# Port from another EDA

A design from EasyEDA, Altium, Eagle… into a template project. Goal: the same circuit under the team's rules. kicad-project, kicad-symbol-create and kicad-footprint-create apply to every step: load them before starting.

## Requirements

1. **The source netlist is the reference.** Export it from the fresh import (`before.net`); after every step kicad-cli `netdiff` says identical, with only the renames the step intended (`OLD=NEW`, `OLD.PIN=NEW.PIN`). A step that changes connectivity is undone, not patched.
2. **Ask first**, besides the template questions: replace the imported symbols and footprints or keep them; target library for new parts; the fab rules (the source's or the template's); stackup and thickness. A changed thickness breaks thickness-specific connectors (straddle, mid-mount): list them.
3. **Rules from the source**: track, clearance, via, hole-to-hole, edge clearance from its rule set (EasyEDA Pro: the `.epcb` inside the project zip) or its fab; each changed rule in `main.kicad_dru` commented `as the original`. kicad-cli `check` must say the rule file is loaded.
4. **Inherited violations stay the owner's**: DRC errors that the source also has (dense courtyards, a via under text, a track near the edge) are reported as inherited, not fixed by moving parts.
5. **Every deviation from the source** gets a changelog line: library swap (netlist identical), land pattern changes, rules, outline, connector, thickness.

## Workflow

1. Template project (this skill), questions (requirement 2).
2. **Import**: the user imports in the KiCad GUI (no kicad-cli command) into `<data>`. Copy the sheets and the board items into `hardware/`; the template keeps its board header (setup, stackup, title block), sheets get the template title block, the root sheet is `main`.
3. **Repair the import**, `check` and `netdiff` after each item. Observed with EasyEDA Pro → KiCad 10.0.8:
   - Footprints not linked to symbols (no `path`): link by reference, then check parity.
   - All labels local, so nets between sheets are broken: hierarchical labels and sheet pins (style), not global labels.
   - Net-tie symbols without a footprint: a wire (ERC `multiple_net_names` stays) or a NetTie part.
   - Keep-out regions become `items_not_allowed` keep-outs, some on `Edge.Cuts`: compare each with the source.
   - Copper fills with high priority and solid connection make unconnected items: compare with the source's filled copper.
   - Board cut-outs become zones on `Edge.Cuts`: rebuild the outline from the source gerber outline layer.
   - Vendor properties on every footprint (`Supplier`, `Manufacturer`, `JLC_3D*`, `LCSC Part Name`…): remove; team fields go on the schematic (kicad-project, requirement 6).
4. **Replace the parts** (if agreed): passives and standard parts to official symbols and footprints with team fields; ICs and connectors to existing or generated ones. Schematic: the new symbol takes the old one's reference and pins by number; a numbering change is a pin rename for `netdiff`. Board: pcbnew (kicad-cli): add the new footprint, flip if on the bottom, choose the rotation that best fits the common pad centres, nets by pad number, copy path and sheet; then DRC. An official land larger than the source's can hit existing vias and tracks: reroute, or shrink it (exposed pad) and record the deviation.
5. **Rules** (requirement 3), then `check`: compare counts with the import.
6. **Silkscreen** per style; references that do not fit are hidden and listed for the owner.
7. **Report**: netdiff result, check counts (inherited marked), deviations (requirement 5), GUI work left for the owner (routing, placement, fab questions).
