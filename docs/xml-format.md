# Stormworks Microcontroller XML Format Reference

Derived from first-principles analysis of the 19 files in `examples/` (game data_version 3,
2026). Every claim below is tagged:

- **[V]**: verified directly against an example file in this repo.
- **[S]**: from the sw-rs Rust library (see §11), cross-checked against its
  game-generated samples in `references/sw-rs/samples/`. Near-authoritative.
- **[P]**: probable, from general Stormworks knowledge, not yet confirmed by an example.
- **[?]**: unknown / open question (collected in §9).

When adding new knowledge, always cite the example file that proves it.

---

## 1) The two container shapes

### A. Vehicle export (what all current examples are) [V]

Saving a vehicle that contains a microcontroller block produces:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<vehicle data_version="3" bodies_id="1616">
  <authors/>
  <bodies>
    <body unique_id="1616">
      <components>
        <c d="microprocessor">                 <!-- d = block definition name -->
          <o r="1,0,0,0,1,0,0,0,1" sc="18">    <!-- placed object -->
            <microprocessor_definition ...>    <!-- ★ THE PAYLOAD (§2) -->
            <vp y="1"/>                        <!-- voxel position on the vehicle -->
            <logic_slots><slot/>...</logic_slots>  <!-- one <slot/> per MC node -->
          </o>
        </c>
      </components>
    </body>
  </bodies>
  <logic_node_links/>   <!-- vehicle-level wiring between blocks; empty in examples -->
</vehicle>
```

Wrapper details (all ignorable for logic extraction):

- `o/@r`: 3×3 rotation matrix, row-major, of the placed block. [V]
- `o/@sc`: fits `2*(w*l + w + l)` for every example (surface count of the enclosure
  mesh). Derived metadata; ignore. [V]
- `vp`: voxel position (x/y/z attrs, 0 omitted). [V]
- `logic_slots`: exactly one `<slot/>` per node the MC exposes; holds vehicle-side link
  state (empty when unwired). [V]
- A vehicle can contain **multiple** microcontrollers → a parser must handle every
  `microprocessor_definition` found, not just the first. [P]

### B. Standalone microcontroller file [V]

MCs saved from the in-game logic editor live in
`%APPDATA%\Stormworks\data\microprocessors\*.xml` with root element `<microprocessor>`
whose attributes/children match `microprocessor_definition` below, plus:

- `@sym0`..`@sym15`: sixteen u16 values: the MC's 16×16 editor icon, one bit-row each. [S]
- Extra state sections after `components_bridge` (`component_states`,
  `component_bridge_states` in sw-rs's model, serialized as `c0, c1, c2…` tags) holding
  runtime values: ignore for logic. [S]
- Standalone files may be **pretty-printed** (tab-indented, newlines between elements),
  unlike the single-line vehicle exports. Parsers must not assume one-line files. [V]

Confirmed against sw-rs's game-generated samples (`one_of_every_default.xml` etc.,
root `<microprocessor>`). A parser should accept a root of `microprocessor` /
`microprocessor_definition` **or** scan any document for descendant
`microprocessor_definition` elements.

---

## 2) `<microprocessor_definition>` [V]

```xml
<microprocessor_definition name="and" description="No description set."
                           width="1" length="3"
                           id_counter="35" id_counter_node="8">
  <nodes>    ... </nodes>     <!-- external pins (§4) -->
  <group>                     <!-- the logic canvas -->
    <data type="16448"><inputs/><outputs/></data>   <!-- §5 -->
    <components>        ... </components>           <!-- placed logic blocks (§6) -->
    <components_bridge> ... </components_bridge>    <!-- canvas endpoints for pins (§7) -->
    <groups/>                                       <!-- always empty in examples [?] -->
  </group>
