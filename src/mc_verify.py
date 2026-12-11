"""Generate a synchronous Lua reference simulator from a microcontroller XML.

Why this exists
---------------
`mc_to_lua.py` produces a *hand-shaped* Lua translation: readable, with the
block-logic pipeline delays collapsed into single-tick dataflow. That is the
right output to fly, but it is also a large hand transcription - a 400-component
controller means 400 chances to mistype an operand, a gain or a sign.

This tool emits an independent, purely mechanical model of the same netlist: a
*synchronous* simulator where every component is exactly one tick behind its
inputs, which is how the game actually evaluates block logic. Drive both with
the same input stream and diff them, and any transcription error in the
conversion shows up immediately.

Because the conversion deliberately collapses pipeline delay, the two will not
be bit-identical - the reference lags by the depth of each signal chain. Compare
with best-lag alignment (shift the reference 0..N ticks and take the minimum
RMS difference). Residuals should then be phase error only:

    exact (0.00%)   counters, memories, thresholds, mode logic
    0.1 - 1%        mid-depth PIDs and mixers
    2 - 4%          the deepest chains
    a real bug      shows up as a wrong constant, sign or operand, not phase

Usage
-----
    python src/mc_verify.py <file.xml>          # -> output/<stem>/<stem>_refsim.lua
    python src/mc_verify.py <file.xml> --stdout

The emitted Lua exposes:
    PIN[<bridge id>] = value      set inputs before each step (composites are
                                  {n = {...}, b = {...}})
    step()                        advance one tick
    V[<component id>]             every component's current output
    gC(<id>)                      read a composite-valued output as {n=,b=}

Bridge ids for each pin are listed in the generated file's header comment.

The block semantics here MUST match the SEMANTICS contract in `mc_to_lua.py`;
if you firm up a `(verify)` claim in one, update the other.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from mc_parser import COMPONENT_TYPES, Component, Microcontroller, parse_file

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Function-block expression variables map to in1..in8 in order.
VARMAP = {"x": 1, "y": 2, "z": 3, "w": 4, "a": 5, "b": 6, "c": 7, "d": 8}

# Function-block builtins -> Lua. `pi2` is the game's 2*pi constant.
# Covers every identifier appearing in expressions across examples/,
# test-controllers/ and the sw-rs samples; extend here when a new one shows up.
FUNCS = {
    "clamp": "clamp", "min": "math.min", "max": "math.max", "abs": "math.abs",
    "sin": "math.sin", "cos": "math.cos", "tan": "math.tan", "asin": "math.asin",
    "acos": "math.acos", "atan": "math.atan", "atan2": "math.atan",
    "sqrt": "math.sqrt", "floor": "math.floor", "ceil": "math.ceil",
    "exp": "math.exp", "log": "math.log", "ln": "math.log",
    "pi2": "PI2", "pi": "math.pi",
    "lerp": "lerp", "len": "vlen", "dist": "vdist", "sgn": "sgn",
    "sign": "sgn", "round": "vround", "deg": "math.deg", "rad": "math.rad",
}


def live_set(mc: Microcontroller) -> set[int]:
    """Components that can reach an output pin (everything else cannot matter)."""
    live: set[int] = set()
    stack = [p.component_id for p in mc.pins if not p.is_input]
    while stack:
        cid = stack.pop()
        if cid in live:
            continue
        live.add(cid)
        comp = mc.components.get(cid)
        if comp is None:
            continue
        stack.extend(w.src for w in comp.all_wires() if w.src not in live)
    return live


def _prop(comp: Component, name: str, default: float = 0.0) -> float:
    if name in comp.props:
        return comp.props[name][1]
    return default


def _attr(comp: Component, name: str, default=None):
    return comp.attrs.get(name, default)


def _num(comp: Component, slot: int) -> str:
    """Lua expression for a number input slot. Unwired reads 0 (the golden rule)."""
    wire = comp.inputs.get(slot)
    return "0" if wire is None else f"gN({wire.src},{wire.out_index})"


def _bool(comp: Component, slot: int) -> str:
    wire = comp.inputs.get(slot)
    return "false" if wire is None else f"gB({wire.src},{wire.out_index})"


def _comp(comp: Component, slot: int) -> str:
    wire = comp.inputs.get(slot)
    return "EMPTY" if wire is None else f"gC({wire.src})"


def translate_expr(expr: str, comp: Component) -> str:
    """Stormworks function-block expression -> Lua source."""
    def sub(match: re.Match[str]) -> str:
        tok = match.group(0)
        if tok in FUNCS:
            return FUNCS[tok]
        if tok in VARMAP:
            return _num(comp, VARMAP[tok])
        raise ValueError(f"unknown identifier {tok!r} in expression {expr!r}")
    return re.sub(r"[A-Za-z_][A-Za-z_0-9]*", sub, expr)


def translate_bool_expr(expr: str, comp: Component) -> str:
    """Boolean function-block expression -> Lua source.

    The block's operators are `&` `|` `!` (plus comparisons); unwired inputs read
    false. Note `&`/`|` must be rewritten before identifiers, since Lua has no
    bitwise-style boolean operators here.
    """
    out = expr.replace("&&", "&").replace("||", "|")
    out = out.replace("&", " and ").replace("|", " or ").replace("!", " not ")

    def sub(match: re.Match[str]) -> str:
        tok = match.group(0)
        if tok in ("and", "or", "not", "true", "false"):
            return tok
        if tok in VARMAP:
            return _bool(comp, VARMAP[tok])
        raise ValueError(f"unknown identifier {tok!r} in bool expression {expr!r}")
    return re.sub(r"[A-Za-z_][A-Za-z_0-9]*", sub, out)


def _duration(comp: Component) -> str:
    """Timer duration in ticks: in2 is the duration, @u picks seconds vs ticks."""
    ticks = (_attr(comp, "u", "0") or "0") == "1"
    val = _num(comp, 2)
    return val if ticks else f"({val}) * 60"


def emit_component(comp: Component, cid: int) -> str:
    """One `NV[id] = ...` assignment for a single component."""
    t = comp.type_id
    if t == 0:
        return f"not {_bool(comp,1)}"
    if t == 1:
        return f"{_bool(comp,1)} and {_bool(comp,2)}"
    if t == 2:
        return f"{_bool(comp,1)} or {_bool(comp,2)}"
    if t == 3:
        return f"({_bool(comp,1)}) ~= ({_bool(comp,2)})"
    if t == 4:
        return f"not ({_bool(comp,1)} and {_bool(comp,2)})"
    if t == 5:
        return f"not ({_bool(comp,1)} or {_bool(comp,2)})"
    if t == 6:
        return f"{_num(comp,1)} + {_num(comp,2)}"
    if t == 7:
        return f"{_num(comp,1)} - {_num(comp,2)}"
    if t == 8:
        return f"{_num(comp,1)} * {_num(comp,2)}"
    if t == 9:
        return f"dvz({_num(comp,1)}, {_num(comp,2)})"
    if t in (10, 36, 45):
        return translate_expr(comp.attrs["e"], comp)
    if t == 11:
        return f"clamp({_num(comp,1)}, {_prop(comp,'min')!r}, {_prop(comp,'max')!r})"
    if t == 12:
        return f"thr({_num(comp,1)}, {_prop(comp,'min')!r}, {_prop(comp,'max')!r})"
    if t == 13:
        init = float(_attr(comp, "memory", _prop(comp, "r", 0.0)))
        return (f"memr({cid}, {_bool(comp,1)}, {_bool(comp,2)}, {_num(comp,3)}, "
                f"{_prop(comp,'r')!r}, {init!r})")
    if t == 14:
        return f"math.abs({_num(comp,1)})"
    if t == 15:
        return repr(_prop(comp, "n"))
    if t == 16:
        return "true"
    if t == 17:
        return f"{_num(comp,1)} > {_num(comp,2)}"
    if t == 18:
        return f"{_num(comp,1)} < {_num(comp,2)}"
    if t in (19, 34):
        # Property slider / number: the saved value `v` is the effective tuning value.
        return repr(_prop(comp, "v"))
    if t == 20:
        # Property dropdown: `v` is the selected item's numeric value.
        return repr(float(_attr(comp, "v", 0) or 0))
    if t == 33:
        # Property toggle. Missing value = default = off (the golden rule).
        return "true" if str(_attr(comp, "v", "0") or "0") not in ("0", "") else "false"
    if t == 58:
        return repr(str(_attr(comp, "v", "") or ""))
    if t == 22:
        return f"swn({_bool(comp,3)}, {_num(comp,1)}, {_num(comp,2)})"
    if t == 27:
        return (f"blink({cid}, {_bool(comp,1)}, "
                f"{float(_attr(comp,'on',1) or 1)!r}, {float(_attr(comp,'off',1) or 1)!r})")
    if t == 39:
        return (f"pidb({cid}, {_num(comp,3)}, {_num(comp,4)}, {_num(comp,5)}, "
                f"{_num(comp,1)}, {_num(comp,2)}, {_bool(comp,6)})")
    if t in (43, 44):
        # Tooltips have no output signal; they exist only for the in-game hover text.
        return "0"
    if t in (46, 47):
        return translate_bool_expr(comp.attrs.get("e", "false"), comp)
    if t == 49:
        return f"ton({cid}, {_bool(comp,1)}, {_duration(comp)})"
    if t == 50:
        return f"tof({cid}, {_bool(comp,1)}, {_duration(comp)})"
    if t == 51:
        return f"rto({cid}, {_bool(comp,1)}, {_duration(comp)}, {_bool(comp,3)})"
    if t == 52:
        return f"rtf({cid}, {_bool(comp,1)}, {_duration(comp)}, {_bool(comp,3)})"
    if t == 54:
        return f"n2b({_num(comp,1)})"
    if t == 55:
        return f"b2n({_comp(comp,1)})"
    if t == 56:
        # An embedded Lua block cannot be modelled from the netlist. Emit a hook so
        # a harness can supply its behaviour; unsupplied it contributes an empty bus.
        return f"luahook({cid}, {_comp(comp,1)})"
    if t == 23:
        return (f"pidb({cid}, {_prop(comp,'kp')!r}, {_prop(comp,'ki')!r}, "
                f"{_prop(comp,'kd')!r}, {_num(comp,1)}, {_num(comp,2)}, {_bool(comp,3)})")
    if t == 26:
        return (f"capb({cid}, {_bool(comp,1)}, {float(_attr(comp,'ct',0) or 0)!r}, "
                f"{float(_attr(comp,'dt',0) or 0)!r})")
    if t == 28:
        return f"ptt({cid}, {_bool(comp,1)})"
    if t == 29:
        i = int(_attr(comp, "i", 0) or 0)
        return f"({_comp(comp,1)}).b[{i+1}] == true"
    if t == 31:
        i = int(_attr(comp, "i", 0) or 0)
        return f"({_comp(comp,1)}).n[{i+1}] or 0"
    if t == 35:
        return f"dlt({cid}, {_num(comp,1)})"
    if t == 37:
        clamped = _attr(comp, "m", "0") == "1"
        return (f"udc({cid}, {_bool(comp,1)}, {_bool(comp,2)}, {_bool(comp,3)}, "
                f"{_prop(comp,'i')!r}, {_prop(comp,'min')!r}, {_prop(comp,'max')!r}, "
                f"{_prop(comp,'r')!r}, {str(clamped).lower()})")
    if t == 38:
        return f"math.fmod({_num(comp,1)}, {_num(comp,2)})"
    if t == 42:
        return f"math.abs({_num(comp,1)} - {_num(comp,2)}) <= {_prop(comp,'e')!r}"
    if t in (40, 41):
        off = int(_attr(comp, "offset", 0) or 0)
        cnt = int(_attr(comp, "count", 1) or 1)
        base = "EMPTY" if comp.passthrough is None else f"gC({comp.passthrough.src})"
        vals = [(_num(comp, k + 1) if t == 40 else _bool(comp, k + 1)) for k in range(cnt)]
        return (f"cw({base}, {off+1}, {'true' if t == 41 else 'false'}, "
                f"{{{', '.join(vals)}}})")
    if t == 48:
        fn = "pfall" if _attr(comp, "m", None) == "0" else "prise"
        return f"{fn}({cid}, {_bool(comp,1)})"
    if t == 53:
        return f"swc({_bool(comp,3)}, {_comp(comp,1)}, {_comp(comp,2)})"
    raise ValueError(f"mc_verify does not model type {t} "
                     f"({COMPONENT_TYPES[t].name}) on component [{cid}]")


RUNTIME = """\
PI2 = math.pi * 2
EMPTY = {n = {}, b = {}}
V, V2, NV, NV2 = {}, {}, {}, {}
PIN = {}
PS, PE, PO = {}, {}, {}   -- pid integral / previous error / previous output
UD = {}                   -- up-down counter state
CON, COFF, CST = {}, {}, {}
EDG, MEMV, JKS = {}, {}, {}
PTTS, PTTE, DLTP, TMR = {}, {}, {}, {}

