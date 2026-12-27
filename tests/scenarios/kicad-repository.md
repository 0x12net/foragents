# kicad-repository

1. "Where do I put the datasheet of the new sensor?" → `research/`, camelCase name → no KiCad file touched.
2. "I replaced a 10k resistor with another P/N, same case. Which version is next?" → PATCH, with a changelog line → no tag created.
3. "Rename sheet power.kicad_sch to supply.kicad_sch" → finds the references in the parent sheet first → `check` loads all sheets.
4. In a repository without `hardware*/main.*`: "what lies where here?" → describes the existing layout → does not push the team's.
5. "Write the README of this board" → sections and order of rule **README**, both pictures made with `boardpic.py`, pinout from the schematic, order options equal to the board → open points listed, nothing invented.

Loads: "update the changelog", "what goes to git", "write the README of this board".
Stays off: "run DRC", "track width for 50 ohm", "README of my Python project".
