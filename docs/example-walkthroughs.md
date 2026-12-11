# Example Walkthroughs

Every microcontroller in `examples/`, fully decoded from the raw XML alone. `[N]` is the
component object id from the file. "Conceptual Lua" is what a conversion should
emit (channel numbers assume pins are numbered by grid position).

---

## Blanks: `blank_1x5.xml`, `blank_3x3.xml`, `blank_5x5.xml`

Empty enclosures (no nodes, no logic). Useful as the boilerplate baseline: everything in
them is vehicle wrapper. Only differences: `name`, `width`/`length`, and `o/@sc`
(= 2·(w·l+w+l): 22 / 30 / 70).

## `1x5_nodes_no_logic.xml`: pins only, zero logic

Five pins, no components. Demonstrates two format facts:

| node id | label | mode | type | pos z | bridge |
|---|---|---|---|---|---|
| 1 | "bool out" | 1 = **input** (!) | bool | 0 | [1] type 0 |
| 2 | "number in" | input | number | 1 | [8] type 2 |
| 3 | "composite out" | output | composite | 4 | [9] type 5 |
| 4 | "bool out" | output | bool | 3 | [6] type 1 |
| 5 | "composite in" | input | composite | 2 | [10] type 4 |

1. **Labels are lies**: node 1 is labeled "bool out" but `mode="1"` makes it an input.
   Only `mode` determines direction.
2. Full verified bridge-type table falls out of this one file (bool 0/1, number 2/3,
   composite 4/5).

---

## `and_gate.xml`: "and", 1×3

Pins: "bool 1" (in, z0 → bridge [31]), "bool 2" (in, z1 → [32]), "and out" (out, z2 → [34]).

```
[31] IN  bool 1 ─┐
                 ├─→ [35] AND ─→ [34] OUT "and out"
[32] IN  bool 2 ─┘
```

`[35] type 1: in1←31, in2←32` · `[34] bridge: in1←35`.

Conceptual Lua: `output.setBool(3, input.getBool(1) and input.getBool(2))`

## `or_gate.xml`: "or", 1×3

Identical topology, `[36] type 2` (OR). Node ids 6–8 with `id_counter_node="8"` show ids
survive delete/recreate churn and need not start at 1.

Conceptual Lua: `output.setBool(3, input.getBool(1) or input.getBool(2))`

---

## `function.xml`: "function_example", 1×4

Pins: num 1 (in→[15]), num 2 (in→[19]), num 3 (in→[26]), function out (out→[17]).

`[24] type 10 Function, e="(x+y)/z": x←15, y←19, z←26` → `[17] OUT`.

Conceptual Lua: `output.setNumber(4, (n1 + n2) / n3)`

## `large_function.xml`: same pins, 8-input function

`[27] type 36, e="clamp(x,y,z)+a+b+c/d": in1=x←15, in2=y←19, in3=z←26`; **a,b,c,d
unwired → read as 0**. So the block literally computes `clamp(n1,n2,n3) + 0 + 0 + 0/d`
with d=0: reading the XML exposes that the expression uses variables that were never
connected.

## `chained_function.xml`: three chained 3-input functions

Same four pins. Logic:

```
[15] num1 ─→ x [28] "x+y" ──→ x
[19] num2 ─→ y            │    [30] "x/z" ─→ [17] OUT
     [19] ─→ x [29] "y/z" └──→ y   (!)
[26] num3 ─→ y [29]
```

- `[28] e="x+y"`: x←num1, y←num2 → computes `num1+num2`. ✔
- `[29] e="y/z"`: **in1(x)←num2, in2(y)←num3, z unwired** → computes `num3/0`.
- `[30] e="x/z"`: **in1(x)←[28], in2(y)←[29], z unwired** → computes `(num1+num2)/0`;
  [29]'s value feeds y which the expression never uses.

The wiring/expression mismatch is in the file itself (slots are positional: in1=x, in2=y,
in3=z: they do *not* re-bind to the variables the expression mentions). A converter that
reports "y/z where y=num3, z=<unwired>" is proving it read the XML correctly. Also the
first example of **fan-out** ([19] feeds two blocks) and block→block chaining.

---

## `custom_bool.xml`: "custom bool", 1×4

Pins: bool 1 (in→[31]), bool 2 (in→[32]), bool 3 (in→[38]), bool out (out→[34]).

`[37] type 46 Boolean Function, e="x|y&z"` (stored as `x|y&amp;z`): x←bool1, y←bool2,
z←bool3 → `[34] OUT`.

Conceptual Lua: `output.setBool(3, b1 or (b2 and b3))`: assuming `&` binds tighter than
`|`; precedence unverified (open question for the expression grammar).

---

## `memory_register.xml`: "memory register", 1×4