</microprocessor_definition>
```

| attr | meaning |
|---|---|
| `name`, `description` | user text [V] |
| `width`, `length` | enclosure footprint in blocks; pin grid is `width × length` [V] |
| `id_counter` | highest **component** object id ever allocated (editor bookkeeping: ids of deleted components are not reused, so live ids can be sparse) [V] |
| `id_counter_node` | same for **node** ids [V] |

---

## 3) THE GOLDEN RULE: default omission [V]

Stormworks omits every attribute (and some elements) whose value equals its default -
almost always `0`:

- `<node ...>` without `mode` → `mode=0` (output pin). Without `type` → `type=0` (bool).
- `<position z="2"/>` → `x=0, z=2`. Missing `<position>` entirely → `(0,0)`.
- `<pos x="3"/>` → `y=0`.
- `<c>` without `type` in either component list → `type=0`.
- Property elements: `<r text="0"/>` has no `value` attr because `value=0` is default -
  the `text` attr (the raw string the user typed) is kept, the parsed `value` is omitted.

**A parser must treat every missing attribute as its default and never require it.**

Refinement [S]: the default is *usually* 0/empty but not always: e.g. property-block
`@name` defaults to `"value"`/`"toggle"`/`"number"`, Capacitor `@ct`/`@dt` and Blinker
`@on`/`@off` default to **1**. Per-block defaults live in `component-types.md`.

---

## 4) `<nodes>`: the external pins [V]

Each node is a physical connection point on the MC enclosure, visible on the vehicle.

```xml
<n id="4" component_id="20">
  <node label="reset" mode="1" type="0"
        description="The input signal to be processed.">
    <position x="0" z="3"/>
  </node>
</n>
```

| field | meaning |
|---|---|
| `n/@id` | node id, unique among nodes, **not necessarily contiguous** (deleting nodes leaves gaps: `and_gate.xml` has ids 6,7,8) [V] |
| `n/@component_id` | id of this pin's **bridge component** on the canvas (§7) [V] |
| `node/@label` | free user text. **Untrustworthy for semantics**: `1x5_nodes_no_logic.xml` has an *input* labeled "bool out". Direction comes ONLY from `mode`. [V] |
| `node/@mode` | `1` = **input** (vehicle → MC), `0`/absent = **output** (MC → vehicle) [V] |
| `node/@type` | signal type, see table [V for 0/1/5] |
| `node/position` | pin's grid cell on the enclosure face: `x ∈ [0,width)`, `z ∈ [0,length)` [V] |
| `node/description` | tooltip text, constant default in examples [V] |

Node signal types (0/1/5 verified by our examples; full enum from sw-rs `types.rs`):

| type | signal | status |
|---|---|---|
| 0 | boolean (on/off) | [V] |
| 1 | number | [V] |
| 2 | power | [S]: "not normally available ingame" |
| 3 | fluid | [S]: same |
| 4 | electric | [S]: same |
| 5 | composite (32 bool + 32 number channels) | [V] |
| 6 | video | [S] |
| 7 | audio | [S] |
| 8 | rope | [S]: "not normally available ingame" |

---

## 5) `<data>` [?]

`<data type="16448"><inputs/><outputs/></data>`: identical in every non-blank example;
blanks lack the `type` attr. 16448 = 0x4040 (possibly a 64×64 canvas dimension).
`inputs`/`outputs` always empty so far. **Parsers ignore this element.**

---

## 6) `<components>`: the logic blocks [V]

One `<c>` per block the user placed in the logic editor:

```xml
<c type="23">                      <!-- WHAT the block is (component type id) -->
  <object id="32">                 <!-- unique id, shared namespace with bridges -->
    <pos x="0.25" y="0.5"/>        <!-- canvas position, floats, 0.25 grid, y-up -->
    <in1 component_id="15"/>       <!-- input slot 1 wired to output of component 15 -->
    <in2 component_id="26"/>
    <in3 component_id="31"/>
    <kp text="5" value="5"/>       <!-- block property (§8) -->
    <ki text="1" value="1"/>
    <kd text="3" value="3"/>
  </object>
