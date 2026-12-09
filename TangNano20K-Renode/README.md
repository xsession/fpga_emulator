# Tang Nano 20K in Renode

Version 0.4.0

This Renode board overlay runs user RTL for the Sipeed **Tang Nano 20K**, GW2AR-LV18QN88C8/I7. The Renode machine contains the FPGA board object and the system-bus namespace used to name it. It has no CPU, firmware ELF, address space mapping, or soft core. Verilator executes the HDL and the board model connects logical pad signals to the fitted peripherals.

## Build and run

The tested host was Linux x86-64 with Renode 1.17.1, Verilator 5.032, GCC with C++20, GNU Make, and Python 3.9 or later. Use an x86-64 Linux guest or WSL2 for this build on a Windows host. Extract the archive and run these commands from `TangNano20K-Renode`.

```sh
python3 tang.py build
python3 tang.py test
python3 tang.py run
```

If your tools are outside PATH, set `RENODE` and `VERILATOR` or use the corresponding CLI options. The build produces `build/libtangnano20k.so`. Use `python3 tang.py run --trace` to capture a VCD during an interactive session. Unloading the model or quitting Renode flushes the waveform. Each session has a unique directory under `build/runs`; headless tests also write a Renode log there.

Run the headless device suite to test a replacement HDL design and the attached devices.

```sh
python3 tests/run.py
```

This builds a second design with the regular user-RTL build command, then checks the SPI device handlers and verifies the SDRAM, RGB LCD, WS2812, SD slot, and audio signals from that design in Renode.

### Replay Sipeed's published LED bitstream

The FPGA-only replay downloads the official `blink_led.fs`, checks its checksum, and derives an executable model from its configuration frames. The original source is built as an independent reference. See [FIRMWARE-REPLAY.md](FIRMWARE-REPLAY.md) for the example and the measured LED transitions.

### Try it in the Monitor

```text
peripherals
sysbus.fpga SetButton 1 true
sysbus.fpga DrivePin 42 1
sysbus.fpga SendUart "Tang20K"
emulation RunFor "0.002"
sysbus.fpga GetLeds
sysbus.fpga ReadPin 48
sysbus.fpga ReadUartHex
```

The example mirrors S1/S2 onto LED0/LED1, runs an LED from the 27 MHz counter, echoes UART bytes, and reflects external pin 42 onto pin 48 and LED5. It reads four bytes from SPI flash on reset. Load an image beginning with ASCII `TANG` before advancing time to light the flash-match LED. The headless test builds this input automatically.

`GetLeds` returns a bit mask with bit 0 for LED0. `DrivePin N -1` releases an external driver. Drive and probe operations refer to QN88 package numbers. `PinContention` reports a sticky disagreement between an FPGA output and an external driver until reset. You can connect Renode GPIO peripherals to the board's numbered GPIO input/output endpoints. Use staged `RunFor` steps around external stimulus. Connections publish pad values at the 10 µs synchronization interval. UART, SPI, WS2812, LCD, audio, and HDL see the native pin samples within each interval.

`showAnalyzer sysbus.fpga` opens a terminal in a GUI-enabled Renode instance. To use the overlay from an existing Renode Monitor, first load `renode/setup.resc` from the extracted directory and then call `sysbus.fpga LoadModel "/absolute/path/to/libtangnano20k.so"`. A second string argument enables a VCD path. The Python launcher opens a console session and uses the same REPL and C# source. The overlay can also be loaded into a Renode source checkout without modifying the engine.

### Load your own HDL

```sh
python3 tang.py build --rtl rtl/blank.sv --output build/blank.so
python3 tang.py run --model build/blank.so
```

Replace `rtl/blank.sv` with an adapter that instantiates your top-level RTL. Pass `--rtl` once for each Verilog/SystemVerilog file, with packages before their consumers. Use `--include` and `--define` for HDL include paths and macros. The adapter module `tangnano20k_design` has the fixed ports below.

| Port | Meaning |
|---|---|
| `pads[88:1]` | Sampled pad levels, indexed by package pin |
| `drive[88:1]` | FPGA output values |
| `enable[88:1]` | Active-high output enables for the corresponding pins |
| `sim_reset` | Simulation initialization and reset request. Wire it to the design reset as needed. S1 and S2 remain ordinary user inputs. |

The platform uses portable RTL source. Provide compatible primitive models or wrappers for vendor IP and pre-process any VHDL in a compatible HDL flow before building this adapter. Each build uses an isolated Verilator workspace. The supplied `rtl/sdram32.sv` includes the package-internal SDRAM with split DQ signals. Instantiate it beside your controller and connect its DQ output, per-byte drive enables, and command pins to the adapter for your controller. SDRAM does not appear on the board headers.

