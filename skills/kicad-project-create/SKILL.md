---
name: kicad-project-create
description: Create a new KiCad hardware repository from the team template 0x12net/hardware-template - board stackup choice, main.* project files, title block, README, license. Use when the user starts a new board or device ("new KiCad project", "create a hardware repo", "start a PCB project from the template", "set up a project for a 4-layer board") or ports a design from another EDA ("port this EasyEDA project to KiCad", "convert the Altium board").
---

# KiCad project create

Source of truth: the README section "Before use" of [0x12net/hardware-template](https://github.com/0x12net/hardware-template) (setup steps, stackup options). Read it in the fresh copy every time.

## Terms

- **Stackup**: the fab's layer stack code (`JLC0216`, `JLC04xx1H-7628`…): one `.kicad_pro`/`.kicad_pcb` pair in the template root, impedance calculations in `calc/`.
- **Project code**: the repository name and `# <code>` of the README.

## Requirements

1. **Ask before creating**: project code, target folder, stackup (show the README list with its recommendations), board thickness, organization for the title block, license. Create nothing until the user answered.
2. **No remote actions**: no GitHub repository, commit or push. The user makes the repository and clones it; the agent works in the clone.
3. **Empty target only**: refuse a folder that exists and is not empty, except the user's fresh clone of the template.
4. **Only the chosen stackup stays**, as `hardware/main.kicad_pro` and `hardware/main.kicad_pcb`; other stackups' root and `calc/` files are deleted. Names are not uniform (`3313.kicad_pro` serves 4 and 6 layers; `calc/JLC041611-7628_*` is `JLC04161H-7628`): show the keep/delete list before deleting.
5. **Placeholders**: replace every `SET!!!` in `hardware/main.kicad_sch` and `main.kicad_pcb` (title = project code, date = today `YYYY-MM-DD`, company). Keep every `vV.V.V-VVV`: CI substitutes the version.
6. **Thickness**: the template is 1.6 mm; another one the user sets in Board Setup → Physical Stackup; record it in README `## Production:`.
7. **License**: any; `LICENSE` = its full official text, or deleted if none.
8. **Check**: kicad-cli `check`. Expected: fiducials without courtyard and fields; report anything else.

## Workflow

1. Get the template:
   - user's clone: work in it;
   - no GitHub repository yet: `git clone --depth 1 https://github.com/0x12net/hardware-template <target>`, then `rm -rf <target>/.git && git -C <target> init -b main`.
2. Read `<target>/README.md` "Before use"; ask the questions of requirement 1.
3. Apply the steps of "Before use" with requirements 4–7. Remove the "Before use" section from the README; fill `# <code>`, a one-line description and `## Production:` (keep only the chosen values).
4. Check (requirement 8).
5. **Port** from another EDA: continue with [port.md](references/port.md).
6. Report: the files kept and deleted, check results, what the user does next: thickness in GUI if not 1.6 mm, board photo, `hardware/main.kicad_dru` for the fab, project `AGENTS.md`, first commit and push.