</c>
```

- `c/@type`: component type id; `0` when omitted. Full table in
  `component-types.md`.
- `object/@id`: unique within **one shared id namespace covering both `components` and
  `components_bridge`** (wires reference either list interchangeably). [V]
- Extra `object/@*` attributes carry simple properties, e.g. `e` (expression string on
  function blocks, XML-escaped: `&amp;` = `&`) and `count` (channel count on composite
  writes). [V]
- `pos` is purely visual: irrelevant to logic, useful only for layout heuristics /
  deterministic tie-breaking. [V]

### 6.1 The connection model: the single most important thing

**Wires are stored only on the consumer.** `<inN component_id="K"/>` means: *input slot N
of this component is driven by the output of component K.*

- There is no output/wire list anywhere. Fan-out = several components referencing the
  same source id. [V]
- Unconnected slots usually have no `<inN>` element (`large_function.xml` wires only
  in1–in3 of an 8-input block): but they can ALSO appear as **empty elements**
  (`<in2/>` with no `component_id`): `comp_write_10ch_starting_on_4.xml` emits all ten
  `<in1/>..<in10/>` with only in1 populated. Treat `<inN>` without `component_id` as
  unconnected. Unconnected inputs read as `0`/`off` in game. [V]
- Slot numbering is **fixed per component type** (e.g. PID: in1=setpoint,
  in2=process variable, in3=active: confirmed by user pin labels in `pid.xml`). It is
  NOT compacted: a block with only in3 wired stores exactly `<in3 .../>`. [V]
- Wire signal type is implied by the slot: each slot accepts exactly one signal type, and
  the source component's output must match. [V]
- **Multi-output components:** a wire element carries an optional `node_index`
  attribute: the **0-based index of the source's output pin**, omitted when 0 (golden
  rule). Verified by `numerical_junction.xml`: `<in1 component_id="22"/>` = junction
  output 0 (**on path**), `<in1 component_id="22" node_index="1"/>` = output 1
  (**off path**). Same mechanism applies to the Lua block (output 0 = composite,
  output 1 = video [P]). [V]
- **Composite write pass-through:** the composite input of composite write blocks is a
  special wire element named **`<inc component_id="..."/>`**: *not* a numbered slot.
  Value channels occupy in1..in32. Verified by `comp_write_with_passthrough.xml`. [V]
- **Composite write variable start channel:** when `@offset="-1"`, the start channel
  comes at runtime from a number input stored as the special element
  **`<inoff component_id="..."/>`** (sw-rs sample `composite_test.xml`). [S]
- **Composite read variable channel:** reads (29/31) have a hidden second input
  `in2` = channel number, used when `@i="-1"`; the game serializes in2 *after* the
  block's `out1` state element in that case (order quirk, irrelevant to parsing). [S]
- **Runtime value-state elements:** any component may carry `<out1>`/`<out2>` children
  (and connection elements may carry a `@v` attr or `<v>` child with `@bools`,
  `@01`..`@20` attributes) holding saved signal values. Not logic: tolerate and ignore.
  Note the attribute names starting with digits (`01=".."`): non-standard-looking but
  well-formed. Numerical Junction quirk: the game tags BOTH of its state elements
  `out1` (sw-rs works around the same bug). [S]

---

## 7) `<components_bridge>`: pins as canvas endpoints [V]

Every external node (§4) automatically gets one *bridge component* inside the canvas -
that is the round connector you drag wires to in the logic editor. Same element shape as
§6, ids in the same namespace, linked from the node via `n/@component_id`.

Bridge type ids: even = into-canvas source (MC **input** pin), odd = out-of-canvas sink
(MC **output** pin, has `in1`):

| type | pin direction | signal | status |
|---|---|---|---|
| 0 | input | bool | [V] |
| 1 | output | bool | [V] |
| 2 | input | number | [V] |
| 3 | output | number | [V] |
| 4 | input | composite | [V] |
| 5 | output | composite | [V] |
| 6/7 | input/output | video | [S]: sw-rs `BridgeComponentType` |
| 8/9 | input/output | audio | [S] |

So the dataflow direction in the canvas is *inverted* relative to the pin: an MC input
pin is a **source** (no `inN` children), an MC output pin is a **sink** (exactly one
`in1`). [V]

Consistency invariant worth validating in the parser: `bridge type == 2*node.type +
(node.mode == 1 ? 0 : 1)` for bool/number/composite… careful: measured mapping is
`(bool,in)=0, (bool,out)=1, (number,in)=2, (number,out)=3, (composite,in)=4,
(composite,out)=5`. Note composite is node-type **5** but bridge pair **4/5**, so bridge
type is *not* literally `2*node.type`; it enumerates (signal, direction) pairs in its own
order. Treat the table as authoritative, not a formula. [V]

---

## 8) Block properties [V]

Two encodings, both observed:

1. **Attribute on `<object>`**: strings, counts, selectors: `e="(x+y)/z"`, `count="10"`,
   `offset="3"`, `i="4"`, `m="1"`, `n="property 1"` (label of a property block),
   `script="..."` (Lua source, see §8.2).
2. **Child element per property**: numeric fields with both the raw user string and the
   parsed value: `<kp text="5" value="5"/>`, `<r text="0"/>` (value omitted = 0),
   `<min text="0"/>`/`<max text="1" value="1"/>` (clamp/threshold), `<v>` (property
   number value), `<n>` (constant number value: note: element `n` is the *value* on a
   Constant, while attribute `n` is the *label* on a Property block).

### 8.1 Channel selectors are 0-based [V]

The in-game UI is 1-based; the XML stores 0-based values (and omits 0):

- Composite read: `i="4"` = **channel 5** (`comp_read_on_5.xml`); `i="5"` = channel 6
  (`lua_script_with_num_out_on_6.xml`); no `i` = channel 1.
- Composite write: `offset="3" count="10"` = **channels 4..13**
  (`comp_write_10ch_starting_on_4.xml`); no `offset` = start channel 1.

Any future channel-like attribute should be presumed 0-based until proven otherwise.
Lua emission must add 1 when mapping to `input.getNumber(ch)` etc.

**`-1` is a sentinel meaning "variable (from node)"** [S]: reads take the channel from
their hidden `in2` input; writes take the start channel from their `inoff` input (§6.1).

### 8.2 The `script` attribute and the newline trap [V]

Lua blocks store their entire source in `script="..."` **with literal newlines and tabs
inside the attribute value**. The XML spec requires conforming parsers to normalize
those to spaces: Python's ElementTree will silently flatten the script to one line,
which corrupts it (`--` comments swallow everything after them). `mc_parser.py` therefore
pre-escapes `\n`/`\r`/`\t` to `&#10;`/`&#13;`/`&#9;` inside attribute values before
parsing. **Quoting rule** [S]: the game writes attributes double-quoted normally, but
switches to **single-quote delimiters when the value contains a literal `"`**
(sw-rs `escape_test.xml`; their quick-xml fork exists to reproduce exactly this, plus
digit-leading attribute names like `01=`). So the pre-escape must track real tag/quote
state: mc_parser's does: not naive quote parity. Any other tool touching these files must
do the same, or regex the raw text like StormworksLuaExtract does (§11). Writing XML
back to the game should re-emit literal newlines and matching quote style.

