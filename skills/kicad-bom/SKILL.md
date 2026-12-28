---
name: kicad-bom
description: Works on the bill of materials of a KiCad project and chooses electronic components - checks stock, price, lifecycle and part numbers of every BOM line at JLCPCB/LCSC and DigiKey for a batch, fills mpn and supplier numbers into the schematic, finds parts by parameters and alternatives, also without a project. Use to check a BOM ("can we order 50 boards", "what is out of stock", "what does the BOM cost", "fill in the part numbers"), when a part must be found or chosen ("need a 25 ohm resistor", "pick a 10uF 25V capacitor", "what can replace AMS1117"), or to check stock, price or Basic/Extended type of an LCSC part number.
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/shared/*)
---

# KiCad BOM

Two tasks: the BOM of a project (check it, fill its part numbers) and the choice of a part. Sources: JLCPCB/LCSC, locally or online, and DigiKey (stock, price, lifecycle of a known part number). Symbols and footprints for the chosen part: kicad-symbol, kicad-footprint. BOM file for the order: kicad-cli.

## Terms

- **BOM line**: parts with the same numbers, value and footprint; DNP and excluded parts are left out.
- **Basic**: always loaded on JLCPCB machines, no loading fee.
- **Preferred Extended**: Extended with no loading fee in Economic assembly.
- **Extended**: loading fee per unique part (current fee on jlcpcb.com).

## Rules

### Actions

1. **No bulk requests**: the jlcpcb.com API is undocumented; send only the requests the task needs. `bom.py` asks once per part and keeps the answer for 6 hours; `--fresh` asks again, only for the last check right before an order.
2. **Local database**: `local.py update --yes` downloads ~220 MB (~0.5 GB on disk after). The first time ask; that permission covers later updates: no question, say so in the report.
3. **Assume, then say so**: a parameter the user left out gets the usual value (resistor 1 %, capacitor X7R/X5R with voltage margin, the project's package size, else 0603), stated in the report. Ask only when the answer changes which part is right and nothing in the request or the project tells it (rail voltage, load current), all in one message.
4. **Schematic fields only on request**: `fill` and `set` print the plan; `--write` when the user asked for that change. The script exits 4 while the schematic is open in KiCad: ask the user to save and close it.
5. **A filled field is the designer's**: `fill` never changes it. A number that contradicts the `mpn` is a finding for the user, not something to correct silently: either one can be the wrong one.

### Result

6. **Stock at the supplier that will be used**, in the needed quantity. Assembly at JLCPCB: JLCPCB stock; LCSC is another warehouse, ignore it.
7. **Parameters with margin**: voltage, power, current, tolerance match the request with margin.
8. **Connectors: same function**, not just the series name: `detail` params `Number of Contacts`, `Protocol Standard`, `Mounting Type` (USB-C: 6P is power only, 16P USB 2.0, 24P USB 3.x; straddle/mid-mount fits one board thickness). Confirmed with the datasheet before recommending.
9. **Priority**:
   1. Assembly at JLCPCB: Basic → Preferred Extended → Extended. Another assembler: skip this.
   2. Within a type: known manufacturer, larger stock, lower price.
   3. Across types prefer: second sources and pin-to-pin alternatives in JLCPCB stock, leaded SMD over leadless, parts already used in the project or product line (fewer BOM lines).
10. **Compatibility only from the datasheet**: every alternative you know of is verified by search; its compatibility is **full** (other packing), **other package**, **pin-to-pin** (other IC, same package and pinout) or **functional** (schematic change), read from the datasheet; not checked: "check the datasheet".

## Tools

Commands below are short: `x.py …` stands for `python3 ${CLAUDE_SKILL_DIR}/scripts/x.py --data="${CLAUDE_PLUGIN_DATA}" …`. Always run the full form: permissions and the data dir depend on it.

In `${CLAUDE_PLUGIN_ROOT}/shared/` instead of this skill's `scripts/`: `datasheet.py`, `digikey.py`.

### Local or online

| Task | Source |
|---|---|
| Find candidates by parameters, compare many variants, several limits at once | `local.py` |
| Whole BOM while designing, large BOMs, no network | `bom.py --source local` |
| Final check of the chosen parts, BOM right before an order | online: `jlcpcb.py detail`, `bom.py check --fresh` |
| Part just added to the catalog, or not found locally; datasheet link | online: `jlcpcb.py` |

Local answers take under a second and send no requests, but stock and price are days old (`stock_date`): never call a part available for an order on local data alone. No database (`local.py status`): ask once (rule **Local database**), meanwhile work online.

### `scripts/bom.py`: BOM of a project

PATH: `.kicad_pro`, `.kicad_sch` or the project folder. Works on any project: common field names (`MPN`, `Manufacturer Part Number`, `LCSC Part #`…) are recognised and printed; another name: `--field mpn="<name>"`.

```sh
# Lines with findings: missing or contradicting numbers, footprint for another case, too little stock, not Active; totals per supplier. --all, --csv <file>
bom.py check hardware --qty 10 [--source local | jlcpcb,digikey] [--fresh]
# Empty mpn from the supplier number, empty supplier number from the mpn (exact match only)
bom.py fill hardware [--source local | jlcpcb,digikey] [--write]
# Chosen part into the schematic
bom.py set hardware R1,R2 mpn=0402WGF1002TCE lcsc=C25744 [--write]
```

Exit codes: 0 no findings, 1 findings or nothing to fill, 2 error (no network, no database, no kicad-cli: not a finding), 4 open in KiCad. Needs kicad-cli. Network: jlcpcb.com, api.digikey.com (`--source digikey`, with the user's key: without it exit 2, continue with JLCPCB).

> [!WARNING]
> - Test pads, mounting holes, fiducials, net ties and solder jumpers without a number are left out and listed; with a number they are checked.
> - `set` warns when `lcsc` and `mpn` name different parts (`WARN: … two different parts`), also before `--write`: settle it with the user first.
> - About a second per line on the first run: over ~80 lines (proposal) run it in the background.
> - `footprint is SOT-23-6, the part comes in SOT-666-6`: one of the two is wrong, ask which. Compared are chip sizes, SOT, SOD and TO at JLCPCB; no finding says nothing about QFN, SOP or modules.
> - The same part on several lines: stock and price break are checked for the sum.
> - `NOTE: … repeated sheet`: the change reaches the other references too; tell the user.
> - Prices are for the batch quantity without attrition and shipping.
> - Lifecycle comes only from DigiKey; JLCPCB has none.

### `scripts/local.py`: local catalog

```sh
local.py status   # exists, stock_age_days; over 7 (proposal): update
local.py update --yes   # about 2 minutes: in the background
# Limits compare numbers: 25V also finds 35V and 50V. Words are looked up in number, description, maker, category
local.py search --attr Capacitance=10uF --min "Rated Voltage=25V" --package 0805 --in-stock --brief
local.py search ldo --attr "Output Voltage=3.3V" --min "Output Current=500mA" --in-stock --brief
# Parameter names of a category; with a name: its values
local.py values --category "power inductor" [ "Rated Current" ]
local.py detail C25744 --brief
```

Exit codes: 0 done, 1 nothing found (`detail`), 2 error or no database. Network only in `update`: yaqwsx.github.io (parameters), bouni.github.io (stock, price, type).

> [!WARNING]
> - Parameter names differ from the live catalog: `Rated Voltage`, `Rated Current`, `DC Resistance`, `Power`; the live names in the table below are understood too, others: `values`.
> - About a quarter of the parts, mostly new ones, have no parameters (chip resistors, ceramic capacitors and inductors get the main ones from the description). Few or no hits by parameters: search by words, or online.
> - `--package` is the catalog's exact name: `SMD,7x6.6mm`; unsure: search without it.

### `scripts/jlcpcb.py`: online catalog

If it fails (the API is undocumented): continue with `local.py`, tell the user. Exit codes: 0 done, 1 nothing found (`detail`), 2 network, API or wrong input. Flags: `--help`. Start with `--brief`; without it, full JSON (`params`, price breaks, `category`, `datasheet`).

```sh
# Passives: --attr exact (repeat a name for OR), --min/--max limits
jlcpcb.py search --attr Resistance=24.9Ω --package 0603 --in-stock --brief
jlcpcb.py search --attr Capacitance=10uF --min "Voltage Rating=25V" --package 0805 --basic --brief
jlcpcb.py search --attr Inductance=10uH --min "Current Rating=2A" --max "DC Resistance(DCR)=100mΩ" --in-stock --brief
# Category names; exact value spelling for --attr/--package
jlcpcb.py categories regulators
jlcpcb.py values --category "Resistors / Chip Resistor - Surface Mount" --package 0603 --basic
jlcpcb.py values Tolerance --category "Resistors / Chip Resistor - Surface Mount" --attr Resistance=10kΩ
jlcpcb.py search "AMS1117-3.3" --in-stock --brief
jlcpcb.py detail C25744 C15850 C6186 --brief
# PDF into the data dir (path printed); read it with the PDF tool
jlcpcb.py datasheet C3235557
datasheet.py <MPN> --lcsc C3235557
```

| Class | Attributes (others: `values`) |
|---|---|
| Resistor | `Resistance`, `Tolerance`, `Power(Watts)` |
| Capacitor | `Capacitance`, `Voltage Rating`, `Temperature Coefficient` (dielectric) |
| Inductor | `Inductance`, `Current Rating`, `DC Resistance(DCR)` |
| Ferrite bead | `Impedance @ Frequency` (`600Ω@100MHz`), `Current Rating`, `DC Resistance(DCR)` |

> [!WARNING]
> - `--attr` is an exact string match: `10kΩ`, not `10k`; `100nF`, not `0.1uF`; unsure: `values`. Ratings go to `--min`/`--max`: exact `Voltage Rating=25V` misses 35 V and 50 V parts. Limits work inside one category; without `--category` the script takes the most frequent one and says so.
> - Keyword search is fuzzy: "10k 0402" also returns 0805, "25Ω" returns ferrite beads and fuses; set `--package`, check `category`. Resistor values always with `Ω`: `100` returns 10 MΩ and 1 kΩ, `1M` nothing.
> - Searching a function by words ("power mux") returns signal multiplexers: search by `--category` (Workflow, ICs).
> - `datasheet` tries the catalog's link, then LCSC's page of the part. Both failed: `datasheet.py <MPN>` (manufacturer's file by DigiKey's link, needs the user's API key: `digikey.py` says how), else give the user the link.
> - `datasheet: null`: try `detail` of a sibling part with the same package; say which part the datasheet is for.

## Workflow

### BOM of a project

1. `check` with the batch quantity (not given: 1, and say so); source by the table **Local or online**; an order today: `--fresh`. Assembler or supplier other than JLCPCB, or lifecycle asked: `--source jlcpcb,digikey`.
2. Contradicting numbers first: decide by value, package and the datasheet which one is right, show both to the user.
3. Missing numbers: `fill`; a part with neither number: choose it (below).
4. Too little stock or not `Active`: an alternative (below), the same package first.
5. Changes agreed: `fill --write`, `set --write`, then `check` again. Version and changelog: kicad-repository.

### Passives and other parts by parameters

1. Parameters, package, quantity: from the request and the project (rule **Assume, then say so**).
2. A value outside the E-series (resistors E24/E96, C and L E6/E12, e.g. 25 Ω) means rare, costly Extended parts: also search the nearest series values (24.9 Ω, 24 Ω) and put both in the table with the deviation in %: the user picks from it, no question first. Basic covers only part of a series: check neighbouring values.
3. Candidates from `local.py` if the database exists, else `jlcpcb.py`: with `--basic` first, then without. The chosen ones: `jlcpcb.py detail`.
4. Check the candidates against Rules → Result; choose by rule **Priority**.

### ICs

Suffixes (variant, package code, packing `R`/`T`, grade `Q1`) differ by manufacturer: read them from "Ordering Information", do not guess.

1. Exact part number, then the base (`TPS2116`: all packages and packings), then the family (`TPS211`).
2. Missing or low stock → alternatives, in order:
   1. Same part number from other manufacturers (`AMS1117-3.3`: AMS, UMW, MSKSEMI).
   2. Pin-to-pin from the family or another vendor ("Device Comparison", "Related Products").
   3. Functional: `--category` of the original + key parameters:
      ```sh
      jlcpcb.py search --category "Power Management (PMIC) / Voltage Regulators - Linear, Low Drop Out (LDO) Regulators" --attr "Output Voltage=3.3V" --package SOT-23-5 --in-stock --brief
      ```
3. Rate each alternative by rule **Compatibility only from the datasheet**.

## Report

BOM: what blocks the order (stock, wrong or missing numbers), cost and covered lines per supplier, loading fees, fields written; then a table of the lines that need a decision, each with a proposal.

Part choice: candidate table, then the recommendation. Column headers in the user's language:

| LCSC | Name | Package | Part number (manufacturer) | Type | JLCPCB stock | Price per 1 pc |
|---|---|---|---|---|---|---|
| C22916 | 24.9Ω 1% 100mW | 0603 | 0603WAF249JT5E (UNI-ROYAL) | Extended | 62 425 | $0.0017 |

- Name: parameters of the found part as `--brief` prints them (`10uF X7R 25V`, `10uH 2A 50mΩ`, `600Ω@100MHz 200mA 450mΩ`, `LDO 3.3V 1A`, IC: part number).
- ICs: add a Compatibility column; the recommendation lists the IC's pin-to-pin alternatives (LCSC, stock) and flags low stock or none as a risk.
- Stock and price with the query date.
