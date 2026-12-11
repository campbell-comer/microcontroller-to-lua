# Component Type IDs

Type ids for `<c type="N">` inside `<components>`. Bridge types (`<components_bridge>`)
are a separate table: see `xml-format.md` §7. **The table is now complete: 0–59.**

Source tags:
- **[V]**: verified against a file in `examples/` (our own game exports).
- **[S]**: from the sw-rs Rust library (`references/sw-rs/src/components_mod.rs`), whose
  serde definitions round-trip real files byte-identically, cross-checked against its
  game-generated sample `one_of_every_default.xml` (all 58 non-legacy types parse
  cleanly with this table). Near-authoritative; promote to [V] when one of our own
  exports exercises the block's wiring.
- Input slots are in1..inN in XML order; multi-output blocks list outputs by
  `node_index` (0-based).

| type | block | inputs (in1, in2, …) | outputs (index 0, 1) | properties / attrs | src |
|---|---|---|---|---|---|
| 0 | NOT | a:bool | bool |: | [V] |
| 1 | AND | a, b :bool | bool |: | [V] |
| 2 | OR | a, b :bool | bool |: | [V] |
| 3 | XOR | a, b :bool | bool |: | [S] |
| 4 | NAND | a, b :bool | bool |: | [S] |
| 5 | NOR | a, b :bool | bool |: | [S] |
| 6 | Add | a, b :num | num |: | [S] |
| 7 | Subtract | a, b :num | num |: | [S] |
| 8 | Multiply | a, b :num | num |: | [S] |
| 9 | Divide | a, b :num | **0: quotient, 1: div_by_zero (bool)** |: | [S] |
| 10 | Function (3 in) | x, y, z :num | num | `@e` expr; mystery `@p1-p3` (f32::MAX) | [V] |
| 11 | Clamp | value :num | num | `<min>`, `<max>` | [V] |
| 12 | Threshold | value :num | bool (min ≤ x ≤ max) | `<min>`, `<max>` | [V] |
| 13 | Memory Register | set:bool, reset:bool, value:num | num | `<r>` reset value; `@memory` runtime state | [V] |
| 14 | Abs | value :num | num |: | [S] |
| 15 | Constant Number |: | num | `<n>` = the constant | [V] |
| 16 | Constant On |: | bool |: | [S] |
| 17 | Greater Than | a, b :num | bool |: | [S] |
| 18 | Less Than | a, b :num | bool |: | [S] |
| 19 | Property Slider |: | num | `@name` (default `"value"`); `<min>`, `<max>`, `<int>` (integer-only), `<v>` (value) | [S] |
| 20 | Property Dropdown |: | num | `@name`; `<items><i l="label"><v text value/></i>…</items>` | [S] |
| 21 | Numerical Junction | value:num, switch:bool | **0: on path, 1: off path** :num | **!** game bug: its own value-state elements are BOTH tagged `out1` | [V] |
| 22 | Numerical Switchbox | **if_on**, if_off :num, switch:bool | num | in1=on order confirmed by sw-rs | [V] |
| 23 | PID | setpoint, process_var :num, active:bool | num | `<kp>`, `<ki>`, `<kd>`; runtime state `@te @p2 @pe @pes` | [V] |
| 24 | SR Latch | set, reset :bool | **0: out, 1: not_out** | runtime `@p1` | [S] |
| 25 | JK Flip-Flop | set, reset :bool | **0: out, 1: not_out** |: | [S] |
| 26 | Capacitor | charge :bool | bool | `@ct`, `@dt` (charge/discharge time, **default 1**); runtime `@c1 @c2 @p` | [S] |
| 27 | Blinker | control :bool | bool | `@on`, `@off` (durations, **default 1**); runtime `@c` | [S] |
| 28 | Push to Toggle | toggle :bool | bool |: | [S] |
| 29 | Composite Read Bool | composite, variable_channel:num | bool | `@i` = channel−1; **−1 = channel from in2** | [V] |
| 30 | (legacy) Composite Write Bool | composite, value:bool | composite | `@i` channel; replaced by 41 | [S] |
| 31 | Composite Read Number | composite, variable_channel:num | num | same as 29 | [V] |
| 32 | (legacy) Composite Write Number | composite, value:num | composite | `@i`; replaced by 40 | [S] |
| 33 | Property Toggle |: | bool | `@n` (default `"toggle"`), `@on`/`@off` labels, `@v` value | [S] |
| 34 | Property Number |: | num | `@n` (default `"number"`), `<v>` value | [V] |
| 35 | Delta | value :num | num | runtime `@vp @ip` | [S] |
| 36 | Function (8 in) | x,y,z,w,a,b,c,d :num | num | `@e` | [V] |
| 37 | Up/Down Counter | up, down, reset :bool | num | `@m` (**1 = clamp to min/max**), `<r>` reset, `<i>` increment, `<min>`, `<max>`; runtime `@is` | [V] |
| 38 | Modulo | a, b :num | num |: | [S] |
| 39 | PID (Advanced) | setpoint, process_var, P, I, D :num, active:bool | num | runtime `@te @p2 @pe @pes` | [V] |
| 40 | Composite Write Number | `inc`=composite pass-through, in1..in32 = values, `inoff`=variable start:num | composite | `@count` (required), `@offset` = start−1; **−1 = start from inoff** | [V] |
| 41 | Composite Write Bool | same as 40, bool values | composite | same | [V] |
| 42 | Equal | a, b :num | bool | `<e>` = epsilon (element! distinct from `@e` expr attr) | [S] |
| 43 | Tooltip (Number) | value:num, is_error:bool | *(none: UI only)* | `@l` label, `@m` 0=always 1=if-error 2=if-no-error | [S] |
| 44 | Tooltip (Bool) | display :bool | *(none)* | `@l`, `@on`, `@off`, `@m` | [S] |
| 45 | Function (1 in) | x :num | num | `@e` | [V] |
| 46 | Boolean Function (4 in) | x,y,z,w :bool | bool | `@e`: **4 inputs, not 8** (our custom_bool only wired 3) | [V] |
| 47 | Boolean Function (8 in) | x,y,z,w,a,b,c,d :bool | bool | `@e` | [S] |
| 48 | Pulse | input :bool | bool | `@m`: absent=off→on, 0=on→off, 2=always; runtime `@p` | [S] |
| 49 | Timer TON (delay on) | enable:bool, duration:num | complete:bool | `@u` units: 0=sec, 1=tick; runtime `@t` | [S] |
| 50 | Timer TOF (delay off) | enable:bool, duration:num | timing:bool | same | [S] |
| 51 | Timer RTO (retained on) | enable, duration, reset | complete:bool | same | [S] |
| 52 | Timer RTF (retained off) | enable, duration, reset | timing:bool | same | [S] |
| 53 | Composite Switchbox | if_on, if_off :composite, switch:bool | composite |: | [S] |
| 54 | Number → Composite Binary | value :num | composite |: | [S] |
| 55 | Composite Binary → Number | composite | num |: | [S] |
| 56 | Lua Script | composite_in, video_in | **0: composite_out, 1: video_out** | `@script` = Lua source (see xml-format.md §8.2) | [V] |
| 57 | Video Switchbox | if_on, if_off :video, switch:bool | video |: | [S] |
| 58 | Property Text |: | *(none: read via `property.getText`)* | `@n` name, `@v` value | [S] |
| 59 | Audio Switchbox | if_on, if_off :audio, switch:bool | audio |: | [S] |

