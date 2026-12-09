# FPGA emulation environment for Renode · v0.5.0

Run designs for Tang Nano 20K and Spartan-6 in an FPGA-only Renode machine. The shared runner accepts RTL, recovered HDL and configuration images for the included LUT, flip-flop and video designs.

On Linux x86-64, put Python 3.10 or later, Renode, Verilator, GNU Make and G++ on PATH. Extract the three project directories next to one another in a path without spaces.

```sh
cd FPGA-Emulation-Pilot
python3 run.py --case tang-lut
python3 run.py --case tang-ff
python3 run.py --case mandelbrot-video
```

Run all nine cases with `python3 run.py`. Each invocation prints its output directory. The Spartan-6 video case produces a full raster in `trace.bin` and compares its RGB444 and sync pins with the original VHDL. The Tang cases read LUT, flip-flop or input-pull fuses from Gowin `.fs` files and observe QN88 pin 15. To exercise all twelve packaged register images, run `python3 tools/tang_ff_campaign.py --simulate` from the pilot directory.

| Directory | Contents |
|---|---|
| [FPGA-Emulation-Pilot](FPGA-Emulation-Pilot/README.md) | Shared runner, runnable cases, raw image importers, test vectors, VGA export and validation results |
| [TangNano20K-Renode](TangNano20K-Renode/README.md) | Board device models, Gowin mapping experiments, controlled configuration images and board correlation tools |
| [Spartan6-Lab](Spartan6-Lab/README.md) | XC6SLX9 bitstream, routing and hard-block recovery utilities, example images and original lab tests |

The Mandelbrot display test seeds external SRAM with a deterministic image and exercises writes at the pixel FIFO interface. Its capture state machine, SRAM input registers and 13 palette memories come from the published bitstream. The fractal DSP pipeline, SPI command path and physical board correlation remain open. The Tang importers cover two calibrated LUT placements and one flip-flop placement with its data input pad. The LED counter has a separate recovered HDL case.

To check the contents of the extracted archive from its root, run `sha256sum -c SHA256SUMS`.