## Board connections and implementation

Sipeed's 3921 schematic, rev 1.30, is the pin reference for this overlay. Shared functions retain their package pin numbers, including the LCD and TMDS overlap.

| Function | QN88 package pins | Renode model |
|---|---|---|
| Crystal oscillator | 4 | 27,000,000 RTL cycles per virtual second |
| Auxiliary clocks | 10, 11, 13 | `SetAuxClock pin hz` sets independent digital sources from 0 to 27 MHz |
| Buttons S1, S2 | 88, 87 | Active-high stimulus via `SetButton button pressed` |
| LED0–LED5 | 15–20 | Active-low outputs via `GetLeds` |
| WS2812 | 79 | Digital GRB decoding. `GetRgb` returns packed RGB after a complete word and latch gap. |
| BL616 UART | 69 FPGA TX, 70 FPGA RX | 115200 baud, 8N1, full duplex. Renode UART analyzer support. |
| External NOR | 59 SCK, 60 CS#, 61 DI, 62 DO, 57 WP#, 63 HOLD# | 8 MiB single-bit SPI mode 0. Load/export raw media with `LoadFlash` and `SaveFlash`. |
| microSD | 81 DAT3/CS#, 82 CMD/MOSI, 83 SCK, 84 DAT0/MISO, 80 DAT2, 85 DAT1 | Raw read-only SDHC image in SPI mode. `MountSd` and `EjectSd`. |
| RGB LCD | 77 PCLK, 26 VS, 25 HS, 48 DE, 49 BL, 42–27 RGB565 | DE-qualified RGB565 sink. `ConfigureLcd width height vsyncHigh` and `SaveLcd path.ppm`. |
| HDMI / DVI | 33/34 clock pair, 35–40 data pairs, 52/53 DDC | Pad-level visibility and VCD. Shared display pads follow the loaded RTL. |
| Audio | 54 DATA, 55 WS, 56 BCLK, 51 amplifier enable | Digital Philips I²S capture of the first 16 bits of each channel. `ConfigureAudio rate` and `SaveAudio path.wav`. |
| SDRAM | Internal to FPGA package | 8 MiB, 4 banks × 2,048 rows × 256 32-bit words. Supports CL2/3, sequential bursts of 1/2/4/8, masks, and precharge. |
| BL616 host SPI, JTAG | 13/75/76/86 and 5–9 | Digital pad access for integration. |

The SPI NOR uses a generic 64-Mbit JEDEC profile (`EF 40 17`). Commands include identification, status, read, fast read, write enable/disable, page program, and 4 KiB sector erase. Programming and erase complete at transaction end. Flash data survives an RTL reset. SD implements the SPI-mode initialization and single 512-byte block reads; it returns a CRC16 for each read block. The board reset clears the virtual UART state and the peripheral session, while preserving flash data, loaded media, and external switch settings. Use a fresh Renode machine or unload and reload for a new HDL instance.

### Validation limits

The board represents source RTL, supported decoded configurations, digital connections, and selected device protocols. Programming through USB/JTAG, configuring the MS5351 over the BL616, QSPI commands, native SDIO, HDMI decoding, electrical I/O behavior, and routed timing need separate models or the physical board. The SDRAM model is functional, with a single active burst. Refresh timing and setup/hold checks are outside the functional SDRAM model. Video and audio capture test the connector streams. Physical board correlation and Windows-native builds remain unverified.

## JTAG discovery and fabric mapping

See [FPGA-MAPPING.md](FPGA-MAPPING.md) for JTAG SAMPLE, the device catalogs, controlled LUT and flip-flop experiments, routing fuse audits, and how to compile a supported decoded configuration into a Renode FPGA model.

## References

- Board features and package. [Sipeed Tang Nano 20K](https://en.wiki.sipeed.com/hardware/en/tang/tang-nano-20k/nano-20k.html)
- Board connections. [Sipeed 3921 schematic](https://dl.sipeed.com/fileList/TANG/Nano_20K/2_Schematic/Tang_Nano_20K_3921_Schematics.pdf)
- Internal SDRAM signal widths. [LiteX Tang Nano 20K platform](https://github.com/litex-hub/litex-boards/blob/master/litex_boards/platforms/sipeed_tang_nano_20k.py)
- Renode HDL and UART context. [Renode HDL co-simulation](https://renode.readthedocs.io/en/latest/advanced/co-simulating-with-an-hdl-simulator.html)
