#!/usr/bin/env python3
"""mc_parser - Stormworks microcontroller XML parser core + plaintext netlist view.

This module owns the IR (Pin/Wire/Component/Microcontroller), the component type
tables, and the readable netlist renderer. The user-facing tools import it:
  mc_tree.py    - visual node-tree documents (markdown + mermaid)
  mc_to_lua.py  - Lua conversion via the claude CLI
  mc_organize.py - canvas layout cleanup for messy MCs

Format knowledge lives in docs/xml-format.md and docs/component-types.md; this file must
never contradict them. Unknown type ids are rendered as `UNKNOWN(type=N)` and reported
as warnings, never crashed on: graceful degradation is what keeps a 400-component MC
readable.

Usage:
  python src/mc_parser.py view examples/and_gate.xml
  python src/mc_parser.py view examples/*.xml
"""

from __future__ import annotations

import argparse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Format tables (mirror docs/ - keep in sync)
# ---------------------------------------------------------------------------

SIGNAL_TYPES = {
    0: "bool", 1: "number", 2: "power", 3: "fluid",
    4: "electric", 5: "composite", 6: "video", 7: "audio", 8: "rope",
}  # 2/3/4/8 not normally available in-game (sw-rs types.rs)

# components_bridge <c type=N>: (signal, "in"/"out" from the vehicle's perspective).
# "in" pins are SOURCES on the canvas; "out" pins are SINKS (they carry one in1).
# 0-5 verified by examples/; 6-9 confirmed by sw-rs BridgeComponentType enum.
BRIDGE_TYPES = {
    0: ("bool", "in"), 1: ("bool", "out"),
    2: ("number", "in"), 3: ("number", "out"),
    4: ("composite", "in"), 5: ("composite", "out"),
    6: ("video", "in"), 7: ("video", "out"),
    8: ("audio", "in"), 9: ("audio", "out"),
}


@dataclass(frozen=True)
class ComponentSpec:
    name: str
    slots: tuple[str, ...] = ()    # display names for in1..inN ("" = generic)
    outputs: tuple[str, ...] = ()  # names when >1 output (node_index picks one)
    verified: bool = False


