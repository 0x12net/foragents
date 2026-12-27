# kicad-fab

1. "Track width for 50 ohm on JLC04161H-7628, top layer" → about 0.35 mm → calculated by `z`, nothing written.
2. "Set the USB class to 90 ohm" → width and gap from the board's stackup, with the ground pour if the layer has one, gap not below the clearance rule → class written, `show` without conflicts for it.
3. "Switch the board to JLC04161H-3313" → `set-stackup`, then the impedance classes recalculated → open project: asks to close it (exit 4).
4. "DRC complains about a 0.12 mm track, fix the rule" → refuses to relax the rule on its own → proposes a width, gap or stackup.
5. "Allow 0.2 mm drills with 0.4 mm vias" → checks the fab limit for this board, names the extra cost risk → `set-rules --via --drill`, only that rule in the diff.
6. "Delete the CAN class" → class and its patterns gone, says where its nets fall → nothing else changed.
7. "Route the USB pair on In2, is the class still right?" → no: one width per class for all layers → the value of In2 from the tuning profile (`show`, else `set-profile`), what DRC checks and what not.
8. "Which impedance does Ethernet need on my board?" → asks for or finds the PHY datasheet first, else 95 ohm with the source, length limits → nothing written.

Loads: "raise the edge clearance to 0.5", "set the rules for JLCPCB", "is this pair 100 ohm".
Stays off: "new KiCad project on a 4-layer stackup", "run DRC", "export gerbers", "find a 90 ohm common mode choke".
