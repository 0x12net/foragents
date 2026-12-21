---
name: jlcpcb-parts-search
description: Searches the JLCPCB/LCSC catalog for electronic components to be assembled by JLCPCB. Use when a part must be found or chosen ("need a 25 ohm resistor", "pick a 10uF 25V capacitor", "what can replace AMS1117"), to find an alternative, to check stock, price or Basic/Extended type of an LCSC part number, or to check a BOM for availability at JLCPCB.
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*)
---

# JLCPCB parts search

Find and choose parts in the JLCPCB assembly catalog: passives by parameters, ICs with alternatives, BOM availability. Symbols and footprints for the chosen part: kicad-symbol-create, kicad-footprint-create.

## Terms

- **Basic**: always loaded on JLCPCB machines, no loading fee.
- **Preferred Extended**: Extended with no loading fee in Economic assembly.
- **Extended**: loading fee per unique part (current fee on jlcpcb.com).

## Rules

### Actions

1. **No bulk requests**: the jlcpcb.com API is undocumented; send only the requests the task needs.
2. **Large downloads only with permission**: `jlcparts.py update --yes` downloads tens of MB; run it only after the user explicitly allowed it.

### Result

3. **JLCPCB stock** in the needed quantity. LCSC stock is another warehouse: ignore it.
4. **Parameters with margin**: voltage, power, current, tolerance match the request with margin.
5. **Connectors: same function**, not just the series name: `detail` params `Number of Contacts`, `Protocol Standard`, `Mounting Type` (USB-C: 6P is power only, 16P USB 2.0, 24P USB 3.x; straddle/mid-mount fits one board thickness). Confirmed with the datasheet before recommending.
6. **Priority**:
   1. Basic → Preferred Extended → Extended.
   2. Within a type: known manufacturer, larger stock, lower price.
   3. Across types prefer: second sources and pin-to-pin alternatives in JLCPCB stock, leaded SMD over leadless, parts already used in the project or product line (fewer BOM lines).
7. **Compatibility only from the datasheet**: every alternative you know of is verified by search; its compatibility is **full** (other packing), **other package**, **pin-to-pin** (other IC, same package and pinout) or **functional** (schematic change), read from the datasheet; not checked: "check the datasheet".

## Tools

Every script call carries `--data="${CLAUDE_PLUGIN_DATA}"` as written below: downloads then go to the plugin's data dir, which survives plugin updates (Bash commands do not get it otherwise).

### `scripts/jlcpcb.py`: live catalog

Flags: `--help`. Start with `--brief`; without it, full JSON (`params`, price breaks, `category`, `datasheet`).

```sh
# Passives: --attr exact (repeat a name for OR), --min/--max limits
python3 ${CLAUDE_SKILL_DIR}/scripts/jlcpcb.py --data="${CLAUDE_PLUGIN_DATA}" search --attr Resistance=24.9Ω --package 0603 --in-stock --brief
python3 ${CLAUDE_SKILL_DIR}/scripts/jlcpcb.py --data="${CLAUDE_PLUGIN_DATA}" search --attr Capacitance=10uF --min "Voltage Rating=25V" --package 0805 --basic --brief
python3 ${CLAUDE_SKILL_DIR}/scripts/jlcpcb.py --data="${CLAUDE_PLUGIN_DATA}" search --attr Inductance=10uH --min "Current Rating=2A" --max "DC Resistance(DCR)=100mΩ" --in-stock --brief
# Category names; exact value spelling for --attr/--package
python3 ${CLAUDE_SKILL_DIR}/scripts/jlcpcb.py --data="${CLAUDE_PLUGIN_DATA}" categories regulators
python3 ${CLAUDE_SKILL_DIR}/scripts/jlcpcb.py --data="${CLAUDE_PLUGIN_DATA}" values --category "Resistors / Chip Resistor - Surface Mount" --package 0603 --basic
python3 ${CLAUDE_SKILL_DIR}/scripts/jlcpcb.py --data="${CLAUDE_PLUGIN_DATA}" values Tolerance --category "Resistors / Chip Resistor - Surface Mount" --attr Resistance=10kΩ
python3 ${CLAUDE_SKILL_DIR}/scripts/jlcpcb.py --data="${CLAUDE_PLUGIN_DATA}" search "AMS1117-3.3" --in-stock --brief
python3 ${CLAUDE_SKILL_DIR}/scripts/jlcpcb.py --data="${CLAUDE_PLUGIN_DATA}" detail C25744 C15850 C6186 --brief
# PDF into the data dir (path printed); read it with the PDF tool
python3 ${CLAUDE_SKILL_DIR}/scripts/jlcpcb.py --data="${CLAUDE_PLUGIN_DATA}" datasheet C3235557
```