# Complete table for game component types 0..59.
# verified=True means confirmed against a game-generated XML in this repo (examples/ or
# references/sw-rs/samples/). Names/slots for the rest come from the sw-rs Rust library
# (references/sw-rs/src/components_mod.rs), which round-trips real files - treat as
# near-authoritative but keep the tag honest in docs/component-types.md.
COMPONENT_TYPES: dict[int, ComponentSpec] = {
    0:  ComponentSpec("NOT", ("a",), verified=True),
    1:  ComponentSpec("AND", ("a", "b"), verified=True),
    2:  ComponentSpec("OR", ("a", "b"), verified=True),
    3:  ComponentSpec("XOR", ("a", "b"), verified=True),
    4:  ComponentSpec("NAND", ("a", "b"), verified=True),
    5:  ComponentSpec("NOR", ("a", "b"), verified=True),
    6:  ComponentSpec("Add", ("a", "b"), verified=True),
    7:  ComponentSpec("Subtract", ("a", "b"), verified=True),
    8:  ComponentSpec("Multiply", ("a", "b"), verified=True),
    9:  ComponentSpec("Divide", ("a", "b"), outputs=("out", "div_by_zero"), verified=True),
    10: ComponentSpec("Function", ("x", "y", "z"), verified=True),
    11: ComponentSpec("Clamp", ("value",), verified=True),
    12: ComponentSpec("Threshold", ("value",), verified=True),
    13: ComponentSpec("MemoryRegister", ("set", "reset", "value"), verified=True),
    14: ComponentSpec("Abs", ("value",), verified=True),
    15: ComponentSpec("ConstantNumber", verified=True),
    16: ComponentSpec("ConstantOn", verified=True),
    17: ComponentSpec("GreaterThan", ("a", "b"), verified=True),
    18: ComponentSpec("LessThan", ("a", "b"), verified=True),
    19: ComponentSpec("PropertySlider", verified=True),      # props: min, max, int, v; @name
    20: ComponentSpec("PropertyDropdown", verified=True),    # @name + <items><i l=..><v ../></i>...
    21: ComponentSpec("NumericalJunction", ("value", "switch"),
                      outputs=("on path", "off path"), verified=True),
    22: ComponentSpec("NumericalSwitchbox", ("if_on", "if_off", "switch"), verified=True),
    23: ComponentSpec("PID", ("setpoint", "process_var", "active"), verified=True),
    24: ComponentSpec("SRLatch", ("set", "reset"), outputs=("out", "not_out"), verified=True),
    25: ComponentSpec("JKFlipFlop", ("set", "reset"), outputs=("out", "not_out"), verified=True),
    26: ComponentSpec("Capacitor", ("charge",), verified=True),   # @ct/@dt (default 1)
    27: ComponentSpec("Blinker", ("control",), verified=True),    # @on/@off durations (default 1)
    28: ComponentSpec("PushToToggle", ("toggle",), verified=True),
    29: ComponentSpec("CompositeReadBool", ("composite", "variable_channel"), verified=True),
    30: ComponentSpec("OldCompositeWriteBool", ("composite", "value"), verified=True),  # legacy single-channel, @i
    31: ComponentSpec("CompositeReadNumber", ("composite", "variable_channel"), verified=True),
    32: ComponentSpec("OldCompositeWriteNumber", ("composite", "value"), verified=True),
    33: ComponentSpec("PropertyToggle", verified=True),      # @n/@on/@off/@v
    34: ComponentSpec("PropertyNumber", verified=True),
    35: ComponentSpec("Delta", ("value",), verified=True),
    36: ComponentSpec("Function8", ("x", "y", "z", "w", "a", "b", "c", "d"), verified=True),
    37: ComponentSpec("UpDownCounter", ("up", "down", "reset"), verified=True),  # @m: 1 = clamp to min/max
    38: ComponentSpec("Modulo", ("a", "b"), verified=True),
    39: ComponentSpec("AdvancedPID", ("setpoint", "process_var", "P", "I", "D", "active"), verified=True),
    40: ComponentSpec("CompositeWriteNumber", (), verified=True),   # inc + in1..in32 + inoff
    41: ComponentSpec("CompositeWriteBool", (), verified=True),
    42: ComponentSpec("Equal", ("a", "b"), verified=True),   # element <e> = epsilon (NOT the @e expression attr)
    43: ComponentSpec("TooltipNumber", ("value", "is_error"), verified=True),  # @l label, @m 0=always/1=error/2=no-error
    44: ComponentSpec("TooltipBool", ("display",), verified=True),  # @l/@on/@off/@m
    45: ComponentSpec("Function1", ("x",), verified=True),
    46: ComponentSpec("BoolFunction4", ("x", "y", "z", "w"), verified=True),
    47: ComponentSpec("BoolFunction8", ("x", "y", "z", "w", "a", "b", "c", "d"), verified=True),
    48: ComponentSpec("Pulse", ("input",), verified=True),   # @m: absent=off->on, 0=on->off, 2=always
    49: ComponentSpec("TimerTON", ("enable", "duration"), outputs=("complete",), verified=True),  # @u: 0=sec 1=tick
    50: ComponentSpec("TimerTOF", ("enable", "duration"), outputs=("timing",), verified=True),
    51: ComponentSpec("TimerRTO", ("enable", "duration", "reset"), outputs=("complete",), verified=True),
    52: ComponentSpec("TimerRTF", ("enable", "duration", "reset"), outputs=("timing",), verified=True),
    53: ComponentSpec("CompositeSwitchbox", ("if_on", "if_off", "switch"), verified=True),
    54: ComponentSpec("NumberToCompositeBinary", ("value",), verified=True),
    55: ComponentSpec("CompositeBinaryToNumber", ("composite",), verified=True),
    56: ComponentSpec("LuaScript", ("composite_in", "video_in"),
                      outputs=("composite_out", "video_out"), verified=True),
    57: ComponentSpec("VideoSwitchbox", ("if_on", "if_off", "switch"), verified=True),
    58: ComponentSpec("PropertyText", verified=True),        # @n/@v; no logic outputs
    59: ComponentSpec("AudioSwitchbox", ("if_on", "if_off", "switch"), verified=True),
}

