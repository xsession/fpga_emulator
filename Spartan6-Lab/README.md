# Spartan6 Lab

Version 0.8.0

## Replay a Spartan-6 bitstream in FPGA-only Renode

The Papilio Pro replay reconstructs two published XC6SLX9-TQG144 designs from their `.bit` files, including the clock path from P94 through BUFGMUX1 and GCLK1 to the LED logic. It checks the LED chaser and breathing LED PWM against their upstream Verilog in an FPGA-only Renode machine. The archive includes both bitstreams, source, pin constraints, and test evidence. See [BITSTREAM-REPLAY.md](BITSTREAM-REPLAY.md) for setup and results.

The Mandelbrot Explorer stress test uses a published Papilio Duo bitstream for the same Spartan-6 part. The runner exports the programmed switch map, decodes the PLL and BRAM port settings, checks the routed read-only controls on all 13 palettes, and verifies palette reads against the original VHDL in Verilator and Renode. It also reports the configuration and clock routes of the DSP48A1 sites. See [MANDELBROT-STRESS.md](MANDELBROT-STRESS.md) for scope and results.

## Cortex-M3 reference lab

Spartan6 Lab is a small Renode project for developing and debugging firmware that talks to an FPGA. The included ARM Cortex‑M3 firmware runs against a C# model with two configuration milestones, a command register, and a completion IRQ. The board, register map, and timings are reference fixtures for the virtual lab.

## Run the reference design

