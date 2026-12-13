# FPGA emulation pilot for Renode

Run Tang Nano 20K, Papilio Pro and Papilio Duo designs through the same FPGA-only Renode machine. The runner imports the Tang LUT and register probes from Gowin `.fs` files and the Mandelbrot capture logic and palettes from a Spartan-6 `.bit` file. Other cases supply RTL or recovered HDL. [Architecture and device coverage](ARCHITECTURE.md)

## Run the cases

The tested host was Linux x86-64 with Renode 1.17.1, Verilator 5.032, Python 3.12.16, GNU Make and G++ 14.2.0. The native scheduler uses the unsigned 128-bit integer type provided by GCC and Clang. Use a build directory with a space-free path for the Verilator makefiles. From the extracted directory, run the following command with the tools on PATH.

```sh
python3 run.py
```

To run just one design or choose your executables, use the following form. A normal Verilator installation sets the location of its runtime. For an unpacked toolchain you can supply its standard `VERILATOR_ROOT` environment variable.

```sh
python3 run.py --case tang-blink --renode /opt/renode/renode --verilator /opt/verilator/bin/verilator
```

Each invocation creates a separate `build/run-*/` directory with a compiler log, a native library, a Renode script and log, and machine-readable checks. Each sample checks the Renode timestamp, both rising-edge counters, the entire output-enable mask, and the levels of driven lanes. The `mandelbrot-video` case additionally captures 663,168 raster samples at 25 ns intervals and compares them with the untouched upstream VHDL reference. `--out` sets the parent directory. A missing sample, a mismatch, or a failed build or simulator run returns a nonzero exit code.

## Run a configuration image

The Tang example below uses the baseline LUT at a second physical placement. Its expectation file checks the raw pad level for all 16 input values. The default `tang-lut` case checks the four-bit holdout change at the fixed placement. Both use the same pin wrapper. The importer recognizes images from the two included calibration campaigns, verifies the routed input and output connections, then reads the 16 physical fuses for the selected site.

```sh
python3 run.py --case tang-lut \
  --image ../TangNano20K-Renode/mapping-evidence/lut-sweep/baseline.fs \
  --vectors cases/tang-lut/baseline.csv
python3 run.py --case mandelbrot-video \
  --image cases/mandelbrot-video/upstream/mandlebrottop.bit
```

For the Papilio Duo case, the runner checks the raw image identity against its routing map, unpacks all 32 block RAMs and writes the selected memory contents and capture HDL into the run directory. Each 18-bit word preserves its two parity bits. The importer needs the matching map for this XC6SLX9 design. `result.json` records the input image, map and generated-file hashes. A failed trace comparison records the first differing timestamp, pin value and output-enable mask.

### Tang flip-flop and input pulls

The `tang-ff` case reads five register and pad settings from the input image. The importer verifies the fixed circuit from the QN88 input buffers through the data pass-through LUT and flip-flop to pin 15. Pin 42 supplies the external test clock. Pin 48 can be driven high, driven low, or released. A released pad resolves to the configured pull level. With the pull disabled its value is unknown. A register capture propagates that distinction. The Q output buffer remains enabled through startup and floating-data tests.

```sh
python3 run.py --case tang-ff
python3 tools/tang_ff_campaign.py --simulate
```

The second command checks all 12 configurations with 86 pin observations each. The fixture replays a recorded structural simulation and then exercises release, pulls, control priority and clock enable. The default `holdout.fs` configures a falling-edge register with asynchronous preset and a pull-up. Digital pad settling is instantaneous in this model. Matching local placement and routing data are required for new designs.

| Monitor bits | Meaning |
|---|---|
| Input 0, 1, 2, 3 | External clock, data, dedicated control and clock enable on QN88 pins 42, 48, 87 and 88 |
| Input 4 | Drive pin 48 when high, release it when low |
| Output 0, 1 | Pin 15 Q value and resolved data-pad value, each masked until known |
| Output 2, 3, 4 | Data known, Q known and Q output buffer enabled |

## Lattice, Artix-7 and Arria 10

Seven cases share one probe design, `hdl/family_probe.v`: a counter with a carry chain, a rotating pattern, an output multiplexer and a parity tree. Two more use `hdl/family_ram.v`, a 256-word memory. `tools/family_probe.py` holds a reference model written from the design description and generates each case's vectors from its clock frequency.

| Case | Input | How it becomes a model |
|---|---|---|
| `ice40-probe`, `ice40-ram` | iCE40 HX1K `.bin` | `iceunpack`, then `icebox_vlog` writes the LUTs, registers, carry cells and routes as Verilog. Block RAM runs on the Yosys `SB_RAM40_4K` model. |
| `ecp5-probe` | ECP5 LFE5U-25F `.bit` | `ecpunpack`, then `lattice/trellis.py` joins the programmed arcs with the fixed connections and default settings of every tile in the Trellis database, follows each output pad back to its sources and writes the reached slices as Verilog. |
| `artix7-probe`, `spartan6-probe` | Netlist of 7-series or Spartan-6 primitives | Each primitive runs on the Yosys Xilinx simulation library. |
| `spartan6-chaser-image` | Spartan-6 XC6SLX9 `.bit` made by ISE | `xilinx/spartan6.py` lays the frames out on the device grid of the Project Combine database, decodes every routing multiplexer and cell setting, follows wires across cells and the clock spine, and writes the logic that the named pads depend on. Pin names come from a UCF file. |
| `artix7-harness` | Artix-7 XC7A35T `.bit` made by Vivado | `xilinx/xray.py` splits the image into frames, names the set bits with the Project X-Ray database, joins programmed and fixed connections across tiles and writes the slices reached from the output pads as Verilog. |
| `artix7-routed`, `spartan7-routed` | XC7A35T and XC7S50 `.bit` of the probe design, placed and routed by nextpnr-xilinx | The same reader; the Spartan-7 case uses the Spartan-7 part of the database. |
| `zynq7-selftest` | XC7Z010 `.bit` of the UART self-test (`hdl/uart_selftest.v`: block RAM, LUT RAM, a DSP48E1, carry chains), placed and routed by nextpnr-xilinx | The same reader with the `zynq7` part of the database: the programmable logic of a Zynq-7000 only. The decoded image answers 64 bytes as the source does in simulation and meets its 125 MHz clock on the slow figures (6.0 ns). Not loaded into a device. |
| `artix7-regfile` | XC7A35T `.bit` of `hdl/family_ram.v` built as 1,024 registers | The same reader. |
| `artix7-bram`, `artix7-bram-shapes` | XC7A35T `.bit` with a `RAMB18E1` primitive, and with five memories inferred from arrays | The same reader. Each 18 Kbit half of a block RAM tile becomes an instance of `xc7_ramb18` in `xilinx/xc7_blocks.v`, with its widths, write modes, output registers and content read from the image. |
| `artix7-lutram` | XC7A35T `.bit` with distributed RAM and shift registers | The same reader. A SLICEM LUT in RAM or shift mode becomes a 64-bit register that the LUT reads. |
| `artix7-tristate`, `artix7-ddr` | XC7A35T `.bit` with released and bidirectional pads, and with `ODDR` and `IDDR` | The same reader. A pad that can be released gets an `__oe` port; a pad that is also read gets an `__out` port beside its own name. |
| `artix7-dsp` | XC7A35T `.bit` with two cascaded `DSP48E1` | The same reader, with `xc7_dsp48e1` from `xilinx/xc7_blocks.v`. |
| `artix7-pll` | XC7A35T `.bit` with a `PLLE2_ADV` | The same reader. The report lists multiplier, dividers and phase of every output. |
| `artix7-latches`, `spartan7-falling-edge` | Transparent latches, and registers on the falling edge | The same reader. A latch becomes `always_latch`. |
| `artix7-clock-gates`, `artix7-clock-divider` | `BUFGMUX`, `BUFGCE`, `BUFGCTRL`, and `BUFR` with a divider | The same reader, with `xc7_bufgctrl` and `xc7_bufr` from `xilinx/xc7_blocks.v`. |
| `artix7-bram-thin` | Block RAM one bit wide, over one and over two halves | The same reader. |
| `artix7-dsp-lanes` | `DSP48E1` as two and four adders, with carry outputs, pattern detector and A/B cascades | The same reader. |
| `artix7-serdes` | `OSERDESE2` and `ISERDESE2` at double and single data rate | The same reader, with `xc7_oserdes` and `xc7_iserdes`. |
| `spartan7-differential` | LVDS pads in and out, with `IDELAYE2` | The same reader. The design gets one port for each pair. |
| `artix7-100t-selftest`, `spartan7-50-selftest` | XC7A100T-2FGG484 and XC7S50-2CSGA324 `.bit` of the UART self-test | The same reader. The whole design answers over its serial pins. |
| `artix7-100t-riscv`, `spartan7-50-riscv` | XC7A100T-2FGG484 and XC7S50-2CSGA324 `.bit` of a microcontroller in the FPGA: `hdl/riscv_soc.v` with a PicoRV32 processor (RV32IM), 8 KB of block RAM that holds its firmware, a UART and LEDs | The same reader. The processor runs `firmware/selftest.c` out of the decoded block RAM and its replies match the source. |
| `spartan7-toggle` | XC7S50 `.bit` made by `tools/xc7_patch.py` | The same reader. The tool writes a tiny design straight from the database, for parts where no place-and-route tool is at hand. |
| `arria10-probe` | Netlist of Arria 10 atoms | `twentynm_lcell_comb`, `dffeas`, pad and clock buffers run on `intel/twentynm_cells.v`. |

