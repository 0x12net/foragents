---
name: kicad-symbol
description: Creates, edits and checks KiCad 10 schematic symbols in the official KiCad library style (KLC) from a datasheet pin table, using the official KiCad symbol generator. Use when a symbol is missing or must be drawn ("make a symbol for TPS62130", "create a schematic symbol from the datasheet pinout", "add the part to my symbol library"), when an existing one must be changed ("add a pin to the symbol", "fix the pin types", "rearrange the pins", "change its footprint"), as the second half of a whole new part (symbol, footprint and 3D model, after kicad-footprint), to check a symbol against KLC or the datasheet, or to find whether KiCad or the user's libraries already have one.
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/shared/*)
---

# KiCad symbol

Schematic symbols: new ones from a datasheet pin table with the official KiCad generator, changes to existing ones, checks against KLC. Footprints: kicad-footprint.

## Terms

- **`<data>`**: the plugin's data dir, `${CLAUDE_PLUGIN_DATA}`, else `~/.claude/plugins/data/foragents-0x12net`. `klt.py status` prints it.
- **Pin table**: CSV, metadata + one row per pad: [pin-table.md](references/pin-table.md).
- **Pin stack**: same-name pads as separate pins at one position: the lowest number visible, the others hidden (KLC S4.3). Hidden pins of a `power_in`/`power_out` stack are `passive`: a hidden `power_in` joins the global net of its name (KLC S4.4, S4.6). `gen` makes them; KiCad 10 native stacks (`[4,5]`) are not used.

## Rules

### Actions

1. **Reuse first**: an existing symbol (official or the user's tables) whose pins match (`show`), not just its name; a two-pin part takes the `_Small` version where the official library has one (`Device:C_Small`), because it saves room on the sheet. Parts with the same pins (numbers, names, types) share one symbol named for all of them with `x` (`1EDCxxx12AH`): no second symbol, no `extends` copy. An installed symbol is renamed only with the owner's consent.
2. **Pins: two sources, else ask**: the table (number, name, type, side, unit, page) before generating. Go on without asking when the pin numbers and names agree with a second source (EasyEDA symbol, the pinout drawing next to the pin table, a KiCad symbol of the same family) or every difference is settled on the datasheet page. Ask the user to confirm when the datasheet contradicts itself, a pin's function is unclear, or there is no second source; over ~60 pins (proposal) show a summary (per unit: counts by type and side, groups, stacks, pins typed unlike their group), not the table.
3. **Layout from a sample**: when the user points to an existing symbol of the part, or any of their libraries has one, take that symbol itself (current file, not an older CSV in `<data>`: people edit symbols after generation) and change only what is wrong: fields, footprint, pins that contradict the datasheet. Keep its pin sides, order, alternate functions and size. No such symbol: follow the most similar official one and rule **Body**.
4. **Generator for new symbols**: change the CSV and regenerate. A symbol taken over or edited by a person is changed in the `.kicad_sym` itself, never regenerated; bring the CSV, if kept, in line.
5. **Placement from context**: the target `.kicad_sym`, the first that applies: given by the user or chosen with the footprint; the open repository is itself a library (`*.kicad_sym` or `*.kicad_symdir` in it); the project's own library table; the default library in the user's memory or instructions; the only non-official library in `klt.py status`. Several there: the one whose category fits (`…_Connectors`, `…_IC_PowerSupply`). Ask only when none or several fit equally. `--replace` without asking only over a symbol made in this session; anything else is the owner's work: ask.
6. **Downloads**: `setup --yes` (~40 MB, nothing works without it): run it without asking, say so in the report. `digikey.py setup --yes` (~10 MB): normally the plugin hook has done it; run it only when a download says `the site rejects scripts`.
7. **Galvanic isolation**: a dashed line between the domains; the generator cannot draw it: tell the user to add it in the Symbol Editor.
8. **The library's rules win**: before the work read the target library's `AGENTS.md`/`CLAUDE.md` and `README.md`: they say what a part must be like, this skill how to make it. Where they are silent, rule **Library defaults**.
9. **GitHub finds** are somebody's drawing: every pin is checked against the datasheet. No recognised license: look only; any other: the owner decides before it goes into the library. Queries hold part numbers only, never project names.
10. **One message with all questions**, before generating, each with a recommended answer; nothing open: no questions. Everything decided without asking goes into the report, so the user can correct it.

### Result

11. **Pins from the datasheet** pin-function table of the exact package, every pad incl. EP, page recorded. Render the pinout pages and read the drawing (`pdftoppm -r 150`): text extraction drops pins drawn only in figures (an LED's common anode exists only as `4+` in the polarity sketch).
12. **Fields** (KLC S6.2): Footprint = an existing `<nickname>:<name>` with a 3D model (missing: kicad-footprint first), EP parts without vias (not `*_ThermalVias`); the filter matches it. `check` reports fields the official library does not have (S6.2).
13. **Pins = pads**: every pin number is a pad of the Footprint and every pad has a pin, except MP and NPTH; `check` prints `PINS/PADS` for each difference (`SH` against `20`…`23`). Two-pad diodes and LEDs: K 1, A 2; transistors: the package's pin numbers.
14. **Library defaults**, only where the target library has no rule of its own (a project's `localLib`, a library without `AGENTS.md`):
    - Name (KLC S2): the part number with `x` for characters that do not matter (`1EDCxxx12AH`), no packing or grade suffixes; one generic symbol for a chip of several vendors.
    - Origin at the body centre (KLC S3.1); an offset along one axis is allowed.
    - Fields as in the official library: `lcsc`, MPN and vendor fields go on the schematic.
    - An installed symbol keeps its pin positions, numbers and units: schematics use it. Otherwise a new name, or ask.
    - The pin-table CSV stays in `<data>`; no commit unless asked.
15. **Body**: outline width 0 (KiCad default, unlike KLC S3.3), background fill, compact and symmetric, because large symbols fill the sheet. `gen` does it, `check` prints `LAYOUT` for each breach, also in a symbol drawn by hand:
    - Only as large as the visible pins and their names need; 100 mil from the outer pins to the edge, more only where names would touch.
    - Equal gaps above and below; two pins alone on a side at ±2.54 mm. Over 20.32 mm the body stays centred and the gaps may differ by one pitch.
    - Hidden NC pins lie on the outline and never make the body higher.
    - Reference and Value right above the body, clear of the top pins.

    Yours to choose in the pin table: supplies on the sides when that is smaller (unlike KLC S4.2), a long column split over both sides, a long second function as an alternate (`CFG2;SCL`, not `CFG2/SCL`).
16. **KLC clean** except these expected findings:

    | Finding | Why it is fine |
    |---|---|
    | S3.1 `slightly off-center` (warning) | Columns differ in height (rule **Library defaults**): balance with `space` rows, or report it when the offset is along one axis only |
    | S3.3 `outline is thickness 0mil` (error) | House style (rule **Body**), do not fix |
    | S4.2 supply or ground pins not at the top or bottom (error) | House style (rule **Body**): they may stand on the sides |
    | S5.1 footprint not found | FP not in the KiCad tables yet; pass `--project DIR` for project libraries, `--fp-lib` for a `.pretty` in `<data>` |
    | S4.3 `Found legacy pin-stack` (warning) | Expected for every stack: hidden-pin stacks by choice, not native ones. Any other S4.3 finding is a fault |

    Faults to fix: S5.2 filter mismatch (fix `footprint_filter`); S4.5 `Pin N is missing` (a pad has no row: add it or explain).

## Tools

Commands below are short: `x.py …` stands for `python3 ${CLAUDE_SKILL_DIR}/scripts/x.py --data="${CLAUDE_PLUGIN_DATA}" …`. Always run the full form: permissions and the data dir depend on it.

In `${CLAUDE_PLUGIN_ROOT}/shared/` instead of this skill's `scripts/`: `datasheet.py`, `digikey.py`, `easyeda.py`, `github.py`, `klt.py`.

```sh
klt.py status   # data dir, tools, kicad-cli, libraries
klt.py setup --yes   # rule Downloads
sym.py find 'TPS6213' [--lib 'Regulator_*'] [--pins 17] [--project DIR]
sym.py show Regulator_Switching:TPS62130   # or <file>.kicad_sym:TPS62130
sym.py verify <part>.csv --pins 17   # pads incl. EP; exit 1 on errors
sym.py gen <part>.csv   # -> <data>/kicad-lib/sym/<name>.kicad_sym
sym.py check <file>.kicad_sym [-c <name>] [--fp-lib <dir>/<nick>.pretty]   # KLC, pins against the pads of the Footprint, layout, PNG per unit; --fp-lib: FP library not in the KiCad tables
sym.py install <file>.kicad_sym --to <path>/<library>.kicad_sym [--replace]   # or <library>.kicad_symdir: a file per symbol
easyeda.py sym C2040   # EasyEDA symbol pins: number, name, type
easyeda.py sym C2040 --compare <part>.csv   # or <file>.kicad_sym [-c NAME], LIB:NAME; exit 1 on differences
github.py search TPS54331 --kind sym   # GitHub, by content; needs the user's token
github.py repos TPS54331   # no token: repositories; then: files owner/repo --match <regex>, grep owner/repo <text>
github.py get owner/repo <path>   # or the file's link -> <data>/github/, license, a copy in the installed KiCad's format
digikey.py part <MPN>   # exact part, status, package, parameters, datasheet, EDA links
datasheet.py <MPN> --lcsc C2040   # datasheet only: the manufacturer's file, else LCSC's copy; `datasheet.py C2040` needs no DigiKey key
digikey.py docs <MPN>   # datasheet (PDF) -> <data>/datasheets/<MPN>/
digikey.py setup --yes   # only for `the site rejects scripts`: rule Downloads
```

Exit codes: 0 done; 1 findings, differences, several parts or nothing found; 2 wrong input, tools, key or network missing.

| Script | Needs | Without it |
|---|---|---|
| `klt.py setup` | `git`, `uv` or Python's `venv`; gitlab.com, PyPI | no `gen`, no `check` |
| `sym.py check` | kicad-cli, `rsvg-convert` or ImageMagick | SVG instead of PNG |
| `easyeda.py` | easyeda.com | work from the datasheet |
| `digikey.py`, `datasheet.py <MPN>` | key; api.digikey.com, the manufacturer's site | `datasheet.py C<n>` (LCSC) |
| `github.py search` | key; api.github.com, raw.githubusercontent.com | `repos`, then `files --match`, `grep`; also for libraries over 384 KB, which `search` does not see |
| Pinout drawings | `pdftoppm` | ask the user for a picture |

Keys (`GITHUB_TOKEN`; `DIGIKEY_CLIENT_ID`, `DIGIKEY_CLIENT_SECRET`) are the user's own, in the environment or in `<data>/secrets.env`, which the user writes: never read, write or print that file.

A download that says `the site rejects scripts`: `digikey.py setup --yes`, once; a JavaScript check, login or 404: give the user the link.

`find`, `show`, `verify`, `easyeda.py`, `digikey.py` need no setup. Fix `verify` warnings or tell the user why they stay.

> [!WARNING]
> - `check` exits 1 on warnings too.
> - `install` needs a library saved by KiCad 10 (format `20251024`+); it inserts in name order and touches nothing else.
> - `LAYOUT … need W x H` estimates the width of the names; a symbol with drawings inside is not measured. Top names over side names widen the body: move the supplies to the sides or add `space` rows.
> - Replacing a symbol already placed on a schematic: the sheet's `lib_symbols` cache keeps the old drawing; the user runs Tools → Update Symbols from Library. Never edit the cache by hand: ERC `lib_symbol_mismatch` follows.

## Workflow

### New symbol

1. **Identify** the orderable parts and packages (which share a symbol, which FP), and the pin-table and pinout pages. Part with an MPN: `digikey.py part` (package, status, `Base` part shared by variants), `docs` for the datasheet (no DigiKey key: `datasheet.py C<n>`); a `WARNING: status` goes to the user first.
2. **Search** with `find` (part number and family, suffixes stripped) and `show` (rule **Reuse first**). On a match, answer `LIB:NAME` and stop. None, and the user asks for GitHub or the pin table is long: `github.py` (rule **GitHub finds**); a good one replaces steps 5 and 7.
3. **Footprint** exists (rule **Fields**). Missing, or a whole new part was asked for: kicad-footprint first, then continue here.
4. **Placement** by rule **Placement from context**; a question left goes into the one message of step 5.
5. **Pin table** `<data>/kicad-lib/specs/<name>.csv` by [pin-table.md](references/pin-table.md), `verify --pins <pads>`. Part with an LCSC number: `easyeda.py sym C<n> --compare <csv>`; check each `DIFF` on the datasheet page: a missing or swapped pin is a fault in one of them, a renamed one (`SWDIO`/`SWD`) is not; the datasheet wins (rule **Pins from the datasheet**). EasyEDA pin types are often `unspecified`: never copy them. Then rule **Pins: two sources, else ask**, with every other open question.
6. **Setup** if `status` shows tools missing (rule **Downloads**).
7. **Generate and check.** Open every PNG: layout as in pin-table.md or the sample (put both side by side), no overlapping names, stacks where expected; try the supplies on the sides if the body is wide or high. Go through Rules → Result; fix the CSV, regenerate, `check` again until only expected findings remain.
8. **Install**, then `check` the target with `-c <name>`. A folder library (`<lib>.kicad_symdir`): `check` the file of the symbol in it, with `--fp-lib <lib>.pretty`. The library has its own checker (`tools/check.py` or what its rules name): run it last, its errors count as faults.

### Change an existing symbol

1. **Current state**: the file in the library, not a copy in `<data>`; `show` and `check -c <name>` before the change. Findings that were there before are reported, not fixed unasked.
2. **What depends on it**: a changed pin number, position or unit breaks the wires of schematics that use the symbol (rule **Library defaults**). Say so before the change and offer a new name; go on when the user confirms. Names, types, fields, graphics: no question.
3. **Source**: pin changes from the datasheet page (rule **Pins from the datasheet**); the request alone is enough for looks and fields.
4. **Edit** by rule **Generator for new symbols**: made in this session: CSV, `gen`, `install --replace`. Otherwise the text of this one symbol in the `.kicad_sym`, nothing else in the file; the user has it closed in the Symbol Editor, which would overwrite the edit.
5. **Check**: `check -c <name>`: no findings beyond those of step 1; `show` differs from step 1 only in what was asked; `git diff` touches one symbol. Open the PNG.
6. **Schematics** that use it: the user runs Tools → Update Symbols from Library, then kicad-cli `check`.

## Report

- `LIB:NAME` and file, or the existing match; decisions made without asking and why (library, tools installed).
- Pins and stacks (from `verify`) with datasheet pages and the second source; EasyEDA differences and how each was settled.
- `check` result (expected findings marked), PNG paths, Result items not met and why. GitHub finds: `source:` link and license.
- Open points: derived variants, warnings kept, commit message. After a change: what differs and which schematics need the update.

Whole part: one summary for the owner: symbol `LIB:NAME`, footprint `LIB:NAME`, 3D model path and source, and the open points of both skills.
