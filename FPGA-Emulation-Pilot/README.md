# FPGA emulation pilot for Renode

Run Tang Nano 20K, Papilio Pro and Papilio Duo designs through the same FPGA-only Renode machine. The runner imports the Tang LUT and register probes from Gowin `.fs` files and the Mandelbrot capture logic and palettes from a Spartan-6 `.bit` file. Other cases supply RTL or recovered HDL. [Architecture and device coverage](ARCHITECTURE.md)

## Run the nine cases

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

## Model boundary

| Case | Clock A | Connector into the model | Observed connector |
|---|---:|---|---|
| `tang-blink` | 27 MHz | Clock mapped to QN88 pin 4 | Lane 0 gives the raw level of pin 15. Low lights LED0. |
| `tang-lut` | 27 MHz board clock | Four combinational inputs on QN88 pins 42, 48, 87 and 88 | Raw pin 15 for each of the 16 input values |
| `tang-ff` | 27 MHz board clock | External clock on pin 42, data on 48, control on 87 and enable on 88 | Q on pin 15, with known-state and data-pad probes |
| `spartan-chaser` | 32 MHz | Clock P94 and active-low reset on input lane 0 | Eight active-high LEDs |
| `mandelbrot-palettes` | 200 MHz | Eight address bits and a four-bit bank selector supplied at the palette subsystem | Twelve RGB bits from a selected synchronous read port |
| `dual-clock` | 27 MHz | Clock B runs at 15 MHz. Input bit 0 enables counting and bit 1 enables the low output byte. | Counter and its value sampled by clock B |
| `async-sram` | 1 MHz | Five address bits, CE/OE/WE and an eight-lane resolved bus | Known data, enables, overlap and contention |
| `mandelbrot-capture` | 200 MHz | Resolved SRAM pads and three branch signals | Physical current and next state, capture enable, address, RGB and bus status on every clock |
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

1. Copy `cases/dual-clock` into a directory named for your design. Give `top.sv` a top module named `fpga_top` with the same five ports. Instantiate your DUT and connect its clock, inputs, outputs, and output-enable signals. List all HDL source paths in `case.json` and specify the two clock frequencies in hertz. A zero second frequency disables clock B. The supported range for each enabled clock is 1 Hz to 500 MHz.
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