```sh
python3 run.py --case ice40-probe --image my_design.bin
python3 run.py --case ecp5-probe --image my_design.bit
python3 run.py --case arria10-probe --library /opt/quartus/eda/sim_lib/twentynm_atoms.v
XRAY_DB=/path/to/prjxray-db python3 run.py --case artix7-harness --image my_design.bit
PRJCOMBINE_SPARTAN6=/path/to/spartan6.txt python3 run.py --case spartan6-chaser-image --image my_design.bit
```

`XRAY_DB` may list several database roots, separated like `PATH`; each family is taken from the first root that holds its directory (`artix7`, `spartan7`, `zynq7`). The Zynq-7000 devices in the table of the reader are the 7007S, 7010, 7015, 7020, 7030, 7035, 7045 and 7100; only a 7010 image was run.

`tools/soft_mcu.py` compiles C for that processor and puts it into the block RAM (`RISCV_GCC` names the compiler; `firmware/monitor.c` is a small command line over the UART). With `--part` it also builds the bitstream:

```bash
python3 tools/soft_mcu.py firmware/monitor.c -o build --part xc7a100tfgg484-2 --div 868
```

The 7-series reader needs a checkout of the [Project X-Ray database](https://github.com/f4pga/prjxray-db) (CC0; the `artix7` and `spartan7` directories are enough, about 250 MB). The case names the exact part, for example `xc7a35tcsg324-1`; XC7A35T, XC7A50T, XC7A100T, XC7A200T and XC7S50 are described there. Images may be packed with gzip. Images written with compression are read; encrypted ones are refused.

`tools/xc7_flow.py` makes such images from Verilog with open tools: Yosys, nextpnr-xilinx, `fasm2frames` and `xc7frames2bit`. `OPENXC7` points at an unpacked openXC7 package, `XRAY_DB` at the database:

```bash
python3 tools/xc7_flow.py top.v --top top --part xc7a100tfgg484-2 --xdc pins.xdc -o build
python3 tools/xc7_flow.py top.v --top top --part xc7s50csga324-2 --xdc pins.xdc -o build
```

What the 7-series reader does not model stops the import with the name of the cell: FIFO18E1 and FIFO36E1, block RAM with error correction or as 64K x 1, the XADC, ICAP, BSCAN, DNA and the internal configuration clock, DSP auto-reset on a pattern and `MULTSIGNOUT`, ISERDES in memory mode, gigabit transceivers, and fractional dividers where the reader has to make the clock itself. Input delay lines count their taps but add no delay; the report says so.

The Spartan-6 reader needs one file of [Project Combine](https://github.com/prjunnamed/prjcombine), `databases/spartan6.txt` (0BSD, 2 MB); it was written against commit `234343d2` (SHA-256 `013c6f0d…8e46d9`, the value in `xilinx/spartan6.py`). The case names device and package, for example `xc6slx9-tqg144`, and a UCF file with `NET name LOC="pin"` lines names the pads. A later write of single frames in the image is applied on top of the first.

The Virtex-II reader (`xilinx/virtex2.py`, frontend `virtex2-combine`) needs `databases/virtex2.txt` of the same project and commit (0BSD, 3.7 MB; the project has since moved to Codeberg). Set `PRJCOMBINE` to the directory that holds it. The file describes every Virtex-II, Virtex-II Pro and Virtex-II Pro X device, 30 in all; only XC2VP30 images were read. The case names device and package, for example `xc2vp30-ff896`, with a UCF file for the pads. Compressed images (repeated frames) are followed; encrypted ones are refused.

The Virtex-4 reader (`xilinx/virtex4.py`, frontend `virtex4-combine`) needs `databases/virtex4.txt` from the same directory (5.5 MB). It lays out the LX and SX devices; the FX devices, which have PowerPC blocks and transceivers, are refused. That file has no identification codes, so the reader carries the table of the configuration guide (UG071); only the XC4VLX25 code was seen in an image. The case names device and package, for example `xc4vlx25-ff668`. Only the pads named in the UCF file are traced, so a large design can be read one output at a time. Compressed and encrypted images are refused.

For your own design, copy a case directory, replace the image or netlist and the pin file, and adapt `top.sv` and the vectors. The pin file (`.pcf`, `.lpf` or `.xdc`) only names the pads; the logic comes from the image.

### What was checked

- The iCE40 and ECP5 importers each pass on three placements of the probe (nextpnr seeds 1, 7 and 23). Flipping one LUT bit in the ECP5 image made the run diverge at 2,538 ns.
- The ECP5 report lists set bits the database does not name. The probe has 11, in pad tiles and one clock spine tile.
- The Vivado-made Arty A7 harness image (5,408 frames) is read with every set bit explained by a database feature. Its eight LED pads trace back through long lines to constant LUTs, and its one register traces to the clock pad through the BUFG and BUFH sites. The harness region is empty, so this checks frames, pads and routing, not logic.
- The probe was placed and routed with nextpnr-xilinx (openXC7 package `upstream-2026-12-07`) on the XC7A35T and the XC7S50 with seeds 1, 7 and 23. Each of the six decoded designs matched the source RTL in simulation over 2,000 clock cycles with resets and selector changes. The features the reader extracts equal the FASM file nextpnr wrote.
- The register-file design (1,028 registers, 653 LUTs) matched its RTL over 6,000 cycles of random reads and writes. A design with twelve F7 and one F8 multiplexer matched on three placements.
- Seven designs with hard blocks (`hdl/xc7_block_designs.v`) were placed and routed for the XC7A35T. `tools/xc7_block_cases.py --check 20000` decodes each image and compares it with its reference in Icarus Verilog over 20,000 cycles of random inputs; all match, with no unexplained bits and no input assumed high. The references are the source RTL for the inferred memories, LUT RAM and shift registers, the Yosys simulation library for `DSP48E1` and `SRLC32E`, and hand-written models for the block RAM primitive, `ODDR`, `IDDR` and the PLL (`hdl/xc7_block_refs.v`). The block RAM primitive's reference is the reader's own model with the primitive's settings, so that case checks the decoding, while the five inferred shapes check the model against RTL.
- What the block designs cover: block RAM in true and simple dual port, widths 4, 9, 18 and 36, read-first, write-first and no-change, output register, byte enables, both resets, RAMB36 as two halves; RAM32M, RAM64M, RAM128X1D, RAM256X1S, SRL16E, SRLC32E and the MC31 chain; `DSP48E1` with pre-adder, two-stage input registers, run-time OPMODE, ALUMODE and INMODE, P feedback and the PCIN cascade; `ODDR` and `IDDR` in all three edge modes with clock enables.
- Eight more designs cover latches, falling-edge registers, clock switches, the regional divider, one-bit block RAM, split DSP adders, serialisers and differential pads. These and the seven above were also built for the XC7A100T-2FGG484 and the XC7S50-2CSGA324 and compared over 8,000 cycles, with no difference. The Spartan-7 tables of the database lack a few names, among them one-bit ports of a 36 Kbit block RAM; the reader takes those from the Artix-7 tables, whose tiles are the same. Two designs exist for the XC7A100T only: nextpnr-xilinx finds no place for a `BUFR` on the XC7S50, and the latches are tied to sites of the larger device.
- nextpnr-xilinx cannot place latches, so `tools/xc7_block_cases.py` turns four registers into latches in the FASM text before it makes the image. It also leaves the enable input of a `BUFHCE` tied high; the reader follows that input, but no image has tested it.
- `tests/test_xc7_models.py` holds the clock and serialiser models against UG471 and UG472 on their own, because the cases use the same models on both sides. It found that the clock switch could leave a pause of 0.1 ns; the model now waits for the new clock to go low once, as the guide describes.
- No board with an XC7A100T or XC7S50 was tried.
- PLL and MMCM settings were read back from three images: multiplier 8 with dividers 8, 16, 4 at 90 degrees; MMCM multiplier 10 with dividers 10, 40 and an odd 5 at 180 degrees. With the timed model in Icarus Verilog the decoded designs counted 100, 50 and 200 MHz from a 100 MHz input, and 100, 25 and 200 MHz, with the shifted clocks a quarter and a half period late.
- The block work found four more reader faults before it matched: the block RAM write enables use every second site pin, the output-latch values are stored from the top bit down, the bypass pin feeds the O6 half of a split LUT RAM, and DSP pins that can be tied off take their routed signal when neither tie is set.
- These runs found two faults in the first version of the reader: the two inputs of the second register's multiplexer were swapped, and a LUT pin that only the O5 output reads was traced for O6 as well.
- Two XC2VP30 images made by ISE for the XUP Virtex-II Pro board were read with `xilinx/virtex2.py` and compared with their Verilog sources in Icarus Verilog. A PS/2 keyboard reader (35 LUTs, 25 registers, one of them in a pad cell) matched over 400 random key frames. A VGA text display (83 LUTs, 9 carry chains, 50 registers, one block RAM as a 36-bit-wide font ROM, a divided pixel clock, F5 and F6 multiplexers) matched on all 29 pads over 2 million clock cycles, about one and a quarter video frames. The first run found one fault: the two sides of the six-input multiplexer were swapped. The images are public but carry no licence, so they are not in this repository; `tools/public_images.py` fetches them at fixed commits and the tests use them when `FPGA_PUBLIC_IMAGES` points at the result.
- One XC4VLX25 image was read with `xilinx/virtex4.py`: a public system-on-chip build for the Xilinx ML401 board (synthesised by Synplify, placed by ISE). All 5,892 frames are placed, each of the 525,734 routing multiplexers holds a setting the database lists, no long line has two drivers, and the 448 package pads map to pad cells with the board's 100 MHz clock on a global clock pad. Against the design's Verilog source: the receive-activity indicator (a 19-bit down counter, 25 LUTs, 9 carry stages, 19 slice registers with synchronous set and clock enable, one pad output register) matched in Icarus Verilog over 3 million clock cycles; four address pads and one clock pad the source ties to 0 read as constant 0; the memory clock pad reads as the clock pad. The first comparison failed until the interface tiles, which join pad cells to the routing, were added.
- `tools/xc7_patch.py` writes an exclusive-or LUT and a toggle register straight from the database. The reader reads it back on both parts. An image for another device, and an IO site with a serialiser whose width is not set, are rejected.
- A cell without a model stops the run with `Unresolved active resources` and its name. That covers ECP5 block RAM, DSP, PLLs and tristate pads, `RAMB18E1` and `RAMB36E1` in the 7-series netlist entry (the Yosys library declares them without behaviour; the image entry has its own model), and Arria 10 transceivers and shared-arithmetic or extended-LUT cells.

### Checked on real boards

`hdl/uart_selftest.v` is a design made to be compared across a real board, its decoded image and its source. Every byte received at 115200 baud is folded into a 32-bit state through a memory, a LUT RAM, a 16 x 16 multiplier and an adder, and one digest byte comes back. A wrong cell changes every later reply, and the replies depend only on the bytes sent, so no timing has to agree. `hdl/uart_blocks.v` speaks the same protocol through seven memories of different shapes and three multipliers.

| Case | Board | Image | Cells in the image |
|---|---|---|---|
| `artix7-basys3-selftest` | Digilent Basys 3, XC7A35T-1CPG236, 100 MHz | `.bit` from nextpnr-xilinx, read by `xilinx/xray.py` | Block RAM, LUT RAM, one DSP48E1, CARRY4 chains |
| `tang-selftest` | Sipeed Tang Nano 20K, GW2AR-18 QN88, 27 MHz | `.fs` from nextpnr-himbaechel, read by `gowin/apicula.py` | One block RAM with its content, a `MULT18X18`, LUT RAM, carry cells |
| `tang-selftest-fabric` | the same board | the same design built with `-nobram -nodsp` | 18 LUT RAMs, carry cells, LUT5 to LUT8 muxes, long wires; memory and multiplier built from LUTs |
| `tang-blocks` | the same board | `hdl/uart_blocks.v` | Seven block RAMs: two ports at 1, 4, 9 and 18 bits, byte enables, one port in read-before-write and in write-through mode; two `MULT18X18` (one signed) and a `MULT9X9` |
| `tang-clocks` | the same board | `hdl/clock_hazards.v` | An rPLL, a clock made by a register, a two-register synchroniser and a crossing without one (see "Clocks and timing") |
| `tang-clocks-late` | the same board | `hdl/clock_hazards.v` | The same design with its PLL at 162 MHz, past the single-period path; late data is acted out and the expected pad levels come from the decoded image |
| `artix7-basys3-clocks` | Basys 3 | `hdl/clock_hazards.v` (with `XC7` defined) | A PLLE2 that makes 80 MHz, a clock made by a register, a two-register synchroniser and a crossing without one |
| `artix7-basys3-clocks-late` | Basys 3 | `hdl/clock_hazards.v` (with `XC7` defined) | The same design with its PLL at 240 MHz, past the single-period path on this board; late data is acted out |

Each image was loaded into the SRAM of its board with openFPGALoader (nothing was written to flash) and sent 256 bytes over the board's own USB serial port. Both boards returned all 256 digest bytes of the self-test, and the Tang those of the fabric and block images, exactly as the source does in Icarus Verilog. The decoded images return the same bytes in Icarus Verilog (64 bytes; 96 for the block image) and pass in Renode (12 bytes, checked on the transmit pad and the LEDs between their changes).

```bash
python3 tools/uart_selftest_cases.py --check 64                                  # decoded images against the source
python3 tools/uart_selftest_cases.py tang-selftest --board /dev/ttyUSB3          # load the board's SRAM and compare
python3 run.py --case artix7-basys3-selftest --case tang-selftest --case tang-blocks --case tang-clocks --renode /opt/renode/renode
```

The Gowin reader, `gowin/apicula.py` (frontend `gowin-apicula`), runs `gowin_unpack` from Project Apicula and then mends its netlist. Each point was found by comparing with the board:

- **Clock taps.** The four spines a tap can read share one fuse pattern and the unpacker names the last. The reader takes the spine that the chip database lists for that column and joins it to its driver.
- **Long wires.** The unpacker writes where a long wire is entered and where a row taps it, but not the wire between them nor the horizontal branch. Both are added from the segment table of the database.
- **Select inputs with a spare fuse.** A routing multiplexer whose set fuses fit no source exactly is left unconnected by the unpacker (six `SEL7` inputs in this image). The reader takes the one source whose fuses are all set when no other fits as well, and refuses the image otherwise.
- **Cell shapes.** Carry cells get a model with the third LUT input, the LUT RAM loses a fifth output wire, and every wire is declared before use.
- **Block RAM.** The unpacker writes a block RAM without settings or content and leaves the pins in its two side tiles open. The settings are spread over three tiles and share fuses, so the reader tries every setting the packer can write for a block with two ports and takes the one that gives exactly the fuses in the image. The 18,432 content bits are read from the rows after the fabric. The pins come from the node table of the database. `gowin/gowin_blocks.v` holds the model: a 1,024 x 18 array with two ports of 1 to 18 bits.
- **Multipliers.** The unpacker writes nothing for a DSP block. The reader matches the DSP fuses against what the packer sets for a `MULT9X9` or `MULT18X18` without registers and wires the cell from the database.
- **PLL.** The unpacker writes an rPLL of this family without pins or dividers. The reader takes both from the fuses and the node table. The PLL output becomes an input port of the decoded design (`pll_clkout`), because the emulator steps a design on the edges of the clocks it is given; the lock output rises on the eighth edge of the input clock.

### Clocks and timing

A zero-delay run cannot show what a clock that is too fast, a missing synchroniser or a PLL outside its range do on a board. `clocking.py` looks for them in the decoded design. A case that has a `timing` entry in its `case.json` fails when an issue turns up that the case does not accept, before or after its vectors pass.

| Check | What is reported |
|---|---|
| Clocks | The root of every register clock: a pad, a PLL output or plain logic. Per clock: registers, delay from the root, the spread of that delay and how many registers get the clock over general routing instead of the clock network. A clock made by logic and a clock without a frequency are issues. |
| Setup | The longest path between registers of each clock, on the slow figures of the delay tables, against the period; between clocks with a fixed phase relation, against the shortest time from a launch edge to the next capture edge over their common period. Registers on the falling edge count with that edge. Every endpoint that needs more is counted and the first five are named. |
| Hold | The shortest path, on the fast figures, against the spread of the clock edge and, between related clocks, against the hold relation of their edges. |
| Phases | For every pair of related clocks: the setup and hold relations of their edges, the common period and how many launch edges it holds. The outputs of one PLL are related to each other with the phase and duty cycle the image gives them; two related clocks whose phase does not repeat within 100000 edges are an issue. |
| Crossings | Registers that sample a signal from another clock. A crossing passes when its first register feeds one more register of the same clock and nothing else. |
| Feedback | Combinational loops. |
| PLL | The output frequency from the dividers in the image, against the frequency the case states for clock B, and the phase detector, VCO and output frequencies against the limits in Project Apicula's PLL table. |

```json
"clock_hz": [27000000, 54000000],
"timing": {"clocks": {"clk": 27000000}, "accept": ["crossing pll_clkout -> clk"]}
```

`clocks` names the pads that are clocks. The frequency of a PLL output follows from its input; clock B of the case drives it in the emulator, so the two must agree. Each `accept` entry is a regular expression for the start of an issue the design holds on purpose. `related` may list groups of clocks whose crossings are to be timed instead of checked for a synchroniser. `phases` may give a pad clock a phase and duty cycle (`{"clk": {"phase_deg": 0, "duty": 0.5}}`). A PLL output and its own input stay unrelated unless `related` names them: the graph does not model how the feedback path compensates the clock tree.

#### Several clocks, phase and duty cycle

The emulator drives any number of clocks (runtime ABI 2), each with its frequency, phase and duty cycle. A case lists them in `clocks` instead of `clock_hz`, in the order of the clock ports of its `fpga_top`:

```json
"clocks": [
  {"port": "clk_a", "hz": 27000000},
  {"port": "clk_b", "pll": "pll_clkout", "from": "clk_a"},
  {"port": "clk_c", "pll": "pll_clkoutp", "from": "clk_a"},
  {"port": "clk_d", "hz": 12000000, "phase_deg": 90, "duty": 0.25}
]
```

A `pll` entry takes frequency, phase and duty cycle from the decoded PLL settings of the image: its outputs rise with the rising edges of the `from` clock, then move by their own phase. A stated `hz` beside it must agree. `run.py` writes `fpga_clocks.h` (which index drives which port) for `runtime/model.cpp`, loads the model with `FpgaPins.LoadClocks`, and every sample checks the rising-edge count of every clock against `clockplan.py`'s own computation of the edge times, besides the pins. Times are exact: phases and duty cycles are kept in millidegrees of each clock's period and edges of different clocks are ordered by exact integer comparison; edges at the same instant change together in one evaluation.

PLL outputs that become emulator clocks: on a Gowin rPLL CLKOUT, CLKOUTP (PHASE in 22.5 degree steps, duty from the DUTY fuses), CLKOUTD (CLKOUT or CLKOUTP divided by SDIV) and CLKOUTD3, each as a port of its own (`pll_clkout`, `pll_clkoutp`, `pll_clkoutd`, `pll_clkoutd3`); PHASE, DUTY and SDIV are read by matching the exact fuse set of each value, since the unpacker's first-match guess is wrong for most of them. On a 7-series PLLE2/MMCME2 every output that is not the input or an even division of it, or that has a phase (counted from the feedback output's) or a duty cycle other than 50 %, becomes `pll_clkoutN`.

Cases `tang-phase-clocks` and `artix7-basys3-phase-clocks` (`hdl/phase_clocks.v`, written by `tools/phase_clock_cases.py`) run four clocks each: the board clock, twice it at 0 and at 90 degrees and a slower one (25 % duty on the Basys 3), plus a counter on the falling edge of the board clock. Their expected LEDs come from the PLL settings of the source, not from the decoder. On the Basys 3 the 0 to 90 degree crossing is checked against the 1.25 ns between its edges (0.78 ns needed).

`tools/phase_probe.py` measures the same PLL settings on a board (`hdl/phase_probe.v`): a flop toggles on every rising and every falling edge of each clock, a second PLL samples the toggles at a ratio that walks through their periods (equivalent-time sampling, 61 places per period) and one burst of samples goes out of the UART. The same image is decoded by the emulator's reader, so board and emulator are compared on one bitstream. The toggles reach the sampler over routes of their own, worth up to 27 degrees at 200 MHz; a second build with no phase shift and 50 % duty on every output, which the tool checks is placed and routed the same, measures that routing and is subtracted. Images go into SRAM only.

| Basys 3 (2026-12-11), two builds with different routing | Decoded | Build 1 | Build 2 |
|---|---|---|---|
| CLKOUT1 rising after CLKOUT0 | 90 degrees (1.25 ns) | 93.0 (1.29 ns) | 88.6 (1.23 ns) |
| CLKOUT1 duty | 0.5 | 0.500 | 0.514 |
| CLKOUT2 duty | 0.25 | 0.249 | 0.254 |
| CLKOUT2 rising against CLKOUT0 | together | +0.08 ns | -0.15 ns |

The sampling step is 0.16 ns for the 200 MHz clocks and 1.3 ns for the 25 MHz one. On the Tang Nano 20K a first run without the routing correction (0.6 ns step) gave CLKOUTP 90.8 degrees after CLKOUT (decoded 90), duty cycles 0.497 to 0.499 (decoded 0.5) and CLKOUTD rising with CLKOUT within one 2.4 ns step; the corrected run is not done. A stream that nobody reads stopped the Tang's USB-UART bridge until the board was replugged, which is why the probe sends one burst and the tool opens the port before loading.

`gowin/timing.py` builds the delay graph for an image read by `gowin/apicula.py`. The decoded netlist keeps every routing switch as one assignment, so each gets the delay of the wire class it drives, and every cell gets its arcs from the delay tables of the chip database for the speed grade of the part (`C8/I7_LV` on the Tang Nano 20K). Three things keep the graph true to the design: a LUT input that its truth table ignores carries no path, a carry does not pass a chain head whose propagate table is constant, and registers that nothing depends on (the spare ones of every touched slice) are left out.

The same placed designs, as nextpnr-himbaechel reports them and as read back from the image alone:

| Image | nextpnr | From the image | Note |
|---|---|---|---|
| `tang-selftest-fabric` | 73.9 MHz | 82.0 MHz | The routing on nextpnr's longest path sums to 6.26 ns here and 6.60 ns there. |
| `tang-blocks` | 139.1 MHz | 92.1 MHz | The longest path here runs through a multiplier without registers (3.6 ns in the table); nextpnr's longest path does not pass one. |
| `tang-selftest` | 170.7 MHz | 101.3 MHz | The same. |

`hdl/clock_hazards.v` is the test design. Its PLL clock drives a path that has one period, and the result is compared three periods later with the same logic settled; a difference counts as an error that the UART reports. It also holds a clock made by a register, a two-register synchroniser and a byte that crosses without one. In `tang-clocks` the PLL doubles the board clock. Renode runs it with the PLL output as clock B at 54 MHz, the four issues the design holds on purpose are accepted, and the real board reports no error.

`tools/clock_sweep.py` builds the design for one PLL setting after another, checks each decoded image and asks the real board for its error count:

```bash
python3 tools/clock_sweep.py --work build/sweep 1,0,16 3,0,8 16,2,4 --board /dev/ttyUSB3   # FBDIV,IDIV,ODIV; SRAM only
```

| PLL clock | Slack from the image | Endpoints short of setup | Errors on the board (16-bit counter, read twice one second apart) |
|---|---|---|---|
| 54 MHz | +9.06 ns | 0 | 0, 0 |
| 81 MHz | +2.89 ns | 0 | 0, 0 |
| 108 MHz | -0.20 ns | 5 | 0, 0 |
| 135 MHz | -2.05 ns | 16 | 0, 0 |
| 144 MHz | -2.52 ns | 16 | 0, 0 |
| 148.5 MHz | -2.73 ns | 17 | 0, 0 |
| 153 MHz | -2.92 ns | 18 | 6, 12 |
| 162 MHz | -3.29 ns | 33 | 6,674, 20,164 |
| 189 MHz, 216 MHz | -4.17 ns, -4.83 ns | 46, 48 | counter full |

The placement is the same in every row. Its longest path, 9.46 ns on the slow figures, is the enable of the error counter, and the check counts it from 108 MHz up because it times every path against one period. That path reads values that stand still for three periods, so the board does not fail on it. The path that really has one period is 6.80 ns in the tables, which the check stops guaranteeing above 147 MHz. This board, on a desk at room temperature, first miscounts between 148.5 and 153 MHz: its path takes about 6.6 ns, 0.97 of the table figure. The check names the right path and the right kind of failure and errs on the safe side; it does not know which paths have several periods by design. The packer refuses a PLL whose VCO is out of range, so that issue was only exercised with altered dividers in the unit tests.

#### The same on an Artix-7

`xilinx/timing.py` builds the delay graph for an image read by `xilinx/xray.py`. The reader notes, while it lowers the image, which routed pins and which signals every cell reads. Each routed pin is then followed back to its driver through the programmed switches, adding the delay the Project X-Ray database gives for every switch and site pin, and every slice cell gets its figures from the timing files of the database (`timings/*.sdf`, speed grade -1): the slowest slow-corner figure for setup, the fastest fast-corner figure for hold. A carry cell is timed from each input to each output, as its table lists it. Clock buffers are passed and their delay counted, so a clock that goes through a `BUFG` counts as on the clock network.

A PLL or MMCM output that the input clock's own edges cannot make (anything but the input frequency or an even division of it) becomes an input port of the decoded design, `pll_clkout`, which the case wires to clock B, as on the Tang. The check computes its frequency from the dividers in the image and compares it with the frequency the case states, and tests the phase detector, VCO and output frequencies against the -1 limits of the data sheet.

```bash
python3 tools/clock_sweep.py --target basys3 --work build/xsweep 8,1,8 8,1,5 12,1,5 --board /dev/ttyUSB3   # FBDIV,IDIV,ODIV; SRAM only
```

| PLL clock | Period | Single-period path, slow figures | Errors on the Basys 3 (read twice, three seconds apart) |
|---|---|---|---|
| 100 MHz to 220 MHz | 10.0 to 4.55 ns | 8.10 ns | the count stands still |
| 228.6 MHz | 4.375 ns | 8.10 ns | 0, 0 |
| 233.3 MHz | 4.286 ns | 8.10 ns | 0, 1 |
| 240 MHz | 4.167 ns | 8.10 ns | 41, 152 |
| 250 MHz | 4.000 ns | 8.10 ns | 8,722, 61,248 |

The placement is again the same in every row. The path with one period is 8.10 ns on the slow figures (the enable path of the error counter is 10.39 ns), so the check stops guaranteeing it above 123 MHz. This board first miscounts between 228.6 and 233.3 MHz: its path takes about 4.3 ns, **0.53** of the slow figure. The fast-corner figures of the same tables are about 0.4 of the slow ones, so a device on a desk sits between the two corners, where the Tang's single table was within 3 %. On most settings the count is not zero but stands still: a few results go wrong while the PLL locks, because nothing holds the design in reset until then.

With `"derate": 0.53` the check and the emulation follow this device instead of the slow corner: `artix7-basys3-clocks-late` runs the 240 MHz image with late data acted out and counts wrong results, as the board does, and the same image at 220 MHz would count none.

### What is not established

- **7-series designs routed by Vivado.** The placed designs come from nextpnr-xilinx, which uses the same Project X-Ray database as the reader. The only Vivado-made image is the empty harness. Agreement with nextpnr shows the reader follows the database, and the database was built from Vivado output, but no Vivado-routed logic has been run and nothing was loaded into a device. An input pad is taken as true when `ZINV_D` is set and inverted otherwise. Latches and inverted clocks were not exercised.
- **Zynq-7000.** Only the programmable logic is read. An image whose logic depends on the processor system (its clocks, resets, AXI ports or EMIO pins) stops the import with the name of the `PS7` pin; the processor itself is not emulated here. No image made by Vivado and no Zynq board was tried: the test image came from nextpnr-xilinx, which uses the same database.
- **7-series blocks that stop the import.** Block RAM as FIFO, with ECC, in cascade or one bit wide across a RAMB36; DSP pattern detection, carry outputs, SIMD lanes and the A and B cascades; ISERDES, OSERDES, IDELAY, plain (single-edge) registers in the pad logic and differential pads; fractional MMCM dividers and dynamic reconfiguration; BUFGCTRL set-ups other than a plain BUFG. Clock buffer enables are taken as on.
- **7-series block behaviour not exercised.** The set and reset pins of `ODDR` and `IDDR` are decoded but no test drives them: nextpnr-xilinx refuses a design that does. Block RAM ports on two different clocks, latches and inverted slice clocks were not in any test design. One-bit and zero-width block RAM ports read alike in the database.
- **PLL and MMCM in the emulator.** Renode steps the design on the edges of its input clocks, so the reader writes a PLL output only when it is the input clock or an even division of it with no phase shift, and takes lock as the eighth input edge. Any other output without a phase shift becomes the input port `pll_clkout` for clock B (several such outputs get numbered ports, but a case has one clock B); one with a phase shift or an uneven duty cycle stops the import with its ratio. `xray.build(..., timed=True)` writes an `xc7_clock_synth` instance instead, for simulators that keep time. The reset polarity bit is read as nextpnr-xilinx writes it, which is the reverse of what its database name suggests; this was not confirmed on a device.
- **The block models.** They follow the published primitive descriptions, not vendor simulation sources. Write collisions between block RAM ports, timing and the PLL loop are not modelled.
- **Spartan-6 hard blocks from a bitstream.** `xilinx/spartan6.py` reads the fabric of any image for a device without transceivers: logic, carry, registers, pads and the global clock path. It stops with the name of the block when an output depends on block RAM, DSP48A1, DCM, PLL, an input register, IODELAY or SERDES. LUT memories and shift registers are written after the 7-series layout and marked `unverified` in the report, because no vendor tool was at hand to make a reference. It was checked on two public XC6SLX9 images only; other devices of the family use the same code but no image of them was tried. Compressed and encrypted images are not read.
- **Virtex-II beyond what the two images use.** Read and compared: LUTs, carry chains, slice and pad registers, F5 and F6 multiplexers, block RAM with 36-bit ports, the global clock buffers and their rows, general routing with long lines. Decoded but never compared with a source: block RAM at other widths and its write side, the seven-input multiplexer, latches, the second reset of a register. Refused by name: LUT RAM and shift registers, the eight-input multiplexer, the sum-of-products chain, multipliers, DCMs, tristate buffers, double-data-rate pad registers, the PowerPC blocks and the transceivers. No plain Virtex-II or Pro X image was read, no image was loaded into a device, and there is no case that runs one in Renode yet.
- **Virtex-4 beyond one counter.** Compared with a source: LUTs, the carry chain, slice registers with clock enable and synchronous set, the plain pad input, one pad output register, the path from a global clock pad through a clock buffer to the registers. Written from the Project Combine notes and never compared: F5 and wider multiplexers, asynchronous resets, latches, pad input registers, the output-enable path, clock buffers with constant selects. Refused by name: LUT RAM and shift registers, block RAM, DSP blocks, DCMs and the other clock blocks, double-data-rate and serialising pad cells, switching clock buffers. Of the 156 driven pads of the ML401 image, 23 trace through to named pads or constants; the other 133 stop on those blocks (53 on block RAM, 36 on LUT RAM, 36 on double-data-rate outputs, 8 on a DCM), so the whole design was not simulated. No image was loaded into a device, no second device or package was read, and there is no case that runs one in Renode.
- **Gowin hard blocks beyond the tested shapes.** Block RAM: 36-bit words, ROM and the split read and write port are refused; the output register, the reset pins, two ports on different clocks and a write on both ports to one word were not in any test design. DSP: anything but a multiplier without registers is refused by name (input, pipeline and output registers, adders, accumulators, `MULT36X36`, cascades). PLL: only `CLKOUT` with fixed dividers and internal feedback; the phase-shifted and divided outputs, dynamic dividers and bypass are refused. The oscillator, pad registers, serialisers and clock dividers are refused. Only the GW2AR-18 QN88 and GW1NR-9 QN88P pin tables are listed, and only the first has been run.
- **Gowin images from the vendor tool.** All Tang images were placed by nextpnr-himbaechel, which uses the same database as the reader. Registers that the unused half of a touched slice holds are kept with a tied clock. Pads without a name read low.
- **Timing of other families.** Only images read by `gowin/apicula.py` and `xilinx/xray.py` get a delay graph. Spartan-6, ECP5, iCE40 and Arria 10 designs are run without any clock or timing check.
- **The 7-series delay figures.** Switch and pin delays are the database's own; the resistance and capacitance it lists for wires add almost nothing in the simple way they are weighed here, and fan-out is not weighed. Block RAM and DSP are timed as one register each with the slowest figure of their whole table, and a DSP without an output register as one path. The timing files give setup and hold for the slow corner only; hold is scaled to the fast corner like the cell's clock-to-output delay. Pad delays are zero. Only -1 figures are in the database. One Basys 3 was compared, on one design; 0.53 is that device at room temperature, not a property of the family. The 7-series cases other than the two clock cases do not ask for the check.
- **The delay figures.** They are the table values of the chip database, without fan-out loading and with pad delays of zero. Switch classes the tables do not list (into cell pins, carry and long wires) are taken as the shortest fabric switch. One board at room temperature was compared; it is faster than the tables, as the sweep shows, and by how much will differ from device to device.
- **What a failed check does to the run.** By default nothing: the emulator clocks ideal registers, so a design that misses setup computes right values in Renode and the case fails on the report alone. A Gowin or 7-series case with `"act_out": true` in `timing` (and a `derate` for the delay tables) is rewritten so that every flip-flop input that misses setup (on 7-series: data and enable inputs) reads its logic as fed by the values the late launch registers held one edge earlier. `tang-clocks-late` does this at 162 MHz and `artix7-basys3-clocks-late` at 240 MHz, and both count wrong results, as the real boards do. It is a coarse picture: an input is either late on every edge or on none, a late launch register is old on all its paths to that input, hold failures and inputs of block RAM, DSP and pad cells are not acted out, and the number of errors is not the number a device shows (this board is wrong about once in 3,000 results, the emulated design on nearly every one).
- **Clock relations.** A PLL output and its input are taken as unrelated unless the case lists them in `related`; outputs of one PLL are related with their decoded phases, but the jitter and the phase error of a real PLL are not modelled, and on the 7 series a register on an inverted clock pin is still timed as a rising-edge register. The PLL phases and duty cycles of the Basys 3 were measured on a board (see *Several clocks, phase and duty cycle*); on the Tang only without the routing correction. A path that has several periods by design is timed against one. A crossing of a value that stands still while it is read (the snapshot of `clock_hazards.v`) is flagged like any other. PLL lock takes eight input edges here, not its real time, and a PLL outside its range still locks.
- **Pad levels.** The board runs say nothing about pad voltages or drive.
- **Vivado, ISE and Quartus output.** The test netlists were built with Yosys in the vendor's cell names. No netlist written by Vivado, ISE or Quartus has been run.
- **The Arria 10 atoms.** The models follow the open ALM description that Yosys keeps for Cyclone V. They were not compared with the Quartus simulation library. A real post-fit netlist may also leave cell inputs open and rely on the library's defaults; pass the Quartus library with `--library` in that case.
- **ECP5 beyond the probe.** One device (LFE5U-25F) and one design were tried. Open routing inputs are taken as high, and clock buffers on the global network as enabled.

## Model boundary

| Case | Clock A | Connector into the model | Observed connector |
|---|---:|---|---|
| `tang-blink` | 27 MHz | Clock mapped to QN88 pin 4 | Lane 0 gives the raw level of pin 15. Low lights LED0. |
| `tang-lut` | 27 MHz board clock | Four combinational inputs on QN88 pins 42, 48, 87 and 88 | Raw pin 15 for each of the 16 input values |
| `tang-ff` | 27 MHz board clock | External clock on pin 42, data on 48, control on 87 and enable on 88 | Q on pin 15, with known-state and data-pad probes |
| `artix7-basys3-selftest`, `tang-selftest`, `tang-selftest-fabric`, `tang-blocks` | 100 MHz and 27 MHz | UART receive pad on input lane 0 | Transmit pad on lane 0, four LED pads on lanes 1 to 4 |
| `tang-clocks` | 27 MHz | Clock B at 54 MHz is the PLL output. UART receive pad on input lane 0 | Transmit pad on lane 0, the PLL lock on lane 4 |
| `tang-clocks-late` | 27 MHz | Clock B at 162 MHz is the PLL output. UART receive pad on input lane 0 | Transmit pad on lane 0, the PLL lock on lane 4 |
| `artix7-basys3-clocks` | 100 MHz | Clock B at 80 MHz is the PLL output. UART receive pad on input lane 0 | Transmit pad on lane 0, the PLL lock on lane 4 |
| `artix7-basys3-clocks-late` | 100 MHz | Clock B at 240 MHz is the PLL output. UART receive pad on input lane 0 | Transmit pad on lane 0, the PLL lock on lane 4 |
| `spartan-chaser`, `spartan6-chaser-image` | 32 MHz | Clock P94 and active-low reset on input lane 0 | Eight active-high LEDs |
| `mandelbrot-palettes` | 200 MHz | Eight address bits and a four-bit bank selector supplied at the palette subsystem | Twelve RGB bits from a selected synchronous read port |
| `dual-clock` | 27 MHz | Clock B runs at 15 MHz. Input bit 0 enables counting and bit 1 enables the low output byte. | Counter and its value sampled by clock B |
| `async-sram` | 1 MHz | Five address bits, CE/OE/WE and an eight-lane resolved bus | Known data, enables, overlap and contention |
| `mandelbrot-capture` | 200 MHz | Resolved SRAM pads and three branch signals | Physical current and next state, capture enable, address, RGB and bus status on every clock |
| `ice40-probe`, `ecp5-probe`, `artix7-probe`, `arria10-probe`, `spartan6-probe` | 12, 25, 100, 50 and 50 MHz | Input lane 0 is the active-low reset, lanes 1 and 2 select the output view | Five LED lanes and a parity lane |
| `artix7-harness` | 100 MHz | Eight input lanes on the switch and button pads; they end at the harness boundary | Eight LED lanes, constant high |
| `artix7-routed`, `spartan7-routed` | 100 MHz | Input lane 0 is the active-low reset, lanes 1 and 2 select the output view | Five LED lanes and a parity lane |
| `zynq7-selftest` | 125 MHz | UART receive pad on input lane 0 | Transmit pad on lane 0, the LEDs on lanes 1 to 4 |
| `tang-phase-clocks` | 27 MHz | Clocks B, C, D are the PLL outputs: 54 MHz, 54 MHz at 90 degrees, 13.5 MHz | Sixteen LED lanes: four counters, one per clock domain and one on the falling edge |
| `artix7-basys3-phase-clocks` | 100 MHz | Clocks B, C, D: 200 MHz, 200 MHz at 90 degrees, 25 MHz at 25 % duty | Sixteen LED lanes, as above |
| `artix7-regfile` | 100 MHz | Eight address lanes, write enable and four data lanes | Four registered read-data lanes |
| `artix7-bram`, `artix7-bram-shapes`, `artix7-lutram`, `artix7-tristate`, `artix7-ddr`, `artix7-dsp`, `artix7-pll` | 100 MHz | Listed at the top of each case's `top.sv` | Listed there too; `artix7-ddr` is also sampled after each falling edge, `artix7-tristate` checks the drive enables |
| `spartan7-toggle` | 100 MHz | Lanes 0 to 3 are a, b, en and rst | Lane 0 is a xor b, lane 1 the toggle register |
| `ice40-ram` | 12 MHz | Eight address lanes, write enable and four data lanes | Four registered read-data lanes |
| `mandelbrot-video` | 200 MHz | Seeded 512 KiB SRAM, a pixel FIFO interface, palette and cursor controls | VGA RGB444, sync, SRAM bus and register views |

The host uses on-demand synchronization. Immediately before a monitor read or drive, it advances the HDL to the current Renode machine time. A drive at an exact clock edge follows that edge. Schedule an input earlier when the design must sample it on the edge. The native clock scheduler orders half-edges by exact ratios and submits all coincident clock changes together. Each clock starts low and its first rising edge occurs half a period after loading. Renode observations have integer-nanosecond resolution. The `RunForNanoseconds` monitor helper calls Renode's normal virtual-time run method with an integer interval.

The monitor model accepts zero-delay, edge-driven HDL and publishes output data and output enable through monitor observations. The bus fixture preserves known, floating, overlapping and conflicting lanes. The packaged `.repl` creates a single FPGA peripheral on Renode's registration bus. It has no CPU, ISA, ELF, or memory-mapped hardware interface.

## Recover the SRAM capture cone

`spartan6/collect_capture_map.py` validates the pinned Project Combine database, package bond map, routing export and the eight Papilio Duo SRAM data pins. The capture decoder checks 22,528 combinations of reachable state, branch inputs and SRAM data. In the video model its four state registers and decoded next-state LUTs control the FIFO interface and pad strobes. Its eight data registers are the only source of palette addresses. The VHDL-derived controller supplies the write request, horizontal and vertical display-range conditions, counters, address arithmetic, strobes and cursor. The two range signals jointly decide whether the next transfer is a read. Their individual physical source-net identities remain unresolved.

The independent pin sweep drives all byte values, inserts writes and idle transfers, and checks each 200 MHz clock for 81,920 samples across 13 banks and three fallback selections. Swapping DIO0 and DIO1 produced the first mismatch at 15 ns. The complete display test runs with preloaded framebuffer data and accepts writes at the pixel FIFO interface. DSP fractal generation and SPI commands remain outside that test.

### Regenerate the references and view a frame

Run these commands from this directory. The first GHDL command rebuilds the adapted controller. The second runs the untouched upstream display controller and its original 13 VHDL palettes to recreate both the video vectors and the frame reference. GHDL 5.0.1 was used for this release. The normal runner uses the included controller and references.

```sh
python3 tools/build_video_controller.py --ghdl ghdl
python3 tools/reference_video.py --ghdl ghdl --out build/reference
python3 tools/reference_capture.py --out build/sweep-reference
python3 -m unittest discover -s tests -v
```

Pass the `trace.bin` produced by the video run to the exporter. It locates the active area from VSYNC, checks both sync signals across the raster and expands the observed RGB444 levels to RGB888. An 800×600 export from the release run is included. [Frame from Renode](evidence/mandelbrot-frame.png)

```sh
python3 tools/render_vga.py build/run-EXAMPLE/mandelbrot-video/trace.bin frame.png
```

To export the captured release frame using Python alone, run `python3 tools/render_vga.py evidence/mandelbrot-video-pins.bin.gz frame.png`.

## Add an RTL or recovered-netlist case

1. Copy `cases/dual-clock` into a directory named for your design. Give `top.sv` a top module named `fpga_top` with the same five ports. Instantiate your DUT and connect its clock, inputs, outputs, and output-enable signals. List all HDL source paths in `case.json` and specify the two clock frequencies in hertz. A zero second frequency disables clock B. The supported range for each enabled clock is 1 Hz to 500 MHz. For more clocks, or a phase or duty cycle, give `clocks` instead (see *Several clocks, phase and duty cycle*) and one input port per clock.
2. Define `vectors.csv` with columns `label,time_ns,drive,outputs,enable`. Times are absolute from model initialization, increasing or equal. Use a unique word label per row. A blank drive field holds the existing input word. A blank output and enable pair performs a drive without a sample. The expected enable is a bit mask. A disabled output lane is excluded from the data comparison. Both pin buses are 32 bits wide.
3. Run `python3 run.py --case /absolute/path/to/your-case`. Put raw levels in the trace and describe package pins, polarity, oscillator source, and any internally injected signals in the manifest. Set expectations from design specifications, independent RTL or board captures.

`generate_vectors.py` recreates the supplied vectors using the upstream LED behavior, VHDL palette tables and a Python rational-time model of the two-clock fixture. It reads the VHDL directly from the pinned Mandelbrot Git object. The included CSV files are sufficient for normal offline runs.

```sh
python3 generate_vectors.py --mandelbrot /path/to/Mandelbrot-Explorer
```

## Rebuild the input HDL from the original images

The Tang LED-counter and Papilio Pro chaser cases use the packaged HDL recovered from those designs. The two family projects alongside this directory contain the original recovery workflows. The checked-in capture HDL and palette model snapshots remain available for inspection. The three Mandelbrot cases rebuild their selected modules or memory contents from the actual image at run time.

| Earlier project | Command in that project | File to compare with the packaged model |
|---|---|---|
| TangNano20K-Renode v0.4.0 | `python3 replay_vendor.py --out build/tang` | `build/tang/image-model/compact.v` |
| Spartan6-Lab v0.8.0 | `python3 replay_bitstream.py --example chaser --out build/chaser` | `build/chaser/decoded.v` |
| Spartan6-Lab v0.8.0 | `python3 replay_mandelbrot.py --out build/fractal` | `build/fractal/decoded-palettes.sv` |

The Tang decode uses Apicula 0.36. Python alias selection in the unpacker can change internal signal names between processes. Use the original image hash and independent pin tests to compare those regenerations. The Spartan decoder uses fpgatools revision `b7fdb3e48edf7548ef4f2c38c66aa5bcc879c616` and the complex-design routing changes in the lab. Its original unpatched reader still exits before routing extraction on the Mandelbrot image. `evidence/decoder-mandelbrot.json` records both results.

## Design sources

- Sipeed's Tang Nano 20K LED example supplies the Gowin image and matching source. [Pinned design](https://github.com/sipeed/TangNano-20K-example/tree/e23949a0a77381b94960cbc4e97a7c5e5ba8d222/led/blink_led)
- Matt DeFano's Papilio Pro example supplies the chaser image and RTL. The original MIT notice is included in `cases/spartan-chaser/LICENSE.txt`. [Pinned design](https://github.com/defano/digital-design/tree/2e449bda8ce91f217087a9e098cf55f31f607aff/knight-rider)
- The Papilio Duo Mandelbrot Explorer design supplies the palette image contents and the separate VHDL reference tables. [Pinned design](https://github.com/elkayem/Mandelbrot-Explorer/tree/264d275543c7eb54e194099491bbfbe7d7740ba6)
