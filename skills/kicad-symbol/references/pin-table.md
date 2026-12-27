# Pin table CSV

Input of `sym.py verify`/`gen` (SKILL.md Workflow, step **Pin table**), in the official `from_csv_generator.py` format. Lines starting with `# ` are comments.

```csv
name,TPS62130RGT
reference,U
footprint,Package_DFN_QFN:VQFN-16-1EP_3x3mm_P0.5mm_EP1.68x1.68mm
footprint_filter,VQFN*1EP*3x3mm*P0.5mm*
datasheet,https://www.ti.com/lit/ds/symlink/tps62130.pdf
description,"3A step-down converter, 3-17V input, DCS-Control, VQFN-16"
keywords,buck converter step-down
,,,,
Pin,Name,Type,Side
# left: inputs, top to bottom in file order
3,PVIN,power_in,left
4,PVIN,power_in,left
2,EN,input,left
...
```

## Metadata

Ends at the first empty row (`,,,,`). Only these lowercase keys; any other (even the official template's `Footprint Filter`) stops the generator:

| Key | Content |
|---|---|
| `name` | Symbol name = Value (SKILL.md rule **Library defaults**, or the library's own rule) |
| `reference` | `U` for ICs; KLC S6.1 prefixes otherwise (`J` connector, `Q` transistor, `D` diode, `Y` crystal, `SW` switch, `K` relay, `L`, `R`, `C`, `T` transformer, `FB` ferrite) |
| `footprint` | `LIB:NAME` for a part with one package; empty for a generic symbol |
| `footprint_filter` | Space-separated globs without the library, matching `footprint`: `SOIC*3.9x4.9mm*P1.27mm*` (KLC S5.2) |
| `datasheet` | URL |
| `description` | One line: function, key ratings, package |
| `keywords` | Space-separated, without the name |
| `generator_min_aspect_ratio` | Optional minimum body width/height |

## Pin rows

Header `Pin,Name,Type,Side` (+ `Unit` for multi-unit), any column order.

| Column | Values |
|---|---|
| `Pin` | Pad number as in the FP (`1`, `A3`; EP = pin count + 1). `"4,5"` (quoted) or `4-7` for several pads. **No letter ranges**: `A1-A5` yields one wrong pin |
| `Name` | Datasheet name. Active-low `~{RESET}`. Alternates after `;`: `PA9;USART1_TX` (first is main); one symbol covers every pin function, none hidden |
| `Type` | `input`, `output`, `bidirectional`, `tri_state`, `passive`, `power_in`, `power_out`, `open_collector`, `open_emitter`, `unspecified`, `free`, `no_connect`; `space` = empty slot |
| `Side` | `left`, `right`, `top`, `bottom` |
| `Unit` | `A`, `B`, `PWR`…; ordered by name |

File order = order on the side (top→bottom, left→right). `,,space,left` leaves a gap between groups.

## Rules (KLC S4)

- **Placement:** inputs left, outputs right; matching pins (`IN+`/`OUT+`) on one line. Supplies top and ground bottom (S4.2), or on the sides when the symbol gets smaller: a small part with few signals, long supply names. One `space` row between groups, none without a reason: each adds height. Balance the columns: move a group over before one side grows long.
- **Types (S4.4):**
  - Supply inputs are `power_in`; regulator outputs that drive a net are `power_out`.
  - MCU GPIO is `bidirectional`; analog pins are `passive` unless the direction is clear.
  - An EP that must be soldered to GND is `power_in`, named as in the datasheet (`GND`/`EP`); an EP that is only thermal is `passive`.
- **Same name = stack (S4.3, SKILL.md Terms):** one type per name in the table. `no_connect` pins are never stacked.
- **NC (S4.5, S4.6):** list "NC" pins as `no_connect` (hidden, placed on the outline by `gen`: any side, no `space` rows for them) so `verify --pins` matches the package. "DNC" pins too, and mention them in the report.
- **Every pad has a pin**, except MP and NPTH. Mounting pads that must reach a net get an `MP` pin, `passive`, bottom (`Conn_01x04_MountingPin`).
- **Units (S3.8):** large parts split by port or bus; identical functions (dual op-amp) one unit each, plus a power unit for shared supplies.
- **Double inversion:** do not combine an overbar name with an inverted pin style.

## Large parts (FPGA, SoC, BGA)

- **Source**: vendors publish machine-readable pinout files; use them, not the PDF table. AMD/Xilinx: package files `<device><package>pkg.txt` (verified: `https://www.xilinx.com/support/packagefiles/z7packages/xc7z020clg400pkg.txt`); Lattice, Intel/Altera, Microchip publish CSV or TXT pinouts on the device page (unverified). Record the file name and date.
- **Convert with a script** in a scratch directory, never by hand; check every pad appears exactly once.
- **Units**: one per I/O bank (I/O and its `VCCO`), one for configuration/JTAG, one for core power and ground, as the official FPGA symbols do (`sym.py show FPGA_Xilinx_Artix7:XC7A35T-CSG324`). Split a long bank over the left and right sides, keeping differential pairs (`_P`/`_N`) together.

## Reading the datasheet

1. One symbol per pinout; a different pinout needs another (or derived) symbol.
2. Cross-check the pin-function table against the pinout drawing. `-` or an empty cell: no such pin in that package.
3. Keep the datasheet's spelling; drop footnote marks (`VDD(1)`, `RESET*`).
