#!/usr/bin/env python3
"""mc_organize - rewrite a messy microcontroller's canvas layout into a clean flow.

Takes an MC XML whose logic canvas is a scrambled spiderweb and produces a NEW XML in
which every component sits in a tidy left-to-right dataflow layout, organized the way a
careful builder would organize their own MC:

  - INPUT PINS are pinned to the far left; signal flows strictly left-to-right through
    topological layers to the output pins,
  - components are grouped into horizontal LANES by which output(s) they feed - each
    control branch (e.g. "Pitch", "Roll") reads as its own compact band, and shared
    trunk logic sits between the lanes it serves,
  - constants/property blocks are pulled next to their consumers instead of piling up
    in column 0,
  - spacing is tight (like hand-built MCs), and the whole layout is kept inside the
    64x64 logic canvas (coords ~+-32; we target +-30 for safety margin),
  - independent subsystems are stacked vertically with clear separation.

ONLY `<pos x y/>` elements inside <components>/<components_bridge> are touched - the
rewrite is textual surgery on the raw file (quote-aware, attribute-value-safe), never a
reserialization, so wiring, properties, scripts, pin grid positions, quoting style and
everything else stay byte-identical. The result stays game-loadable.

Self-validation after writing: the organized file is re-parsed and its netlist
(render_view is position-independent) must be byte-identical to the original's.

Usage:
  python src/mc_organize.py my_controller.xml
      -> cleaned-controllers/my_controller_organized.xml
"""

from __future__ import annotations

import argparse
import math
import re
from dataclasses import dataclass
from pathlib import Path

from mc_parser import (
    COMPONENT_TYPES, Component, Microcontroller, parse_file, render_view, _topo_order,
)
from mc_tree import ancestors, connected_subsystems

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# The logic canvas is 64x64 units (the constant <data type="16448"> = 0x4040), centered
# on the origin => usable coords ~+-32. We target +-30 for margin and shrink the layer
# pitch on deep controllers to stay inside; if a layout still can't fit, a loud warning
# is printed (the file is written regardless - the game clamps, but check it in-editor).
SAFE_HALF = 30.0
LAYER_PITCH_MAX = 2.25   # comfortable horizontal distance between topological layers
LAYER_PITCH_MIN = 1.75   # tightest pitch before blocks start crowding
ROW_GAP = 0.25           # vertical gap between stacked components (hand-built density)
LANE_GAP = 0.75          # extra vertical gap where the output branch changes
SUBSYSTEM_GAP = 2.0      # vertical gap between independent subsystems
MAX_COL_HEIGHT = 50.0    # a single layer's column wraps sideways past this (rare);
                         # kept well under the canvas height so wrap tolerance and
                         # lane gaps can't push a column past the +-30 envelope
GRID = 0.25              # canvas snap


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------

def _est_height(comp: Component) -> float:
    """Rough canvas height of a block: header + one row per visible pin."""
    if comp.is_bridge:
        return 0.75
    spec = COMPONENT_TYPES.get(comp.type_id)
    n_in = len(spec.slots) if spec and spec.slots else max(list(comp.inputs) + [1])
    n_out = max(len(spec.outputs), 1) if spec else 1
    if comp.passthrough is not None or comp.var_offset is not None:
        n_in += 1
    return 0.5 + 0.25 * max(n_in, n_out, 1)


def _layers(mc: Microcontroller, cluster: list[int]) -> dict[int, int]:
    """Longest-path layer per component (topological); cycle members approximated."""
    in_cluster = set(cluster)
    layer: dict[int, int] = {}
    for comp in _topo_order(mc):          # cycle members come last, get best-effort layers
        if comp.id not in in_cluster:
            continue
        preds = [w.src for w in comp.all_wires() if w.src in in_cluster]
        layer[comp.id] = max((layer.get(p, -1) for p in preds), default=-1) + 1

    # Pull source-only LOGIC blocks (constants, property blocks) next to their
    # consumers instead of piling them all up in column 0. Input-pin bridges are
    # deliberately NOT pulled: user inputs stay on the far left so the canvas reads
    # left-to-right.
    consumers: dict[int, list[int]] = {cid: [] for cid in cluster}
    for cid in cluster:
        for w in mc.components[cid].all_wires():
            if w.src in in_cluster:
                consumers[w.src].append(cid)
    for cid in cluster:
        comp = mc.components[cid]
        has_preds = any(w.src in in_cluster for w in comp.all_wires())
        if not has_preds and consumers[cid] and not comp.is_bridge:
            layer[cid] = max(0, min(layer[c] for c in consumers[cid]) - 1)
    return layer


