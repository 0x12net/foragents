---
name: kicad-footprint
description: Creates, edits and checks KiCad 10 footprints (PCB land patterns) and their 3D models (STEP) in the official KiCad library style (KLC) from a datasheet, using the official KiCad generators. Use when a footprint or its 3D model is missing or must be drawn ("make a footprint for TPS62130", "create a QFN-24 land pattern from the datasheet", "the footprint has no 3D model", "add a footprint to my library"), when an existing one must be changed ("make the pads longer", "fix the courtyard", "replace the 3D model", "the model is rotated"), when a whole new part is needed for a KiCad library: symbol, footprint and 3D model ("make the part TPS62130 for KiCad", "add a new component to my library"), to check a footprint or its model against KLC or the datasheet, or to find whether KiCad or the user's libraries already have one.
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/shared/*)
---

# KiCad footprint

Footprints and their 3D models: new ones from a datasheet with the official KiCad generators, changes to existing ones, checks against KLC. Schematic symbols: kicad-symbol.

**Whole part** (symbol + footprint + 3D model): this skill goes first, because the symbol's Footprint field names an existing FP; then kicad-symbol (Workflow, step **Symbol**).

## Terms

- **`<data>`**: the plugin's data dir, `${CLAUDE_PLUGIN_DATA}`, else `~/.claude/plugins/data/foragents-0x12net`. `klt.py status` prints it.
- **FP**: footprint, `<name>.kicad_mod` in a `<lib>.pretty` directory.
- **Lead span** (`overall_size`): gull-wing tip-to-tip size across the leads, JEDEC E.
- **EasyEDA FP**: the footprint LCSC/EasyEDA has for an LCSC number (`C2040`); JLCPCB places parts by it. A second opinion, drawn by LCSC or by users.
- **EP**: exposed pad, numbered pin count + 1. **MP**: mechanical pad (soldered, unconnected). **SH**: shield pad. NPTH holes have no number.

## Rules

### Actions

1. **Reuse first**: an existing FP (official or the user's tables) whose pads match (`show`: count, pitch, span ±0.05 mm, similar pad size), not just its name. Without a 3D model: `copy` it and give the copy one.
2. **Dimensions: two sources, else ask**: a dimension table confirmed by a second source before generating, because a wrong lead span is the most common error; what counts as agreement: [dimensions.md](references/dimensions.md). No second source, or they disagree: ask the user to confirm the table.
3. **Generator, not hand drawing**: draw by hand only what it cannot do, and tell the user.
4. **Placement from context**: library nickname, path and 3D model folder. Ask only when none or several fit equally.
    - The first that applies: given by the user; the open repository is itself a library (`*.pretty` in it); the project's own library table; the default library in the user's memory or instructions; the only non-official library in `klt.py status`.
    - Several `.pretty` there: the one holding similar parts; the model folder and its `${VAR}` as in the neighbours' `(model …)` lines.
    - `--force` without asking only over files made in this session; anything else is the owner's work: ask.
5. **Downloads**: `setup --yes` (~40 MB, nothing works without it): run it without asking, say so in the report. `setup --3d --yes` (CadQuery, ~1.7 GB): only after the user explicitly allowed it. `digikey.py setup --yes` (~10 MB): normally the plugin hook has done it; run it only when a download says `the site rejects scripts`.
6. **The library's rules win**: before the work read the target library's `AGENTS.md`/`CLAUDE.md` and `README.md`: they say what a part must be like, this skill how to make it. Where they are silent, rule **Library defaults**.
7. **Series**: make only the requested variant (pin count), but write the model script with the count as a parameter; the report offers the rest of the series.
8. **GitHub finds** are somebody's drawing: check them as a new FP; a copy of the EasyEDA or vendor file is no second source. No recognised license: look only; any other: the owner decides before it goes into the library. Queries hold part numbers only, never project names.
9. **One message with all questions**, before generating, each with a recommended answer; nothing open: no questions. Everything decided without asking goes into the report, so the user can correct it.

### Result

10. **Datasheet values only**, from the drawing of the exact orderable part: min/nom/max unrounded, page recorded. The EasyEDA FP only cross-checks them (its land patterns are often longer, its numbering its own); where they differ, the datasheet wins and the report says so.
11. **Courtyard** = body + pads + 0.25 mm (0.5 connectors, crystals, canned capacitors; 1.0 BGA; 0.15 parts under 1.5 mm). A simple outline: one block for the body and one per row of pads, no slots between pads, because nothing fits into them. The pin-1 silk arrow may stay outside it.
12. **Library defaults**, only where the target library has no rule of its own (a project's `localLib`, a library without `AGENTS.md`):
    - Origin at the body centre, THT included (`box`: `at: [-w/2, h/2]`); `check` compares it with the F.Fab centre.
    - Name (`box` only, package families name themselves): `-` inside a part, `_` between parameters, `x` for "any" characters, no manufacturer when several make it.
    - Fields as in the official library: no `lcsc`, MPN or vendor fields; `KiLib_Generator` stays.
    - A copy of an official FP keeps its name, origin and pads (`copy` without `--roundrect`).
    - An installed FP keeps its origin and pads: boards use it. Otherwise a new name, or ask.
    - Spec and model script stay in `<data>`; no commit unless asked.
13. **`descr` has the datasheet URL** (KLC F9.1), via `size_source` or `datasheet`.
14. **EP without vias**: the plain variant over `*_ThermalVias`, no `thermal_vias` in specs, unless the owner asks.
15. **SMD contacts with THT pegs or shell** (USB, HDMI, card sockets): `(attr smd)` as the official ones; `through_hole` breaks KLC F6/F7. DRC `footprint_type_mismatch` on them is expected.
16. **Team rules on top of KLC**, for hand soldering and inspection: QFN/DFN pads 0.2 mm beyond the body, rounded-rectangle pads, a pin-1 mark visible after soldering: [pads.md](references/pads.md).
17. **THT holes** (proposal): drill = largest lead diameter (rectangular lead: its diagonal, from the maximum dimensions) + 0.2 mm, unless the datasheet gives the hole; annular ring at least 0.15 mm (KLC F7.5) and the fab's minimum. A flat lead wider than about 1 mm and twice its thickness needs a slot: `box` cannot make one, so report it as manual work.
18. **Pad numbers as KiCad's symbols expect**: diodes and LEDs with two pads: cathode 1, anode 2. Transistors and other packages with a numbered outline: the package's pin numbers (`1`, `2`, `3`), never `B`/`C`/`E`; the symbol maps the function. A datasheet that numbers differently: follow this and report it.
19. **3D model**: present, looks like the part, pins on pads, size matches the drawing: [3d-model.md](references/3d-model.md).
20. **KLC clean** except these expected findings:

    | Finding | Why it is fine |
    |---|---|
    | F9.3 model path not `${KICAD10_3DMODEL_DIR}` / directory differs | Normal outside the official library |
    | F6.3 `Pad 'N' missing layer 'Paste'` on a segmented-paste EP | Official QFNs have it too |
    | F7.2 `Pad '1' not located at origin` (THT) | The library wants the body centre (rule **Library defaults**) |
    | `CHECK: origin is not the body centre` | Only for an official FP reused or copied, or when the owner chose another origin |
    | `CHECK: courtyard has N notches`, `courtyard is N mm from the pads`, `pin-1 triangle is under the body` | Only in a copy of an official FP, which stays as it is |
    | F9.2 `solder_mask_margin` ≠ 0 | From `mask_margin` in the spec: the vendor's mask opening (BGA NSMD). Official BGAs have it too |

## Tools

Commands below are short: `x.py …` stands for `python3 ${CLAUDE_SKILL_DIR}/scripts/x.py --data="${CLAUDE_PLUGIN_DATA}" …`. Always run the full form: permissions and the data dir depend on it.

In `${CLAUDE_PLUGIN_ROOT}/shared/` instead of this skill's `scripts/`: `datasheet.py`, `digikey.py`, `easyeda.py`, `github.py`, `klt.py`.

```sh
klt.py status   # data dir, tools (venv BROKEN -> setup --yes), CadQuery, kicad-cli, libraries, ${VARS}
klt.py setup [--3d] --yes   # rule Downloads
fp.py find '^QFN-24-1EP_4x4mm' --pads 25 [--project DIR]   # official + KiCad tables; regex, pad-number count
fp.py show Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm   # pads (summary above 40; --all), extents, model [ok|MISSING]
fp.py models 'QFN-24-1EP_4x4mm'   # model files in ${*3DMODEL*} folders
fp.py gen no_lead <spec>.yaml --lib <nickname> --model '${MY_3DMODEL_DIR}/{name}.step' [--3d]   # -> <data>/kicad-lib/<nickname>.pretty/ (+ models/<name>.step)
fp.py copy Package_DFN_QFN:<name> --lib <nickname> --model '<model path>' [--name <new name>] [--roundrect]   # existing FP -> <data>/kicad-lib/<nickname>.pretty/ with this model; pads as they are, --roundrect: rounded (own FPs only)
fp.py check <file>.kicad_mod   # KLC, origin, courtyard, pin-1 mark, model exists and fits, PNG (framed on the courtyard), _3d.png (iso), _3d_top/_front/_right.png (one per axis), _3d_xray.png; exit 1 on findings
fp.py install <file>.kicad_mod --to <path>/<nickname>.pretty [--model '${MY_3DMODEL_DIR}/{name}.step'] [--model-file <x>.step] [--force]   # --model: model path of the installed copy; STEP -> that path
easyeda.py fp C2040 [--all]   # EasyEDA FP: pads (mm, y down, its origin), body/silk extents, 3D model name
easyeda.py fp C2040 --compare <file>.kicad_mod   # or LIB:NAME; pads by number, best turn; exit 1 on differences > 0.05 mm
easyeda.py model C2040 --for <file>.kicad_mod [--write]   # EasyEDA STEP -> <data>/models/C2040.step; offset/rotate for that FP (--write: into a file in <data>)
github.py search TYPE-C-31-M-12 --kind fp   # GitHub, by content; needs the user's token
github.py repos TYPE-C-31-M-12   # no token: repositories; then: files owner/repo --match <regex>, grep owner/repo <text>
github.py get owner/repo <path>   # or the file's link -> <data>/github/, license, a copy in the installed KiCad's format
digikey.py part <MPN>   # exact part, status, package, parameters, datasheet, drawings, STEP and EDA links
datasheet.py <MPN> --lcsc C2040   # datasheet only: the manufacturer's file, else LCSC's copy; `datasheet.py C2040` needs no DigiKey key
digikey.py docs <MPN>   # datasheet + product/3D drawings (PDF) -> <data>/datasheets/<MPN>/
digikey.py model <MPN> [--url U]  # manufacturer STEP (plain or zipped) -> <data>/models/<MPN>.step
digikey.py setup --yes   # only for `the site rejects scripts`: rule Downloads
```

Exit codes: 0 done; 1 findings, differences, several parts or nothing found; 2 wrong input, tools, key or network missing.

| Script | Needs | Without it |
|---|---|---|
| `klt.py setup` | `git`, `uv` or Python's `venv`; gitlab.com, PyPI | no `gen`, no `check` |
| `fp.py check` | kicad-cli, `rsvg-convert`, ImageMagick | SVG instead of PNG |
| `easyeda.py` | easyeda.com, modules.easyeda.com | work from the datasheet |
| `digikey.py`, `datasheet.py <MPN>` | key; api.digikey.com, the manufacturer's site | `datasheet.py C<n>` (LCSC) |
| `github.py search` | key; api.github.com, raw.githubusercontent.com | `repos`, then `files --match`, `grep` |
| Drawings, photos | `pdftoppm`; www.lcsc.com, assets.lcsc.com | ask the user for a picture |

Keys (`GITHUB_TOKEN`; `DIGIKEY_CLIENT_ID`, `DIGIKEY_CLIENT_SECRET`) are the user's own, in the environment or in `<data>/secrets.env`, which the user writes: never read, write or print that file.

| Family | Packages |
|---|---|
| `gullwing` | SOIC, SSOP, TSSOP, MSOP, QFP, SOT |
| `no_lead` | QFN, DFN, SON |
| `grid_array` | BGA, LGA, CSP |
| `box` | connectors, modules, anything else with axis-aligned pads |

Chip passives, SOD, SMA/SMB, TO-220, DIP and pin headers are in the official library: find them, do not generate.

> [!WARNING]
> - `box`: the YAML key is the name; `pins`/`at` use **y up**; no pad rotation, slots or keep-outs (finish those in the Footprint Editor).
> - Spec errors appear as Python exceptions (`KeyError: 'body_size_x'`): compare with an official spec in `<data>/kicad-library-tools/data/package/<family>/`.
> - `gen --3d` without the 3D keys makes the FP and prints `no 3D model made`: the generator skips the model silently otherwise.
> - `easyeda.py fp --compare`: `numbered X in EasyEDA` is a numbering difference, not a fault (EasyEDA merges stacked pads: `A1B12`). A turn or an origin away from 0 matters for JLCPCB assembly: tell the user, the CPL needs that correction. Diodes and LEDs are compared by polarity: EasyEDA often numbers the anode 1.
> - `digikey.py docs`/`model`: `the site rejects scripts`: `digikey.py setup --yes`, once. `JavaScript check or login`, `HTTP 404` or a host that refuses: give the user the link, then use the file they give.
> - `digikey.py part` may match a near MPN (`B2B-PH-K-S` → `B2B-PH-K-S(LF)(SN)`): it prints `NOTE: DigiKey matched`; check it is the orderable part.

## Workflow

### New footprint

1. **Identify** the orderable part, its package code and the pages with the package drawing and recommended land pattern. Ask if the package is ambiguous. Part with an MPN: `digikey.py part` (a `WARNING: status` goes to the user before any drawing), then `docs` (a `Product Drawings` PDF often has the land pattern); else `datasheet.py C<n>`. No direct PDF anywhere: search the document's title and number (`UG865`) for a copy of the same revision, and report where it came from.
2. **Search** with `find`/`show` (rule **Reuse first**). A match with a model: answer `LIB:NAME`, stop. No match, and the user asks for GitHub or the generator cannot draw the part: `github.py` (rule **GitHub finds**); go on with `copy` of the file `get` prints for the installed KiCad. Without a model: `copy` it (after step 3) instead of steps 4–6, then step 7 (for a generated model: its official spec in step 4).
3. **Placement** by rule **Placement from context**, before `copy`/`gen`; whole part: the target symbol library too. A question left goes into the one message of step 4 (`copy`: ask now).
4. **Spec**: the family section of [generator-specs.md](references/generator-specs.md) + one similar official spec → `<data>/kicad-lib/specs/<part>.yaml`. Part with an LCSC number: `easyeda.py fp C<n>` beside the dimension table; where they disagree, read the drawing again first. Then the table by [dimensions.md](references/dimensions.md), with every other open question (rule **One message with all questions**).
5. **Setup** if `status` shows tools missing or venv `BROKEN` (rule **Downloads**).
6. **Generate**: `gen`.
7. **Model**: by [3d-model.md](references/3d-model.md): the manufacturer's, else a third party's, else made by us; every one checked against the drawing; a model made with CadQuery, and measuring any model: [cadquery-model.md](references/cadquery-model.md).
8. **Check**: `check`, then open the PNGs: pin 1 as in the datasheet top view, pad count, rows, courtyard; the model by [3d-model.md](references/3d-model.md#verify): all three axis views, then the dimension table. Go through Rules → Result; fix, `check` again until only expected findings remain.
9. **Compare** with the datasheet's recommended land pattern: a pad or span difference over 0.1 mm (proposal): take the datasheet's land ([generator-specs.md](references/generator-specs.md#land-pattern-from-the-datasheet)), but keep the QFN/DFN overhang of rule **Team rules on top of KLC**; regenerate and report both values. Part with an LCSC number: also `easyeda.py fp C<n> --compare <file>`; explain every `DIFF` (datasheet page) and report the turn and origin for JLCPCB (EasyEDA differences alone change nothing).
10. **Install** (`--model-file` for a new STEP), `check` the installed file. Checked before with an absolute `<data>` model path (`check` cannot find `${VAR}/<x>.step` before it is installed): `install --model '${VAR}/{name}.step'`, no hand edit. The library has its own checker (`tools/check.py` or what its rules name): run it last, its errors count as faults. Kept in `<data>` instead: no `install`; `--model` = absolute `<data>/kicad-lib/models/{name}.step` (F9.3 expected).
11. **Symbol** (whole part): load kicad-symbol with the installed `LIB:NAME` and the symbol library already chosen; it does not ask again.

### Change an existing footprint

1. **Current state**: the file in the library, not a copy in `<data>`; `show --all` and `check` before the change. Findings that were there before are reported, not fixed unasked.
2. **What depends on it**: a changed origin, pad number or pad position moves or disconnects the part on boards that use it, and an origin or turn also shifts its CPL row (rule **Library defaults**). Say so before the change and offer a new name; go on when the user confirms. Silk, courtyard, fields, 3D model: no question.
3. **Source**: pad changes from the datasheet drawing (rule **Dimensions: two sources, else ask**), except a size the user gives. An official FP is not changed: `copy` it into the user's library first.
4. **Edit**: made in this session with its spec: change the spec, `gen`, `install --force`. Otherwise the text of the `.kicad_mod`, only the lines concerned; moved or resized pads take the courtyard (rule **Courtyard**), silk and paste apertures with them. The user has it closed in the Footprint Editor, which would overwrite the edit. 3D model: [3d-model.md](references/3d-model.md).
5. **Check**: `check`: no findings beyond those of step 1; `show --all` differs from step 1 only in what was asked. Open the PNGs.
6. **Boards** that use it: the user runs Tools → Update Footprints from Library, then kicad-cli `check` (DRC: longer pads can hit tracks and vias).

## Report

- `LIB:NAME` and path, or the existing match; decisions made without asking and why (library, land pattern, tools installed).
- Dimension table with datasheet pages and the second source; EasyEDA differences and turn (LCSC parts).
- `check` result (expected findings marked), PNG paths, Result items not met and why.
- 3D model: source, why earlier tiers were skipped. GitHub finds: `source:` link and license.
- Open points: manual edits, files behind a login (links), commit message. After a change: what differs and which boards need the update.
