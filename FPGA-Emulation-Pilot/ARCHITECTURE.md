# Building a general FPGA emulation environment

Build one FPGA-only machine in Renode. Give it a digital model with clocks, timestamped pin inputs, and observable outputs. Load RTL directly when it is available. For a configuration image, select a decoder for the exact FPGA part and lower the recovered circuit into the same model interface. This lets a new board reuse the clock scheduler, peripherals and tests while its device database improves.

```mermaid
flowchart TD
  A["RTL and IP models"] --> C["Elaborate executable HDL"]
  B["Implementation netlist"] --> C
  D["Bitstream and device database"] --> E["Recover cells, routes and configuration"]
  E --> C
  C <--> F["Renode virtual time and board pins"]
```

## What ran on the shared Renode platform

| Design and boundary | Shared-host result |
|---|---|
| Tang Nano 20K, Gowin GW2AR | 7 samples on the raw active-low LED0 pad. The first transition occurred on rising edge 13,500,002 at the first observable nanosecond, 500,000,056 ns. |
| Papilio Pro, Spartan-6 LX9 | 37 samples on eight LEDs. The test covered 15 shifts, an asynchronous reset and the first shift after restart. |
| Papilio Duo, Spartan-6 LX9 | 104 reads before and after the clock edge in 13 palette banks from the Mandelbrot image. The test supplied address and bank select at the memory boundary. |
| Tang flip-flop probe | The default model exercises a falling-edge asynchronous preset with a data-pad pull-up. A separate 12-image run covers all eight register modes, clock enable and three pad configurations. |
| Tang LUT probe | Two calibrated placements, with all four-input combinations checked on the raw LED pin. |
| SRAM fixture | 15 observations of drives, releases, overlapping drivers and masked writes. |
| Papilio Duo SRAM capture | 81,920 samples covering every palette address, writes, reads, idle and turnaround. |
| Papilio Duo scanout | 663,168 RGB444 and sync samples for a complete raster against original GHDL behavior. |
| Two-clock source RTL | 19 samples with 27 and 15 MHz clocks, coincident rising edges, input changes and output-enable changes. |

