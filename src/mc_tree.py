#!/usr/bin/env python3
"""mc_tree - Stormworks microcontroller XML -> visual node-tree document.

Produces a Markdown file with mermaid dataflow diagrams (rendered natively by
GitHub, no external tooling needed):

  1. header + pin table
  2. the logic decomposed into CONNECTED SUBSYSTEMS (independent signal islands),
     one mermaid flowchart per subsystem - this is what turns a 150-component
     spiderweb into something a human or AI can actually follow
  3. per-subsystem component reference (topological order, all properties)
  4. embedded Lua scripts, verbatim
  5. parser warnings, if any

Usage:
  python src/mc_tree.py examples/pid_advanced_example.xml  # -> output/<stem>/<stem>_tree.md
  python src/mc_tree.py file.xml -o some/dir --stdout      # explicit output directory
"""

from __future__ import annotations

import argparse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

from mc_parser import (
    COMPONENT_TYPES, SIGNAL_TYPES, CHANNEL_READ_TYPES, CHANNEL_WRITE_TYPES,
    Component, Microcontroller, Wire, parse_file, _topo_order,
)

# ---------------------------------------------------------------------------
# Graph decomposition
# ---------------------------------------------------------------------------

def connected_subsystems(mc: Microcontroller) -> list[list[int]]:
    """Weakly-connected components of the wire graph, largest first.

    Isolated single components (placed but unwired) are grouped into one final
    'orphans' bucket so they don't each get their own section.
    """
    parent = {cid: cid for cid in mc.components}

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for comp in mc.components.values():
        for wire in comp.all_wires():
            if wire.src in parent:
                union(comp.id, wire.src)

    groups: dict[int, list[int]] = {}
    for cid in mc.components:
        groups.setdefault(find(cid), []).append(cid)

    clusters = sorted(groups.values(), key=len, reverse=True)
    real = [c for c in clusters if len(c) > 1]
    orphans = [cid for c in clusters if len(c) == 1 for cid in c]
    if orphans:
        real.append(sorted(orphans))
    return real


def ancestors(mc: Microcontroller, start: int) -> set[int]:
    """All components upstream of `start` (backward-reachable over wires), incl. start."""
    seen = {start}
    stack = [start]
    while stack:
        comp = mc.components.get(stack.pop())
        if comp is None:
            continue
        for wire in comp.all_wires():
            if wire.src in mc.components and wire.src not in seen:
                seen.add(wire.src)
                stack.append(wire.src)
    return seen


def subsystem_title(mc: Microcontroller, cluster: list[int]) -> str:
    """Name a subsystem after the MC output pins it drives (best available handle)."""
    outs = [c.pin.label for cid in cluster
            if (c := mc.components[cid]).is_bridge and c.pin and not c.pin.is_input]
    if outs:
        return " / ".join(f'"{label}"' for label in sorted(outs))
    ins = [c.pin.label for cid in cluster
           if (c := mc.components[cid]).is_bridge and c.pin and c.pin.is_input]
    if ins:
        return "internal logic fed by " + " / ".join(f'"{label}"' for label in sorted(ins))
    if all(len(mc.components[cid].all_wires()) == 0
           and not mc.consumers_of(cid) for cid in cluster):
        return "unwired components"
    return "internal logic"


# ---------------------------------------------------------------------------
# Mermaid rendering
# ---------------------------------------------------------------------------

def _esc(text: str) -> str:
    """Escape a string for use inside a quoted mermaid node/edge label."""
    return (text.replace("&", "#amp;").replace('"', "#quot;")
                .replace("<", "#lt;").replace(">", "#gt;"))


def _clip(text: str, n: int = 30) -> str:
    return text if len(text) <= n else text[: n - 1] + "..."


