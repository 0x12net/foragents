---
name: kicad-symbol-create
description: Creates KiCad 10 schematic symbols in the official KiCad library style (KLC) from a datasheet pin table, using the official KiCad symbol generator, and checks existing ones. Use when a symbol is missing or must be drawn ("make a symbol for TPS62130", "create a schematic symbol from the datasheet pinout", "add the part to my symbol library"), as the second half of a whole new part (symbol, footprint and 3D model, after kicad-footprint-create), to check a symbol against KLC or the datasheet, or to find whether KiCad or the user's libraries already have one.
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*)
---

# KiCad symbol create

Schematic symbols from a datasheet pin table with the official KiCad generator, checked against KLC. Footprints: kicad-footprint-create.

## Terms

- **`<data>`**: the plugin's data dir, which survives plugin updates: every script call carries `--data="${CLAUDE_PLUGIN_DATA}"` as written in Tools, because Bash commands do not get it otherwise; without it, the same standard path `~/.claude/plugins/data/foragents-0x12net`. `klt.py status` prints it.
- **Pin table**: CSV, metadata + one row per pad: [pin-table.md](references/pin-table.md).
- **Pin stack**: same-name pads as separate pins at one position: the lowest number visible, the others hidden (KLC S4.3). Hidden pins of a `power_in`/`power_out` stack are `passive`: a hidden `power_in` joins the global net of its name (KLC S4.4, S4.6). `gen` makes them; KiCad 10 native stacks (`[4,5]`) are not used.

## Rules

### Actions

