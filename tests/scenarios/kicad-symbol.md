# kicad-symbol

1. "Add the EP pin to TPS62130 in my library" → datasheet page, only that symbol in the diff → `check -c`, note about Update Symbols from Library.
2. "Swap the pin sides of this symbol" → warns that placed symbols lose their wires, offers a new name → no edit before the answer.
3. "Make a symbol for TPS62130" → finds the official one and stops → nothing generated.
4. "Make a symbol from this datasheet" for a part no library has → pin table with a second source, `verify`, `gen`, `check` → installed into the library from context, the diff touches one symbol.
5. "Is this part in our library?" with a folder library (`.kicad_symdir`) → `find` lists its symbols.
6. "Search GitHub for a symbol of this sensor" → own and official libraries first, pins of the find checked against the datasheet → installed after the owner agreed to the license.

Loads: "create a schematic symbol from the pinout", "fix the pin types", "change the footprint field of the symbol".
Stays off: "add a resistor to the schematic", "swap two nets on the MCU".
