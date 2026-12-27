# kicad-bom

1. "Can we order 50 of these boards?" in a project → `check --qty 50`, lines short of stock with a proposal → nothing written.
2. "Fill in the missing part numbers" → `fill` plan, then `--write`; filled fields unchanged → exit 4 with the schematic open.
3. "Need a 25 ohm 0603 resistor" without a project → nearest series values in the table with the deviation → Basic first.
4. "What can replace AMS1117-3.3?" → same number of other makers, then pin-to-pin, compatibility from the datasheet.
5. "Compare all 10 uH inductors over 2 A and under 50 mΩ" → `local.py` with limits, the chosen one confirmed online → no database: asks before the download.
6. "We order today, is everything in stock?" → online check with `--fresh`, not the local one → query date in the report.
7. "Put C1525 on C14" where the mpn is of another part → `set` warns, the agent asks which one is right → nothing written before the answer.

Loads: "what does the BOM cost", "is C25744 basic", "check stock for the BOM at DigiKey".
Stays off: "export the BOM for the order", "make a symbol for TPS62130", "track width for 50 ohm".