def node_decl(mc: Microcontroller, comp: Component) -> str:
    """One mermaid node declaration with shape + class encoding the component's role."""
    nid = f"n{comp.id}"
    if comp.is_bridge and comp.pin is not None:
        pin = comp.pin
        sig = SIGNAL_TYPES.get(pin.signal, "?")
        label = _esc(f"{pin.label} : {sig}")
        if pin.is_input:
            return f'{nid}(["IN {label}"]):::inPin'
        return f'{nid}(["OUT {label}"]):::outPin'

    spec = COMPONENT_TYPES.get(comp.type_id)
    name = spec.name if spec else f"type {comp.type_id}?"
    detail = ""
    if "e" in comp.attrs:
        detail = _clip(comp.attrs["e"])
    elif comp.type_id in CHANNEL_READ_TYPES:
        i = int(comp.attrs.get("i", 0))
        detail = "ch from in2" if i == -1 else f"ch {i + 1}"
    elif comp.type_id in CHANNEL_WRITE_TYPES:
        off, cnt = int(comp.attrs.get("offset", 0)), int(comp.attrs.get("count", 1))
        detail = "ch from inoff" if off == -1 else (
            f"ch {off + 1}" if cnt == 1 else f"ch {off + 1}..{off + cnt}")
    elif comp.type_id == 15 and "n" in comp.props:
        detail = comp.props["n"][0]
    elif comp.type_id in (19, 20, 33, 34, 58):
        detail = comp.attrs.get("n", comp.attrs.get("name", ""))
    elif comp.props:
        detail = " ".join(f"{k}={t or v}" for k, (t, v) in list(comp.props.items())[:3])

    label = _esc(f"{comp.id} {name}") + (f"<br/><i>{_esc(_clip(detail))}</i>" if detail else "")
    if comp.type_id == 56:
        return f'{nid}[["{label}"]]:::lua'
    if comp.type_id in (15, 16, 19, 20, 33, 34, 58):   # constants & property blocks
        return f'{nid}[/"{label}"/]:::constProp'
    return f'{nid}["{label}"]'


def edge_decl(mc: Microcontroller, comp: Component, slot_label: str, wire: Wire) -> str:
    src = mc.components.get(wire.src)
    parts = []
    if src is not None and not src.is_bridge:
        sspec = COMPONENT_TYPES.get(src.type_id)
        if sspec and sspec.outputs and wire.out_index < len(sspec.outputs):
            parts.append(sspec.outputs[wire.out_index])
        elif wire.out_index:
            parts.append(f"out#{wire.out_index + 1}")
    if slot_label:
        parts.append(slot_label)
    label = " -> ".join(parts)
    arrow = f'-- "{_esc(label)}" -->' if label else "-->"
    return f"n{wire.src} {arrow} n{comp.id}"


def mermaid_subsystem(mc: Microcontroller, cluster: list[int]) -> list[str]:
    lines = ["```mermaid", "flowchart LR"]
    cluster_set = set(cluster)
    for cid in sorted(cluster):
        lines.append("    " + node_decl(mc, mc.components[cid]))
    for cid in sorted(cluster):
        comp = mc.components[cid]
        spec = COMPONENT_TYPES.get(comp.type_id) if not comp.is_bridge else None
        multi_slot = len(comp.inputs) > 1 or comp.passthrough or comp.var_offset
        for slot in sorted(comp.inputs):
            wire = comp.inputs[slot]
            if wire.src not in cluster_set:
                continue
            name = ""
            if multi_slot:
                if spec and slot - 1 < len(spec.slots):
                    name = spec.slots[slot - 1]
                elif spec is not None and comp.type_id in CHANNEL_WRITE_TYPES:
                    off = int(comp.attrs.get("offset", 0))
                    name = f"ch {off + slot}" if off != -1 else f"value {slot}"
                else:
                    name = f"in{slot}"
            lines.append("    " + edge_decl(mc, comp, name, wire))
        if comp.passthrough and comp.passthrough.src in cluster_set:
            lines.append("    " + edge_decl(mc, comp, "pass-through", comp.passthrough))
        if comp.var_offset and comp.var_offset.src in cluster_set:
            lines.append("    " + edge_decl(mc, comp, "start ch", comp.var_offset))
    lines += [
        "    classDef inPin stroke:#16a34a,stroke-width:2.5px",
        "    classDef outPin stroke:#ea580c,stroke-width:2.5px",
        "    classDef lua stroke:#8b5cf6,stroke-width:2.5px",
        "    classDef constProp stroke-dasharray:4 3",
        "```",
    ]
    return lines


