#!/usr/bin/env python3
"""mc_to_lua - Stormworks microcontroller XML -> documented Lua script, via the claude CLI.

Pipeline: deterministic part first (parse the XML into the exact netlist with
mc2lua), then hand that ground truth plus a per-component semantics cheat-sheet to
`claude -p` (headless Claude Code) for the part that needs understanding: explaining
what the MC does end-to-end and synthesizing one readable, ready-to-paste Lua script
that reproduces it.

Outputs, next to the input (or -o DIR):
  <stem>.analysis.md   full model response: end-to-end explanation, I/O contract,
                       assumptions, and the script
  <stem>.lua           the extracted Lua script alone

Usage:
  python src/mc_to_lua.py examples/pid_advanced_example.xml
  python src/mc_to_lua.py file.xml --model opus --timeout 600
  python src/mc_to_lua.py file.xml --prompt-only     # write prompt, don't invoke claude
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

from mc_parser import COMPONENT_TYPES, Microcontroller, parse_file, render_view

# ---------------------------------------------------------------------------
# Component semantics cheat-sheet (game behavior, for the prompt)
# ---------------------------------------------------------------------------
# One line per type. Wording matters: this is what the model uses to translate.
# "(verify)" marks behavior not yet pinned down by in-game testing.

SEMANTICS: dict[int, str] = {
    0:  "NOT: out = not a.",
    1:  "AND: out = a and b.",
    2:  "OR: out = a or b.",
    3:  "XOR: out = a ~= b.",
    4:  "NAND: out = not (a and b).",
    5:  "NOR: out = not (a or b).",
    6:  "Add: out = a + b.",
    7:  "Subtract: out = a - b.",
    8:  "Multiply: out = a * b.",
    9:  "Divide: out = a / b; second output 'div_by_zero' is true when b == 0.",
    10: "Function(3): out = expression e with x,y,z = in1..in3; unwired variables read 0.",
    11: "Clamp: out = math.min(math.max(value, min), max).",
    12: "Threshold: out(bool) = (min <= value <= max).",
    13: "Memory Register: while set is on, stored <- value each tick; while reset is on, "
        "stored <- reset value r (reset wins over set, verify); out = stored. Stateful.",
    14: "Abs: out = math.abs(value).",
    15: "Constant Number: out = n, always.",
    16: "Constant On: out = true, always.",
    17: "Greater Than: out = a > b.",
    18: "Less Than: out = a < b.",
    19: "Property Slider: out = the microcontroller property named @name "
        "(translate to property.getNumber(name)); min/max/int describe the slider UI, "
        "v is the currently-saved value (use as the effective tuning value).",
    20: "Property Dropdown: out = number value of the selected item of property @name "
        "(translate to property.getNumber(name)); items list label=value pairs.",
    21: "Numerical Junction: routes value by switch. switch on: 'on path' out = value, "
        "'off path' out = 0; switch off: 'off path' out = value, 'on path' out = 0.",
    22: "Numerical Switchbox: out = switch and if_on or if_off.",
    23: "PID: classic PID on (setpoint - process_var) with constant gains kp/ki/kd, "
        "runs at 60 ticks/s while active is on; inactive: output 0 and integral resets (verify).",
    24: "SR Latch: set -> Q=true, reset -> Q=false (reset priority, verify); outputs Q and not-Q. Stateful.",
    25: "JK Flip-Flop: set/reset like SR, but both on toggles Q (verify edge behavior). Stateful.",
    26: "Capacitor: charges while input on (time constant ct seconds), output stays true "
        "until discharged (dt seconds) after input off - smooths/latches pulses. Stateful.",
    27: "Blinker: while control on, output cycles true for @on seconds then false for @off seconds. Stateful.",
    28: "Push To Toggle: rising edge on input toggles the stored output. Stateful.",
    29: "Composite Read Bool: out = bool channel N of the composite input "
        "(channel shown in netlist; if 'from in2', channel number comes from the in2 signal).",
    30: "LEGACY Composite Write Bool: copies composite input, overwrites one bool channel with value.",
    31: "Composite Read Number: like Composite Read Bool but number channels.",
    32: "LEGACY Composite Write Number: like legacy write bool but number channel.",
    33: "Property Toggle: out = property.getBool(name).",
    34: "Property Number: out = property.getNumber(name); v is the saved value.",
    35: "Delta: out = value - value_previous_tick. Stateful.",
    36: "Function(8): expression e with x,y,z,w,a,b,c,d = in1..in8.",
    37: "Up/Down Counter: counter += i while up on, -= i while down on (per tick, verify "
        "edge vs held); reset sets counter = r; if m==1 clamp to [min,max]; out = counter. Stateful.",
    38: "Modulo: out = math.fmod(a, b).",
    39: "PID (Advanced): like PID but gains P/I/D are runtime signal inputs.",
    40: "Composite Write Number: output composite = pass-through composite (or empty if "
        "unwired) with number channels [start..start+count-1] overwritten by value inputs "
        "in order; start shown in netlist (or from inoff signal).",
    41: "Composite Write Bool: same but bool channels.",
    42: "Equal: out = math.abs(a - b) <= epsilon e.",
    43: "Tooltip (Number): shows label+value when hovering the MC in-game; mode 0=always, "
        "1=only if error signal, 2=only if no error. NO effect on signals - document as comment.",
    44: "Tooltip (Bool): shows @on/@off text per display signal; no signal effect.",
    45: "Function(1): expression e with x = in1.",
    46: "Boolean Function(4): boolean expression e with x,y,z,w = in1..in4; ops & | and "
        "comparisons; unwired inputs read false.",
    47: "Boolean Function(8): same with x,y,z,w,a,b,c,d.",
    48: "Pulse: one-tick pulse on input edge; mode absent = off->on edge, 0 = on->off edge, "
        "2 = 'always' (verify meaning). Stateful.",
    49: "Timer TON (on-delay): 'complete' turns true after enable has been continuously on "
        "for duration (units @u: 0=seconds, 1=ticks); resets when enable drops. Stateful.",
    50: "Timer TOF (off-delay): 'timing' true while enable on and stays true for duration "
        "after enable drops. Stateful.",
    51: "Timer RTO (retentive on): accumulates time while enable on; 'complete' when "
        "accumulated >= duration; only reset input clears. Stateful.",
    52: "Timer RTF (retentive off): retentive variant of TOF with reset input. Stateful.",
    53: "Composite Switchbox: out composite = switch and if_on or if_off (whole bus).",
    54: "Number -> Composite Binary: encodes the number's binary representation onto "
        "composite bool channels (verify exact encoding).",
    55: "Composite Binary -> Number: inverse of 54.",
    56: "Lua Script block: runs the embedded script; its composite_in feeds "
        "input.getNumber/getBool inside that script, its composite_out is what the script "
        "writes via output.setNumber/setBool. video_in/video_out for screens. INLINE its "
        "logic into your translation (its channel numbers refer to ITS composite wiring, "
        "shown in the netlist).",
    57: "Video Switchbox: pass if_on or if_off video by switch.",
    58: "Property Text: property.getText(name); no logic pins.",
    59: "Audio Switchbox: pass if_on or if_off audio by switch.",
}

def channel_demand(mc: Microcontroller) -> str:
    """Best-effort tally of composite channel demand, for the prompt.

    Counts the MC's number/bool pins and, for each composite pin, the channels that
    composite reads/writes directly attached to it touch. Consumers that take the whole
    bus (switchboxes, Lua blocks, pass-throughs) are flagged as opaque - the model must
    budget those from the netlist.
    """
    lines: list[str] = []
    for direction, pins in (("INPUT", [p for p in mc.pins if p.is_input]),
                            ("OUTPUT", [p for p in mc.pins if not p.is_input])):
        nums = sum(1 for p in pins if p.signal == 1)
        bools = sum(1 for p in pins if p.signal == 0)
        comps = [p for p in pins if p.signal == 5]
        lines.append(f"- {direction} side: {nums} number pin(s), {bools} bool pin(s), "
                     f"{len(comps)} composite pin(s).")
        for pin in comps:
            num_ch: set[int] = set()
            bool_ch: set[int] = set()
            opaque = False
            variable = False
            if pin.is_input:
                for comp in mc.components.values():
                    if comp.is_bridge:
                        continue
                    hits = [w for w in comp.all_wires() if w.src == pin.component_id]
                    if not hits:
                        continue
                    if comp.type_id in (29, 31):
                        i = int(comp.attrs.get("i", 0))
                        if i == -1:
                            variable = True
                        else:
                            (bool_ch if comp.type_id == 29 else num_ch).add(i + 1)
                    else:
                        opaque = True
            else:
                # walk the write chain feeding this output pin
                bridge = mc.components.get(pin.component_id)
                cur = bridge.inputs.get(1) if bridge else None
                while cur is not None:
                    comp = mc.components.get(cur.src)
                    if comp is None or comp.is_bridge:
                        break
                    if comp.type_id in (40, 41):
                        off = int(comp.attrs.get("offset", 0))
                        cnt = int(comp.attrs.get("count", 1))
                        if off == -1:
                            variable = True
                        else:
                            tgt = bool_ch if comp.type_id == 41 else num_ch
                            tgt.update(range(off + 1, off + cnt + 1))
                        cur = comp.passthrough
                    else:
                        opaque = True
                        break
            desc = []
            if num_ch:
                desc.append(f"number ch {sorted(num_ch)}")
            if bool_ch:
                desc.append(f"bool ch {sorted(bool_ch)}")
            if variable:
                desc.append("VARIABLE channel selection (budget the full range it can address)")
            if opaque:
                desc.append("whole bus used opaquely (switchbox/Lua/pass-through - budget from netlist)")
            lines.append(f'  - composite pin "{pin.label}": '
                         + ("; ".join(desc) if desc else "no attached readers/writers found"))
    return "\n".join(lines)


GENERAL_RULES = """\
GAME MODEL (ground rules for translation):
- The MC runs at 60 ticks/second. In the block editor EVERY component adds one tick of
  pipeline delay; in Lua the whole dataflow collapses into a single onTick() evaluated in
  topological order. That is normally fine (uniform latency shrinks), BUT feedback loops
  and stateful blocks (memory, latches, counters, timers, delta, capacitor, blinker,
  pulse, PID integral) must keep explicit state variables updated once per tick.