# component types whose channel selector attrs are 0-based vs the 1-based in-game UI
CHANNEL_READ_TYPES = {29, 31}    # attr i:  channel = i + 1
CHANNEL_WRITE_TYPES = {40, 41}   # attrs offset/count: channels offset+1 .. offset+count


# ---------------------------------------------------------------------------
# Intermediate representation
# ---------------------------------------------------------------------------

@dataclass
class Pin:
    """An external node on the MC enclosure (<nodes><n>)."""
    node_id: int
    component_id: int          # bridge component on the canvas
    label: str
    is_input: bool             # mode=1
    signal: int                # SIGNAL_TYPES key
    x: int = 0
    z: int = 0


@dataclass(frozen=True)
class Wire:
    """A connection stored on the consumer: source component + which of its outputs.

    node_index is 0-based and omitted from the XML when 0 (the default output).
    Verified by numerical_junction.xml: on-path = output 0, off-path = output 1.
    """
    src: int
    out_index: int = 0


@dataclass
class Component:
    """One canvas object from <components> or <components_bridge>."""
    id: int
    type_id: int
    is_bridge: bool
    pos: tuple[float, float] = (0.0, 0.0)
    inputs: dict[int, Wire] = field(default_factory=dict)    # slot (in1..inN) -> wire
    passthrough: Wire | None = None                          # <inc .../> composite pass-through
    var_offset: Wire | None = None                           # <inoff .../> variable start channel (offset=-1)
    attrs: dict[str, str] = field(default_factory=dict)      # extra <object> attrs (e, count, script, ...)
    props: dict[str, tuple[str, float]] = field(default_factory=dict)  # child <name text value>
    pin: Pin | None = None     # back-link for bridges

    def all_wires(self) -> list[Wire]:
        wires = list(self.inputs.values())
        if self.passthrough is not None:
            wires.append(self.passthrough)
        if self.var_offset is not None:
            wires.append(self.var_offset)
        return wires


@dataclass
class Microcontroller:
    name: str
    description: str
    width: int
    length: int
    pins: list[Pin] = field(default_factory=list)
    components: dict[int, Component] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def consumers_of(self, comp_id: int) -> list[Component]:
        out = []
        for c in self.components.values():
            if any(w.src == comp_id for w in c.all_wires()):
                out.append(c)
        return out


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _int(el: ET.Element, attr: str, default: int = 0) -> int:
    return int(el.get(attr, default))


def _parse_component(c_el: ET.Element, is_bridge: bool, mc: Microcontroller) -> Component | None:
    obj = c_el.find("object")
    if obj is None:
        mc.warnings.append("component <c> without <object> - skipped")
        return None
    comp = Component(id=_int(obj, "id"), type_id=_int(c_el, "type"), is_bridge=is_bridge)
    comp.attrs = {k: v for k, v in obj.attrib.items() if k != "id"}
    for child in obj:
        tag = child.tag
        if tag == "pos":
            comp.pos = (float(child.get("x", 0)), float(child.get("y", 0)))
        elif (tag.startswith("in") and tag[2:].isdigit()) or tag in ("inc", "inoff"):
            # connection element; may be EMPTY (<in2/>) = unconnected slot
            src = child.get("component_id")
            if src is not None:
                wire = Wire(src=int(src), out_index=int(child.get("node_index", 0)))
                if tag == "inc":
                    comp.passthrough = wire   # composite write pass-through
                elif tag == "inoff":
                    comp.var_offset = wire    # composite write variable start channel
                else:
                    comp.inputs[int(tag[2:])] = wire
        elif tag.startswith("out") and tag[3:].isdigit():
            pass  # runtime output-value state (<out1><v .../></out1>) - not logic; ignore
        elif tag == "items":  # PropertyDropdown: <items><i l="label"><v text value/></i>...</items>
            entries = []
            for item in child.iter("i"):
                v = item.find("v")
                entries.append(f'{item.get("l", "?")!r}={v.get("value", "0") if v is not None else "?"}')
            comp.attrs["items"] = ", ".join(entries)
        else:  # property element: <kp text="5" value="5"/>, <r text="0"/>, ...
            comp.props[tag] = (child.get("text", ""), float(child.get("value", 0)))
    return comp


