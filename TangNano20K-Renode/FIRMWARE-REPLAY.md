# Replay Sipeed's Tang Nano 20K LED bitstream

The board uses the GW2AR-LV18QN88C8/I7. Sipeed's published configuration is a Gowin `.fs` image. The FPGA-only Renode machine runs a gate model reconstructed from that image. A separate Verilator build of Sipeed's original Verilog provides the reference.

- [Download blink_led.fs](https://raw.githubusercontent.com/sipeed/TangNano-20K-example/e23949a0a77381b94960cbc4e97a7c5e5ba8d222/led/blink_led/blink_led.fs)
- [View the matching example directory](https://github.com/sipeed/TangNano-20K-example/tree/e23949a0a77381b94960cbc4e97a7c5e5ba8d222/led/blink_led)
- SHA-256 `3df3ada7d53e1541f6268b18a9081d0846e76244266dacac8af014538229d13e`

## Run the regression

From the project directory on Linux or WSL2, put Renode, Verilator, GNU Make, and a C++20 compiler on PATH. Create an isolated decoder environment with Python 3.11 or later.

```sh
python3 -m venv .venv-unpack
.venv-unpack/bin/python -m pip install -r decoder-requirements.txt yowasp-yosys==0.71.0.0.post1285
PATH="$PWD/.venv-unpack/bin:$PATH" .venv-unpack/bin/python replay_vendor.py
```

The program downloads the published image, Verilog, and constraints and checks all three SHA-256 digests before decoding. Use `--example-dir /path/to/led/blink_led` with a local copy. Use a fresh `--out` path to repeat a run. With a custom tool installation, pass `--renode`, `--verilator`, `--yosys`, and `--unpacker` as needed.

The output directory contains the original and normalized structural Verilog, the compiled model under `image-model/libdecoded.so`, the Renode log, and `replay.json`. To observe the image interactively after a successful run, use the normal board launcher.

```sh
python3 tang.py run --model build/vendor-blink/image-model/libdecoded.so
```

In the Renode Monitor, query the LED mask as simulated time advances.

```text
emulation RunFor "0.49999"
sysbus.fpga GetLeds
emulation RunFor "0.00002"
sysbus.fpga GetLeds
```

The two reads return `0` and `1`. The latter means LED0 is lit and its active-low FPGA output is low.

## Expected result

The 27 MHz oscillator feeds package pin 4. LED0 is on package pin 15. The source initializes LED0 off. The counter visits 0 through 13,500,000, and a registered terminal-count flag controls the LED on the next rising edge.

| Rising edges since start | Approximate virtual time | LED0 after this edge |
|---:|---:|---|
| 0 | 0 s | Off |
| 13,500,002 | 0.5 s | On |
| 27,000,003 | 1.0 s | Off |
| 40,500,004 | 1.5 s | On |

The native comparison samples the exact cycles around all three transitions against the original RTL and the state predicted from the source. Renode samples on either side of each transition at its 10 µs synchronization interval. See the included `mapping-evidence/vendor-blink/replay.json` for the recorded results.

## What the replay reconstructs

| Feature | Reconstruction |
|---|---|
| Clock input | The decoded I/O buffer and fabric route connect the oscillator to `R28C1_CLK0`, which feeds `TLBDCLK2`. |
| Global clocks | The frame bits select spines 1, 9, and 17 from that input. Each tap's fuse pattern matches several candidate spines in the decoder database. The replay uses the candidate enabled by the corresponding central mux. |
| Counter | The replay reads the 22 arithmetic LUT truth tables that Apicula emits as named ALUs. It lowers their original fuse values into propagate, generate, sum, and carry logic. Two chain-head LUTs come from Apicula's raw decode. |
| LED register | The slice attributes specify inverted local set/reset at R29C27. The replay applies that polarity to the decoded register input and retains the decoded route to LED0. |

This replay targets the pinned example. It models two unrouted ALU inputs as high and the chain head carry-in as low. The three ties agree with the source comparison and await electrical verification. The results describe digital behavior in Verilator and Renode. Full-fabric mapping, routed timing, and physical Tang Nano 20K correlation remain open.