- Unwired inputs read 0 / false. Numbers are floats. Channel numbers in the netlist are
  ALREADY 1-based (ready for input.getNumber(ch) / output.setNumber(ch, v)).
- Property blocks map to property.getNumber / property.getBool / property.getText with
  the same property name string.
- Composite pins on the MC boundary: an MC input pin of type composite arrives in Lua as
  the script's composite input channels; composite output pins are built with
  output.setNumber/setBool. If the original MC has MULTIPLE composite pins or non-composite
  pins, you cannot wire them 1:1 into a single Lua script block - design a clear channel
  mapping and document it (see OUTPUT REQUIREMENTS).
- Available Lua: onTick(), onDraw(), input.getNumber/getBool, output.setNumber/setBool,
  property.getNumber/getBool/getText, math.*, string.*, table.*, pairs/ipairs/tostring/
  tonumber. math.atan(y, x) is the 2-arg form. No os/io/require.

CHANNEL BUDGET (hard constraint - design like a smart Stormworks builder):
- A Lua script block has exactly ONE composite input and ONE composite output, each
  carrying 32 number channels + 32 bool channels. Every original pin and composite
  channel you keep must fit that budget on each script's bus.
- Work the budget in this order:
  1. Drop channels that are provably unused (nothing reads them) - document each drop.
  2. If BOOL channels run out: carry bools on spare NUMBER channels as 0/1 and read
     them with `v > 0`. If numbers are also scarce, pack several bools into one number
     as a bitmask (integer-exact up to 2^24) - document the bit layout.
  3. If NUMBER channels run out: reuse channels that are documented as mutually
     exclusive (e.g. mode-gated), or combine values that are only ever used summed.
  4. If one script still cannot fit: SPLIT the controller into two or more Lua scripts,
     partitioned along subsystem boundaries with the fewest cross-signals (the way a
     builder would put e.g. stabilization and navigation in separate MCs). Each script
     gets its own composite bus; route shared intermediate values out of one script's
     output channels into the next script's input bus. Remember each hop adds 1 tick -
     never split a feedback loop across scripts. Document every bus completely,
     including the wiring between scripts.