---

## 9) Open questions: resolve each with a dedicated example file

### Resolved (2026-08-14 batch)

| # | question | answer | proven by |
|---|---|---|---|
| 1 | Multi-output wire disambiguation | `node_index` attr on the wire element, 0-based, omitted at 0. Junction: 0 = on path, 1 = off path. | `numerical_junction.xml` |
| 2 | Composite write pass-through slot | special element `<inc component_id=.../>`; values are in1..inN | `comp_write_with_passthrough.xml` |
| 3 | Channel attr names | read: `i` (0-based); write: `offset` + `count` (0-based start): §8.1 | `comp_read_on_5.xml`, `comp_write_10ch_starting_on_4.xml` |
| 4 | Lua script block | **type 56**; source in `script` attr with literal newlines (§8.2); in1 = composite in; output 0 = composite out | `lua_script_with_num_out_on_6.xml` |
| 5 | Property Number block | type 34; label = `n` attr, value = `<v text value>` element | `constant_and_properties.xml` |
| 6 | Constant number | type 15; value = `<n text value>` element | `constant_and_properties.xml` |

### Resolved by sw-rs extraction (2026-08-14, second batch)

| # | question | answer |
|---|---|---|
| 9 | Standalone MC file shape | root `<microprocessor>`, same children + `@sym0-15` icon rows + component-state sections; may be pretty-printed (§1B) |
| 10 | Video/audio bridge types; Lua video slots | bridges 6/7 video, 8/9 audio; Lua: video_in = in2, video_out = output index 1 |
| 11 | Switchbox on/off order | in1 = value-if-on (sw-rs `NumericalSwitchbox[on(1), off(2), switch(3)]`) |
| 12 | Counter `@m` | 1 = clamp to min/max, 0 = no clamp |
| 13 | Remaining type ids | table complete, 0–59: see `component-types.md` |