Pins: value (num in→[15]), set (bool in→[23]), out (num out→[17]), reset (bool in→[20]).

`[22] type 13 Memory Register: in1=set←23, in2=reset←20, in3=value←15, reset value r=0`
→ `[17] OUT`. Slot order is *proven* here because the user labeled the pins.

Conceptual Lua:
```lua
if reset then stored = 0 elseif set then stored = value end
output.setNumber(3, stored)
```

---

## `num_switchbox.xml`: "numerical switchbox", 1×4

Pins: num 1 (in→[15]), num 2 (in→[19]), switchbox (bool in→[20]), switchbox out (out→[17]).

`[21] type 22 Numerical Switchbox: in1←num2, in2←num1, in3←switch` → `[17] OUT`.

With in1 = value-if-on: `output.setNumber(3, switch and n2 or n1)`.

## `num_switchbox_with_comp_read.xml`: composite feeding logic

Same, but the switch pin is a **composite** input (node 4, type 5 → bridge [22] type 4)
and a Composite Read Boolean sits in between:

```
[22] IN composite ─→ [23] CompReadBool (default channel) ─→ in3 of [21] Switchbox
[19] num2 ─→ in1, [15] num1 ─→ in2 ─────────────────────────→ [17] OUT
```

Conceptual Lua: `output.setNumber(3, input.getBool(1) and n2 or n1)`: the composite
read collapses into `input.getBool`, which is exactly why MCs translate so cleanly to Lua.

---

## `comp_read_bool.xml` / `compsite_read_num.xml`: 1×2 pass-throughs

composite in → `[9] type 29 CompReadBool` (resp. `[7] type 31 CompReadNum`) → bool/num out.

Lua: `output.setBool(2, input.getBool(1))` / `output.setNumber(2, input.getNumber(1))`.

## `comp_write_bool.xml` / `comp_write_num.xml`: 1×2 the other way

bool/num in → `[14] type 41 CompWriteBool count=1` (resp. `[16] type 40 CompWriteNum`)
→ composite out. Value is **in1** (proven: in1 points at the bool/num pin bridge), so
value channels start at in1; where the composite pass-through input lives is open Q #2.

Lua: `output.setBool(1, input.getBool(1))` / `output.setNumber(1, input.getNumber(1))`.

---

## `pid.xml`: "PID_example", 1×4

Pins: setpoint (num in→[15]), process_var (num in→[26]), enable_pid (bool in→[31]),
out (num out→[17]).

`[32] type 23 PID: in1=setpoint, in2=process_var, in3=active; kp=5, ki=1, kd=3`
→ `[17] OUT`. Gains stored as `<kp text="5" value="5"/>` etc.: slot order proven by labels.

## `pid_advanced_example.xml`: "PID_example_large", 2×4

First 2-wide example: pins use both grid columns (`position x="1"` appears):
setpoint (0,0), process_var (0,1), out (0,2), enable_pid (0,3), P (1,0), I (1,1), D (1,2).

`[33] type 39 Advanced PID: in1=setpoint←15, in2=process_var←26, in3=P←35, in4=I←37,
in5=D←39, in6=active←31` → `[17] OUT`. Gains are runtime *inputs*, not properties -
hence no kp/ki/kd elements. All six slots proven by labels.

---

# Second batch (2026-08-14): the open-question resolvers

## `numerical_junction.xml`: "junction", 1×4 · **resolved open Q #1**

Pins: num in (num in→[15]), on path (num out→[23]), off path (num out→[17]),
switch (bool in→[20]).

`[22] type 21 NumericalJunction: in1=value←15, in2=switch←20`. The two output pins:

- `[23]` "on path": `<in1 component_id="22"/>`: **no `node_index` → output 0**
- `[17]` "off path": `<in1 component_id="22" node_index="1"/>`: **output 1**

So multi-output wiring = `node_index` attr on the wire, 0-based, omitted at 0 (golden
rule strikes again). Junction output 0 = on path, 1 = off path: proven by labels.

Conceptual Lua: `if switch then on = v; off = 0 else on = 0; off = v end`

## `lua_script_with_num_out_on_6.xml`: "lua script", 1×2 · **resolved open Q #4**

Pins: comp_in (composite in→[38]), num_out (num out→[40]).

```
[38] IN composite ─→ [41] LuaScript (type 56, in1=composite)
[41] output 0 (composite) ─→ [42] CompReadNum i="5" (= channel 6) ─→ [40] OUT
```

- **Lua Script block = type 56.** Source lives in the `script` attribute: 13 lines of
  Lua with literal newlines/tabs inside the attribute value (the default in-game example
  script). **!** XML parsers normalize those to spaces; see xml-format.md §8.2 for the
  mandatory pre-escape.
