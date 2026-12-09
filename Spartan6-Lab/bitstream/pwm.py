"""Independent PWM expectations for the published breathing LED example."""

PERIOD = 128
DUTY_STEP = 1 << 19
STAGES = (0, 1, 16, 63, 64, 126, 127, 128, 129, 160, 192, 254, 255, 256)


def led_mask(cycle):
    if cycle == 0:
        return 0
    stage, phase = divmod(cycle - 1, DUTY_STEP)
    level = stage % PERIOD
    slot = phase % PERIOD
    high = slot < level if stage // PERIOD % 2 else slot > level
    return 0xFF if high else 0


def native_samples(lib, fpga):
    rows = []

    def observe(label, expected):
        rows.append((label, lib.s6_cycles(fpga), expected, lib.s6_leds(fpga)))

    observe("reset_boot", 0)
    lib.s6_reset(fpga, 0)
    previous = 0
    for stage in STAGES:
        start = stage * DUTY_STEP
        lib.s6_step(fpga, start - previous)
        for offset in range(1, PERIOD + 1):
            lib.s6_step(fpga, 1)
            observe(f"pwm_{stage}_{offset}", led_mask(start + offset))
        previous = start + PERIOD
    lib.s6_reset(fpga, 1)
    observe("reset_midrun", 0)
    lib.s6_step(fpga, PERIOD)
    observe("reset_held", 0)
    lib.s6_reset(fpga, 0)
    lib.s6_step(fpga, 1)
    observe("restart_before", 0)
    lib.s6_step(fpga, 1)
    observe("restart_after", 0xFF)
    return rows


def renode_plan(advance, observe, commands, cycles_per_us):
    observe("boot", 0, 0)
    commands.append("sysbus.fpga SetReset false")
    previous = 0
    for stage in STAGES:
        # Keep each measured interval inside a constant-duty step, including
        # the timer's synchronization tolerance at either end.
        start = (stage * DUTY_STEP // cycles_per_us // 10) * 10 + 100
        advance(start - previous)
        observe(f"pwm_{stage}_start", start)
        advance(200)
        previous = start + 200
        observe(f"pwm_{stage}_end", previous)
    commands.append("sysbus.fpga SetReset true")
    observe("reset_midrun", previous, 0)
    advance(20)
    previous += 20
    observe("reset_held", previous, 0)
    commands.append("sysbus.fpga SetReset false")
    advance(40)
    observe("restart_window", previous + 40)


def renode_duty(samples):
    """Check LED0 high clocks over actual sampled FPGA cycles."""
    duty = []
    for stage in STAGES:
        start = samples[f"pwm_{stage}_start"]
        end = samples[f"pwm_{stage}_end"]
        expected = sum(bool(led_mask(cycle)) for cycle in range(start["cycle"] + 1, end["cycle"] + 1))
        actual = end["led0_high_cycles"] - start["led0_high_cycles"]
        cycles = end["cycle"] - start["cycle"]
        duty.append({"stage": stage, "cycles": cycles, "expected_high_cycles": expected,
                     "observed_high_cycles": actual, "passed": cycles > 0 and expected == actual})
    reset_start, reset_end = (samples[label] for label in ("reset_midrun", "reset_held"))
    restart = samples["restart_window"]
    elapsed = restart["cycle"] - reset_end["cycle"]
    expected = sum(bool(led_mask(cycle)) for cycle in range(1, elapsed + 1))
    actual = restart["led0_high_cycles"] - reset_end["led0_high_cycles"]
    duty.append({"stage": "restart", "cycles": elapsed, "expected_high_cycles": expected,
                 "observed_high_cycles": actual,
                 "passed": elapsed > 0 and expected == actual
                 and reset_start["led0_high_cycles"] == reset_end["led0_high_cycles"]})
    return duty