def _lanes(mc: Microcontroller, cluster: list[int]) -> dict[int, float]:
    """Lane sort-key per component: which output branch(es) it belongs to.

    Every component is signed by the SET of output pins it (transitively) feeds.
    Components with the same signature form one lane - a control branch reads as its
    own horizontal band. A shared trunk feeding outputs A and B gets a key between
    A's and B's lanes, so it sits between the branches it serves. Components feeding
    no output (dead ends, tooltip feeders) sink to the bottom.
    """
    in_cluster = set(cluster)
    out_bridges = [cid for cid in cluster
                   if (b := mc.components[cid]).is_bridge and b.pin and not b.pin.is_input]
    # stable output order: by pin grid position
    out_bridges.sort(key=lambda cid: (mc.components[cid].pin.x, mc.components[cid].pin.z))
    out_index = {cid: i for i, cid in enumerate(out_bridges)}

    sig: dict[int, set[int]] = {cid: set() for cid in cluster}
    for ob in out_bridges:
        for a in ancestors(mc, ob):
            if a in in_cluster:
                sig[a].add(ob)

    keys: dict[int, float] = {}
    for cid in cluster:
        s = sig[cid]
        if not s:
            keys[cid] = float(len(out_bridges) + 1)          # dead-end lane, bottom
        else:
            keys[cid] = sum(out_index[o] for o in s) / len(s)  # between its branches
    return keys


def _layout_cluster(mc: Microcontroller, cluster: list[int],
                    pitch: float) -> dict[int, tuple[float, float]]:
    """Lay out one connected subsystem; top edge at y=0, growing downward.

    Columns are packed per topological layer (compact), and every column is sorted by
    lane key first - so each output branch occupies the same vertical region across all
    layers and reads as a horizontal band, with a small gap where the branch changes.
    """
    layer = _layers(mc, cluster)
    lane_key = _lanes(mc, cluster)

    by_layer: dict[int, list[int]] = {}
    for cid in cluster:
        by_layer.setdefault(layer[cid], []).append(cid)

    pos: dict[int, tuple[float, float]] = {}
    x_cursor = 0.0
    bottom = 0.0
    for ln in sorted(by_layer):
        lst = by_layer[ln]

        def pred_y(cid: int) -> float:
            ys = [pos[w.src][1] for w in mc.components[cid].all_wires() if w.src in pos]
            return -sum(ys) / len(ys) if ys else 0.0   # negate: higher preds first
        lst.sort(key=lambda cid: (lane_key[cid], pred_y(cid), cid))

        heights = {cid: _est_height(mc.components[cid]) for cid in lst}
        total_h = sum(heights.values()) + ROW_GAP * max(len(lst) - 1, 0)
        # a single monster column (rare) wraps into balanced sub-columns to stay on canvas
        ncols = max(1, math.ceil(total_h / MAX_COL_HEIGHT))
        target = total_h / ncols
        col, col_h = 0, 0.0
        y = 0.0
        prev_key: float | None = None
        for cid in lst:
            h = heights[cid]
            if col_h > 0 and col_h + h > target + 1.0 and col < ncols - 1:
                col, col_h, y, prev_key = col + 1, 0.0, 0.0, None
            if prev_key is not None and lane_key[cid] != prev_key:
                y -= LANE_GAP - ROW_GAP      # visible separation between branches
                col_h += LANE_GAP - ROW_GAP
            y -= h / 2
            pos[cid] = (x_cursor + col * pitch, round(y / GRID) * GRID)
            y -= h / 2 + ROW_GAP
            col_h += h + ROW_GAP
            prev_key = lane_key[cid]
            bottom = min(bottom, y + ROW_GAP)
        x_cursor += ncols * pitch
    return pos


