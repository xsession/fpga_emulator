# FPGA emulation environment for Renode · v0.8.0

Run designs for Tang Nano 20K, Spartan-6, Lattice iCE40 and ECP5, Artix-7, Spartan-7 and Arria 10 in an FPGA-only Renode machine. The shared runner accepts RTL, recovered HDL, configuration images and vendor implementation netlists.

On Linux x86-64, put Python 3.10 or later, Renode, Verilator, GNU Make and G++ on PATH. Extract the three project directories next to one another in a path without spaces.

```sh
cd FPGA-Emulation-Pilot
python3 run.py --case tang-lut
python3 run.py --case tang-ff
python3 run.py --case mandelbrot-video
```

Run all twenty-eight cases with `python3 run.py`. The Lattice cases also need Project IceStorm, Project Trellis and Yosys on PATH; the OSS CAD Suite has all three. The twelve 7-series image cases need `XRAY_DB` set to a checkout of the Project X-Ray database, and the Spartan-6 image case needs `PRJCOMBINE_SPARTAN6` set to the Project Combine file `databases/spartan6.txt`. Each invocation prints its output directory. The Spartan-6 video case produces a full raster in `trace.bin` and compares its RGB444 and sync pins with the original VHDL. The Tang cases read LUT, flip-flop or input-pull fuses from Gowin `.fs` files and observe QN88 pin 15. To exercise all twelve packaged register images, run `python3 tools/tang_ff_campaign.py --simulate` from the pilot directory.

| Directory | Contents |
|---|---|
| [FPGA-Emulation-Pilot](FPGA-Emulation-Pilot/README.md) | Shared runner, runnable cases, raw image importers, test vectors, VGA export and validation results |
| [TangNano20K-Renode](TangNano20K-Renode/README.md) | Board device models, Gowin mapping experiments, controlled configuration images and board correlation tools |
| [Spartan6-Lab](Spartan6-Lab/README.md) | XC6SLX9 bitstream, routing and hard-block recovery utilities, example images and original lab tests |

The Mandelbrot display test seeds external SRAM with a deterministic image and exercises writes at the pixel FIFO interface. Its capture state machine, SRAM input registers and 13 palette memories come from the published bitstream. The fractal DSP pipeline, SPI command path and physical board correlation remain open. The Tang importers cover two calibrated LUT placements and one flip-flop placement with its data input pad. The LED counter has a separate recovered HDL case.

## Families added in v0.6.0

| Family | Entry | What runs |
|---|---|---|
| Lattice iCE40 | Bitstream, through IceStorm | Whole routed designs: logic, carry, registers, block RAM |
| Lattice ECP5 | Bitstream, through the Trellis database | Logic and carry slices, registers, global clocks, plain pads. Block RAM, DSP, PLLs and tristate pads stop the import by name. |
| Artix-7, Spartan-7 | Bitstream, through the Project X-Ray database | Slice logic, carry, registers, wide multiplexers, pads, BUFG and BUFH clock paths; since v0.7.0 block RAM, LUT RAM, shift registers, DSP48E1, DDR pad registers, tristate pads, and PLL or MMCM outputs that are the input clock or an even division of it. FIFO and ECC block RAM modes, serialisers and other clock ratios stop the import by name. |
| Artix-7, Spartan-7 | Implementation netlist of 7-series primitives | Logic, carry, registers, buffers on the open Yosys models. Block RAM needs the Vivado library. |
| Spartan-6 | Netlist of library primitives | Same open models. |
| Spartan-6 | Bitstream, through the Project Combine database (since v0.8.0) | Slice logic, carry, registers, wide multiplexers, pads with their output cells, inverters, the BUFIO2, BUFGMUX, clock spine and clock row path. LUT memories and shift registers are written but not compared with vendor tools. Block RAM, DSP48A1, DCM, PLL, input registers, IODELAY and SERDES are refused by name. |
| Arria 10 | Quartus post-fit netlist | Plain ALM logic, arithmetic and registers on open atom models. No open description of the programming file exists. |

The 7-series reader was checked on designs placed and routed with nextpnr-xilinx (openXC7) for the XC7A35T and XC7S50, and on a Vivado-made harness image. Each hard block was compared with a reference over 20,000 cycles in simulation and runs as a case in Renode. No Vivado-routed logic has been run. The Artix-7, Spartan-6 and Arria 10 test netlists were built with Yosys, not with the vendor tools. [Details](FPGA-Emulation-Pilot/README.md#lattice-artix-7-and-arria-10)

To check the contents of the extracted archive from its root, run `sha256sum -c SHA256SUMS`.
