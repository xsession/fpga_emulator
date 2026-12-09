# Spartan-6 bitstream replay in Renode

Both examples use a Papilio Pro with the Xilinx Spartan-6 XC6SLX9-TQG144 and a LogicStart MegaWing. The machine contains the FPGA peripheral and the Renode system-bus namespace. The FPGA model is reconstructed from configuration frames. Each original Verilog design provides an independent reference.

| Example | Behavior | Published image |
|---|---|---|
| `chaser` | One LED sweeps back and forth across eight outputs | [knightrider.bit](https://raw.githubusercontent.com/defano/digital-design/2e449bda8ce91f217087a9e098cf55f31f607aff/knight-rider/papilio/knightrider.bit) |
| `pwm` | All eight LEDs fade together using pulse-width modulation | [breathingled.bit](https://raw.githubusercontent.com/defano/digital-design/2e449bda8ce91f217087a9e098cf55f31f607aff/breathing-led/papilio/breathingled.bit) |

The archive includes both original images, shared pin constraints, both Verilog designs, and the MIT notice in `bitstream/example/`. Each run checks the three inputs for its selected example against the published SHA-256 digests.

## Run the regression

Install Python 3.9 or later, Git, GCC with C++20, GNU Make, Verilator, and Renode on Linux. On Windows, use a WSL2 Linux distribution. The test used Renode 1.17.1 and Verilator 5.032.

From the extracted `Spartan6-Lab` directory, run:

```sh
python3 replay_bitstream.py
python3 replay_bitstream.py --example pwm
```

The runner fetches the pinned fpgatools revision, builds independent Verilator models from the image and the source, compares their output, and runs the decoded model in Renode. The default output paths are `build/bitstream-replay` and `build/pwm-replay`. Pass `--fpgatools /path/to/checkout` to reuse a local checkout at commit `b7fdb3e48edf7548ef4f2c38c66aa5bcc879c616`. Pass `--renode` and `--verilator` if they are outside PATH. Use a fresh `--out` path to repeat a run.

The output directory contains the decoded floorplan, connected package and slice pins, generated Verilog, native models, Renode Monitor script and log, and `replay.json`. To observe the same design in an interactive Renode Monitor, start Renode from the project directory and run the commands below. Replace the shared library path with the absolute path from your run.

```text
include @bitstream/setup.resc
sysbus.fpga LoadModel "/absolute/path/to/build/bitstream-replay/decoded-model/obj/libreplay.so"
sysbus.fpga GetLeds
sysbus.fpga SetReset false
emulation RunFor "0.06556"
sysbus.fpga GetLeds
```

The LED mask starts at `0x80` while reset is asserted and reads `0x40` after the first transition. `SetReset true` drives package pin P114 low and returns the mask to `0x80` immediately. Release reset to restart the animation.

## LED chaser

The constraints specify a 32 MHz clock on P94. The source's 21-bit counter advances the animation every 2,097,152 clocks, or **65.536 ms**.

| Clock cycles after reset release | LED mask | LED |
|---:|---:|---:|
| 0 | `0x80` | 7 |
| 2,097,152 | `0x40` | 6 |
| 14,680,064 | `0x01` | 0 |
| 16,777,216 | `0x02` | 1 |
| 29,360,128 | `0x80` | 7 |
| 31,457,280 | `0x40` | 6 |

The regression checks one clock before, at, and one clock after each of 15 transitions. It also checks asynchronous reset, reset hold, and the first transition after release. Renode samples on either side of each transition and allows one 10 µs synchronization interval for its observed clock count. Recorded results are in `validation/bitstream/chaser/`.

## Breathing LED PWM

The PWM period is 128 clocks, or **4 µs** at 32 MHz. The width changes every 524,288 clocks, or **16.384 ms**. A full fade from bright to dark and back takes **4.194304 s**.

| Duty step from reset release | LED0 high clocks per 128-clock period |
|---:|---:|
| 0 | 127 |
| 63 | 64 |
| 127 | 0 |
| 128 | 0 |
| 192 | 64 |
| 255 | 127 |

The native test compares all 128 cycles of each of 14 PWM periods across the fade, then verifies reset and restart. In Renode, each duty check subtracts the LED0 high-cycle counters at the start and end of the observation window. That gives the exact PWM high-clock count while the Monitor samples at 10 µs intervals. The Monitor command `sysbus.fpga GetLed0HighCycles` returns the cumulative high-clock count since model load. To use it interactively, load the native model under `build/pwm-replay/decoded-model/obj/libreplay.so` and release reset. The recorded windows and reset checks are in `validation/bitstream/pwm/`.

## Reconstruction and scope

| Feature | What the replay uses |
|---|---|
| Package routing | The decoder reads 369 programmed switches for the chaser and 387 for PWM. The PWM path uses an inter-tile logic-input tap and a top-edge routing turnback. Two bidirectional switches in the PWM image appear in the decoded floorplan and are joined as conductive connections. The original UCF identifies the package pins. |
| LUTs | The decoder reads the LUT configuration from the original image. For a split LUT, the replay joins the two 32-bit halves and selects the half for the O6 output with its decoded A6 input. |
| Sequential logic | The LED cones include 30 reachable flip-flops for the chaser and 28 for PWM. Carry, data, enable, reset routing, and the configured set/reset values determine their behavior. The decoder represents some default O6 register mux choices implicitly. |
| Clock routing | Configuration bits and routed connections establish the path from the P94 oscillator through BUFGMUX1 input I0, GCLK1, and the horizontal clock branches to every reachable LED register. |

### Clock path

The board constraints provide the oscillator frequency. The configuration supplies the path. On both images, type-2 IOB word 760 is `0x0020`. Its regional selector picks the P94 input directly in `CLK_E`. The center clock mux in frame row 2, major 9, minor 25 has code `0100` for BUFGMUX1 I0 and `0000` for I1. I0 selects the east regional clock. The select line is an inverted pull-up, so it holds the mux on I0. The output follows the configured north-right HCLK fold to the slice clock inputs.

The `clock_route` section of `replay.json` lists the decoded fields, wire coordinates, programmed switches, active HCLK branches, and register sites. The generated Verilog uses a named GCLK1 signal for the registers. The checks reject unsupported input selections, a disconnected path, or registers outside the verified clock domain.

Run the clock path regression against the bundled decoder output with `python3 -m unittest test_clock_route`. It checks both fixtures and simulates failures in the selector bits, input connectivity, regional distribution, and a register clock connection.

The Spartan-6 clock field definitions and package mapping were cross-checked against the Project Combine database at revision `234343d23e737e57f2727630e19008b509d7d522`. The replay runner needs only fpgatools. [Project Combine Spartan-6 database](https://github.com/prjunnamed/prjcombine/blob/234343d23e737e57f2727630e19008b509d7d522/databases/spartan6.txt) · [Spartan-6 clocking resources guide, UG382](https://docs.amd.com/api/khub/documents/uZmELOYPcEuAutWXD8u6FA/content)

This replay supports the two bundled uncompressed images and their static clock selection. Dynamic clock switching, propagation delays, electrical effects, physical Papilio Pro correlation, and general Spartan-6 bitstream support remain open.

[Spartan-6 configurable logic block guide, UG384](https://docs.amd.com/api/khub/documents/rwv96epRtR2oqLtHAG1jyQ/content) · [fpgatools decoder](https://github.com/Wolfgang-Spraul/fpgatools/tree/b7fdb3e48edf7548ef4f2c38c66aa5bcc879c616)