def layout_mc(mc: Microcontroller) -> dict[int, tuple[float, float]]:
    """New canvas position for every component of the MC, centered on the origin."""
    clusters = connected_subsystems(mc)

    # one pitch for the whole MC so layers align across subsystems; shrink it on deep
    # controllers so the flow fits the 64x64 canvas (floor-snap so it never overshoots)
    max_layers = 1
    for cluster in clusters:
        max_layers = max(max_layers, max(_layers(mc, cluster).values()) + 1)
    pitch = max(LAYER_PITCH_MIN, min(LAYER_PITCH_MAX, (2 * SAFE_HALF) / max_layers))
    pitch = math.floor(pitch / GRID) * GRID

    laid = []
    for cluster in clusters:
        placed = _layout_cluster(mc, cluster, pitch)
        width = max(x for x, _y in placed.values()) + pitch      # + block allowance
        height = -min(y for _x, y in placed.values())
        laid.append((placed, width, height))

    # shelf-pack subsystems: stack them vertically until the canvas height is spent,
    # then start a new stack to the right - independent circuits sit side by side
    # instead of overflowing the bottom of the canvas.
    pos: dict[int, tuple[float, float]] = {}
    canvas_h = 2 * SAFE_HALF
    stack_x, stack_top, stack_w = 0.0, 0.0, 0.0
    for placed, width, height in laid:
        if stack_top != 0.0 and (-stack_top) + height > canvas_h:
            stack_x += stack_w + SUBSYSTEM_GAP
            stack_top, stack_w = 0.0, 0.0
        for cid, (x, y) in placed.items():
            pos[cid] = (x + stack_x, y + stack_top)
        stack_top -= height + SUBSYSTEM_GAP
        stack_w = max(stack_w, width)

    # center the whole layout on the origin, like real game files
    if pos:
        xs = [p[0] for p in pos.values()]
        ys = [p[1] for p in pos.values()]
        dx = round(((min(xs) + max(xs)) / 2) / GRID) * GRID
        dy = round(((min(ys) + max(ys)) / 2) / GRID) * GRID
        pos = {cid: (x - dx, y - dy) for cid, (x, y) in pos.items()}
    return pos


# ---------------------------------------------------------------------------
# Quote-aware textual surgery
# ---------------------------------------------------------------------------

@dataclass
class _ObjSpan:
    obj_id: int
    tag_start: int          # index of '<' of the <object ...> start tag
    tag_end: int            # index just past its '>'
    tag_text: str
    self_closing: bool
    def_index: int          # which microprocessor definition scope in the file
    pos_span: tuple[int, int] | None = None   # span of existing <pos .../> child


def _scan_tags(text: str):
    """Yield (start, end, name, self_closing, closing) for every tag.

    Quote-aware: '>' inside quoted attribute values does not end a tag, and the game's
    single-quote-delimited attributes are handled. Assumes no comments/CDATA (game files
    have neither); skips the <?xml?> declaration.
    """
    i, n = 0, len(text)
    while i < n:
        lt = text.find("<", i)
        if lt == -1:
            return
        if text.startswith("<?", lt):
            i = text.find("?>", lt) + 2
            continue
        j = lt + 1
        closing = j < n and text[j] == "/"
        if closing:
            j += 1
        k = j
        while k < n and text[k] not in " \t\r\n/>":
            k += 1
        name = text[j:k]
        quote: str | None = None
        m = k
        while m < n:
            ch = text[m]
            if quote is not None:
                if ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif ch == ">":
                break
            m += 1
        self_closing = (not closing) and m > 0 and text[m - 1] == "/"
        yield lt, m + 1, name, self_closing, closing
        i = m + 1


def _parse_attrs(tag_text: str) -> dict[str, str]:
    """Attributes of one start tag, scanned sequentially so quoted values (which may
    contain '=' or ' name=' lookalikes, e.g. Lua script bodies) can't confuse it."""
    attrs: dict[str, str] = {}
    pat = re.compile(r'[\s]+([^\s=/>]+)\s*=\s*(["\'])')
    i = tag_text.find(" ")
    if i == -1:
        return attrs
    while True:
        m = pat.search(tag_text, i)
        if m is None:
            return attrs
        close = tag_text.find(m.group(2), m.end())
        if close == -1:
            return attrs
        attrs[m.group(1)] = tag_text[m.end():close]
        i = close + 1


