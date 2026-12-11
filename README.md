# microcontroller-to-lua

Python tools that turn raw Stormworks microcontroller XML (vehicle exports or
standalone MC files) into readable, machine-friendly views, and into
documented Lua. A scrambled spiderweb of logic blocks that would take hours
to trace in the editor becomes a netlist, a diagram, a simulator, or a single
ready-to-paste script.

## The tools

All five share one parser core and intermediate representation.

| Tool | Output |
|---|---|
| `mc_parser.py view <file.xml>` | topologically sorted plaintext netlist: every pin, component, property and wire |
| `mc_tree.py <file.xml>` | Markdown document with one mermaid dataflow diagram per connected subsystem, plus a component reference |
| `mc_to_lua.py <file.xml>` | documented Lua translation with an end-to-end explanation and I/O contract (see below) |
| `mc_verify.py <file.xml>` | a synchronous Lua reference simulator generated from the netlist, for differential testing |
| `mc_organize.py <file.xml>` | the same MC with its canvas rewritten into a clean left-to-right layout, still game-loadable |

Requirements: Python 3.10+, no third-party packages. `mc_to_lua.py`
additionally drives the `claude` CLI for the translation step and works
without it in `--prompt-only` mode, which writes the full conversion prompt
(netlist, per-component semantics, channel budget rules) for use with any
model or by hand.

## How a conversion is trusted

Block logic and a Lua script have different timing semantics: in the editor
every component adds one tick of pipeline delay, while a Lua translation
collapses each dataflow into a single `onTick`. A hand-shaped translation of
a 400-component controller is therefore 400 chances to mistype an operand, a
gain or a sign.

`mc_verify.py` closes that gap. It emits a purely mechanical, synchronous
simulator of the same netlist, where every component is exactly one tick
behind its inputs, the way the game actually evaluates block logic. Drive the
translation and the simulator with the same input stream, align for the known
pipeline lag, and diff: stateful logic should match exactly, deep arithmetic
chains to within phase error, and any real transcription mistake shows up as
a wrong constant, sign or operand rather than a phase residual.

## Layout

```
src/            the five tools
docs/           format documentation
  xml-format.md          the XML format, section by section, with confidence tags
  component-types.md     complete component type table, ids 0..59
  example-walkthroughs.md  every example decoded by hand from the raw XML
examples/       small game-generated XMLs, one per format feature
references/     how to fetch the third-party format reference (not vendored)
```

Generated artifacts land in `output/<stem>/` and organized canvases in
`cleaned-controllers/` (both created on demand).

## Format knowledge

`docs/xml-format.md` documents the format from first principles with a
confidence tag on every claim: verified against a game export, corroborated
by the [sw-rs](https://github.com/PieKing1215/sw-rs) Rust library, or
probable-but-unconfirmed. The load-bearing facts:

- The format omits every attribute and element whose value equals its
  default, so parsers must treat absence as default, not as missing data.
- Wires are stored on the consumer as `<inN component_id=.. node_index=..>`,
  where `node_index` selects the source's output pin.
- The game writes Lua source into a `script="..."` attribute with literal
  newlines, which the XML spec makes conforming parsers normalise to spaces.
  The parser protects them with character references before parsing, since a
  swallowed newline turns the rest of a script into one long Lua comment.
- Channel selector attributes are 0-based in the XML and 1-based in the
  in-game UI.

`examples/` is the ground-truth corpus behind the verified tags: minimal
game-generated files that each pin down one feature of the format.