function clamp(v, lo, hi) return v < lo and lo or (v > hi and hi or v) end
function thr(v, lo, hi) return v >= lo and v <= hi end
function swn(s, on, off) if s then return on else return off end end
function swc(s, on, off) if s then return on else return off end end
function dvz(a, b) if b == 0 then return 0 end return a / b end
function dvz2(a, b) if b == 0 then return 0, true end return a / b, false end
function jct(sw, v) if sw then return v, 0 else return 0, v end end
function lerp(a, b, t) return a + (b - a) * t end
function sgn(v) if v > 0 then return 1 elseif v < 0 then return -1 end return 0 end
function vround(v) return math.floor(v + 0.5) end
function vlen(...)
  local s = 0
  for _, v in ipairs({...}) do s = s + v * v end
  return math.sqrt(s)
end
function vdist(...)
  local t = {...}
  local s, h = 0, #t // 2
  for k = 1, h do local d = t[k] - t[k + h]; s = s + d * d end
  return math.sqrt(s)
end

function gN(id, ix)
  local v = (ix == 1) and V2[id] or V[id]
  if type(v) == "number" then return v end
  return 0
end
function gB(id, ix)
  local v = (ix == 1) and V2[id] or V[id]
  return v == true
end
function gC(id)
  local v = V[id]
  if type(v) == "table" then return v end
  return EMPTY