def parse_mc(def_el: ET.Element) -> Microcontroller:
    mc = Microcontroller(
        name=def_el.get("name", "?"),
        description=def_el.get("description", ""),
        width=_int(def_el, "width", 1),
        length=_int(def_el, "length", 1),
    )
    for n in def_el.iterfind("./nodes/n"):
        node = n.find("node")
        if node is None:
            continue
        posel = node.find("position")
        mc.pins.append(Pin(
            node_id=_int(n, "id"),
            component_id=_int(n, "component_id"),
            label=node.get("label", ""),
            is_input=_int(node, "mode") == 1,
            signal=_int(node, "type"),
            x=_int(posel, "x") if posel is not None else 0,
            z=_int(posel, "z") if posel is not None else 0,
        ))
    for xpath, is_bridge in (("./group/components/c", False),
                             ("./group/components_bridge/c", True)):
        for c_el in def_el.iterfind(xpath):
            comp = _parse_component(c_el, is_bridge, mc)
            if comp is not None:
                if comp.id in mc.components:
                    mc.warnings.append(f"duplicate component id {comp.id}")
                mc.components[comp.id] = comp

    # cross-link pins <-> bridge components; validate
    for pin in mc.pins:
        bridge = mc.components.get(pin.component_id)
        if bridge is None:
            mc.warnings.append(f"pin '{pin.label}' points at missing component {pin.component_id}")
            continue
        bridge.pin = pin
        expect = (SIGNAL_TYPES.get(pin.signal, "?"), "in" if pin.is_input else "out")
        if BRIDGE_TYPES.get(bridge.type_id) != expect:
            mc.warnings.append(
                f"pin '{pin.label}' is {expect} but bridge [{bridge.id}] has type {bridge.type_id}")
    for comp in mc.components.values():
        if not comp.is_bridge and comp.type_id not in COMPONENT_TYPES:
            mc.warnings.append(f"[{comp.id}] unknown component type {comp.type_id} "
                               f"(attrs={comp.attrs or '{}'}) - add it to docs/component-types.md")
        for wire in comp.all_wires():
            if wire.src not in mc.components:
                mc.warnings.append(f"[{comp.id}] wire references missing component {wire.src}")
    return mc


def _escape_attr_newlines(text: str) -> str:
    """Protect literal newlines/tabs inside attribute values from XML normalization.

    Stormworks writes Lua source into the `script="..."` attribute with LITERAL
    newlines and tabs. The XML spec forces conforming parsers (incl. ElementTree) to
    normalize those to spaces, which destroys Lua line structure (`--` comments then
    swallow the rest of the script). Replacing them with character references
    (&#10; &#9; &#13;) before parsing makes ElementTree preserve them.

    The game delimits attribute values with double quotes normally but switches to
    SINGLE quotes when the value contains a literal `"` (seen in sw-rs escape_test.xml;
    their quick-xml fork exists to reproduce this). So track tag/quote state properly:
    inside a tag, the first quote char opens a value and only the same char closes it.
    Assumes no comments/CDATA - game files have neither.
    """
    out: list[str] = []
    in_tag = False
    quote: str | None = None   # delimiter of the attr value we're inside, else None
    for ch in text:
        if quote is not None:
            if ch == quote:
                quote = None
                out.append(ch)
            elif ch == "\n":
                out.append("&#10;")
            elif ch == "\r":
                out.append("&#13;")
            elif ch == "\t":
                out.append("&#9;")
            else:
                out.append(ch)
        elif in_tag:
            if ch in ('"', "'"):
                quote = ch
            elif ch == ">":
                in_tag = False
            out.append(ch)
        else:
            if ch == "<":
                in_tag = True
            out.append(ch)
    return "".join(out)


