---
name: kicad-footprint-create
description: Creates KiCad 10 footprints (PCB land patterns) and their 3D models (STEP) in the official KiCad library style (KLC) from a datasheet, using the official KiCad generators, and checks existing ones. Use when a footprint or its 3D model is missing or must be drawn ("make a footprint for TPS62130", "create a QFN-24 land pattern from the datasheet", "the footprint has no 3D model", "add a footprint to my library"), to check a footprint or its model against KLC or the datasheet, or to find whether KiCad or the user's libraries already have one.
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*)
---

# KiCad footprint create

Footprints and their 3D models from a datasheet with the official KiCad generators, checked against KLC. Schematic symbols: kicad-symbol-create.

## Terms

- **`<data>`**: `$CLAUDE_PLUGIN_DATA`, else the foragents `.local/`; `klt.py status` prints it.
- **FP**: footprint, `<name>.kicad_mod` in a `<lib>.pretty` directory.
- **Lead span** (`overall_size`): gull-wing tip-to-tip size across the leads, JEDEC E.
- **EP**: exposed pad, numbered pin count + 1. **MP**: mechanical pad (soldered, unconnected). **SH**: shield pad. NPTH holes have no number.

## Rules

### Actions

1. **Reuse first**: an existing FP (official or the user's tables) whose pads match (`show`: count, pitch, span ±0.05 mm, similar pad size), not just its name. Without a 3D model: `copy` it and give the copy one.
2. **Confirm before generating**: dimension table (value, datasheet symbol, page); the lead span (gull-wing) or body and pads (no-lead) confirmed by the user: a wrong lead span is the most common error.
3. **Generator, not hand drawing**: draw by hand only what it cannot do, and tell the user.
4. **The owner decides placement**: ask for the library nickname, its path and its 3D model folder; never choose them. `--force` only with consent.
5. **Large downloads only with consent**: `setup --yes` (~30 MB), `setup --3d --yes` (CadQuery, ~1.7 GB), only after the user explicitly allowed it.

### Result

6. **Datasheet values only**, from the drawing of the exact orderable part: min/nom/max unrounded, page recorded.
7. **Courtyard** = body + pads + 0.25 mm (0.5 connectors, crystals, canned capacitors; 1.0 BGA; 0.15 parts under 1.5 mm). The pin-1 silk arrow may stay outside it.
8. **Origin at the body centre**, THT included, unless the owner says otherwise (`box`: `at: [-w/2, h/2]`).
9. **`box` names** (package families name themselves): `-` inside a part, `_` between parameters, `x` for "any" characters, no manufacturer when several make it (`QTH-060-x-x-x`).
10. **`descr` has the datasheet URL** (KLC F9.1), via `size_source` or `datasheet`.
11. **EP without vias**: the plain variant over `*_ThermalVias`, no `thermal_vias` in specs, unless the owner asks.
12. **SMD contacts with THT pegs or shell** (USB, HDMI, card sockets): `(attr smd)` as the official ones; `through_hole` breaks KLC F6/F7. DRC `footprint_type_mismatch` on them is expected.
13. **Team rules on top of KLC**: QFN/DFN pads 0.2 mm beyond the body (hand soldering, inspection; if the datasheet gives less, propose it). Pin numbers without leading zeros. Rounded-rectangle pads (`copy` converts rectangular SMD pads, `--keep-pads` not); round only for a round datasheet land. Pin 1 also marked on copper where the package has a convention.
14. **3D model**: present, looks like the part, pins on pads, size matches the drawing: [3d-model.md](references/3d-model.md).
15. **KLC clean** except these expected findings:

    | Finding | Why it is fine |
    |---|---|
    | F9.3 model path not `${KICAD10_3DMODEL_DIR}` / directory differs | Normal outside the official library |
    | F6.3 `Pad 'N' missing layer 'Paste'` on a segmented-paste EP | Official QFNs have it too |
    | F9.2 `solder_mask_margin` ≠ 0 | From `mask_margin` in the spec: the vendor's mask opening (BGA NSMD). Official BGAs have it too |

## Tools

```sh
python3 ${CLAUDE_SKILL_DIR}/scripts/klt.py status        # data dir, tools (venv BROKEN -> setup --yes), CadQuery, kicad-cli, libraries, ${VARS}
python3 ${CLAUDE_SKILL_DIR}/scripts/klt.py setup [--3d] --yes   # rule Large downloads only with consent
python3 ${CLAUDE_SKILL_DIR}/scripts/fp.py find '^QFN-24-1EP_4x4mm' --pads 25 [--project DIR]   # official + KiCad tables; regex, pad-number count
python3 ${CLAUDE_SKILL_DIR}/scripts/fp.py show Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm   # pads (summary above 40; --all), extents, model [ok|MISSING]
python3 ${CLAUDE_SKILL_DIR}/scripts/fp.py models 'QFN-24-1EP_4x4mm'   # model files in ${*3DMODEL*} folders
python3 ${CLAUDE_SKILL_DIR}/scripts/fp.py gen no_lead <spec>.yaml --lib <nickname> --model '${MY_3DMODEL_DIR}/{name}.step' [--3d]   # -> <data>/kicad-lib/<nickname>.pretty/ (+ models/<name>.step)
python3 ${CLAUDE_SKILL_DIR}/scripts/fp.py copy Package_DFN_QFN:<name> --lib <nickname> --model '<model path>' [--keep-pads]   # existing FP -> <data>/kicad-lib/<nickname>.pretty/ with this model, rect SMD pads -> roundrect
python3 ${CLAUDE_SKILL_DIR}/scripts/fp.py check <file>.kicad_mod     # KLC, model exists and fits, PNG (framed on the courtyard), _3d.png, _3d_top.png, _3d_xray.png; exit 1 on findings
python3 ${CLAUDE_SKILL_DIR}/scripts/fp.py install <file>.kicad_mod --to <path>/<nickname>.pretty [--model '${MY_3DMODEL_DIR}/{name}.step'] [--model-file <x>.step] [--force]   # --model: model path of the installed copy; STEP -> that path
```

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

## Workflow

1. **Identify** the orderable part, its package code and the pages with the package drawing and recommended land pattern. Ask if the package is ambiguous. LCSC `www.lcsc.com/datasheet/C<n>.pdf` returns an HTML page: the PDF is the `datasheet.lcsc.com/…pdf` link inside it. If the vendor site gives no direct PDF (script-only viewer, login), search the document's title and number (`UG865`) for a copy of the same revision, and report where it came from.
2. **Search** with `find`/`show` (rule **Reuse first**). A match with a model: answer `LIB:NAME`, stop. Without a model: `copy` it (after step 3) instead of steps 4–6, then step 7 (for a generated model: its official spec in step 4).
3. **Ask** for placement (rule **The owner decides placement**), unless given, before `copy`/`gen`: never pick a library to fill `--lib`.
4. **Spec**: the family section of [generator-specs.md](references/generator-specs.md) + one similar official spec → `<data>/kicad-lib/specs/<part>.yaml`; confirm (rule **Confirm before generating**).
5. **Setup** if `status` shows tools missing or venv `BROKEN` (rule **Large downloads only with consent**).
6. **Generate**: `gen`.
7. **Model**: by [3d-model.md](references/3d-model.md); a model made with CadQuery, and measuring any model: [cadquery-model.md](references/cadquery-model.md).
8. **Check**: `check`, then open the PNGs: pin 1 as in the datasheet top view, pad count, rows, courtyard; the model by [3d-model.md](references/3d-model.md#verify) (pictures first, the dimension table after). Go through Rules → Result; fix, `check` again until only expected findings remain.
9. **Compare** with the datasheet's recommended land pattern: report pad or span differences over 0.1 mm; the user picks.
10. **Install** (`--model-file` for a new STEP), `check` the installed file. Checked before with an absolute `<data>` model path (`check` cannot find `${VAR}/<x>.step` before it is installed): `install --model '${VAR}/{name}.step'`, no hand edit. Kept in `<data>` instead: no `install`; `--model` = absolute `<data>/kicad-lib/models/{name}.step` (F9.3 expected).

## Report

`LIB:NAME` and path (or the existing match), datasheet pages, KLC result (expected findings marked), PNG paths, 3D model with its source and the dimension table, Result items not met and why, open points (manual edits, land-pattern differences).