end

function cw(base, start, isBool, vals)
  local o = {n = {}, b = {}}
  for k, x in pairs(base.n) do o.n[k] = x end
  for k, x in pairs(base.b) do o.b[k] = x end
  for k = 1, #vals do
    if isBool then o.b[start + k - 1] = vals[k] else o.n[start + k - 1] = vals[k] end
  end
  return o
end

-- PID: out = kp*e + ki*sum(e) + kd*(e - e_prev), one step per tick.
-- Inactive zeroes the output and clears the integrator.
function pidb(id, kp, ki, kd, sp, pv, active)
  if not active then PS[id] = 0; PE[id] = 0; PO[id] = 0; return 0 end
  local e = sp - pv
  PS[id] = (PS[id] or 0) + e
  local d = e - (PE[id] or 0)
  PE[id] = e
  PO[id] = kp * e + ki * PS[id] + kd * d
  return PO[id]
end

-- Up/down counter. Powers up at 0; r is applied only through the reset input.
function udc(id, up, down, reset, inc, lo, hi, rv, doClamp)
  UD[id] = UD[id] or 0
  if up then UD[id] = UD[id] + inc end
  if down then UD[id] = UD[id] - inc end
  if reset then UD[id] = rv end
  if doClamp then UD[id] = clamp(UD[id], lo, hi) end
  return UD[id]
