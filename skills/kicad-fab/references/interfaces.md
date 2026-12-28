# Interface targets

Target impedance and length rules of the interfaces that have a net class in the team's projects. For SKILL.md Workflow, step **Impedances**, and for the interface question of a new project.

## Rules

1. **The device decides**: a value in the datasheet or layout guide of this controller, PHY or connector goes before this table, because vendors differ (PCIe: 85, 95 or 100 ohm). Name the source in `docs/impedance.md`.
2. **Starting points, not a guarantee**: above about 1 GHz clock the design needs a simulation; say so in the report.
3. **Not in the table**: search the datasheet, then the standard. Do not guess.

## Impedance

Bold: the values `create.py` of kicad-project uses.

| Net class | Pair, ohm | Single line, ohm | Source |
|---|---|---|---|
| USB: 2.0 | **90** ±15 % | 50 ±15 % (TI: 45 ±10 %) | [1], [2] |
| USB: 3.x SuperSpeed | **90** ±7 ohm | 50 ±15 % | [1], [2] |
| ETH: 10/100/1000Base-T, PHY to magnetics to connector | **95** ±15 % | 55 ±10 % | [1], after Intel 82579; another PHY can ask for 100 |
| PCIE | **85** ±15 % | 50 ±15 % | [1], after Intel; TI: 100 ±10 % or 95 ±5 %, by device [2] |
| HDMI (TMDS) | **100** ±15 %, TI boards ±10 % | | [3], [2] |
| MIPI: CSI-2, DSI (D-PHY) | **100** ±15 % | 50 | [2]; Toradex for DSI: 90 ±15 % [6] |
| CAN | **120** | | [4], for the cable: see Notes |
| RS485: RS-485, RS-422 | **120** | | [7], for the cable: see Notes |
| SDMMC | | 50 ±10 % | [5] |
| QSPI, Octo-SPI | | 50 ±10 % | [5] |
| RGB: parallel display (`RGB_*`, `LCD_*`) | | 50 ±15 % | [6] |
| RF, antenna feed (no class) | | **50** | common value; the module's or antenna's datasheet |

No target: ADC/DAC, I2C, RCC, RS232, SPI, SWD, SYS, UART. Their classes serve clearance, width and colour. Fast SPI (tens of MHz over more than a few cm): treat as QSPI (proposal).

Single lines: `fabsetup.py set-profile <project> SDMMC --target 50 --single`.

## Length and spacing

`h`: distance to the reference plane. Empty: no value in the sources.

| Interface | Skew inside the pair | Between pairs or lines | Longest | Spacing to other signals |
|---|---|---|---|---|
| USB 2.0 | 1.25 mm | | 150 mm, device to connector | 6 h |
| USB 3.x | 0.125 mm | not needed | 150 mm, device to connector | 10 h |
| ETH | 0.25 mm per segment, 0.75 mm in total | | 75 mm PHY to magnetics, 25 mm on to the connector | 6 h |
| PCIE | 0.125 mm | not needed | 300 mm device to connector, 90 mm on an add-in card | 0.5 mm |
| HDMI | 0.125 mm | 888 ps at 225 MHz clock (transmitter) | 100 mm | 0.75 mm; 1.25 mm to clocks |
| CSI-2, D-PHY | UI/50 | 0.1 UI: 40 ps, about 6 mm, at UI 400 ps | 250 mm | 0.75 mm; 1.25 mm to clocks |
| DSI, D-PHY [6] | 0.15 mm | 1.5 mm, clock to data | 200 mm | |
| SDMMC | | 10 mm, clock and command to data | 120 mm, longer: termination | |
| QSPI | | 10 mm in the data group | 120 mm, longer: termination | clock: 3 track widths |
| RGB [6] | | 15 mm, data to clock; more at low resolution | 100 mm with the flex cable; 50 mm to a converter on the board | |

Vias per line, at most: PCIe 2 [1] (TI AM57xx: 0), USB 2.0 4, USB 3.x 2, CSI-2 2, HDMI 0 [2]. AC coupling capacitors of PCIe and USB 3.x: 0402 or smaller [1].

## Notes

- **CSI-2 pairs are loosely coupled**: in low-power mode each line works alone, so 50 ohm per line counts too [2]. `set-profile` takes the smallest gap, a tight pair of thin tracks: it meets 100 ohm, not 50 (JLC04161H-7628: 62 ohm per line). For a camera or display: `z --width` for the single line, `z --target 100 --diff --width <that width>` for the gap; tell the user the compromise between the two.
- **CAN**: 120 ohm belongs to the cable and the terminators. On the board the pair is short; symmetry and a short branch (0.3 m at 1 Mbit/s, all of it [4]) matter more. 120 ohm not reachable: keep the pair, name its value in the report.
- **RS-485, RS-422**: as CAN, 120 ohm is the cable and its terminators [7]; short pair and short branch on the board.

## Sources

Checked 2026-12-27.

- [1] S. Tyutyukov, "Practical recommendations for PCB design" (in Russian), version F.1.3, 2018–2019, appendix Г, pages 141–143
- [2] TI [SPRAAR7J](https://www.ti.com/lit/an/spraar7j/spraar7j.pdf), High-Speed Interface Layout Guidelines, appendix A: values per device family
- [3] TI [HDMI Design Guide](https://e2e.ti.com/cfs-file/__key/telligent-evolution-components-attachments/00-138-01-00-00-10-65-80/Texas-Instruments-HDMI-Design-Guide.pdf), 2007
- [4] TI [SLLA270](https://www.ti.com/lit/an/slla270/slla270.pdf), CAN Physical Layer Requirements
- [5] ST [AN5711](https://www.st.com/resource/en/application_note/an5711-getting-started-with-stm32h5-mcu-hardware-development-stmicroelectronics.pdf) Rev 5, section 9.4: STM32H5; other controllers may differ
- [6] Toradex [Layout Design Guide](https://docs.toradex.com/102492-layout-design-guide.pdf), tables 10 and 17
- [7] TI [SLLA272](https://www.ti.com/lit/an/slla272d/slla272d.pdf), The RS-485 Design Guide, sections 5 and 6