def _collect_object_spans(text: str) -> list[_ObjSpan]:
    """Every <object> that is a canvas component: parent <c>, grandparent
    <components>/<components_bridge>. State-section objects (parents c0, c1, ...) and
    anything outside a microprocessor definition are left strictly alone."""
    spans: list[_ObjSpan] = []
    stack: list[str] = []
    def_index = -1
    current: _ObjSpan | None = None
    current_depth = 0
    for start, end, name, self_closing, closing in _scan_tags(text):
        if closing:
            if current is not None and len(stack) == current_depth and name == "object":
                current = None
            if stack:
                stack.pop()
            continue
        if name in ("microprocessor_definition", "microprocessor"):
            def_index += 1
        if (name == "object" and len(stack) >= 2 and stack[-1] == "c"
                and stack[-2] in ("components", "components_bridge") and def_index >= 0):
            attrs = _parse_attrs(text[start:end])
            span = _ObjSpan(
                obj_id=int(attrs.get("id", 0)),
                tag_start=start, tag_end=end, tag_text=text[start:end],
                self_closing=self_closing, def_index=def_index,
            )
            spans.append(span)
            if not self_closing:
                current = span
                current_depth = len(stack) + 1
        elif (name == "pos" and current is not None
              and len(stack) == current_depth and stack[-1] == "object"):
            current.pos_span = (start, end)
        if not self_closing:
            stack.append(name)
    return spans


def _fmt(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def _pos_xml(x: float, y: float) -> str:
    parts = []
    if x != 0:
        parts.append(f'x="{_fmt(x)}"')
    if y != 0:
        parts.append(f'y="{_fmt(y)}"')
    return ("<pos " + " ".join(parts) + "/>") if parts else "<pos/>"


def rewrite_positions(text: str, layouts: list[dict[int, tuple[float, float]]]) -> tuple[str, int]:
    """Apply new positions; returns (new_text, number_of_components_repositioned)."""
    spans = _collect_object_spans(text)
    edits: list[tuple[int, int, str]] = []   # (start, end, replacement)
    moved = 0
    for span in spans:
        if span.def_index >= len(layouts):
            continue
        target = layouts[span.def_index].get(span.obj_id)
        if target is None:
            continue
        moved += 1
        new_pos = _pos_xml(*target)
        if span.pos_span is not None:
            edits.append((*span.pos_span, new_pos))
        elif span.self_closing:
            # <object id="8"/>  ->  <object id="8"><pos .../></object>
            opened = span.tag_text[:-2].rstrip()   # drop trailing "/>"... keep attrs
            edits.append((span.tag_start, span.tag_end,
                          f"{opened}>{new_pos}</object>"))
        else:
            edits.append((span.tag_end, span.tag_end, new_pos))
    for start, end, repl in sorted(edits, key=lambda e: e[0], reverse=True):
        text = text[:start] + repl + text[end:]
    return text, moved


# ---------------------------------------------------------------------------
# CLI + self-validation
# ---------------------------------------------------------------------------

def organize_file(path: Path, outdir: Path) -> Path:
    raw = path.read_text(encoding="utf-8")
    mcs = parse_file(path)
    if not mcs:
        raise ValueError(f"{path}: no microcontroller found")
    layouts = [layout_mc(mc) for mc in mcs]
    new_text, moved = rewrite_positions(raw, layouts)

    outdir.mkdir(parents=True, exist_ok=True)
    out = outdir / f"{path.stem}_organized.xml"
    out.write_text(new_text, encoding="utf-8", newline="")

    # --- self-validation: logic must be untouched ---
    new_mcs = parse_file(out)
    total = sum(len(mc.components) for mc in mcs)
    if moved != total:
        print(f"  ! repositioned {moved} of {total} components "
              f"(ids missing from layout or spans not found)")
    for old, new in zip(mcs, new_mcs):
        if render_view(old) != render_view(new):
            raise AssertionError(
                f"{out}: netlist changed by reorganization - DO NOT USE, report a bug")
    for lay in layouts:
        if len(set(lay.values())) != len(lay):
            raise AssertionError(f"{out}: two components share a canvas position - layout bug")
    xs = [p[0] for lay in layouts for p in lay.values()]
    ys = [p[1] for lay in layouts for p in lay.values()]
    print(f"organized {path.name}: {moved} components repositioned, "
          f"canvas x [{min(xs):g}..{max(xs):g}] y [{min(ys):g}..{max(ys):g}], "
          f"netlist verified identical")
    if max(abs(min(xs)), abs(max(xs)), abs(min(ys)), abs(max(ys))) > SAFE_HALF:
        print(f"  ! layout exceeds the safe +-{SAFE_HALF:g} canvas envelope - "
              f"open it in the editor and check nothing sits outside the canvas")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mc_organize", description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("-o", "--outdir",
                    help="output directory (default: <project>/cleaned-controllers/)")
    args = ap.parse_args(argv)
    outdir = Path(args.outdir) if args.outdir else PROJECT_ROOT / "cleaned-controllers"
    for raw in args.files:
        out = organize_file(Path(raw), outdir)
        print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