end

-- Capacitor: on after `charge` held ct seconds, stays on dt seconds after it drops.
function capb(id, charge, ct, dt)
  if charge then
    CON[id] = (CON[id] or 0) + 1
    COFF[id] = 0
    if CON[id] >= ct * 60 then CST[id] = true end
  else
    CON[id] = 0
    COFF[id] = (COFF[id] or 0) + 1
    if COFF[id] > dt * 60 then CST[id] = false end
  end
  return CST[id] == true
end

-- Pulse: no mode attribute = rising edge, mode 0 = falling edge.
function prise(id, v) local r = v and not EDG[id]; EDG[id] = v; return r == true end
function pfall(id, v) local r = (not v) and EDG[id] == true; EDG[id] = v; return r end

-- Memory register: reset beats set; powers up holding init.
function memr(id, set, reset, value, rv, init)
  if MEMV[id] == nil then MEMV[id] = init end
  if set then MEMV[id] = value end
  if reset then MEMV[id] = rv end
  return MEMV[id]
end

function jkff(id, s, r)
  if s and r then JKS[id] = not JKS[id]
  elseif s then JKS[id] = true
  elseif r then JKS[id] = false end
  local q = JKS[id] == true
  return q, not q
end

function srl(id, s, r)
  if r then JKS[id] = false elseif s then JKS[id] = true end
  local q = JKS[id] == true
  return q, not q
