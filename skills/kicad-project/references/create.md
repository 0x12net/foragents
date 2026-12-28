# New project

For SKILL.md Workflow, section **New project**: a new hardware repository, or only the KiCad files for a repository of another layout. Commands: SKILL.md Tools.

## Rules

### Actions

1. **Ask once, only what is open**: one message, each question with a recommended answer; write nothing until it is answered. Always the user's, unless given: the stackup, the interfaces with controlled impedance, what the board is (one line), the project code without a clone. Not asked, but reported:
   - project code and target folder: from the user's clone (repository name, its folder), else `<current folder>/<project code>`;
   - no license: do not ask. The user asks for one: offer CERN-OHL-2.0 (Steps, **Ask**);
   - `HS-Code`: `not set` unless the user gave it. It follows from what the finished product is: suggest a code only as a proposal, the owner is liable to customs;
   - thickness 1.6 mm, 1 oz outer copper, production defaults of the script.
2. **No remote actions**: no GitHub repository, commit or push. The user makes the repository and clones it; the agent works in the clone.
3. **Nothing overwritten**: the script stops (exit 1) when one of its files exists. A clone with GitHub's own README or LICENSE: ask the user before removing those files.

### Result

4. **README** as kicad-repository, rule **README**: the description filled in, both board pictures there, `## JLCPCB order:` with the options the user will choose, named as in the order form. What is not known yet stays an empty section.
5. **Placeholders**: every `vV.V.V-VVV` on board and sheet kept: CI substitutes the version.
6. **Impedances**: each `WARN … not reached` of the script is in the report; the values are in `docs/impedance.md`. Only interfaces the user named are calculated: values nobody asked for look like decisions. Each pair class has a tuning profile with the values of every layer, which DRC checks. The user is warned with the `NOTE` lines of the script: what DRC does not see.
7. **AGENTS.md** describes this board; no empty section or placeholder.
8. **Check clean**: kicad-cli `check` has no findings on a fresh project; the `.kicad_dru` counts as `NOT tested` until the board has a track or hole.

## Steps

1. **Ask**. Recommended 1.6 mm stackups, 1 oz outer: `JLC0216A` (2 layers), `JLC04161H-7628` (4), `JLC06161H-3313` (6). `JLC0216` is now the 2 oz one. `JLC04161H-3313` and `JLC06161H-3313` have the same outer dielectric: outer widths stay when the layer count changes. Interfaces: "Which of these will the board have: USB, Ethernet, PCIe, HDMI, MIPI CSI/DSI, CAN, RS-485/422, RF 50 ohm, others, none?"; recommend those the request implies. Targets, their sources and length rules: `interfaces.md` of kicad-fab; the datasheet of the chosen device goes first. Others (parallel RGB display, SDMMC, DDR, LVDS…): kicad-fab after **Create**, results also into `docs/impedance.md`. License, only on request, CERN-OHL-2.0: S strong copyleft (recommended), W weak (only the design itself), P permissive.
2. **Plan**: `create.py` without `--write`; settle warnings with the user if they concern an interface of this board. More options: `--license`, `--code`, `--title`, `--date`, `--track`, `--clearance`, `--via`, `--drill`, `--color`, `--finish`, `--via-covering`, `--assembly Both`, `--hs-code`.
3. **Create**: the same command with `--write`. No clone: then `git -C <dir> init -b main`.
4. **AGENTS.md**: the script fills in the board, structure, checks and rules. Add to `## Project` what the user told about this board and an agent cannot see in the files: purpose, supply, main parts, mechanical limits. Nothing invented, no empty headings.
5. **Pictures**: `boardpic.py` of kicad-cli with `-o <dir>/docs`, else the README shows broken images. The board is still empty: `--quality basic` is enough.
6. **README**: fill `## Features:` with what the user told; the other sections stay empty, name them in the report with what belongs there.
7. **Check** (rule **Check clean**).

The board outline is a sample for the designer. The silkscreen has the two mandatory texts, project code and `vV.V.V-VVV`: they are moved, never deleted. The project code is in capitals; both are left-aligned with their anchors at the same X, so that they stay aligned when CI puts in a version of another length; they are not grouped, so that each can be moved alone. No fiducials: the designer adds them if the board needs its own.

## Report

- Stackup, minimums, table of impedances with the warning of rule **Impedances**, production values that were defaults.
- Check results, Result items not met and why.
- What the user does next: board outline, README sections still open, new board pictures before a release, first commit and push.
