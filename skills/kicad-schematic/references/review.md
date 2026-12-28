# What ERC does not see

For SKILL.md Workflow, **Review**, step **What ERC does not see**. Go through the points the circuit has; each finding with the two numbers compared and the datasheet they are from.

## Every IC

- Pin numbers of the exact package, polarity of enable pins, state of unused pins and of open-drain outputs.
- Absolute maximum of every pin against the highest voltage that can reach it, also when a cable is plugged in or another supply is off.
- Datasheet link and part number belong to the fitted variant.
- Functions the part offers and the circuit leaves unused (pins tied to ground or open): is one of them useful here? Say which and what it costs.
- A status output (power good, fault, supply OK) used to control another part: read in the datasheet every event that changes it and how fast, not only the start-up. One that also drops for a harmless moment restarts what hangs on it.
- Options with 0R and `DNP`: every combination that can be fitted; two sources never on one net.

## Supplies

- Headroom at full load: source minimum minus fuse, inductor, switch and cable drop, against the minimum input of the next stage.
- Power balance: input current = output power / (efficiency × input voltage); the limiter in front trips below what its source can give.
- Feedback divider: output with resistor and reference tolerance, against the limits of the load.
- Ceramic capacitors lose much of their value under bias, more in small cases: effective value against the minimum of the converter; rated voltage with a margin.
- Capacitance at a hot-plugged input against the inrush limit of the source (USB device: 10 µF at attach).
- Capacitive load against the maximum of a DC/DC module.

## Protection

- Resettable fuse: hold current at the highest ambient temperature, not at 25 °C; rated voltage; its resistance counts in the headroom.
- TVS: standoff above the highest working voltage, and clamping voltage at the pulse below the absolute maximum of what it protects. Often both cannot be had: say so.
- Mechanical switches: DC rating; what charged capacitors do to the other contact when it is moved under voltage.
- Each protective part has a job: which fault trips it, at which current, and can the source supply that current at all? One that never trips, or behind a faster one, goes.
- Two sources on one output: reverse current into the one that is off.

## USB-C

- Sink: Rd 5.1 kΩ on each CC. Source: Rp for the current the supply really gives (to 5 V: 56 kΩ default, 22 kΩ 1.5 A, 10 kΩ 3 A).
- CC passed through between connectors: the device can negotiate up to 20 V; everything on that VBUS must stand it, and Rp of our own must be off then.
- A receptacle that is a sink never puts voltage out.

## Isolation

- The barrier is as good as its weakest part: isolator, DC/DC module, capacitors, distance on the board.
- No net, shield or mounting hole joins the two grounds; each side has its own supply and ground names.

## LEDs

- Forward voltage at the wanted current against the supply minus the drop of the driving output: a blue, white or true-green LED (about 3 V and more) hardly lights from 3.3 V.
- Current within the limit of the output that drives it.

## Names and parts

- Letters that only look Latin: `grep -nP '[^\x00-\x7F]' main.kicad_sch`; `µ`, `Ω` in values are fine.
- The footprint is for the case of the ordered part number, not of its family: suffixes of one family mean different cases. `bom.py check` of kicad-bom compares chip sizes, SOT, SOD and TO; compare the others with the ordering table of the datasheet.
- Every footprint exists in the tables; every fitted part has a part number; stock of the ICs without a second source.