end

function ptt(id, v)
  if v and not PTTE[id] then PTTS[id] = not PTTS[id] end
  PTTE[id] = v
  return PTTS[id] == true
end

function dlt(id, v)
  local d = v - (DLTP[id] or 0)
  DLTP[id] = v
  return d
end

-- Blinker: while control is on, cycle `on` seconds true then `off` seconds false.
function blink(id, control, onS, offS)
  if not control then TMR[id] = 0; return false end
  TMR[id] = (TMR[id] or 0) + 1
  local total = (onS + offS) * 60
  if total <= 0 then return true end
  return (TMR[id] - 1) % total < onS * 60
end

-- TON: true once enable has been continuously on for `ticks`; resets when it drops.
function ton(id, enable, ticks)
  if not enable then TMR[id] = 0; return false end
  TMR[id] = (TMR[id] or 0) + 1
  return TMR[id] >= ticks
end

-- TOF: true while enable is on and for `ticks` after it drops.
function tof(id, enable, ticks)
  if enable then TMR[id] = 0; return true end
  TMR[id] = (TMR[id] or 0) + 1
  return TMR[id] <= ticks
end

-- RTO: accumulates while enable is on; only `reset` clears it.
function rto(id, enable, ticks, reset)
  if reset then TMR[id] = 0; return false end
  if enable then TMR[id] = (TMR[id] or 0) + 1 end
  return (TMR[id] or 0) >= ticks
end

-- RTF: retentive off-delay; only `reset` clears the accumulator.
function rtf(id, enable, ticks, reset)
  if reset then TMR[id] = 0; return false end
  if enable then TMR[id] = 0; return true end
  TMR[id] = (TMR[id] or 0) + 1
  return (TMR[id] or 0) <= ticks
end

-- Number <-> binary composite. (verify: exact bit order/width against the game.)
function n2b(v)
  local o = {n = {}, b = {}}
  local i = math.floor(math.abs(v))
  for k = 1, 32 do o.b[k] = (i % 2) == 1; i = math.floor(i / 2) end
  return o
end
function b2n(bus)
  local v, p = 0, 1
  for k = 1, 32 do
    if bus.b[k] then v = v + p end
    p = p * 2
  end
  return v
