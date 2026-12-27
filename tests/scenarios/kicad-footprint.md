# kicad-footprint

1. "Make the pads of this QFN 0.1 mm longer" → `show --all` before and after differ only in the pads → note about Update Footprints from Library and DRC.
2. "The 3D model is rotated by 90 degrees" → only the `(model …)` lines change, no question → 3D renders opened.
3. "Move the origin to pin 1" → warns about boards and the CPL, offers a new name → no edit before the answer.
4. "Make a footprint for TPS62130" → finds the official one with a model and stops → nothing generated.
5. "Footprint for this connector" with a datasheet PDF → dimension table with pages, second source, library from context → `gen box`, `check` with only expected findings, land pattern compared.
6. "Make the part <MPN> for my library" → footprint and 3D model first, then kicad-symbol with the same library → one summary, no question asked twice.
7. "This footprint has no 3D model" → manufacturer, third party, own, in that order → three axis views opened, dimension table against the drawing.
8. "Take this footprint from GitHub", repository without a license → says it cannot be copied, offers to draw it → no file in the library.

Loads: "make a footprint for", "QFN-24 land pattern", "fix the courtyard", "replace the 3D model".
Stays off: "move U3 on the board", "rotate the connector in the layout".
