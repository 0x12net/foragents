---
name: kicad-fab
description: Reads, sets and changes the manufacturing parameters of a KiCad project at any stage - board stackup, fab tolerances (minimum track, clearance, via, drill in .kicad_dru and Board Setup), net classes, and trace impedance calculated offline from the stackup. Use to choose or change the stackup of an existing project ("switch to JLC04161H-3313"), to calculate or check an impedance ("track width for 50 ohm", "USB 90 ohm on 4 layers", "is this pair 100 ohm"), to add, change or delete net classes, to change a single design rule ("allow 0.2 mm drills", "raise the edge clearance to 0.5"), or to fit the design rules to a fab ("set the rules for JLCPCB", "can they make 0.1 mm tracks", "we go to 2 oz copper").
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*)
---

# KiCad fab parameters

What the fab decides in a KiCad project: stackup, design rules, net classes, impedance. A new project: kicad-project. Running DRC and production files: kicad-cli.

## Terms

- **Stackup code**: JLCPCB's name of a layer stack (`JLC04161H-7628`). The same code can exist with several copper weights.
- **Design rules**: the limits of the fab. Track and clearance in Board Setup → Constraints; via, holes, edge, silkscreen in `<project>.kicad_dru` (custom rules). Preferred values are in the net classes, pairs with impedance in tuning profiles.
- **Reference**: the copper plane under (and, for inner layers, above) the trace.

## Rules

### Actions