## Runtime-state attrs (ignore for logic)

Several blocks carry attributes that hold saved runtime state, not configuration:
`@memory` (13), `@te @p2 @pe @pes` (23/39), `@p1` (24), `@c1 @c2 @p` (26), `@c` (27),
`@vp @ip` (35), `@is` (37), `@p` (48), `@t` (49–52), and `<out1>`/`<out2>` child elements
with `<v>` values on any component. sw-rs marks them `??` too. Parse-tolerate, never
interpret. The `@p1-p3` on Function blocks are always f32::MAX: meaning unknown.

## Non-zero defaults (golden-rule refinement)

Omitted ≠ always 0: `@name` defaults to `"value"` (19/20), `"toggle"` (33), `"number"`
(34); `@ct`/`@dt` (26) and `@on`/`@off` (27) default to **1**. From sw-rs's
skip-if-default annotations.

## Function expression language (`e` attribute)

Observed: numeric ops `+ - * /`, parentheses, numeric literals, and `clamp(x,y,z)` -
including nested inside a larger expression (`x+(clamp(y,0,z))*y` in
`mixed_bools_and_functions.xml`); `|` (or), `&` (and) on boolean function blocks. Full
grammar (precedence, function list, comparison ops) not yet documented: treat `e` as an
opaque string for now; translating it is a Phase-2 (Lua emission) problem. Remember it
arrives XML-escaped (`&amp;` → `&`).
