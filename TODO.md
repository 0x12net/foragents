# TODO

Ideas from a review of public KiCad agent skills and MCP servers, 2026-12-13. Every item says what to do, why, the source, and how to check it. Links are permalinks to the commit that was read.

**Licenses**: our plugin is GPL-3.0. MIT code may be copied if the copyright notice is kept. A copied script names its source commit in its header (AGENTS.md, "Sources of truth"). "Idea only" means: reimplement it, do not copy code or text.

## Sources

| Repo | Commit read | License | Notes |
|---|---|---|---|
| [John-owo/pcb-agent-workflow](https://github.com/John-owo/pcb-agent-workflow) | `b2936db` | MIT | KiCad 10.0.6 + JLCPCB 4-layer order; closest to us; Traditional Chinese |
| [Boom-Vitt/kicad-thai](https://github.com/Boom-Vitt/kicad-thai) | `84c0c87` | MIT | ERC/DRC, DRU presets, fab export; tests with a fake kicad-cli |
| [aklofas/kicad-happy](https://github.com/aklofas/kicad-happy) | `6b9767e` | MIT | Large stdlib-only analyzers (schematic, PCB, Gerber), JSON findings |
| [claynicholson/copper-kicad-mcp](https://github.com/claynicholson/copper-kicad-mcp) | `0c1b033` | MIT | KiCad 10 + JLC/LCSC: CPL, sourcing, netlist design review, kicad-cli capability probe |
| [daishuge/pcb-skill](https://github.com/daishuge/pcb-skill) | `6e939b6` | MIT | Adversarial review protocol, independent geometric checkers |
| [sequoia-hope/boardroom](https://github.com/sequoia-hope/boardroom) | `main` (156 MB, not cloned; commit not recorded) | MIT | KiCad + JLC, phase gates, fresh-context reviewer |
| [mixelpixx/KiCAD-MCP-Server](https://github.com/mixelpixx/KiCAD-MCP-Server) | `efb5ad6` | MIT | Many KiCad 10 SWIG/IPC workarounds documented in code |
| [SPREsxm/claude-pcb-designer](https://github.com/SPREsxm/claude-pcb-designer) | `d808009` (branch `master`) | MIT | `pcbcalc.py` calculators |
| [ctresb/hardware-design-toolkit](https://github.com/ctresb/hardware-design-toolkit) | `a7f2aa8` | MIT | Release check script |
| [Keitark/pcba-design-skills](https://github.com/Keitark/pcba-design-skills) | `d41e999` | MIT (nescart case-study assets: CC BY-SA 4.0, do not copy) | Gated review, JLC order operation |
| [ericshang98/hw-review](https://github.com/ericshang98/hw-review) | `e817834` | MIT | Pin-by-pin evidence review (Chinese) |
| [Seeed-Studio/kicad-mcp-server](https://github.com/Seeed-Studio/kicad-mcp-server) | `0b445be` | MIT in `pyproject`, **no LICENSE file** | ERC/DRC report parser |
| [hminhphi/kicad-pcb-workflow](https://github.com/hminhphi/kicad-pcb-workflow) | `7d457cc` | MIT | DC current-density solver |
| [ChengminLi/AI-PCB-layout](https://github.com/ChengminLi/AI-PCB-layout) | `e1b9a64` | CC-BY-4.0 (GPLv3-compatible, attribution) | Power electronics, human review gates |
| [Zane456/PCB-Agent-Teams](https://github.com/Zane456/PCB-Agent-Teams) | `87e622b` | **PolyForm Noncommercial: ideas only** | Checkers derived from kicad-happy: take code from there |
| [oaslananka/kicad-mcp-pro](https://github.com/oaslananka/kicad-mcp-pro) | `ba9d53c` | **AGPL-3.0: ideas only** | DFM, impedance, DRU analysis |

## 1. Fixes

### 1.1 kici: the `fab.py` fixes
- **Problem**: `fab.py` now passes `--exclude-dnp` to `pcb export pos` and `--check-zones` to `pcb export gerbers`; kici `scripts/kicadRelease.sh` (4ad90db) does not, so CI still places DNP parts and plots a stale zone fill. Verified on 10.0.8: a DNP part's row disappears from the CPL; `--check-zones` changed `F_Cu` of a board with a stale fill and left the board file untouched.
- **Also ahead of kici** (list at the top of `fab.py`): inner layers from In7 in the zip, column names changed only in the header line, a CPL correction table without a final line break, a failed run when the team's table is missing or broken.
- **Do**: make the same changes and add both flags in kici (its image is `kicad:10.0`, which has them), then drop the "Ahead of kici" note from the `fab.py` header and the sentence in kicad-cli SKILL.md "Production files".

## 2. Confirmed, affects the team template

### 2.1 The template's `clearance` rules override net-class clearances
- **Confirmed** (KiCad 10.0.8, template board `JLC0216` + its `main.kicad_dru`, a net class `HV` with clearance 1.0 mm, two of its tracks 0.5 mm apart, `pcb drc --all-track-errors`):

  | Rules | HV track pair at 0.5 mm |
  |---|---|
  | no `.kicad_dru` | reported (`netclass 'HV' clearance 1.0 mm`) |
  | template `main.kicad_dru` | **not reported** |
  | only `"Minimum Trace Spacing"` (`A.Type == 'track' && B.Type != 'zone'`) | **not reported** |
  | no `clearance` rules, fab minimum in Board Setup → Constraints (`min_clearance`) | reported |
  | the rule limited with `&& A.NetClass == 'Default' && B.NetClass == 'Default'` | reported |

  A per-pad clearance override still wins over the rule. `"pad to pad clearance (without hole, different nets)"` and `"Pad to Track clearance"` have the same form, so they override the class for their pairs too (not tested separately).
- **Impact**: none while every class has the fab minimum (the template's classes are all 0.127 mm); a project that adds a class with a larger clearance (mains, HV, RF) gets no error for that class on track pairs.
- **Decided by the owner (2026-12-27)**: no general track width, track spacing and pad to pad rules in `.kicad_dru` of new projects; the limits are in Board Setup → Constraints, their list stays as comments. Checked with KiCad 10.0.8: everything they caught is still reported, plus class clearances and thin pairs. 0x12net/hardware-template still has the rules. `"Pad to Track clearance"` removed too, for the same reason.
- **Later**: `check` could warn when a `clearance` rule without `NetClass` in its condition meets a class whose clearance is above the rule's (part of the `.kicad_dru` lint, 3.12).
- **Source**: [kicad-thai jlcpcb-2layer.kicad_dru header](https://github.com/Boom-Vitt/kicad-thai/blob/84c0c875186202616993891bcbbd395933703fea/skills/kicad-check/assets/rules/jlcpcb-2layer.kicad_dru#L1-L12). Optional: their [mains-220v-addon.kicad_dru](https://github.com/Boom-Vitt/kicad-thai/blob/84c0c875186202616993891bcbbd395933703fea/skills/kicad-check/assets/rules/mains-220v-addon.kicad_dru) (IEC 62368-1 creepage/clearance by net class).

### 2.2 `check` reports one error per track
- **Problem**: `pcb drc` without `--all-track-errors` reports only the first violation of each track, so a second defect on the same track stays hidden until the first is fixed (seen in the 2.1 test: the track-to-track violation was hidden behind a track-to-pad one).
- **Do**: decide whether `kicad.py check` passes `--all-track-errors` (counts then differ from CI) or the skill tells the agent to re-run after each fix.

## 3. Scripts

### 3.1 BOM ↔ CPL check (`fab.py` after `-b -c`)
- **What**:
  - required columns;
  - BOM and CPL designator sets equal;
  - no duplicate designators, no unexpanded ranges (`R1-R3`);
  - LCSC matches `^C\d+$`;
  - CPL coordinates and rotation numeric;
  - Layer is `Top`/`Bottom`.
- **Exit codes**: 0 PASS, 1 WARNING, 2 INCOMPLETE/ERROR; optional `--json` report.
- **Why**: JLCPCB rejects or misplaces orders whose BOM and CPL disagree (fiducials, mounting holes, DNP). Their script does not judge rotation, stock or footprint match.
- **Source**: [check_bom_cpl.py](https://github.com/John-owo/pcb-agent-workflow/blob/b2936db280d693a3877d13236d1619866ed19d47/skills/jlc-production-review/scripts/check_bom_cpl.py) (277 lines, stdlib, MIT: copy, adapt column names to our `_bom.csv`/`_cpl_fix.csv`). Also add "no two parts at the same position".
- **Our side**:
  - `fab.py` renames `Value`→`Comment` and `Reference`→`Designator` in the BOM; check the CPL header kicad-cli writes.
  - The team BOM preset `general` already sets `ref_range_delimiter` to `""` (no ranges); keep the range check anyway.
- **Test**: fixture BOM/CPL pairs: equal, one orphan, a range, a bad LCSC number.

### 3.2 Pin ↔ pad check
- **What**: symbol pin numbers from a `kicadxml` netlist against footprint pad numbers, taken from the board (matched by reference) or from `.pretty` directories (matched by footprint name). Reports per reference "pin without pad" (cannot connect: wrong symbol or pin map) and "pad without pin" (left unconnected: explain each, such as shield tabs). Skips `#PWR`/`#FLG`, `exclude_from_board`, and pads with an empty number. Exit codes as 3.1.
- **Why**: catches a symbol/footprint mismatch before the board, for example the `SH` vs `20..23` pin numbering we hit when porting HDMI/USB-C connectors.
- **Source**: [check_pin_pad.py](https://github.com/John-owo/pcb-agent-workflow/blob/b2936db280d693a3877d13236d1619866ed19d47/skills/readable-schematic-layout/scripts/check_pin_pad.py) (185 lines, stdlib, MIT). Input: `kicad-cli sch export netlist --format kicadxml`.
- **Where**: `kicad.py pinpad` in kicad-cli; mention it in the symbol and footprint skills and in kicad-project `references/port.md` (step 4).

### 3.3 `fab.py` output checks
- **What**:
  - the number of copper Gerbers equals the board's copper layer count;
  - an Edge.Cuts Gerber exists;
  - drill files exist;
  - the STEP export fails when the log contains "Could not add 3D model" (kicad-cli only warns).
- **Why**: kicad-cli 8/9 silently skips a renamed copper layer; a missing model is missing from the STEP the user sends.
- **Sources**: [kicad-thai `verify_gerbers()`](https://github.com/Boom-Vitt/kicad-thai/blob/84c0c875186202616993891bcbbd395933703fea/skills/kicad-fab-export/scripts/export_fab.py#L116-L128); [pcb-agent-workflow export_step.py](https://github.com/John-owo/pcb-agent-workflow/blob/b2936db280d693a3877d13236d1619866ed19d47/skills/kicad-enclosure-step/scripts/export_step.py).
- **Our side**: we use `--no-protel-ext`, so match by layer name in the file names, not by `.gtl/.g1` extensions. Copper count from the board's `(layers ...)` or `pcb export stats`.

### 3.5 Connectivity assertions (extends `netdiff`)
- **What**: a JSON file per board:
  ```json
  {"must_connect": [["U1.1", "C1.2"]], "must_not_connect": [["VBUS", "GND"]], "must_be_open": ["TP1.1"]}
  ```
  A member is a pad `REF.PIN` or a net name (expands to its pads).
- **Two levels**:
  1. **Netlist** (cheap, ours): evaluate against the kicad-cli netlist. Catches wrong schematic connections.
  2. **Copper geometry** (their tool): pads, tracks and vias grouped by touching outlines on a shared layer, net names ignored. Catches shorts that the EDA's net model has absorbed; their write-up reports 5 merged nets (I²S data into GND) with ERC at 0. Pours are modelled with `--plane-nets GND`.
- **Why both directions**: must-connect alone never looks for shorts; write rail-vs-rail, rail-vs-GND and diff-pair halves as must-not-connect.
- **Source**: [netlist_assert.py](https://github.com/daishuge/pcb-skill/blob/6e939b64907e3c63236c7522c511af5d7d1afaad/scripts/verify/netlist_assert.py) (345 lines, MIT; needs their `placement/geom2d.py` and `boardmodel.py`; has `--selftest` with a deliberate short and open).
- **Plan**: level 1 in `kicad.py` first; level 2 later, if wanted.

### 3.6 Netlist design review (new script)
- **What**: heuristics on the netlist; each finding only when confident:
  - IC power pin with no decoupling capacitor on its net;
  - I2C without pull-ups;
  - crystal without load capacitors;
  - USB-C CC without 5.1 kΩ to GND (sink);
  - USB data without ESD;
  - regulator without input/output capacitors;
  - floating enable pins;
  - LED without series resistor;
  - single-pin nets;
  - near-duplicate net names;
  - capacitor voltage rating below the net voltage with margin (our `Voltage` field).
- **Source**: [copper review/design_review.py](https://github.com/claynicholson/copper-kicad-mcp/blob/0c1b033c7b00eb4962af7b4404d2fb2b78671edf/src/copper_kicad/review/design_review.py), [electrical.py](https://github.com/claynicholson/copper-kicad-mcp/blob/0c1b033c7b00eb4962af7b4404d2fb2b78671edf/src/copper_kicad/review/electrical.py), [data/electrical.json](https://github.com/claynicholson/copper-kicad-mcp/blob/0c1b033c7b00eb4962af7b4404d2fb2b78671edf/src/copper_kicad/review/data/electrical.json) (MIT). See also [kicad-happy schematic/audits.py](https://github.com/aklofas/kicad-happy/blob/6b9767e19979cdef91631573753b1547efdbeab9/skills/kicad/scripts/schematic/audits.py) (generic `Q_NPN_BCE`/`Q_NMOS_GSD` symbols without an MPN: SOT-23 pinout ambiguous).
- **Effort**: M. Test on the Yuzuki port and a template board; count false positives before adding it to a skill.

### 3.7 CPL improvements
- **What**:
  - Position = centre of the pads, not the footprint anchor (anchor ≠ body centre for connectors).
  - No rotation correction for footprints native to JLC (library name matching `^(?:copper-lcsc|easyeda2kicad|easyeda|lcsc|jlcpcb|jlc[-_ ]?\w*|lceda)$`, or a source field matching `easyeda|jlceda|lceda`): they are already in JLC orientation, and the table turns them by 90–270°.
  - Per-part override fields `JLC Rotation Offset` and `JLC Position Offset`.
  - Bottom side `(180 - rot) % 360 + corr`, position offset mirrored.
- **Source**: [copper review/fab.py `placement_row()` L204-249](https://github.com/claynicholson/copper-kicad-mcp/blob/0c1b033c7b00eb4962af7b4404d2fb2b78671edf/src/copper_kicad/review/fab.py#L204-L249), [data/jlc_rotations.json](https://github.com/claynicholson/copper-kicad-mcp/blob/0c1b033c7b00eb4962af7b4404d2fb2b78671edf/src/copper_kicad/data/jlc_rotations.json) (from JLCKicadTools via kicad-jlcpcb-tools), [data/fabs/jlcpcb.json](https://github.com/claynicholson/copper-kicad-mcp/blob/0c1b033c7b00eb4962af7b4404d2fb2b78671edf/src/copper_kicad/data/fabs/jlcpcb.json).
- **Our side**: `fab.py` uses the team correction CSV from the `metadata` repo plus `correction_cpl_local.csv`. Agree with the team before changing the convention, and change kici too (`cplCorrector.py`).
- **Test**: asymmetric parts on both sides. pcb-skill found a bottom-side mirror bug that 148 symmetric pads hid.

### 3.8 Calculators
- **What**: `pcbcalc.py` subcommands with JSON output; each result names its model and its limits:
  - `trace-width` (IPC-2221);
  - `via-current`;
  - `microstrip`, `stripline`, `diff-microstrip`;
  - `ldo` (thermal margin);
  - `battery-life`;
  - `buck-inductor`;
  - `rc-filter`;
  - `voltage-divider`;
  - `power-budget` (CSV).
- **Source**: [claude-pcb-designer scripts/pcbcalc.py](https://github.com/SPREsxm/claude-pcb-designer/blob/d808009800f78fa37bc13c009cf6070301d34c23/scripts/pcbcalc.py) (stdlib, MIT).
- **Where**: a new skill (`pcb-calc`) or kicad-project. The team's impedance values come from JLC stackup calculations in `docs/impedance.md`; the calculator must not replace those.
- **Later**: DC current density and voltage drop per net from the `.kicad_pcb`, with a heatmap. [kicad-pcb-workflow current_check.py](https://github.com/hminhphi/kicad-pcb-workflow/blob/7d457ccd2f8246f9cb9e9ef71db79e9de0bae45d/skills/pcb-current-check/scripts/current_check.py); needs pcbnew, numpy, PyMuPDF; F.Cu/B.Cu only.

### 3.9 Release freshness and manifest
- **What**:
  - `fab.py` refuses (or warns loudly) when the ERC/DRC JSON is older than the schematic/board, or was made from another file hash.
  - It writes `release-checks.json`: per check pass/warn/fail/skip with a reason, and `hardware_validation: NOT_RUN`.
  - It writes a SHA-256 manifest of the output files.
- **Sources**:
  - [hardware-design-toolkit pcb-engineer/scripts/release_check.py](https://github.com/ctresb/hardware-design-toolkit/blob/a7f2aa860bbf696152cead9d5dd34c566836f752/skills/pcb-engineer/scripts/release_check.py) ("fresh" check);
  - [pcb-agent-workflow scripts/package_release.py](https://github.com/John-owo/pcb-agent-workflow/blob/b2936db280d693a3877d13236d1619866ed19d47/scripts/package_release.py) and [docs/workflow/release-package.md](https://github.com/John-owo/pcb-agent-workflow/blob/b2936db280d693a3877d13236d1619866ed19d47/docs/workflow/release-package.md);
  - [kicad-happy fab_release_gate.py](https://github.com/aklofas/kicad-happy/blob/6b9767e19979cdef91631573753b1547efdbeab9/skills/kicad/scripts/fab_release_gate.py);
  - boardroom [scripts/gate_inputs.py](https://github.com/sequoia-hope/boardroom/blob/main/.claude/skills/pcb-design/scripts/gate_inputs.py): hashes only the aspect each check judged (outline, placement, copper), so a routing edit does not invalidate a placement review.
- **Our side**: releases are built by CI from a tag; the manifest belongs in kici first.

### 3.10 ERC report positions
- **What**: KiCad 10.0.6 writes ERC JSON positions 100× too small, although `coordinate_units` is `mm` (KiCad #25582, reported fixed in 10.0.7). Their `erc_position_scale()` calibrates the factor by matching item UUIDs against the schematic.
- **Do**: check whether 10.0.8 is correct (compare a violation position with the item in the `.kicad_sch`); if older versions matter to the team, port the calibration into `kicad.py summary`.
- **Source**: [Seeed check_report_parser.py L179+](https://github.com/Seeed-Studio/kicad-mcp-server/blob/0b445be8668c00b0d71315e74fa2f180bca686c2/src/kicad_mcp_server/parsers/check_report_parser.py#L179) (no LICENSE file: idea only).

### 3.11 kicad-cli capability probe
- **What**: parse `kicad-cli <cmd> --help` once per binary (cache by path, size, mtime) to decide which flags exist: `--check-zones`, `--refill-zones`, `--save-board`, `--variant`, `--exclude-dnp`. Also warn on known-bad versions (10.0.0–10.0.6 zone fill, see section 5).
- **Source**: [copper kicad/compat.py](https://github.com/claynicholson/copper-kicad-mcp/blob/0c1b033c7b00eb4962af7b4404d2fb2b78671edf/src/copper_kicad/kicad/compat.py), [docs/COMPATIBILITY.md](https://github.com/claynicholson/copper-kicad-mcp/blob/0c1b033c7b00eb4962af7b4404d2fb2b78671edf/docs/COMPATIBILITY.md) (MIT). Needed once 1.2 adds a KiCad-10-only flag.

### 3.12 Lower priority
- **Structural s-expression validator**: KiCad indents one tab per nesting level, so the first line whose indentation does not match its depth is where a text edit broke the file. Useful after scripted `.kicad_sch` edits like those in the Yuzuki port. [KiCAD-MCP-Server commands/validate_kicad_files.py](https://github.com/mixelpixx/KiCAD-MCP-Server/blob/efb5ad6bfc19a165d156dc3615525d3f474d4acd/python/commands/validate_kicad_files.py) (MIT).
- **Via net audit**: compare each via's net with a known-good board (by UUID, then by position); vias can change net on save inside another net's zone. [KiCAD-MCP-Server utils/via_audit.py](https://github.com/mixelpixx/KiCAD-MCP-Server/blob/efb5ad6bfc19a165d156dc3615525d3f474d4acd/python/utils/via_audit.py) (MIT).
- **`.kicad_dru` lint**: duplicate rule names (the last one wins), contradictory minimums. Idea from [kicad-mcp-pro utils/dru_analysis.py](https://github.com/oaslananka/kicad-mcp-pro/blob/ba9d53c1548b6a79b5b38095320f4b05f425a58c/src/kicad_mcp/utils/dru_analysis.py) (AGPL: idea only).
- **Assembly checks**: fiducials (≥ 3 per SMD side, non-collinear), thermal vias under QFN exposed pads, tombstoning risk on 0201/0402. [kicad-happy pcb/assembly.py](https://github.com/aklofas/kicad-happy/blob/6b9767e19979cdef91631573753b1547efdbeab9/skills/kicad/scripts/pcb/assembly.py).
- **Gerber checks**: copper outside the outline, open outline, paste aperture mismatch. [kicad-happy analyze_gerbers.py](https://github.com/aklofas/kicad-happy/blob/6b9767e19979cdef91631573753b1547efdbeab9/skills/kicad/scripts/analyze_gerbers.py).
- **Diff of two analysis runs** ("what changed between vA.B.C tags"): [kicad-happy diff_analysis.py](https://github.com/aklofas/kicad-happy/blob/6b9767e19979cdef91631573753b1547efdbeab9/skills/kicad/scripts/diff_analysis.py).
- **Placement audit**: pin-to-decoupler distance, decouplers turned the wrong way, GND pads with no via site, blocked fan-out. [kistack layout-placement/scripts/placement_audit.py](https://github.com/BackplaneWorks/kistack/blob/c42eda61158cc935b06098b94a542763be0ef804/skills/layout-placement/scripts/placement_audit.py) (MIT plus a logo clause; needs a running KiCad).
- **Symbol stock check against supplier pin data**: pin numbers equal pad numbers; reject permuted pinouts and supply/ground swaps. [copper parts/stock.py](https://github.com/claynicholson/copper-kicad-mcp/blob/0c1b033c7b00eb4962af7b4404d2fb2b78671edf/src/copper_kicad/parts/stock.py). Large effort.
- **kicad-bom**:
  - Drop `C99…` results (customer-consigned parts) in `search` too; `bom.py` (lookup by MPN) already does.
  - LCSC retail detail endpoint `wmsc.lcsc.com/ftps/wm/product/detail?productCode=`.

  [copper parts/search.py](https://github.com/claynicholson/copper-kicad-mcp/blob/0c1b033c7b00eb4962af7b4404d2fb2b78671edf/src/copper_kicad/parts/search.py), [parts/sourcing.py](https://github.com/claynicholson/copper-kicad-mcp/blob/0c1b033c7b00eb4962af7b4404d2fb2b78671edf/src/copper_kicad/parts/sourcing.py). An undocumented API needs team approval (AGENTS.md, Security).

## 4. Skill text

### 4.1 New skill: independent design review (schematic and PCB)
- **Protocol**:
  1. Write the stop condition before starting ("one pass, read-only, end with `FIX FIRST: <ids>`"). An open-ended review produced 22 findings and no fixes.
  2. The reviewer runs in a fresh context (subagent): only the files and the checklist, not the conversation. It exports its own netlist, reports and renders.
  3. Calibration: it first reproduces known numbers (part count, DRC counts) to show its tools measure the right thing.
  4. It recomputes values from the datasheet instead of re-reading the author's.
  5. Each finding has an id, severity, measurement with sheet/coordinates, a physical failure scenario and the cheapest fix.
  6. Separate lists: findings; "checked and correct"; "suspicions not verified" (not findings).
  7. The report ends with what ran and what was skipped (with a reason each) and a verdict; `NOT-REVIEWED` is never `GO`.
  8. Power, RF, USB and charging circuits may not stay "unverified".
- **Sources**:
  - [pcb-skill skills/pcb/references/02-review.md](https://github.com/daishuge/pcb-skill/blob/6e939b64907e3c63236c7522c511af5d7d1afaad/skills/pcb/references/02-review.md);
  - boardroom [references/review-protocol.md](https://github.com/sequoia-hope/boardroom/blob/main/.claude/skills/pcb-design/references/review-protocol.md);
  - [hw-review SKILL.md](https://github.com/ericshang98/hw-review/blob/e8178341b6d0f299aa939886a18cdfe3bb845a59/SKILL.md);
  - [kicad-happy kicad/SKILL.md](https://github.com/aklofas/kicad-happy/blob/6b9767e19979cdef91631573753b1547efdbeab9/skills/kicad/SKILL.md) §Design Review Contract, [references/report-generation.md](https://github.com/aklofas/kicad-happy/blob/6b9767e19979cdef91631573753b1547efdbeab9/skills/kicad/references/report-generation.md).
- **Uses**: 3.2, 3.5, 3.6 and kicad-cli `check` as tools. Checklist content from the team handbook first; do not fill it with general knowledge.

### 4.2 Datasheet audit per part (part of 4.1)
- **Template per IC or critical part**:
  - abs-max against our worst case;
  - required external parts with datasheet page;
  - calculations (formula, page, inputs, result);
  - footprint against the orderable package suffix;
  - every IC pin traced to its real connections (not to a generated net name);
  - layout notes.
- **Storage**: `datasheets/sources.csv` (part, URL, revision, date) committed; PDFs not committed (makers' copyright). Our repo layout has `research/`; decide the location with the team.
- **Source**: boardroom [references/datasheet-audit.md](https://github.com/sequoia-hope/boardroom/blob/main/.claude/skills/pcb-design/references/datasheet-audit.md).

### 4.3 Net table for power and impedance nets
- **What**: one row per net with `v_max`, `i_cont`, `i_peak`, impedance, length limit and the reason. A script checks that every net has a row and that `.kicad_dru` and the net classes match it.
- **Sources**: boardroom [references/net-classes.md](https://github.com/sequoia-hope/boardroom/blob/main/.claude/skills/pcb-design/references/net-classes.md); for power boards [AI-PCB-layout references/electrical-net-table.md](https://github.com/ChengminLi/AI-PCB-layout/blob/e1b9a64ac9ac306647fa30094932fb792d17e373/power-pcb-design/references/electrical-net-table.md) (CC-BY-4.0). Effort M; team decision.

### 4.4 jlcpcb notes
Observed by others in 2026-09; verify before writing, no volatile numbers in skills (AGENTS.md).
- Economic assembly minimum part size is 0402 (kicad-happy's table says 0201).
- Standard assembly needs at least 70×70 mm, or rails and fiducials.
- Supercapacitors and batteries are not assembled, even consigned.
- "In stock" does not mean assemblable.
- In the order ZIP, `YG` is your upload and `ok` is JLC's CAM output: review `ok`. Its `drl` is Gerber, not Excellon.
- PCBA placement confirmation goes to production by itself after 72 h: note the deadline when the email arrives.
- Confirm Production File = Yes and Confirm Parts Placement = Yes.
- Saving a cart changes the order number.

Sources:
- [docs/workflow/jlc-ordering.md](https://github.com/John-owo/pcb-agent-workflow/blob/b2936db280d693a3877d13236d1619866ed19d47/docs/workflow/jlc-ordering.md);
- [skills/jlc-support/references/pitfalls.md](https://github.com/John-owo/pcb-agent-workflow/blob/b2936db280d693a3877d13236d1619866ed19d47/skills/jlc-support/references/pitfalls.md);
- [skills/jlc-production-review/references/procedure.md](https://github.com/John-owo/pcb-agent-workflow/blob/b2936db280d693a3877d13236d1619866ed19d47/skills/jlc-production-review/references/procedure.md): a table of normal CAM changes (teardrops, removed non-functional inner pads, larger mask openings) against suspicious ones, plus [render_compare.py](https://github.com/John-owo/pcb-agent-workflow/blob/b2936db280d693a3877d13236d1619866ed19d47/skills/jlc-production-review/scripts/render_compare.py) and [check_inner_removals.py](https://github.com/John-owo/pcb-agent-workflow/blob/b2936db280d693a3877d13236d1619866ed19d47/skills/jlc-production-review/scripts/check_inner_removals.py).

### 4.5 CPL placement review before paying
- At least 3 separated, non-collinear, asymmetric anchors per side.
- Detect whole-board transforms (units, axis swap, mirror, rotation).
- Check every polarized part visually.
- Fix the source CPL and regenerate; edits in the browser are diagnostics only.
- Separate approvals: part match, placement preview, price/address, payment.
- **Source**: [pcba-design-skills operate-jlcpcb-order/references/cpl-placement-review.md](https://github.com/Keitark/pcba-design-skills/blob/d41e9996f052016727403236cf0f7476f8f23a1b/.agents/skills/operate-jlcpcb-order/references/cpl-placement-review.md).

### 4.6 Human review gates
- Each step ends with "approve / approve with changes / redo / stop"; silence is never approval.
- Before routing, a routing plan the owner approves, with a mode: agent routes / owner routes, agent verifies / hybrid. This fits kicad-project rule **KiCad files are the designer's**.
- **Source**: [AI-PCB-layout power-pcb-design/SKILL.md](https://github.com/ChengminLi/AI-PCB-layout/blob/e1b9a64ac9ac306647fa30094932fb792d17e373/power-pcb-design/SKILL.md) (CC-BY-4.0).

### 4.7 Bring-up
- A strap pad with a GND pad next to it; DNP pads to hedge unknowns; a runbook template.
- Expected values come from the part audit (4.2), not memory.
- **Source**: [pcb-skill references/07-bringup.md](https://github.com/daishuge/pcb-skill/blob/6e939b64907e3c63236c7522c511af5d7d1afaad/skills/pcb/references/07-bringup.md).

### 4.8 Panelization (if we add JLC panels)
- `framing.cuts: "both"` with mouse bites drills through the rails.
- Tooling holes and fiducials overlap when their offsets are equal.
- `paste: true` only means a stencil aperture.
- `-d resolved.json` dumps the merged config.
- **Source**: [kistack skills/panelize/SKILL.md](https://github.com/BackplaneWorks/kistack/blob/c42eda61158cc935b06098b94a542763be0ef804/skills/panelize/SKILL.md).

### 4.9 Self-tests for our checkers
Every checker gets a known-bad case: a deliberate short or open, an orphan designator, an asymmetric part on the bottom side. Sources: pcb-skill `--selftest`; [vibehw-stack references/engineering-acceptance.md](https://github.com/makoshan/vibehw-stack/blob/71c30e50f310452c46f72590a0be8aa879298f4c/skills/pcb-design/references/engineering-acceptance.md).

## 5. KiCad facts to verify, then record

| Fact | Where to record | Source |
|---|---|---|
| KiCad 5 tokens left in the board's `(setup …)` (`trace_min`, `via_min_size`, `user_via`…) set "legacy settings loaded", and KiCad 10 then ignores the `.kicad_pro` board settings | kicad-project `port.md`; kicad-cli check warning | [kicad-happy pcb/dfm.py L29-49](https://github.com/aklofas/kicad-happy/blob/6b9767e19979cdef91631573753b1547efdbeab9/skills/kicad/scripts/pcb/dfm.py#L29-L49) (cites `pcb_io_kicad_sexpr_parser.cpp`, `board.cpp`) |
| KiCad 10.0.0–10.0.6: zone fill can short THT pins and pads of other nets (#25141, #25670) | kicad-cli warning, capability probe (3.11) | copper `docs/COMPATIBILITY.md` |
| `pcbnew.LoadBoard` does not load net classes from `.kicad_pro`; `SaveBoard` can write stale `net_settings` back over it: edit `.kicad_pro` as JSON | kicad-cli "Board edits (pcbnew)" section | [KiCAD-MCP-Server utils/project_settings_guard.py](https://github.com/mixelpixx/KiCAD-MCP-Server/blob/efb5ad6bfc19a165d156dc3615525d3f474d4acd/python/utils/project_settings_guard.py) |
| A sheet used twice needs a symbol instance `(path …)` per use, each with its own reference; otherwise the netlist drops one part and duplicates another, and ERC says nothing (10.0.5) | kicad-cli warning | KiCAD-MCP-Server [docs/KNOWN_ISSUES.md](https://github.com/mixelpixx/KiCAD-MCP-Server/blob/efb5ad6bfc19a165d156dc3615525d3f474d4acd/docs/KNOWN_ISSUES.md), [docs/HEADLESS_AUTHORING.md](https://github.com/mixelpixx/KiCAD-MCP-Server/blob/efb5ad6bfc19a165d156dc3615525d3f474d4acd/docs/HEADLESS_AUTHORING.md) |
| kicad-cli 10.0.6 silently leaves out of the netlist a sub-sheet saved by a newer KiCad | kicad-cli warning | same |
| `LC_ALL=C.UTF-8` may not switch kicad-cli output to English; `LANG` may be needed. Our `run_cli` sets only `LC_ALL`. Not reproduced with flatpak 10.0.8: reports stay English with `LANG`/`LANGUAGE`/`LC_ALL` set to `ru`/`de`. Test on a native install with a non-English user locale | `kicad.py run_cli` | Seeed-Studio/kicad-mcp-server |
| `KICAD_CONFIG_HOME`: KiCad appends `<major.minor>` itself, so do not pass a versioned path | kicad-cli | copper docs |
| Net-class patterns are anchored regex and wildcard at once: `HV+` also matches `HVV`; escape net names | kicad-project style | copper docs |
| SWIG in KiCad 10: `Duplicate(False)` then `Cast_to_FOOTPRINT`; `GetGlobalFootprintLib` removed; no usable stackup API (parse the file); turn off wx logging, or a missing-font dialog can hang a headless run | kicad-cli "Board edits (pcbnew)" section | KiCAD-MCP-Server `python/` |
| IPC API in KiCad 10 cannot edit, save or reload schematics; KiCad 11 removes the pcbnew Python module | kicad-cli "Board edits (pcbnew)" section (planning note) | KiCAD-MCP-Server, kicad-thai [references/kicad-versions.md](https://github.com/Boom-Vitt/kicad-thai/blob/84c0c875186202616993891bcbbd395933703fea/skills/kicad-pcb/references/kicad-versions.md) |
| EasyEDA Pro: PCB units are mil, schematic units are 10 mil | `port.md` | salitronic/eda-agent docs |

## 6. Do not adopt

- Code or text from Zane456/PCB-Agent-Teams (PolyForm Noncommercial) or oaslananka/kicad-mcp-pro (AGPL): ideas only.
- Auto-approval of permission prompts (pcb-skill `setup/auto-approve-*.md`).
- Board edits by an MCP server or autorouter without the user asking. Others' logs: stale MCP copies overwrote disk edits, wrong tracks deleted, a router left hung for about 10 h.
- "DRC 0 / all nets connected = done": it only proves connectivity against the enabled checks.
- Hard-coded fab tables stated as fact; checklists that repeat general knowledge.
- Checkers that model the wrong object (obround pads as rectangles, bounding boxes as pads, net decided by pour outline) without a negative control.
- SKILL.md files of tens of KB, local database paths baked into scripts.
- salitronic/eda-agent for EasyEDA ports: it has no EasyEDA→KiCad converter. It could only supply the source netlist, and needs a browser extension.