- The comp read consumes the Lua block with no `node_index` → composite out is output 0.
- `i="5"` reading UI channel 6 re-confirms 0-based channel storage.

## `comp_write_with_passthrough.xml`: 1×3 · **resolved open Q #2**

Pins: num in (→[15]), comp out (←[12]), passthrough (composite in→[18]).

`[16] type 40 CompWriteNum count=1: <inc component_id="18"/> + in1←15` → `[12] OUT`.
The composite pass-through is the special wire element **`inc`**, not a numbered slot.

Conceptual Lua: copy all 32+32 channels from the pass-through composite, then overwrite
number channel 1 with `num in`.

## `comp_read_on_5.xml`: 1×2 · **resolved open Q #3 (reads)**

Same shape as `comp_read_bool.xml` but `[9] type 29` carries **`i="4"` = UI channel 5**.
Channel attr is `i`, 0-based, omitted at channel 1.

Conceptual Lua: `output.setBool(2, input.getBool(5))`

## `comp_write_10ch_starting_on_4.xml`: 1×2 · **resolved open Q #3 (writes)**

`[16] type 40: count="10" offset="3"` = writes **channels 4..13**. Only in1 is wired
(←num in); the XML still emits all ten slots: `<in1 component_id="15"/><in2/>…<in10/>`
- so **empty `<inN/>` elements = unconnected** must be handled.

Conceptual Lua: `output.setNumber(4, num_in)` (channels 5..13 written as 0).

## `constant_and_properties.xml`: 1×3 · **resolved open Q #5/#6**

Three source-only blocks, three number output pins:

- `[25] type 15 ConstantNumber, <n text="5" value="5"/>` → "const output"
- `[23] type 34 PropertyNumber, n="property 1" (label attr!), <v text="3" value="3"/>` → "property 1 output"
- `[24] type 34 PropertyNumber, n="property 2", v=5` → "property 2 output"

Note the trap: element `<n>` on a Constant is the *value*; attribute `n` on a Property
is the *label*. Property blocks are the MC's `property.getNumber("property 1")`
equivalent: Lua emission should map them to exactly that.

## `up_down_counter.xml`: "up down counter", 1×4

Pins: up (bool in→[31]), down (bool in→[32]), num out (→[39]), reset (bool in→[41]).

`[40] type 37 UpDownCounter, m="1": in1=up←31, in2=down←32, in3=reset←41; r=0.1
(reset value), i=0.2 (increment), min=0, max=1` → `[39] OUT`. Slot order proven by
labels. `m="1"` with min/max present suggests m = clamp mode (open Q #12).

Conceptual Lua:
```lua
if reset then v = 0.1
else v = v + (up and 0.2 or 0) - (down and 0.2 or 0) end
v = math.min(math.max(v, 0), 1)   -- if m=1 really is clamp
```

## `small_function_and_clamp_block.xml`: 1×2

in → `[43] type 45 Function1 e="x*3"` → `[44] type 11 Clamp (min=0, max=1)` → out.
Type 45 is the **1-input function block**: sits right before BoolFunction (46). Clamp
stores `<min text="0"/>` (value 0 omitted) and `<max text="1" value="1"/>`.

Conceptual Lua: `output.setNumber(2, math.min(math.max(input.getNumber(1) * 3, 0), 1))`

## `threshold_gate.xml`: 1×2

num in → `[6] type 12 Threshold (min=1, max=2)` → bool out. Also the first bridge
`<object id="2"/>` with no `<pos>` at all: canvas position (0,0) fully omitted.

Conceptual Lua: `output.setBool(2, v >= 1 and v <= 2)`

## `mixed_bools_and_functions.xml`: "mixed function and bools", 2×4: integration test

8 pins across both grid columns. Two independent subgraphs merging at a switchbox:

```
num2 ─→ x                                  bool1 ─→ [57] NOT ─┐
num3 ─→ y  [52] Fn "x+(clamp(y,0,z))*y" ─┐ bool2 ─┐           ├─→ [58] OR ─┐
num4 ─→ z                                │ bool3 ─┴→ [55] AND ┘            │
                                         ├─→ in1 (if_on)                   │
num5 ────────────────────────────────────┼─→ in2 (if_off)                  │
                                         │←── in3 (switch) ────────────────┘
                                    [54] NumSwitchbox ─→ [39] OUT "num out"
```

`[57]` has **no type attr → type 0 = NOT, verified** (single input, fed by bool 1).

Conceptual Lua:
```lua
switch = (not b1) or (b2 and b3)
fn = n2 + math.min(math.max(n3, 0), n4) * n3   -- x+(clamp(y,0,z))*y
output.setNumber(3, switch and fn or n5)
```
