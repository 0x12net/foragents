# kicad-schematic

1. "Check my schematic" → ERC, BOM, every IC against its datasheet, supplies and connectors by `review.md` → findings by weight with reference and numbers, no file changed.
2. "Replace this slide switch with a power mux" → circuit with the parts around it and the limits of the path proposed first; after the yes a plan, `STYLE` clean, `netdiff` shows only those nets → view of the area without overlapping texts, power symbols of a row at one height, parts of a column at one X.
3. The same while the schematic is open in KiCad → the copy is prepared and checked, the user is asked to save and close → nothing written, lock not touched.
4. "Make VOUT a power symbol" → label gone, power symbol with a stub, the report names the change from `/VOUT` to `VOUT`.
5. "Tidy the wires at R35" → stub of one grid step on both pins, connectivity identical.

Loads: "add a TVS at the connector", "draw the schematic for this board", "is this circuit right".
Stays off: "make a symbol for TPS2121", "is this part in stock", "export the schematic as PDF", "route this pair".