# ---------------------------------------------------------------------------
# Markdown document
# ---------------------------------------------------------------------------

def _component_line(mc: Microcontroller, comp: Component) -> str:
    """Compact one-line markdown reference for a component."""
    if comp.is_bridge and comp.pin is not None:
        pin = comp.pin
        kind = "**INPUT PIN**" if pin.is_input else "**OUTPUT PIN**"
        line = f"- `[{comp.id}]` {kind} '{pin.label}' ({SIGNAL_TYPES.get(pin.signal, '?')})"
    else:
        spec = COMPONENT_TYPES.get(comp.type_id)
        name = spec.name if spec else f"UNKNOWN type {comp.type_id}"
        line = f"- `[{comp.id}]` **{name}**"
        bits = []
        for k, v in sorted(comp.attrs.items()):
            if k != "script":
                bits.append(f"{k}=`{v}`")
        bits += [f"{k}=`{t or v}`" for k, (t, v) in comp.props.items()]
        if bits:
            line += " - " + ", ".join(bits)
    spec = COMPONENT_TYPES.get(comp.type_id) if not comp.is_bridge else None
    ins = []
    for slot in sorted(comp.inputs):
        wire = comp.inputs[slot]
        name = spec.slots[slot - 1] if spec and slot - 1 < len(spec.slots) else f"in{slot}"
        src = mc.components.get(wire.src)
        src_txt = f"[{wire.src}]"
        if src is not None and src.is_bridge and src.pin:
            src_txt = f"[{wire.src}] '{src.pin.label}'"
        elif src is not None:
            sspec = COMPONENT_TYPES.get(src.type_id)
            src_txt = f"[{wire.src}] {sspec.name if sspec else '?'}"
            if sspec and sspec.outputs and wire.out_index < len(sspec.outputs):
                src_txt += f".{sspec.outputs[wire.out_index]}"
        ins.append(f"{name} <- {src_txt}")
    if comp.passthrough:
        ins.append(f"pass-through <- [{comp.passthrough.src}]")
    if comp.var_offset:
        ins.append(f"start-ch <- [{comp.var_offset.src}]")
    if ins:
        line += "  \n  " + "; ".join(ins)
    return line