The nine original cases passed 372 directed samples and 745,088 trace samples in CPU-free Renode. The Tang LUT, register and Mandelbrot cases read their original configuration images during each run. The LED counter and chaser use archived recovered HDL. [Tang example](https://github.com/sipeed/TangNano-20K-example/tree/e23949a0a77381b94960cbc4e97a7c5e5ba8d222/led/blink_led) · [Papilio Pro example](https://github.com/defano/digital-design/tree/2e449bda8ce91f217087a9e098cf55f31f607aff/knight-rider) · [Mandelbrot Explorer](https://github.com/elkayem/Mandelbrot-Explorer/tree/264d275543c7eb54e194099491bbfbe7d7740ba6)

### What the sample counts establish

The independent decoder runs also passed 17 native comparisons against Tang RTL and 50 against the Papilio Pro RTL. On the Mandelbrot image, 6,656 native read-and-hold checks and 13 power-up checks passed at the BRAM boundary. The frame comparison exercises live SRAM traffic using seeded framebuffer data. Fractal DSP arithmetic and SPI commands remain outside that comparison.

<!-- page -->
## Choose the entry point from the inputs you have

**RTL and IP models.** Elaborate the user top, parameters, initial memory files and pin wrapper. Verilator is a practical fast backend for synthesizable Verilog and SystemVerilog. Use GHDL for VHDL, with its synthesis/export route for supported designs, or keep a VHDL simulator coupled at the pin boundary. An encrypted or unavailable IP block needs a compatible simulation model or a declared subsystem boundary. [Verilator model integration](https://verilator.org/guide/latest/connecting.html) · [GHDL synthesis](https://ghdl.github.io/ghdl/using/Synthesis.html)

**Implementation netlist.** Accept structural HDL or a synthesized Yosys JSON/EDIF netlist with its cell libraries. Preserve placement and routes when supplied. Match each primitive and parameter to a functional simulation library. Keep the device resources, the logical circuit and its placement/routing as distinct artifacts. The FPGA Interchange schema already expresses those distinctions. For example, Quartus can export a post-fit gate netlist and Vivado can export functional simulation netlists for its supported parts. [FPGA Interchange](https://www.rapidwright.io/docs/FPGA_Interchange_Format.html) · [Quartus simulation types](https://docs.altera.com/r/docs/683870/25.3/quartus-prime-pro-edition-user-guide-third-party-simulation/supported-simulation-types) · [AMD simulation guide](https://docs.amd.com/r/en-US/ug900-vivado-logic-simulation)

**Configuration image only.** Identify the format, exact device and package, unpack the configuration, decode cells and programmed routes, then emit executable HDL with provenance. The file suffix alone cannot select a decoder. Keep part/package metadata from the design or board when the image does not identify it. Unsupported image encodings and unresolved active resources need explicit results. [Project Combine interconnect](https://prjcombine.org/spartan6/interconnect/index.html) · [Apicula](https://github.com/YosysHQ/apicula)

### Family support and development priority

| Target | Starting point | Status in this work |
|---|---|---|
| GW2AR-LV18QN88C8/I7 | Apicula `gowin_unpack`, GW2A-18C device data, then primitive lowering | Tang Nano 20K LED counter, two LUT probe placements and the eight register modes at one placement tested. Other Tang models get their own part/package profile. |
| XC6SLX9-TQG144 | fpgatools plus the lab's patched route export and Project Combine data | Papilio Pro chaser and Papilio Duo SRAM capture, palettes and scanout tested. Device-wide decode remains partial. |
| Lattice iCE40 | `iceunpack` converts to ASCII configuration and `icebox_vlog` emits structural Verilog | HX1K probe runs from its image on three placements, a block-RAM design on one. PLL and other hard blocks stop the import. |
| Lattice ECP5 | `ecpunpack` plus the Trellis tile database, lowered by `lattice/trellis.py` | LFE5U-25F probe runs from its image on three placements: logic and carry slices, registers, global clocks and plain pads. Block RAM, DSP, PLLs and tristate pads are open. |
| AMD 7-series | Images through the Project X-Ray database (`xilinx/xray.py`). Implementation netlist on the Yosys primitive models. | Designs placed and routed by nextpnr-xilinx run on the XC7A35T and XC7S50: carry chains, wide multiplexers, 1,028 registers, block RAM, LUT RAM and shift registers, DSP48E1, DDR pad registers, tristate pads, and PLL or MMCM clocks. A Vivado-made harness image is read with no unexplained bits. FIFO and ECC modes of the block RAM, serialisers, and clock outputs that are not the input or an even division of it (in a simulator without time) stop the import. No Vivado-routed logic has been run. |
| Intel/Altera | Quartus post-fit netlist with the matching simulation libraries | Arria 10 netlist of plain ALM logic runs on open atom models that were not compared with Quartus. Raw programming-file recovery is a separate project. |

Family sources explain each entry point. [fpgatools scope](https://github.com/Wolfgang-Spraul/fpgatools/blob/master/README) · [IceStorm tool manual](https://manpages.debian.org/testing/fpga-icestorm/icebox_vlog.1.en.html) · [Trellis configuration format](https://prjtrellis.readthedocs.io/en/latest/libtrellis/textconfig.html) · [Project X-Ray](https://f4pga.readthedocs.io/projects/prjxray/en/latest/) · [FASM to BELs](https://github.com/chipsalliance/f4pga-xc-fasm2bels)

<!-- page -->
## Implement clocks and board pins once

**Renode owns virtual time.** Use a CPU-free platform with an FPGA component and a board profile. A native Verilated library is a practical fast path. Renode also documents a SystemVerilog DPI socket transport for compatible simulators. A board profile should specify oscillator frequencies, external resets, package-pin numbers, pulls, active levels and connections to SRAM, flash, UART, displays or other peripherals. For a Tang Nano 20K that includes distinguishing the board oscillator from its programmable clock generator. [Renode HDL co-simulation](https://renode.readthedocs.io/en/latest/advanced/co-simulating-with-an-hdl-simulator.html) · [Renode virtual time](https://renode.readthedocs.io/en/latest/advanced/time_framework.html) · [Sipeed board specification](https://github.com/sipeed/sipeed_wiki/blob/main/docs/hardware/en/tang/tang-nano-20k/nano-20k.md)

**Preserve edge order.** The pilot represents each half-edge as a rational time. At 27 MHz a half-period is about 18.5185 ns. Rounding each half-period to an integer would accumulate error. All clocks due at the same instant change together, then HDL evaluation settles the circuit. Inputs driven at that instant follow the edge. For a setup stimulus, drive at an earlier time. In the two-clock test, clock B samples the previous value of counter A.

| Renode time | Clock A register | Value sampled by clock B | Meaning |
|---|---:|---:|---|
| 499 ns | 13 | 12 | Both outputs still hold their previous values. |
| 500 ns | 14 | 13 | Both clocks rise. B captures the previous A. |
| 501 ns | 14 | 13 | The registered outputs hold. |

**Resolve the external bus.** A production pin record needs the sampled input, output data, output enable and known-state mask. Resolve an undriven pin from its board pulls. Mark a disagreement between strong drivers as contention. Feed the resolved level back into the appropriate input buffer. Test a read/write turnaround on real SRAM signal names. The pilot verifies output enables independently and uses two-state HDL values. A four-state simulator is the comparison backend for startup, floating inputs and conflicting drivers. [Verilator unknown-state behavior](https://verilator.org/guide/latest/languages.html#unknown-states) · [cocotb sampling phases](https://docs.cocotb.org/en/stable/timing_model.html)

**Specify hard-block behavior at the interface.** Record clock edges, reset polarity, initial contents, BRAM read latency and read-during-write mode, and DSP operand widths, signedness and pipeline depth. A power-on state and an external reset can give different results. Expose both operations separately. On the Papilio palette test, the RGB port holds its old value until the next rising edge even after the test has changed the address. [Spartan-6 block RAM](https://docs.amd.com/v/u/en-US/ug383) · [Spartan-6 DSP48A1](https://docs.amd.com/v/u/en-US/ug389)

**Deliver external events at their deadlines.** The pilot advances on monitor drives and reads and has no spontaneously connected peripherals. To drive a live UART receiver, SRAM or VGA sink, extend the backend to return timestamped output changes. Schedule the next change with Renode and stop batching at the earliest external input, model output that can elicit a response, or simulator event. Test the same trace with different batch sizes. HDL with delays also needs the simulator's internal event queue. Timing sign-off requires device delay data, the appropriate timing netlist and a timing-capable simulator. [Verilator timing interface](https://verilator.org/guide/latest/connecting.html) · [AMD timing simulation](https://docs.amd.com/r/en-US/ug900-vivado-logic-simulation)

<!-- page -->
## Recover and validate the configured circuit

**Build a graph of the programmed design.** Decode LUT truth tables, FF clock/reset/enable modes, BRAM contents and port modes, DSP parameters, pad directions and clock selection. Join fixed wires and enabled routing switches, preserving direction and true bidirectional connections. Trace each requested output backwards through its combinational logic, state, clocks, resets and bidirectional enables. Keep the frame coordinates or implementation records supporting each connection. Compile reachable logic and cache the result using hashes of the image, device data, tool versions, board profile and model sources. [Project Combine routing](https://prjcombine.org/spartan6/interconnect/index.html) · [Spartan-6 block RAM](https://docs.amd.com/v/u/en-US/ug383) · [Spartan-6 DSP48A1](https://docs.amd.com/v/u/en-US/ug389)

**Make the evidence inspectable per output.** Record the input image hash, exact part and package, routed clock, unresolved active resources, model assumptions, stimulus and reference. The Tang LED case assumes two unrouted carry operands high and its chain input low. It matches the published RTL on the tested edges. On the Mandelbrot image, all 3,328 palette words match independent VHDL tables. Twelve DSP sites have verified clocks and pipeline configuration, while six have fully resolved operation-control values. Their cascaded arithmetic and generation of the framebuffer from SPI commands remain open. A passing palette test should carry its address-injection boundary into the result displayed to the user.

**Use JTAG for identification and board evidence.** IDCODE identifies a device in the chain. BSDL describes boundary cells and their package-pin associations. A boundary sample observes eligible pads at capture time. Reconstructing internal wiring requires separate evidence. Spartan-6 also has documented configuration readback and memory or state observation where supported. The configuration still needs the part database, and captures need clock/reset context. A practical experiment is to program a known test design, present a repeatable stimulus, and compare timestamped pin or logic-analyzer traces with the same virtual pins. Use board clocks or an on-design counter to align high-speed events. No board or cable was used in this study. [AMD configuration and readback, UG380](https://docs.amd.com/v/u/en-US/ug380) · [Gowin programming guide](https://cdn.gowinsemi.com.cn/UG290E.pdf) · [openFPGALoader](https://github.com/trabucayre/openFPGALoader)

**Give each new decoder feature an independent test.** Place a tiny known design, hold placement and routes fixed, vary one parameter, compare configuration frames, and predict a held-out variant. Repeat at a second site. Cross-check source RTL against the emitted model using identical vectors. Use formal equivalence on closed synchronous sections where initialization and primitive semantics are specified. The pilot's deliberately misordered clocks first failed at 167 ns. Flipping one bit in palette bank 0, address 63 changed RGB from `0xBF0` to `0xBF1` and failed at 8 ns. [Yosys EQY](https://yosyshq.readthedocs.io/projects/eqy/en/latest/)

**Configuration-time experiments.** To exercise pin-level JTAG loading, add a separate TAP and configuration controller with device-specific startup and reset transitions. Whole-image reload can instantiate a fresh model. For devices with partial reconfiguration, define which region and state survive each supported operation. For a fabric you design yourself, OpenFPGA can generate configuration-loading and fabric testbenches from the architecture description. [OpenFPGA fabric testbenches](https://openfpga.readthedocs.io/en/latest/manual/fpga_verilog/testbench/)

<!-- page -->
## Build sequence and acceptance tests

| Work area | Implemented | Further validation or development |
|---|---|---|
| Common execution | CPU-free clock and pin interface, RTL and supported raw configuration images on two families | Add independently characterized designs to each family importer. |
| Board I/O | Asynchronous SRAM, contention and validity masks in the shared runner. The Tang family project also exercises SPI, SDRAM, RGB and I²S devices. | Deliver timestamped changes to external Renode peripherals between monitor observations. |
| Papilio Duo capture | Physical SRAM register/state logic drives 13 palette memories. Every byte and selector is checked across read, write and idle. | Correlate measured package-pin transactions with simulation. |
| Papilio Duo video | A full 800 × 600 display raster from seeded memory matches independent VHDL, including blanking and sync. | Recover the DSP/FIFO/SPI path and compare pixels produced from commands. |
| Tang clocked logic | Two LUT placements and eight flip-flop modes at one register site, with data-pad pulls and output validity. | Characterize additional register sites, larger connected circuits and hard blocks. |
| More families | iCE40, ECP5, Artix-7, Spartan-7 and Spartan-6 images; Artix-7, Spartan-6 and Arria 10 netlists. | A Vivado-routed 7-series design. Spartan-6 hard blocks and a reference for its LUT memories. ECP5 block RAM. Netlists written by the vendor tools. |

The Papilio Duo display model now feeds its palettes exclusively from the eight recovered SRAM input registers. Its decoded state machine supplies the current and next states used by the pad strobes and FIFO interface. A swapped pair of data pads first diverged at 15 ns. [Original VGA and SRAM source](https://github.com/elkayem/Mandelbrot-Explorer/blob/264d275543c7eb54e194099491bbfbe7d7740ba6/VHDL/VgaSram.vhd)

### Run the accompanying pilot

Extract the ZIP on Linux and put Renode, Verilator, GNU Make and G++ on PATH. Keep the three project directories together and run the following command from FPGA-Emulation-Pilot.

```sh
python3 run.py
```

The `evidence` directory contains the per-case output and enable checks, the fault-injection observations and the independent decoder regression reports. The README documents the pin interface, external inputs and the commands for rebuilding from the published images.