1. **Write only on request**: `set-stackup`, `set-class`, `set-profile`, `set-rules` and `set-rule` print the change; add `--write` when the user asked for that change. A calculation or a check writes nothing.
2. **Closed in KiCad**: with the project open the script exits 4, because KiCad overwrites the edit on its next save. Ask the user to save and close it. The same before adding a rule to `.kicad_dru` as text.
3. **The user chooses the stackup and copper weight**: they set the price. Recommend one with the reason (layers, thickness, extra charge, resulting widths).
4. **Never relax a design rule to silence DRC or to fit an impedance**: change the width, gap or stackup. Below the recommended value but above the fab's limit: only after the user agrees, and named in the report.
5. **Fab limits from the source**: the comments in the project's `.kicad_dru`, else the fab's capabilities page ([JLCPCB](https://jlcpcb.com/capabilities/pcb-capabilities)), for this layer count and copper weight. Not from memory: they change.

### Result

6. **The board holds the ordered stackup**: `show` lists the layers of the code in README `## JLCPCB order:` (older: `## Production:`); otherwise every impedance is calculated for another board.
7. **Impedance within 2 % of the target** for the width and gap written to the class (proposal). The fab's own tolerance is wider, see its page.
8. **No conflicts**: `show` ends with `no conflicts`, or each `CONFLICT` line is in the report. No general `track_width` or `clearance` rule in `.kicad_dru`: KiCad takes the last matching rule, not the strictest, so it would hide larger class clearances (mains, HV) and the lower limit of tuning profiles.
9. **DRC loads the rules**: kicad-cli `check` says the `.kicad_dru` is used.

## Tools

Commands below are short: `x.py …` stands for `python3 ${CLAUDE_SKILL_DIR}/scripts/x.py --data="${CLAUDE_PLUGIN_DATA}" …`. Always run the full form: permissions and the data dir depend on it.

Python stdlib, no network: 764 rigid JLCPCB stackups of 2–8 layers are in `scripts/impedance/jlc_stackups.json` (date: `source` line of `stackups <code>`). Lengths in mm.

```sh
# Stackup, net classes with their impedance, minimums, custom rules, conflicts. PATH: .kicad_pro or its folder
fabsetup.py show hardware
# Stackups to choose from; layers of one
fabsetup.py stackups --layers 4 --thickness 1.6 --no-charge
fabsetup.py stackups JLC04161H-7628
# Impedance on the project's stackup (or --stackup <code>): width for a target, pair width for a gap, value of a given trace
fabsetup.py z hardware --target 50
fabsetup.py z hardware --target 90 --gap 0.15 [--layer In1.Cu] [--coplanar 0.2]
fabsetup.py z hardware --width 0.2 --gap 0.15
# Changes; without --write only printed
fabsetup.py set-stackup hardware JLC04161H-7628 --write
fabsetup.py set-class hardware USB --pair-width 0.177 --pair-gap 0.127 --pattern '/*USB*' --write
# Width and gap for each layer from a target: the class's tuning profile, checked by DRC. --single: tracks, not pairs
fabsetup.py set-profile hardware USB --target 90 [--layers F.Cu,B.Cu] [--coplanar 0.2] --write
fabsetup.py set-class hardware USB --remove-pattern '/*USB*' --write
fabsetup.py set-class hardware USB --delete --write
# Limits: track and clearance in Board Setup, via and drill in .kicad_dru (none yet: created with JLCPCB rules)
fabsetup.py set-rules hardware --track 0.127 --clearance 0.127 [--via 0.6 --drill 0.3] --write
# One constraint of one rule, names as `show` prints them; the rest of .kicad_dru stays as it is
fabsetup.py set-rule hardware "Trace to V-Cut" edge_clearance --min 0.5 --write
```

Exit codes: 0 done; 1 target not reachable, no stackup in the board or found by `stackups`, or the layer count differs; 2 wrong input; 4 open in KiCad.

> [!WARNING]
> - Ground copper beside the tracks lowers the impedance. Outer layers: `show` prints both values, `95.8 (90.0)`, in brackets with ground at the class clearance; `z` adds a line with it. A ground pour on that layer (projects made by `create.py` of kicad-project have one): the value in brackets holds. Another gap: `--coplanar`.
> - `set-stackup` does not change the number of copper layers: the user does it in Board Setup → Physical Stackup first.
> - A net class has one width and one pair gap for all layers, and DRC does not check them. Per layer and checked: the **tuning profile** of the class (`set-profile`; Board Setup → Tuning Profiles). Tested with KiCad 10.0.8: a pair of another width or gap than the profile of its layer is reported. By the KiCad documentation the router takes the values of the current layer (not tested).
> - DRC compares geometry, not impedance: a missing plane, no ground copper beside, a changed stackup go unnoticed; `show` marks profiles that no longer fit the stackup (`OFF TARGET`). Layers without an entry are not checked.
> - A width or gap off the profile is a warning (pairs part at pads), so the team CI does not fail on it: list these warnings.
> - `.kicad_dru` holds recommended values; absolute limits are comments. Annular ring and slot width in it depend on layer count and copper weight: after a change of either, set "Pad Size" `annular_width` and "Min. Plated Slot Width" `hole_size` (`set-rule`) by the comments above them. Thermal vias made as pads (QFN) fail "PTH Hole Size" and "Pad Size": the rule for them is in the file, commented out; the user decides.
> - By default the reference is the next copper layer. If there is no solid plane there, name the real one: `--ref In2.Cu`; for an inner layer both, `--ref In1.Cu,In4.Cu`.
> - Copper over 2.5 oz outer or 2 oz inner: JLCPCB publishes no etch or finished thickness, the script warns and uses the nearest entry. Ask the fab, then pass `--etch`.
> - Another fab: the user enters its layers in Board Setup; `z` and `show` then work from the board. Trace thickness, etch and solder mask stay JLCPCB's.
> - Agrees with JLCPCB's calculator (Polar Si9000) within 0.8 % for one or two dielectric materials (227 points; one more is an outlier of the calculator itself). Three materials in one gap and measured boards were not compared.
> - JLCPCB's web form, by its code, always sends εr 4.3 instead of the stackup's value, so its result can differ from this one by a few percent.

## Workflow

1. **Read the state**: `show`. No stackup in the board, or not the one in the README: settle that first.
2. **Stackup**: `stackups` with layers and thickness, then `z --stackup <code>` for the impedances needed; the user chooses; `set-stackup`.
3. **Design rules**: values for this layer count and copper weight, recommended first (comments above each rule of the `.kicad_dru`). General minimums with `set-rules`, any other rule with `set-rule`; a new rule goes into `.kicad_dru` as text. A larger via or drill minimum: raise the net classes too, `show` lists those below it. An older `.kicad_dru` with "Minimum Trace Width", "Minimum Trace Spacing", "pad to pad clearance (without hole…)" or "Pad to Track clearance": propose to remove them, with the reason of rule **No conflicts**, after checking that Board Setup has the same minimums.
4. **Impedances**: target from the device's datasheet, else from [interfaces.md](references/interfaces.md): USB, Ethernet, PCIe, HDMI, MIPI CSI/DSI, CAN, RS-485, SDMMC, QSPI, parallel RGB, with length and spacing rules. The class with its net name pattern: `set-class`. Then `set-profile`: coplanar with ground copper at the class clearance, on inner layers at least 0.2 mm (JLCPCB recommendation for pours there; zones on inner layers need that clearance), right where the layers are poured (look at the board's zones; `create.py` projects: yes); another zone clearance: `--coplanar`. Not poured, or another reference plane: `z --target` with `--ref`, values into the class by `set-class`, and say that DRC does not check them. A layer that is `NOT REACHED`: the pair stays off it. A project with `docs/impedance.md`, or a new interface: write the values there too (class, target, line type such as `differential coplanar stripline`, layers, width, pair gap, gap to the pour or `–` if not coplanar, result), so the calculation stays with the board.
5. **Check**: `show`, then kicad-cli `check`; go through Rules → Result, fix, check again. Existing tracks keep their width after a class change: name the nets to reroute or update (Edit → Edit Track & Via Properties).

## Report

- Stackup: code, thickness, copper, extra charge.
- Table: class, layer, reference, ground copper beside (gap or none), width, gap, target, calculated impedance.
- With impedances: values are for coplanar lines with solid reference planes; what DRC does not see (warnings in Tools).
- Design rules changed, values below the recommended ones, conflicts left.
- For the order: `Layer Stackup`, `Impedance Control` and `Min via hole size/diameter` in README `## JLCPCB order:`; Result items not met and why.
