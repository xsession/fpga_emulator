# Mandelbrot Explorer bitstream stress test

The test uses the published `mandlebrottop.bit` for Papilio Duo LX9 and the same XC6SLX9-TQG144 part used by the Papilio Pro replay. The full design contains a DSP-based fractal engine, multiple clock domains, a FIFO, an external SRAM framebuffer, an SVGA pipeline, and SPI input. The test drives the FPGA palette subsystem through an FPGA-only Renode peripheral. [Pinned upstream project and VHDL](https://github.com/elkayem/Mandelbrot-Explorer/tree/264d275543c7eb54e194099491bbfbe7d7740ba6)

| Test | Result |
|---|---|
| Configuration packet read and IDCODE | Passed, `0x04001093` |
| Original fpgatools baseline | Stopped at the default-bit check before routing extraction |
| Patched routing export | 23,250 programmed switches, including 279 bidirectional switches |
| SRAM data pin configuration | All 8 data pins export both a receiver and an output driver |
| Clock configuration | P94 at 32 MHz, north PLL CLKOUT0 at 200 MHz, and 13 programmed paths from GCLK12 to the palette BRAM clock inputs |
| BRAM inventory | 32 blocks examined, 7 with nonzero initialization |
| Palette RAMB8 ports | 13 independent TDP halves, x18 port A, port B disabled, and no optional output register |
| Palette control routes | All 13 have enable high, reset and both write enables low, and the same eight address nets |
| BRAM data against VHDL | All 3,328 RGB444 words matched across 13 palettes |
| Native clocked reads | 6,656 checks passed across all addresses and 13 decoded power-up values passed |
| FPGA-only Renode | 104 output and timing samples passed, covering four addresses in every palette |
| DSP48A1 configuration | 12 sites with MREG and PREG set and a verified GCLK12 route. Six select B-input cascade and six have fully resolved OPMODE inputs. |

Two spine bits assumed set by the original decoder were clear in the image. They were at `(row, major, minor, bit) = (0, 0, 3, 66)` and `(2, 0, 3, 66)`. The patched reader accepts both observed spine values and retains the three non-spine signature checks. It also uses the same INT_IOI switch endpoints as the routing model, recovering the tie-high switch at `y2 x7` where extraction previously stopped. The SRAM data pins use a shared single-ended receiver field alongside the output drive settings. The original decoder is run first to keep its failure reproducible.

The clock reader decodes the BUFIO2 and PLL input, feedback, and output selectors. The PLL multiplies by 25, uses an input divide of 1, and divides CLKOUT0 by 4. CLKOUT0 passes through CMT channel 11 and BUFGMUX12 to GCLK12. The report lists each programmed horizontal branch and local switch to the palette BRAM clock pin. The route and counter field coordinates were checked against [the pinned Project Combine Spartan-6 database](https://github.com/prjunnamed/prjcombine/blob/234343d23e737e57f2727630e19008b509d7d522/databases/spartan6.txt).

## Recovered hard-block behavior

The BRAM parser recovers both 512-word halves of each initialized block, with 16 data bits and two parity bits per word. The palette ports use synchronous x18 reads on rising CLKA with the optional output register disabled. The generated SystemVerilog has one read port for each decoded half and initializes its output from the corresponding INIT_A. The routed ninth word-address bit is zero, so the upstream VHDL comparison covers the 256 reachable RGB444 values per palette. [AMD Spartan-6 Block RAM User Guide UG383](https://docs.amd.com/v/u/en-US/ug383)

All 13 palettes share the same ordered set of eight routing components. The report traces their slice output endpoints to AQ, AMUX, BQ, BMUX, CQ, CMUX, DQ and DMUX at `y37 x6`, slice 1. Renode drives the address bus and palette selector at the boundary of the reconstructed subsystem. Upstream SRAM data capture and downstream VGA selection remain outside the replay.

The DSP decoder reads A/B input registers, multiplier and output pipeline registers, B-input cascade selection, and related fields. Twelve sites enable MREG and PREG and receive GCLK12 through the decoded horizontal branches. Of their OPMODE inputs, six resolve entirely to routed constants. Three have `0x01` and three have `0x05`. The report lists each bit whose routed constant could be established. It leaves unresolved bits open, including inputs used by the cascade stages. [AMD Spartan-6 DSP48A1 Slice User Guide UG389](https://docs.amd.com/v/u/en-US/ug389)

## Research findings and remaining boundaries

| Source | Finding for this bitstream |
|---|---|
| [Project Combine Spartan-6 database](https://github.com/prjunnamed/prjcombine/blob/234343d23e737e57f2727630e19008b509d7d522/databases/spartan6.txt) | Associates RAMB8 and DSP48A1 settings and pin muxes with frame bits. The Lab combines those fields with the original bitstream's routed switch graph. |
| [Pinned Mandelbrot Explorer VHDL](https://github.com/elkayem/Mandelbrot-Explorer/tree/264d275543c7eb54e194099491bbfbe7d7740ba6/VHDL) | Provides independent palette tables. The published tree references `mult35`, `fifo`, and `clk_manager` without their implementations, so full source equivalence needs more than the published VHDL tree. |
| [XC6SLX9 open place-and-route project](https://github.com/ellisgl/xc6slx9-pnr/tree/09f0939184e91862b217953b57e50731011c7367) | Provides a separate chip database export and bitstream writer for comparison. Its documentation identifies DSP48A1 cascades as a packer limitation at this revision. |

PLL startup and lock behavior, DSP arithmetic and cascaded data lanes, SRAM transactions, FIFO, SPI and VGA output remain outside the tested replay.

## Reproduce the test

Install Python 3.9 or later, Git, GCC with C++20, GNU Make, Verilator, and Renode on Linux. The recorded test used Verilator 5.032 and Renode 1.17.1.

```sh
python3 replay_mandelbrot.py
```

The runner fetches the pinned inputs and checks the published bitstream's SHA-256. Pass `--source /path/to/Mandelbrot-Explorer` and `--fpgatools /path/to/fpgatools` to reuse local checkouts. Use a fresh `--out` path to repeat a run. The default `build/mandelbrot/` directory contains the original and patched decoder logs, routing floorplan and pin connectivity, BRAM contents and hard-block configuration words, generated palette HDL, native model, Renode script and log, and `stress-report.json`.

The runner returns success when the routing checks and palette regression pass. The report retains the original decoder result in `full_fabric_decode`, the patched result in `routing_export`, and the memory and DSP configuration in `hard_blocks`. The release includes the captured report, configuration words, nets and decoder diagnostics under `validation/bitstream/mandelbrot/`. Run `python3 -m unittest test_mandelbrot_clock test_mandelbrot_blocks` to check the recorded configuration and failure cases.
