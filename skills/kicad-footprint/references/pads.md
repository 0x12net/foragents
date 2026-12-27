# Pads and pin-1 mark

Team rules on top of KLC: SKILL.md rule **Team rules on top of KLC**; Workflow, steps **Spec** and **Check** (new), step **Edit** (change). They do not apply to a copy of an official FP, which stays as it is.

- **QFN/DFN pads** end 0.2 mm beyond the body, for hand soldering and inspection; also when the datasheet gives less: apply it and report it.
- **Pin numbers** without leading zeros.
- **Pad shape**: rounded rectangle; round only for a round datasheet land. An own FP with rectangular pads: `copy --roundrect`.
- **Pin 1 on copper** as well, where the package has a convention.
- **Pin-1 triangle** stays visible after soldering: outside the body, clear of pads and silk, pointing at the centre of pad 1 from a free side. QFN, QFP and BGA keep the generator's mark at the body corner.

`gen box` places the triangle and simplifies the courtyard; `check` reports a covered triangle and courtyard slots.