1. **Reuse first**: an existing symbol (official or the user's tables) whose pins match (`show`), not just its name. A pin-compatible variant: derived symbol (`extends`) in the Symbol Editor.
2. **Confirm before generating**: the table (number, name, type, side, unit, page). Over ~60 pins: a summary (per unit: counts by type and side, groups, stacks, pins typed unlike their group), then the renders confirmed before `install`.
3. **Generator only**: change the CSV and regenerate; never edit the `.kicad_sym`, so the CSV stays the source.
4. **The owner decides placement**: ask for the target `.kicad_sym`, never choose it. `--replace` only with consent.
5. **Large downloads only with consent**: `setup --yes` (~30 MB), only after the user explicitly allowed it. Not `digikey.py setup`: the plugin hook installs curl_cffi, so run it when the hook could not.
6. **Galvanic isolation**: a dashed line between the domains; the generator cannot draw it: tell the user to add it in the Symbol Editor.

### Result

7. **Pins from the datasheet** pin-function table of the exact package, every pad incl. EP, page recorded. Render the pinout pages and read the drawing (`pdftoppm -r 150`): text extraction drops pins drawn only in figures (an LED's common anode exists only as `4+` in the polarity sketch).
8. **Fields** (KLC S6.2): Footprint = an existing `<nickname>:<name>` with a 3D model (missing: kicad-footprint-create first), EP parts without vias (not `*_ThermalVias`); the filter matches it. No vendor or P/N fields (LCSC, MPN): they go on the schematic.
9. **Name** (KLC S2): the part number with `x` for characters that do not matter (`1EDCxxx12AH`), no packing or grade suffixes, no spaces. A chip made by several vendors gets one generic symbol.
10. **Origin at the body centre** (KLC S3.1); an offset along one axis is allowed.
11. **Body** (house style, unlike KLC S3.3): outline width 0 (KiCad default), background fill; one pin pitch (100 mil) from the outermost pin to the body edge, not the generator's 200 mil. `gen` applies both; an edge that carries pins stays where it is.
12. **KLC clean** except these expected findings:

    | Finding | Why it is fine |
    |---|---|
    | S3.1 `slightly off-center` (warning) | Columns differ in height (rule **Origin at the body centre**): balance with `space` rows, or report it when the offset is along one axis only |
    | S3.3 `outline is thickness 0mil` (error) | House style (rule **Body**), do not fix |
    | S5.1 footprint not found | FP not in the KiCad tables yet; pass `--project DIR` for project libraries, `--fp-lib` for a `.pretty` in `<data>` |
    | S4.3 `Found legacy pin-stack` (warning) | Expected for every stack: hidden-pin stacks by choice, not native ones. Any other S4.3 finding is a fault |

    Faults to fix: S5.2 filter mismatch (fix `footprint_filter`); S4.5 `Pin N is missing` (a pad has no row: add it or explain).

## Tools

```sh
python3 ${CLAUDE_SKILL_DIR}/scripts/klt.py --data="${CLAUDE_PLUGIN_DATA}" status        # data dir, tools, kicad-cli, libraries
python3 ${CLAUDE_SKILL_DIR}/scripts/klt.py --data="${CLAUDE_PLUGIN_DATA}" setup --yes   # rule Large downloads only with consent
python3 ${CLAUDE_SKILL_DIR}/scripts/sym.py --data="${CLAUDE_PLUGIN_DATA}" find 'TPS6213' [--lib 'Regulator_*'] [--pins 17] [--project DIR]
python3 ${CLAUDE_SKILL_DIR}/scripts/sym.py --data="${CLAUDE_PLUGIN_DATA}" show Regulator_Switching:TPS62130
python3 ${CLAUDE_SKILL_DIR}/scripts/sym.py --data="${CLAUDE_PLUGIN_DATA}" verify <part>.csv --pins 17   # pads incl. EP; exit 1 on errors
python3 ${CLAUDE_SKILL_DIR}/scripts/sym.py --data="${CLAUDE_PLUGIN_DATA}" gen <part>.csv                # -> <data>/kicad-lib/sym/<name>.kicad_sym
python3 ${CLAUDE_SKILL_DIR}/scripts/sym.py --data="${CLAUDE_PLUGIN_DATA}" check <file>.kicad_sym [-c <name>] [--fp-lib <dir>/<nick>.pretty]   # KLC + PNG per unit; --fp-lib: FP library not in the KiCad tables
python3 ${CLAUDE_SKILL_DIR}/scripts/sym.py --data="${CLAUDE_PLUGIN_DATA}" install <file>.kicad_sym --to <path>/<library>.kicad_sym [--replace]
python3 ${CLAUDE_SKILL_DIR}/scripts/lcsc.py --data="${CLAUDE_PLUGIN_DATA}" sym C2040                         # EasyEDA symbol pins: number, name, type
python3 ${CLAUDE_SKILL_DIR}/scripts/lcsc.py --data="${CLAUDE_PLUGIN_DATA}" sym C2040 --compare <part>.csv     # or <file>.kicad_sym [-c NAME], LIB:NAME; exit 1 on differences
python3 ${CLAUDE_SKILL_DIR}/scripts/digikey.py --data="${CLAUDE_PLUGIN_DATA}" part <MPN>             # exact part, status, package, parameters, datasheet, EDA links
python3 ${CLAUDE_SKILL_DIR}/scripts/digikey.py --data="${CLAUDE_PLUGIN_DATA}" docs <MPN>             # datasheet (PDF) -> <data>/datasheets/<MPN>/
python3 ${CLAUDE_SKILL_DIR}/scripts/digikey.py --data="${CLAUDE_PLUGIN_DATA}" setup --yes           # curl_cffi into <data>/net-venv; the plugin hook does it at session start
```

`lcsc.py`: stdlib, network: easyeda.com (part record, cached in `<data>/lcsc/`). No network or no EasyEDA data: exit 2, continue from the datasheet.

`digikey.py`: stdlib, network: api.digikey.com (cached in `<data>/digikey/`), the manufacturer's site for `docs`/`model`. Needs `DIGIKEY_CLIENT_ID`/`DIGIKEY_CLIENT_SECRET` (the user's own DigiKey API app) in the environment or in `<data>/secrets.env`, which the user writes; never read, write or print that file; without them exit 2: continue with LCSC and the datasheet. Exit 1: several parts (give the full MPN) or a file not downloadable. Files go through curl_cffi once `setup` is done (Molex, Würth reject plain scripts); `the site rejects scripts` without it: run `setup --yes` or give the link; a JavaScript check, login or 404: give the user the link.

`find`, `show`, `verify`, `lcsc.py`, `digikey.py` need no setup. Fix `verify` warnings or tell the user why they stay.

> [!WARNING]
> - `check` exits 1 on warnings too.
> - `install` needs a library saved by KiCad 10 (format `20251024`+); it inserts in name order and touches nothing else.
> - A side with few pins and long names can come out far too wide (an 8-pin flash: 78 mm): add `space` rows at both ends of that side and regenerate.
> - Replacing a symbol already placed on a schematic: the sheet's `lib_symbols` cache keeps the old drawing; the user runs Tools → Update Symbols from Library. Never edit the cache by hand: ERC `lib_symbol_mismatch` follows.

## Workflow

1. **Identify** the orderable parts and packages (which share a symbol, which FP), and the pin-table and pinout pages. Part with an MPN: `digikey.py part` (package, status, `Base` part shared by variants), `docs` for the datasheet; a `WARNING: status` goes to the user first.
2. **Search** with `find` (part number and family, suffixes stripped) and `show` (rule **Reuse first**). On a match, answer `LIB:NAME` and stop.
3. **Footprint** exists (rule **Fields**). Missing, or a whole new part was asked for: kicad-footprint-create first, then continue here.
4. **Ask** for the target library (rule **The owner decides placement**), unless given (a whole part: asked with the footprint library).
5. **Pin table** `<data>/kicad-lib/specs/<name>.csv` by [pin-table.md](references/pin-table.md), `verify --pins <pads>`. Part with an LCSC number: `lcsc.py sym C<n> --compare <csv>`; check each `DIFF` on the datasheet page: a missing or swapped pin is a fault in one of them, a renamed one (`SWDIO`/`SWD`) is not; the datasheet wins (rule **Pins from the datasheet**). EasyEDA pin types are often `unspecified`: never copy them. Confirm (rule **Confirm before generating**), with the differences listed.
6. **Setup** if `status` shows tools missing (rule **Large downloads only with consent**).
7. **Generate and check.** Open every PNG: layout as in pin-table.md, no overlapping names, stacks where expected, 100 mil from the outer pins to the body edge. Go through Rules → Result; fix the CSV, regenerate, `check` again until only expected findings remain.
8. **Install**, then `check` the target with `-c <name>`.

## Report

`LIB:NAME` and file (or the existing match), datasheet pages, pins and stacks (from `verify`), EasyEDA pin differences and how each was settled (LCSC parts), KLC result (expected findings marked), PNG paths, Result items not met and why, open points (derived variants, warnings kept).

Whole part: one summary for the owner: symbol `LIB:NAME`, footprint `LIB:NAME`, 3D model path and source, and the open points of both skills.