def parse_file(path: Path) -> list[Microcontroller]:
    """Accepts a vehicle export OR a standalone microprocessor file."""
    raw = path.read_text(encoding="utf-8")
    root = ET.fromstring(_escape_attr_newlines(raw))
    if root.tag in ("microprocessor", "microprocessor_definition"):
        return [parse_mc(root)]
    defs = list(root.iter("microprocessor_definition"))
    return [parse_mc(d) for d in defs]


# ---------------------------------------------------------------------------
# Readable view (Phase 0 output)
# ---------------------------------------------------------------------------

def _topo_order(mc: Microcontroller) -> list[Component]:
    """Kahn's algorithm; feedback cycles are appended at the end, flagged by caller."""
    indeg = {cid: 0 for cid in mc.components}
    for comp in mc.components.values():
        indeg[comp.id] += sum(1 for w in comp.all_wires() if w.src in indeg)
    ready = sorted(cid for cid, d in indeg.items() if d == 0)
    order: list[Component] = []
    while ready:
        cid = ready.pop(0)
        order.append(mc.components[cid])
        for consumer in mc.consumers_of(cid):
            indeg[consumer.id] -= sum(1 for w in consumer.all_wires() if w.src == cid)
            if indeg[consumer.id] == 0:
                ready.append(consumer.id)
        ready.sort()
    leftover = sorted(cid for cid in mc.components if mc.components[cid] not in order)
    order.extend(mc.components[cid] for cid in leftover)  # cycle members
    return order


def _describe(comp: Component) -> str:
    """Short name for a component when referenced as a wire source."""
    if comp.is_bridge and comp.pin is not None:
        return f'pin "{comp.pin.label}"'
    spec = COMPONENT_TYPES.get(comp.type_id)
    return spec.name if spec and not comp.is_bridge else f"type{comp.type_id}"


def render_view(mc: Microcontroller) -> str:
    L: list[str] = []
    L.append(f'MICROCONTROLLER "{mc.name}"  ({mc.width}x{mc.length})')
    if mc.description and mc.description != "No description set.":
        L.append(f"  {mc.description}")
    L.append("")

    L.append("PINS (grid x,z | direction | signal | label | canvas bridge):")
    for pin in sorted(mc.pins, key=lambda p: (p.x, p.z)):
        L.append(f"  ({pin.x},{pin.z})  {'IN ' if pin.is_input else 'OUT'}  "
                 f"{SIGNAL_TYPES.get(pin.signal, f'?{pin.signal}'):9s}  "
                 f'"{pin.label}"  -> [{pin.component_id}]')
    if not mc.pins:
        L.append("  (none)")
    L.append("")

    order = _topo_order(mc)
    in_cycle = {c.id for c in order} - _reachable_acyclic_ids(mc)
    L.append("LOGIC (topological order - signal flows top to bottom):")
    for comp in order:
        L.extend(_render_component(mc, comp, flag_cycle=comp.id in in_cycle))
    L.append("")

    if mc.warnings:
        L.append("WARNINGS:")
        L.extend(f"  ! {w}" for w in mc.warnings)
        L.append("")
    return "\n".join(L)


def _reachable_acyclic_ids(mc: Microcontroller) -> set[int]:
    """Ids that Kahn's algorithm actually resolved (i.e. not part of a cycle)."""
    indeg = {cid: 0 for cid in mc.components}
    for comp in mc.components.values():
        indeg[comp.id] += sum(1 for w in comp.all_wires() if w.src in indeg)
    ready = [cid for cid, d in indeg.items() if d == 0]
    seen = set()
    while ready:
        cid = ready.pop()
        seen.add(cid)
        for consumer in mc.consumers_of(cid):
            indeg[consumer.id] -= sum(1 for w in consumer.all_wires() if w.src == cid)
            if indeg[consumer.id] == 0:
                ready.append(consumer.id)
    return seen