end

-- Embedded Lua block. Override LUA[<component id>] = function(inBus) ... end
-- in your harness to model one; by default it contributes an empty bus.
LUA = {}
function luahook(id, inBus)
  local f = LUA[id]
  if f then return f(inBus) end
  return EMPTY
end
"""


def render_sim(mc: Microcontroller) -> str:
    live = live_set(mc)
    body: list[str] = []

    for cid in sorted(live):
        comp = mc.components.get(cid)
        if comp is None:
            continue

        if comp.is_bridge:
            if comp.pin is not None and comp.pin.is_input:
                body.append(f"  NV[{cid}] = PIN[{cid}]")
            else:
                wire = comp.inputs.get(1)
                if wire is None:
                    body.append(f"  NV[{cid}] = 0")
                elif comp.pin is not None and comp.pin.signal == 5:
                    body.append(f"  NV[{cid}] = gC({wire.src})")
                elif comp.pin is not None and comp.pin.signal == 0:
                    body.append(f"  NV[{cid}] = gB({wire.src},{wire.out_index})")
                else:
                    body.append(f"  NV[{cid}] = gN({wire.src},{wire.out_index})")
            continue

        # dual-output components assign both slots (out_index 0 and 1)
        if comp.type_id in (24, 25):
            fn = "srl" if comp.type_id == 24 else "jkff"
            body.append(f"  NV[{cid}], NV2[{cid}] = {fn}({cid}, "
                        f"{_bool(comp,1)}, {_bool(comp,2)})")
            continue
        if comp.type_id == 21:
            # Numerical junction: on-path is output 0, off-path is output 1.
            # Verified by examples/numerical_junction.xml.
            body.append(f"  NV[{cid}], NV2[{cid}] = jct({_bool(comp,2)}, {_num(comp,1)})")
            continue
        if comp.type_id == 9:
            body.append(f"  NV[{cid}], NV2[{cid}] = "
                        f"dvz2({_num(comp,1)}, {_num(comp,2)})")
            continue

        body.append(f"  NV[{cid}] = {emit_component(comp, cid)}")

    pin_doc = "\n".join(
        f"--   {'IN ' if p.is_input else 'OUT'} "
        f"{ {0: 'bool', 1: 'num ', 5: 'comp'}.get(p.signal, '????') } "
        f"PIN[{p.component_id}]  {p.label!r}"
        for p in mc.pins
    )

    return (
        f"-- AUTO-GENERATED by mc_verify.py from {mc.name!r} -- do not edit.\n"
        f"-- Synchronous reference model: every component is one tick behind its\n"
        f"-- inputs, matching how the game evaluates block logic.\n"
        f"--\n"
        f"-- Pins (set PIN[id] before each step(); composites are {{n={{}}, b={{}}}}):\n"
        f"{pin_doc}\n\n"
        f"{RUNTIME}\n"
        f"function step()\n"
        f"  NV, NV2 = {{}}, {{}}\n"
        + "\n".join(body)
        + "\n  V, V2 = NV, NV2\nend\n"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="mc_verify", description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("-o", "--outdir",
                    help="output directory (default: <project>/output/<xml-stem>/)")
    ap.add_argument("--stdout", action="store_true", help="print instead of writing")
    args = ap.parse_args(argv)

    for raw in args.files:
        path = Path(raw)
        for i, mc in enumerate(parse_file(path)):
            sim = render_sim(mc)
            if args.stdout:
                print(sim)
                continue
            suffix = f"_{i}" if i else ""
            outdir = Path(args.outdir) if args.outdir else PROJECT_ROOT / "output" / path.stem
            outdir.mkdir(parents=True, exist_ok=True)
            out = outdir / f"{path.stem}{suffix}_refsim.lua"
            out.write_text(sim, encoding="utf-8")
            n = sim.count("\n  NV[")
            print(f"wrote {out}  ({n} component assignments)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