- State plainly in the I/O contract how many channels each bus uses out of 32+32.
"""

OUTPUT_REQUIREMENTS = """\
OUTPUT REQUIREMENTS - respond in exactly this structure (markdown):
1. `# <MC name> - analysis`
2. `## What it does` - plain-language end-to-end explanation of the controller: each
   output, what drives it, what the modes/properties do. Write it so a pilot/builder
   who has never seen the internals understands the behavior.
3. `## I/O contract` - a table mapping every original MC pin to composite channels
   (your chosen mapping), plus every property name used, plus per-bus channel usage
   totals (n/32 numbers, n/32 bools). If you split into multiple scripts: one bus map
   per script AND a wiring table showing which output channels of one script feed which
   input channels of another.
4. `## Translation notes` - where you collapsed pipeline delays, how you implemented
   each stateful block, anything the embedded Lua scripts did that you inlined, any
   channel-budget measures taken (drops, bools-as-numbers, packing, splits),
   assumptions and uncertainties (mark anything you were not sure of).
5. `## Script` (or `## Scripts`) - the complete, ready-to-paste Lua script(s). Each
   script goes in its own ```lua fence preceded by a `### Script N - <role>` heading
   when there is more than one. IMPORTANT: ```lua fences are reserved for final
   scripts only - never use them for snippets in the notes sections.
   Style rules: readable first (an external minifier handles size); global variables,
   avoid `local` unless necessary; constants and tuning values at the top; all logic in
   onTick(); onDraw() only if the original had screen output; clamp outputs before
   writing them; comment each section with which original components it replaces
   (reference their [ids]).
Do not use any tools; answer directly from the netlist below.
"""


def build_prompt(mc: Microcontroller, netlist: str) -> str:
    present = sorted({c.type_id for c in mc.components.values() if not c.is_bridge})
    cheat = "\n".join(
        f"- type {t} {COMPONENT_TYPES[t].name}: {SEMANTICS.get(t, '(no semantics on file)')}"
        for t in present if t in COMPONENT_TYPES
    )
    return f"""\
You are converting a Stormworks microcontroller (block logic) into a single Lua script
for a Stormworks Lua Script block. Below is the EXACT netlist extracted from the game
XML: every pin, every component with its type/properties, every wire (topologically
sorted, `inN (slotname) <- [source]`), and every embedded Lua script verbatim.

Understand the controller end-to-end first, then document it and translate it.

{GENERAL_RULES}
ESTIMATED CHANNEL DEMAND (deterministic pre-scan - verify against the netlist):
{channel_demand(mc)}

COMPONENT SEMANTICS for the types present in this MC:
{cheat}

{OUTPUT_REQUIREMENTS}
=== NETLIST ===
{netlist}
"""


# ---------------------------------------------------------------------------
# claude CLI invocation
# ---------------------------------------------------------------------------

def run_claude(prompt: str, model: str | None, timeout: int) -> str:
    exe = shutil.which("claude")
    if exe is None:
        raise FileNotFoundError(
            "claude CLI not found on PATH - install Claude Code or use --prompt-only")
    cmd = [exe, "-p", "--output-format", "text"]
    if model:
        cmd += ["--model", model]
    if exe.lower().endswith((".cmd", ".bat")):
        cmd = ["cmd", "/c", *cmd]
    proc = subprocess.run(
        cmd, input=prompt, capture_output=True, text=True,
        encoding="utf-8", timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"claude exited {proc.returncode}:\n{proc.stderr[-2000:]}")
    return proc.stdout


def extract_lua(response: str) -> list[str]:
    """Pull every ```lua fenced block out of the response (prompt reserves the
    fence for final scripts - one block per script when the MC was split)."""
    blocks = re.findall(r"```lua\s*\n(.*?)```", response, flags=re.DOTALL)
    return [b.strip() + "\n" for b in blocks]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mc_to_lua", description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("-o", "--outdir",
                    help="output directory (default: <project>/output/<xml-stem>/)")
    ap.add_argument("--model", help="model override passed to claude --model")
    ap.add_argument("--timeout", type=int, default=900, help="claude timeout in seconds")
    ap.add_argument("--prompt-only", action="store_true",
                    help="write <stem>.prompt.md and stop (no claude invocation)")
    args = ap.parse_args(argv)

    for raw in args.files:
        path = Path(raw)
        outdir = Path(args.outdir) if args.outdir else PROJECT_ROOT / "output" / path.stem
        outdir.mkdir(parents=True, exist_ok=True)
        for i, mc in enumerate(parse_file(path)):
            suffix = f"_{i}" if i else ""
            stem = path.stem + suffix
            netlist = render_view(mc)
            prompt = build_prompt(mc, netlist)

            if args.prompt_only:
                p = outdir / f"{stem}.prompt.md"
                p.write_text(prompt, encoding="utf-8")
                print(f"wrote {p}")
                continue

            print(f"converting '{mc.name}' "
                  f"({sum(1 for c in mc.components.values() if not c.is_bridge)} components) "
                  f"via claude...", flush=True)
            response = run_claude(prompt, args.model, args.timeout)

            analysis = outdir / f"{stem}.analysis.md"
            analysis.write_text(response, encoding="utf-8")
            print(f"wrote {analysis}")

            scripts = extract_lua(response)
            if not scripts:
                print("!! no ```lua block found in response - see analysis file",
                      file=sys.stderr)
                return 1
            for n, lua in enumerate(scripts, 1):
                name = f"{stem}.lua" if len(scripts) == 1 else f"{stem}.script{n}.lua"
                lua_path = outdir / name
                lua_path.write_text(lua, encoding="utf-8")
                print(f"wrote {lua_path} ({len(lua.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