def render_tree_md(mc: Microcontroller, source_name: str, full_graph_limit: int = 60) -> str:
    L: list[str] = []
    logic = [c for c in mc.components.values() if not c.is_bridge]
    luas = [c for c in logic if c.type_id == 56]

    L.append(f"# {mc.name}")
    L.append("")
    if mc.description and mc.description != "No description set.":
        L.append(f"> {mc.description}")
        L.append("")
    L.append(f"Generated from `{source_name}` - enclosure {mc.width}x{mc.length}, "
             f"{len(mc.pins)} pins, {len(logic)} logic components "
             f"({len(luas)} Lua script block{'s' if len(luas) != 1 else ''}).")
    L.append("")

    # ---- pins ----
    L.append("## Pins")
    L.append("")
    L.append("| Grid | Dir | Signal | Label | Canvas id |")
    L.append("|---|---|---|---|---|")
    for pin in sorted(mc.pins, key=lambda p: (not p.is_input, p.x, p.z)):
        L.append(f"| ({pin.x},{pin.z}) | {'IN' if pin.is_input else 'OUT'} "
                 f"| {SIGNAL_TYPES.get(pin.signal, '?')} | {pin.label} | `[{pin.component_id}]` |")
    L.append("")

    # ---- subsystems ----
    clusters = connected_subsystems(mc)
    if len(clusters) > 1:
        L.append(f"## Dataflow - {len(clusters)} independent subsystems")
        L.append("")
        L.append("The logic decomposes into signal-isolated islands; each is drawn "
                 "separately. Legend: green border = input pin, orange = output pin, "
                 "violet = Lua script, dashed = constant/property.")
    else:
        L.append("## Dataflow")
    L.append("")

    order_index = {c.id: i for i, c in enumerate(_topo_order(mc))}
    for n, cluster in enumerate(clusters, 1):
        title = subsystem_title(mc, cluster)
        L.append(f"### Subsystem {n}: {title}" if len(clusters) > 1 else "### Graph")
        L.append(f"*{len(cluster)} components*")
        L.append("")

        if len(cluster) <= full_graph_limit:
            L.extend(mermaid_subsystem(mc, cluster))
            L.append("")
        else:
            # Too big for one readable diagram: draw the backward cone of each
            # output pin ("what drives this output?"), the way you'd trace it
            # in the editor. Shared upstream logic appears in several cones.
            out_bridges = [mc.components[cid] for cid in cluster
                           if (b := mc.components[cid]).is_bridge and b.pin
                           and not b.pin.is_input]
            L.append(f"Too large for a single readable diagram "
                     f"({len(cluster)} components) - split into one **signal cone "
                     f"per output pin**. Shared upstream logic appears in every cone "
                     f"it feeds.")
            L.append("")
            covered: set[int] = set()
            for bridge in sorted(out_bridges, key=lambda b: (b.pin.x, b.pin.z)):
                cone = ancestors(mc, bridge.id)
                covered |= cone
                L.append(f"#### Output '{bridge.pin.label}' - cone of {len(cone)} components")
                L.append("")
                L.extend(mermaid_subsystem(mc, sorted(cone)))
                L.append("")
            rest = sorted(set(cluster) - covered)
            if rest:
                L.append(f"#### Logic not reaching any output pin ({len(rest)} components)")
                L.append("")
                L.extend(mermaid_subsystem(mc, rest))
                L.append("")

        L.append("<details><summary>Component reference (topological order)</summary>")
        L.append("")
        for cid in sorted(cluster, key=lambda c: order_index.get(c, 0)):
            L.append(_component_line(mc, mc.components[cid]))
        L.append("")
        L.append("</details>")
        L.append("")

    # ---- Lua scripts ----
    if luas:
        L.append("## Embedded Lua scripts")
        L.append("")
        for comp in luas:
            script = comp.attrs.get("script", "")
            L.append(f"### `[{comp.id}]` Lua script "
                     f"({len(script.splitlines())} lines)")
            L.append("")
            L.append("````lua")
            L.append(script)
            L.append("````")
            L.append("")

    if mc.warnings:
        L.append("## Parser warnings")
        L.append("")
        L.extend(f"- ! {w}" for w in mc.warnings)
        L.append("")

    return "\n".join(L)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mc_tree", description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("-o", "--outdir",
                    help="output directory (default: <project>/output/<xml-stem>/)")
    ap.add_argument("--stdout", action="store_true", help="also print to stdout")
    ap.add_argument("--full-graph-limit", type=int, default=60,
                    help="clusters above this size are split into per-output cones (default 60)")
    args = ap.parse_args(argv)

    for raw in args.files:
        path = Path(raw)
        for i, mc in enumerate(parse_file(path)):
            doc = render_tree_md(mc, path.name, full_graph_limit=args.full_graph_limit)
            suffix = f"_{i}" if i else ""
            outdir = Path(args.outdir) if args.outdir else PROJECT_ROOT / "output" / path.stem
            outdir.mkdir(parents=True, exist_ok=True)
            out = outdir / f"{path.stem}{suffix}_tree.md"
            out.write_text(doc, encoding="utf-8")
            print(f"wrote {out}")
            if args.stdout:
                print(doc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