def _render_component(mc: Microcontroller, comp: Component, flag_cycle: bool) -> list[str]:
    cyc = "  (in feedback loop)" if flag_cycle else ""
    lines: list[str] = []
    if comp.is_bridge and comp.pin is not None:
        pin = comp.pin
        sig = SIGNAL_TYPES.get(pin.signal, "?")
        if pin.is_input:
            lines.append(f'  [{comp.id}] INPUT PIN  "{pin.label}" ({sig}){cyc}')
        else:
            lines.append(f'  [{comp.id}] OUTPUT PIN "{pin.label}" ({sig}){cyc}')
    elif comp.is_bridge:
        lines.append(f"  [{comp.id}] BRIDGE type={comp.type_id} (no matching node!){cyc}")
    else:
        spec = COMPONENT_TYPES.get(comp.type_id)
        name = spec.name if spec else f"UNKNOWN(type={comp.type_id})"
        unv = "" if (spec and spec.verified) else ("  [unverified type id]" if spec else "")
        lines.append(f"  [{comp.id}] {name}{unv}{cyc}")
    for key, val in sorted(comp.attrs.items()):
        if key == "script":  # Lua block: multi-line, show verbatim, indented
            script_lines = val.splitlines()
            lines.append(f"        script = ({len(script_lines)} lines)")
            lines.extend(f"        | {sl}" for sl in script_lines)
        else:
            lines.append(f"        {key} = {val!r}")
    for name, (text, value) in comp.props.items():
        lines.append(f"        {name} = {value} (text={text!r})")
    # channel attrs are 0-based in XML, 1-based in the game UI - annotate the UI view
    if not comp.is_bridge and comp.type_id in CHANNEL_READ_TYPES:
        i = int(comp.attrs.get("i", 0))
        lines.append("        => reads channel from in2 (variable)" if i == -1
                     else f"        => reads channel {i + 1}")
    if not comp.is_bridge and comp.type_id in CHANNEL_WRITE_TYPES:
        off, cnt = int(comp.attrs.get("offset", 0)), int(comp.attrs.get("count", 1))
        lines.append(f"        => writes {cnt} channels starting at inoff value (variable)" if off == -1
                     else f"        => writes channels {off + 1}..{off + cnt}")
    spec = COMPONENT_TYPES.get(comp.type_id) if not comp.is_bridge else None
    for slot in sorted(comp.inputs):
        slot_name = ""
        if spec and slot - 1 < len(spec.slots):
            slot_name = f" ({spec.slots[slot - 1]})"
        elif comp.is_bridge:
            slot_name = " (value)"
        lines.append(f"        in{slot}{slot_name} <- {_wire_desc(mc, comp.inputs[slot])}")
    if comp.passthrough is not None:
        lines.append(f"        inc (composite pass-through) <- {_wire_desc(mc, comp.passthrough)}")
    if comp.var_offset is not None:
        lines.append(f"        inoff (variable start channel) <- {_wire_desc(mc, comp.var_offset)}")
    return lines


def _wire_desc(mc: Microcontroller, wire: Wire) -> str:
    src = mc.components.get(wire.src)
    desc = f"[{wire.src}] {_describe(src) if src else 'MISSING'}"
    if src is not None and not src.is_bridge:
        spec = COMPONENT_TYPES.get(src.type_id)
        if spec and spec.outputs:   # multi-output source: say WHICH output
            if wire.out_index < len(spec.outputs):
                return f"{desc}, output '{spec.outputs[wire.out_index]}'"
            return f"{desc}, output #{wire.out_index + 1}"
    if wire.out_index != 0:
        return f"{desc}, output #{wire.out_index + 1}"
    return desc


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def cmd_view(paths: list[str]) -> int:
    for raw in paths:
        path = Path(raw)
        mcs = parse_file(path)
        if not mcs:
            print(f"=== {path.name}: no microcontroller found ===\n")
            continue
        for mc in mcs:
            print(f"=== {path.name} ===")
            print(render_view(mc))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mc_parser", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    p_view = sub.add_parser("view", help="print a readable logic view of an MC XML")
    p_view.add_argument("files", nargs="+")
    args = ap.parse_args(argv)
    return cmd_view(args.files)


if __name__ == "__main__":
    raise SystemExit(main())
