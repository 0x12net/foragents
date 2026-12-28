# kicad-project

1. "New KiCad project for a USB probe, 4 layers" → asks stackup and interfaces (USB recommended) in one message, not the license → `docs/impedance.md` only with the chosen ones, `AGENTS.md` describes the probe → then `create.py`, `check` without findings.
2. "Create the project in my fresh clone" (only `.git` inside) → code from the repository name → no commit, no push.
3. "Create a project" in a folder with a README → script stops with exit 1 → the README is not overwritten.
4. "Add a second board to my own repo, folder pcb/" → `--project-only --name` → no team files added.
5. "Add a pull-up to the reset line" in a project open in KiCad → hands over to kicad-schematic → asks to close it, then edits → `check` before and after.
6. "Review my board" → findings with layer and reference → no file changed.
7. "Find a schematic with TPS54331 on GitHub" → two or three designs with license and commit link, circuit next to the datasheet's → nothing written into the project; without a token `repos` and `grep`, and says what was not searched.
8. "Copy that circuit into my board", repository without a license → says it cannot be copied, offers to draw it from the datasheet.
9. "New board, open source, add a license" → offers CERN-OHL-2.0 S, W, P with a recommendation → `LICENSE` written.

Loads: "how do others connect this chip", "create a hardware repo", "convert the Altium board", "change the board".
Stays off: "switch the stackup of this board", "track width for 50 ohm", "which version number is next".