| Class | Attributes (others: `values`) |
|---|---|
| Resistor | `Resistance`, `Tolerance`, `Power(Watts)` |
| Capacitor | `Capacitance`, `Voltage Rating`, `Temperature Coefficient` (dielectric) |
| Inductor | `Inductance`, `Current Rating`, `DC Resistance(DCR)` |
| Ferrite bead | `Impedance @ Frequency` (`600Ω@100MHz`), `Current Rating`, `DC Resistance(DCR)` |

> [!WARNING]
> - `--attr` is an exact string match: `10kΩ`, not `10k`; `100nF`, not `0.1uF`; unsure: `values`. Ratings go to `--min`/`--max`: exact `Voltage Rating=25V` misses 35 V and 50 V parts.
> - Keyword search is fuzzy: "10k 0402" also returns 0805, "25Ω" returns ferrite beads and fuses; set `--package`, check `category`. Resistor values always with `Ω`: `100` returns 10 MΩ and 1 kΩ, `1M` nothing.
> - Searching a function by words ("power mux") returns signal multiplexers: search by `--category` (Workflow, ICs).
> - LCSC datasheet links return an HTML page whose script redirects (`window.top.location.href='https://datasheet.lcsc.com/datasheet/pdf/<hash>.pdf…'`); `datasheet` follows it. By hand: take that URL; the link is not broken. Other HTML: `not a PDF`, find the datasheet on the manufacturer's site or give the link.
> - `datasheet: null`: try `detail` of a sibling part with the same package; say which part the datasheet is for.

### Fallback sources

Same output; only `search`, `detail`, `--package`, `--basic`, `--in-stock`, `--brief` (no attributes; `--brief` shows the description).

- **`scripts/jlcparts.py`**: offline [jlcparts](https://yaqwsx.github.io/jlcparts/) snapshot, for a whole BOM. `status`; `update --yes` (rule **Large downloads only with permission**).
- **`scripts/jlcsearch.py`**: [jlcsearch](https://jlcsearch.tscircuit.com), only if `jlcpcb.py` is broken (tell the user). `search` returns almost no Basic parts: use `list <category>` (`resistors`, `capacitors`, `ldos`, `diodes`, `mosfets`…; still misses some) or `detail`. `list` values are numbers in base units (`resistance=10000`, `capacitance=1e-7`); `10k` and unknown filters are silently wrong. No manufacturer, 1-pc price only, Basic stock `null`: report "no data".

## Workflow

1. Clarify parameters, package, quantity.
2. A value outside the E-series (resistors E24/E96, C and L E6/E12, e.g. 25 Ω) means rare, costly Extended parts: also search the nearest series values (24.9 Ω, 24 Ω) and ask whether the deviation is acceptable. Basic covers only part of a series: check neighbouring values.
3. Candidates with `--basic` first, then without.
4. Check the candidates against Rules → Result; choose by rule **Priority**.

### ICs

Suffixes (variant, package code, packing `R`/`T`, grade `Q1`) differ by manufacturer: read them from "Ordering Information", do not guess.

1. Exact part number, then the base (`TPS2116`: all packages and packings), then the family (`TPS211`).
2. Missing or low stock → alternatives, in order:
   1. Same part number from other manufacturers (`AMS1117-3.3`: AMS, UMW, MSKSEMI).
   2. Pin-to-pin from the family or another vendor ("Device Comparison", "Related Products").
   3. Functional: `--category` of the original + key parameters:
      ```sh
      python3 ${CLAUDE_SKILL_DIR}/scripts/jlcpcb.py --data="${CLAUDE_PLUGIN_DATA}" search --category "Power Management (PMIC) / Voltage Regulators - Linear, Low Drop Out (LDO) Regulators" --attr "Output Voltage=3.3V" --package SOT-23-5 --in-stock --brief
      ```
3. Rate each alternative by rule **Compatibility only from the datasheet**.

## Report

Candidate table, then the recommendation. Column headers in the user's language:

| LCSC | Name | Package | Part number (manufacturer) | Type | JLCPCB stock | Price per 1 pc |
|---|---|---|---|---|---|---|
| C22916 | 24.9Ω 1% 100mW | 0603 | 0603WAF249JT5E (UNI-ROYAL) | Extended | 62 425 | $0.0017 |

- Name: parameters of the found part as `--brief` prints them (`10uF X7R 25V`, `10uH 2A 50mΩ`, `600Ω@100MHz 200mA 450mΩ`, `LDO 3.3V 1A`, IC: part number).
- ICs: add a Compatibility column; the recommendation lists the IC's pin-to-pin alternatives (LCSC, stock) and flags low stock or none as a risk.
- Stock and price with the query date.