### Still open

| # | question | notes |
|---|---|---|
| 7 | `<groups>` element purpose | sw-rs also maps it to `()` ("unused?"): safe to ignore |
| 8 | `<data type="16448">` meaning | sw-rs also marks it `??`: harmless; ignore |
| 14 | Runtime-state attrs (`@te @pe @pes @memory @vp @ip @t @c…`, `@p1-3` = f32::MAX on Function) | not needed for logic; ignore |
| 15 | Function expression grammar (`@e`): precedence, full function list, bool ops | build test MCs per operator to pin this down |
| 16 | Pulse `@m` encoding oddity (absent=off→on, 0=on→off, 2=always: absent vs 0 differ?) | verify with exports before trusting in Lua emission |

---

## 10) Parsing algorithm (what `src/mc_parser.py` implements)

1. Pre-escape literal newlines/tabs inside attribute values (§8.2), then parse XML;
   collect MC roots: root itself if tagged `microprocessor` /
   `microprocessor_definition`, else all descendant `microprocessor_definition`.
2. Read `nodes` → pin table `{node_id → (label, mode, type, position, component_id)}`.
3. Read `components` and `components_bridge` into ONE component table
   `{object_id → (type_id, is_bridge, pos, inputs{slot→source_id}, props)}`.
4. Cross-link pins ↔ bridge components via `component_id`.
5. Build the dataflow graph: edge `source → (consumer, slot)` for every `<inN>`.
6. Validate: dangling ids, unknown type ids (report, never crash: graceful degradation
   is what keeps a 400-component MC readable).
7. Emit: pins table + components in **topological order** (Kahn), so signal flow reads
   top-to-bottom; components on a feedback cycle are emitted last and flagged. This is
   the step that turns a spiderweb into a readable netlist.

---

## 11) External references

- **sw-rs** (https://github.com/PieKing1215/sw-rs): WIP Rust library doing full two-way
  serde of microcontroller XML; the single most complete format reference found. Key
  files vendored (no license published → **gitignored**, local analysis only) in
  `references/sw-rs/`: `src/components_mod.rs` (complete `ComponentType` enum 0–59 with
  slot/property serde names: source of every [S] fact), `src/types.rs` (signal type
  enum), `src/mc_serde_microcontroller.rs` (file-level structure). Its game-generated
  samples (`samples/`, esp. `one_of_every_default.xml`, `composite_test.xml`,
  `escape_test.xml`) serve as extra parser regression inputs. Their quick-xml fork
  documents two game quirks: single-quoted attributes (when value contains `"`) and
  digit-leading attribute names.
- **StormworksLuaExtract** (https://github.com/Rene-Sackers/StormworksLuaExtract) -
  C# tool that round-trips Lua scripts between MC XML and `.lua` files. Its source
  confirms: vehicle saves live in `%APPDATA%\Stormworks\data\vehicles`, Lua blocks live
  inside `microprocessor_definition` and hold their code in a `script` attribute on
  `<object>`. It regex-matches rather than truly parsing XML: our parser should do
  better (real XML parse; the `script` attr comes out already unescaped).
- **xml2lua** (https://github.com/manoelcampos/xml2lua): Lua-side XML↔table
  (de)serializer. Not used: our parsing happens in Python (`xml.etree.ElementTree`), and
  our output Lua is *translated logic*, not an XML table dump. Kept here in case a
  future in-game/addon-side loader ever needs to read XML from Lua.
