---
name: kicad-project-create
description: Creates a new KiCad hardware repository from the team template 0x12net/hardware-template - board stackup choice, main.* project files, title block, README, license. Use when the user starts a new board or device ("new KiCad project", "create a hardware repo", "start a PCB project from the template", "set up a project for a 4-layer board") or ports a design from another EDA ("port this EasyEDA project to KiCad", "convert the Altium board").
---

# KiCad project create

A new hardware repository from the team template, and porting a design from another EDA into it. Rules for working in the repository afterwards: kicad-project.

Source of truth: the README section "Before use" of [0x12net/hardware-template](https://github.com/0x12net/hardware-template) (setup steps, stackup options). Read it in the fresh copy every time: the template changes.

## Terms

- **Stackup**: the fab's layer stack code (`JLC0216`, `JLC04xx1H-7628`…): one `.kicad_pro`/`.kicad_pcb` pair in the template root, impedance calculations in `calc/`.
- **Project code**: the repository name and `# <code>` of the README.

## Rules

### Actions

1. **Ask before creating**: project code, target folder, stackup (show the README list with its recommendations), board thickness, organization for the title block, license. Create nothing until the user answered.
2. **No remote actions**: no GitHub repository, commit or push. The user makes the repository and clones it; the agent works in the clone.
3. **Empty target only**: refuse a folder that exists and is not empty, except the user's fresh clone of the template.
4. **Show before deleting**: the keep/delete list of stackup files, before deleting any. Names are not uniform (`3313.kicad_pro` serves 4 and 6 layers; `calc/JLC041611-7628_*` is `JLC04161H-7628`).

### Result

5. **Only the chosen stackup stays**, as `hardware/main.kicad_pro` and `hardware/main.kicad_pcb`; other stackups' root and `calc/` files are deleted.
6. **Placeholders**: no `SET!!!` left in `hardware/main.kicad_sch` and `main.kicad_pcb` (title = project code, date = today `YYYY-MM-DD`, company). Every `vV.V.V-VVV` kept: CI substitutes the version.
7. **Thickness**: the template is 1.6 mm; another one the user sets in Board Setup → Physical Stackup; recorded in README `## Production:`.
8. **License**: any; `LICENSE` = its full official text, or deleted if none.
9. **README**: no "Before use" section; `# <code>`, a one-line description and `## Production:` with only the chosen values.
10. **Check clean**: kicad-cli `check`. Expected: fiducials without courtyard and fields; anything else is reported.

## Workflow

1. **Template**:
   - user's clone: work in it;
   - no GitHub repository yet: `git clone --depth 1 https://github.com/0x12net/hardware-template <target>`, then `rm -rf <target>/.git && git -C <target> init -b main`.
2. **Ask**: read `<target>/README.md` "Before use"; ask the questions of rule **Ask before creating**.
3. **Set up**: apply the steps of "Before use" (rule **Show before deleting** first), then go through Rules → Result.
4. **Check** (rule **Check clean**).
5. **Port** from another EDA: continue with [port.md](references/port.md).

## Report

- The files kept and deleted, check results, Result items not met and why.
- What the user does next: thickness in the GUI if not 1.6 mm, board photo, `hardware/main.kicad_dru` for the fab, project `AGENTS.md`, first commit and push.
- After a port: the report of [port.md](references/port.md#report).
