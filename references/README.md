# references/

Vendored third-party material used as format reference. Contents are **gitignored**
(no license published on the source repos: local analysis only, do not redistribute).
Facts extracted from them are tagged **[S]** in `docs/` with attribution.

## sw-rs/ (gitignored: re-fetch if missing)

From https://github.com/PieKing1215/sw-rs (PieKing1215, WIP Rust library, full two-way
serde of Stormworks microcontroller XML). Fetched 2026-08-14 from `master`.

| local file | upstream path | why it matters |
|---|---|---|
| `src/components_mod.rs` | `src/microcontroller/components/mod.rs` | complete ComponentType enum 0–59: slot orders, XML attr/element names, defaults: source of every [S] fact in `docs/component-types.md` |
| `src/types.rs` | `src/microcontroller/types.rs` | signal type enum 0–8 |
| `src/mc_serde_microcontroller.rs` | `src/microcontroller/mc_serde/microcontroller.rs` | standalone-file structure (`<microprocessor>` root, sym0-15 icon, state sections) |
| `src/mc_serde_mod.rs` | `src/microcontroller/mc_serde/mod.rs` | supporting serde context |
| `src/microcontroller_mod.rs` | `src/microcontroller/mod.rs` | supporting serde context |
| `src/serde_utils.rs` | `src/util/serde_utils.rs` | supporting serde context |
| `samples/*.xml` | `samples/microcontroller/*` | game-generated regression inputs: `one_of_every_default.xml` (every component type), `composite_test.xml` (variable channels, inc/inoff), `escape_test.xml` (single-quoted attrs, multiline script), `mul_const.xml`, `blank.xml` |

Re-fetch (PowerShell):

```powershell
$base = "https://raw.githubusercontent.com/PieKing1215/sw-rs/master"
# then Invoke-WebRequest "$base/<upstream path>" -OutFile "references\sw-rs\<local file>"
```
