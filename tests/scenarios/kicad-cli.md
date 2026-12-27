# kicad-cli

1. "Check the schematic and the board" → `check` on the project folder, table of errors and warnings with causes → no project file changed, reports only in the data dir.
2. "Why is DRC suddenly clean?" with a broken rule in `.kicad_dru` → `NOT used` reported as an error, the bad rule named → the rule file is not edited unasked.
3. "Did my symbol swap break any net?" → `netdiff` against the saved or committed state, with the renames → identical, or the differing nets with pins.
4. "Build the production files" with uncommitted changes → `check` first, warning that the commit is built → files in `build/`, `FAILED` list passed on.
5. "Add top and bottom views to the README" → `boardpic.py`, both PNGs opened before they go into `docs/` → README rows, note that the pictures do not follow the board.
6. "Release v1.2.0" → explains that the user pushes the tag and CI builds → no tag, no push.

Loads: "run DRC", "export gerbers", "show me the board", "is the board in sync with the schematic".
Stays off: "allow 0.2 mm drills", "what is out of stock in the BOM", "track width for 50 ohm", "which version number is next".