Install [Renode 1.17.1](https://github.com/renode/renode/releases/tag/v1.17.1) and Python 3.9 or later. An ARM ELF with debug symbols is already included. Run these commands from the extracted `Spartan6-Lab` directory:

```bash
python3 lab.py run normal
python3 lab.py run retry-timeout
python3 lab.py run retry-config-error
python3 lab.py run persistent-timeout
python3 lab.py run ready-before-deadline
python3 lab.py run ready-after-deadline
python3 lab.py run reset-during-command
```

On Windows, use `py -3` in place of `python3` if needed. If Renode is outside your PATH, pass its executable path. The Python launcher opens its result files relative to the project, so you can also call it from another working directory.

```powershell
py -3 lab.py run retry-timeout --renode "C:/Tools/Renode/renode.exe"
```

| Scenario | Monitor mode | FPGA on first attempt | Firmware outcome |
|---|---:|---|---|
| `normal` | 0 | `INIT_B` releases and `DONE` follows | `LAB-OK` after the first configuration and exchange |
| `retry-timeout` | 1 | `INIT_B` releases and `DONE` stays low | The 8 ms startup deadline expires. The second attempt configures and the exchange succeeds. |
| `persistent-timeout` | 2 | `DONE` stays low on both attempts | Firmware reports a startup failure after exhausting its two attempts. Exit code 1 is expected for this scenario. |
| `retry-config-error` | 3 | Initialization begins and configuration reports an error | Firmware retries configuration and then completes the exchange. |
| `ready-before-deadline` | 4 | `DONE` rises at 7.6 ms | Firmware completes the exchange on the first attempt. |
| `ready-after-deadline` | 5 | `DONE` is scheduled at 8.4 ms | The 8 ms startup deadline expires. Retrying cancels the old event, and `DONE` rises on the second attempt. |
| `reset-during-command` | 6 | An injected reset occurs 200 µs after the first command | Firmware verifies that the argument, result, busy flag, and IRQ pending flag are clear. It reconfigures the FPGA and submits a different payload. |

Each run saves `uart.log`, `renode.log`, `trace.json`, and the generated Monitor script under a unique `build/runs/` directory. The launcher reports exit code 0 for `LAB-OK`, 1 for a firmware-reported failure, or 2 for a runner error. The headless script advances 25 ms of virtual time. `--wall-timeout` bounds host-side startup and execution separately.

### Check the regression suite

```bash
python3 lab.py test
python3 lab.py test --case ready-after-deadline --case reset-during-command
```

`test` compares the complete UART transcript, FPGA event sequence, expected firmware exit code, and selected virtual timing intervals against `fixtures/renode.json`. Each timing assertion names its start and end events and gives the inclusive minimum and maximum elapsed times in microseconds. The runner reports the first divergence in each sequence. It exits 0 when all selected scenarios match their fixtures, including the deliberate firmware failure in `persistent-timeout`. A mismatch exits 1, and a runner failure exits 2.

`trace.json` records simulator version, SHA-256 hashes of simulation inputs, FPGA events in machine virtual microseconds, and ordered UART lines. Timing assertions use differences between FPGA event timestamps. UART lines establish the firmware's ordering and exit verdict. The expected traces are written against the example register and IRQ contract. Use independent board captures to establish expectations for a physical target.

The release archive includes the seven verified traces under `validation/`.

### Interactive debugging

```bash
renode renode/interactive.resc
```

The script loads the reference board and opens a UART analyzer. Before starting, select a scenario with `sysbus.fpga SetStartupFault N` using the Monitor mode from the table. Type `start` in the Renode Monitor. To debug firmware, run `machine StartGdbServer 3333` in the Monitor and connect ARM GDB with `target remote :3333`, using `firmware/reference.elf` for symbols. Set a breakpoint on `FPGA_IRQHandler` to inspect the response and acknowledgment.

### Rebuild the firmware

Put `arm-none-eabi-gcc` and its toolchain on PATH, then run `python3 lab.py build`. The build is freestanding and uses no C library. You can pass `--cc` to select the compiler executable. The reference target uses flash at `0x08000000`, SRAM at `0x20000000`, and USART2 at `0x40004400`. It includes only the platform components the example needs.

## Reference FPGA contract

The reference FPGA is a 32-bit MMIO peripheral at `0x60000000`. These offsets and values were created for this lab. Names such as `INIT_B` and `DONE` describe the modeled startup milestones. They are reported in a status register here.

| Offset | Register | Behavior |
|---:|---|---|
| `0x00` | CONTROL | Write `1` to restart configuration and clear the run-time state. Write `2` to submit the sampled argument once configured, idle, and with no pending acknowledgment. |
| `0x04` | STATUS | Bit 0 means `INIT_B` released. Bit 1 means `DONE`. Bit 2 means configuration error. Bit 3 means command busy. |
| `0x08` | ARGUMENT | 32-bit input, writable while configured and idle. |
| `0x0C` | RESULT | Updated when the command completes. The toy logic computes `argument XOR 0xA5A55A5A`. |
| `0x10` | IRQ_STATUS | Bit 0 is the pending completion interrupt. Write `1` to clear it. |
| `0x14` | ID | Constant `0x53364C42`. It identifies this reference model. |
| `0x18` | ATTEMPTS | Number of configuration restarts since the Renode device reset. |

Under normal conditions, Renode timers release initialization after 300 µs and complete configuration after 2.2 ms from the restart. The command completes after 400 µs and asserts a level IRQ wired to Cortex‑M external interrupt 6. The Cortex‑M handler reads `RESULT` and acknowledges the interrupt through `IRQ_STATUS`. The foreground code checks that it received exactly one completion and that the IRQ status cleared. An injected mid-command reset preserves the cumulative attempt counter and clears the configuration and run-time state. The firmware limits recovery to one reconfiguration and replay sequence per exchange.

The reference behavior is in `renode/Spartan6Reference.cs`, the board wiring is in `renode/reference.repl`, and the firmware is in `firmware/reference.c`. Renode records configuration events, command and response values, IRQ edges, and injected resets.

## Adapt it to a real Spartan‑6 board

1. Capture a cold boot and the first meaningful FPGA transaction. Record the FPGA part number, configuration source, clock direction, and the difference between `DONE` and application readiness.
2. Load a Renode platform that supports the actual host MCU and its peripherals. For an MMIO link, place the FPGA model at the correct address and match the firmware’s offsets, access widths, reset values, and interrupt wiring. For SPI or a GPIO-based link, replace the MMIO adapter with a model connected to the appropriate Renode controller or pins.
3. Give the C# model the observed startup and one transaction contract. On an XCF32P board that uses Master SelectMAP, the FPGA supplies the configuration clock. If the MCU only waits for readiness, model what the MCU observes. Add PROM traffic when the configuration bus itself is part of the task.
4. Load the real host firmware with `sysbus LoadELF @...` in your board script. Preserve your firmware’s usual observable result, such as a UART event or readback. The reference launcher interprets `LAB-OK` and `LAB-FAIL` from the demo firmware.
5. Replay the reference transaction on the physical board and in Renode. Once the interface matches, move specific logic to HDL co-simulation where the firmware needs to exercise its actual behavior.

The lab's fidelity ends at the example firmware interface. A board capture, the actual register map and IRQ wiring, or the RTL can provide the inputs for the next fidelity level.

## References

- [Renode peripheral modeling guide](https://renode.readthedocs.io/en/latest/advanced/writing-peripherals.html)
- [Renode platform description format](https://renode.readthedocs.io/en/latest/advanced/platform_description_format.html)
- [Renode HDL co-simulation](https://renode.readthedocs.io/en/latest/advanced/co-simulating-with-an-hdl-simulator.html)
- [AMD Spartan‑6 Configuration User Guide UG380](https://docs.amd.com/api/khub/documents/~cZEJpQs2FyMldtiTCZfOQ/content)
