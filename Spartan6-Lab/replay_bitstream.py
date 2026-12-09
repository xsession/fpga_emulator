#!/usr/bin/env python3
"""Replay a published Papilio Pro XC6SLX9 bitstream in FPGA-only Renode."""

import argparse
from contextlib import contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

from bitstream import pwm
from bitstream.fabric import Fabric
from lab import ROOT, executable


ASSETS = ROOT / "bitstream"
EXAMPLE = ASSETS / "example"
FPGATOOLS_URL = "https://github.com/Wolfgang-Spraul/fpgatools.git"
FPGATOOLS_COMMIT = "b7fdb3e48edf7548ef4f2c38c66aa5bcc879c616"
SOURCE_COMMIT = "2e449bda8ce91f217087a9e098cf55f31f607aff"
EXAMPLES = {
    "chaser": ("knightrider", {
        "knightrider.bit": "182f820858e316ed3392909ee893069340e8da076e792fa978cadb0d65d6477e",
        "knight-rider.v": "1d4447025570c2378347062f31bbb245a2588cdcaa0de07190279f2ef6cce561",
    }),
    "pwm": ("breathingled", {
        "breathingled.bit": "8685ac2fffa8330d18e2c61eab00de741f0313954a90f41f92ef39a033ed9f5d",
        "breathing-led.v": "5b981aa126c37d887c2e91b54d8d6227fda8770cf61b274f71e385938609ad04",
    }),
}
CONSTRAINT_SHA = "5ae52a4615e4be7f25d7fe11f3729146eb734ec1b774ee6a9fb0fd8d6869778e"
CLOCK_HZ = 32_000_000
CYCLES_PER_US = CLOCK_HZ // 1_000_000
SYNC_US = 10
SYNC_CYCLES = SYNC_US * CYCLES_PER_US
INTERVAL = 1 << 21
TRANSITIONS = 15


def command(args, log, timeout, cwd=None, env=None):
    with log.open("ab") as stream:
        result = subprocess.run(args, stdout=stream, stderr=subprocess.STDOUT, cwd=cwd,
                                env=env, timeout=timeout, check=False)
    if result.returncode:
        raise ValueError(f"{Path(args[0]).name} exited with status {result.returncode}. See {log}.")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_decoder(args, out, *, routing=False):
    checkout = args.fpgatools
    log = out / "decoder-build.log"
    if checkout is None:
        checkout = out / "fpgatools"
        if not checkout.exists():
            command(["git", "clone", "--no-checkout", FPGATOOLS_URL, checkout], log, args.timeout)
            command(["git", "-C", checkout, "checkout", "--detach", FPGATOOLS_COMMIT], log, args.timeout)
    revision = subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"],
                                       timeout=args.timeout, text=True).strip()
    if revision != FPGATOOLS_COMMIT:
        raise ValueError(f"Expected fpgatools commit {FPGATOOLS_COMMIT}, found {revision}.")
    libs = checkout.resolve() / "libs"
    names = [f"libfpga-{name}.so" for name in ("bit", "floorplan", "model", "control")]
    cc = executable(args.cc)
    command(["make", "-C", libs, "-j2", f"CC={shlex.quote(cc)} -fcommon", *names], log, args.timeout)
    extra = []
    if routing:
        # Compile the scoped decoder changes from the pinned source. The existing
        # checkout and its libraries remain separate from this decoder executable.
        source = out / "bit_frames.c"
        source.write_bytes(subprocess.check_output(
            ["git", "-C", checkout, "show", f"{FPGATOOLS_COMMIT}:libs/bit_frames.c"], timeout=args.timeout,
        ))
        command(["git", "apply", "--no-index", ASSETS / "fpgatools-routing.patch"],
                log, args.timeout, cwd=out)
        obj = out / "bit_frames.o"
        command([cc, "-O2", "-fcommon", "-I", libs, "-c", source, "-o", obj], log, args.timeout)
        extra.extend(["-DS6_HARD_BLOCK_WIRES", obj])
    decoder = out / ("decode-routing" if routing else "decode")
    command([cc, "-Wall", "-Wextra", "-Werror", "-I", libs, ASSETS / "decode.c",
             *extra, "-L", libs, "-Xlinker", "-rpath", "-Xlinker", libs,
             *[f"-l:{name}" for name in names], "-o", decoder], log, args.timeout)
    return decoder


def decode(args, out, image):
    decoder = build_decoder(args, out)
    floorplan, connections = out / "floorplan.json", out / "connected-pins.txt"
    log = out / "decode.log"
    command([decoder, image, floorplan, connections], log, args.timeout)
    diagnostic = log.read_text(encoding="utf-8").splitlines()
    # The pinned decoder logs this diagnostic but still emits the programmed
    # switch. The connectivity exporter joins the bidirectional endpoints.
    bidir_warning = "#E bit_frames.c:1716 BIDIR not supported yet"
    if any(line.startswith("#E") and line != bidir_warning for line in diagnostic):
        raise ValueError(f"Decoder reported an error. See {log}.")
    constraints = (EXAMPLE / "papilio-pro.ucf").read_text(encoding="utf-8")
    pads = {port.lower(): pin for port, pin in re.findall(r'(?im)^NET\s+(\S+)\s+LOC="(P\d+)"', constraints)}
    model = out / "decoded.v"
    fabric = Fabric(floorplan, connections, pads)
    bidir = [sw for net in fabric.plan["nets"] for sw in net if sw.get("bidir")]
    if diagnostic.count(bidir_warning) != len(bidir):
        raise ValueError(f"Bidirectional switch diagnostics disagree with {floorplan}.")
    evidence = fabric.export(model)
    return model, {"pads": pads, "decoded_verilog_sha256": digest(model),
                   "floorplan_sha256": digest(floorplan), "bidirectional_switches": bidir, **evidence}


def build_model(args, directory, source, reference=False, runtime="runtime.cpp"):
    directory.mkdir()
    flags = ["-Wno-IMPLICIT"] if reference else []
    command([executable(args.verilator), "--cc", "--exe", "--build", *flags,
             "--top-module", "s6_design", "--prefix", "Vfpga", "--Mdir", directory / "obj",
             "-j", "2", "-CFLAGS", "-fPIC -std=c++20", "-LDFLAGS", "-shared",
             "-o", "libreplay.so", *source, ASSETS / runtime],
            directory / "build.log", args.timeout)
    return directory / "obj/libreplay.so"


@contextmanager
def native_model(path, model_io=False):
    lib = ctypes.CDLL(str(path))
    ptr = ctypes.c_void_p
    symbols = {
        "s6_create": ([], ptr),
        "s6_destroy": ([ptr], None),
        "s6_reset": ([ptr, ctypes.c_int], None),
        "s6_step": ([ptr, ctypes.c_uint32], None),
        "s6_cycles": ([ptr], ctypes.c_uint64),
    }
    if model_io:
        symbols["s6_set_inputs"] = ([ptr, ctypes.c_uint32], None)
        symbols["s6_outputs"] = ([ptr], ctypes.c_uint32)
    else:
        symbols["s6_leds"] = ([ptr], ctypes.c_uint32)
    for name, (parameters, returns) in symbols.items():
        method = getattr(lib, name)
        method.argtypes, method.restype = parameters, returns
    instance = lib.s6_create()
    if not instance:
        raise ValueError(f"Could not initialize {path}.")
    try:
        yield lib, instance
    finally:
        lib.s6_destroy(instance)


def expected_leds(cycle):
    phase = (cycle // INTERVAL) % 14
    return 1 << abs(7 - phase)


def native_samples(model, example):
    with native_model(model) as (lib, fpga):
        if example == "pwm":
            return pwm.native_samples(lib, fpga)
        rows = []

        def observe(label, expected):
            rows.append((label, lib.s6_cycles(fpga), expected, lib.s6_leds(fpga)))

        observe("reset_boot", 128)
        lib.s6_reset(fpga, 0)
        previous = 0
        for index in range(1, TRANSITIONS + 1):
            for delta in (-1, 0, 1):
                cycle = index * INTERVAL + delta
                lib.s6_step(fpga, cycle - previous)
                observe(f"edge_{index}_{delta + 1}", expected_leds(cycle))
                previous = cycle
        lib.s6_reset(fpga, 1)
        observe("reset_midrun", 128)
        lib.s6_step(fpga, 1)
        observe("reset_held", 128)
        lib.s6_reset(fpga, 0)
        lib.s6_step(fpga, INTERVAL - 1)
        observe("restart_before", 128)
        lib.s6_step(fpga, 1)
        observe("restart_after", 64)
        return rows


def renode_samples(args, out, model):
    script = out / "run.resc"
    commands = ["include @platform/setup.resc", "peripherals",
                f"sysbus.fpga LoadModel {json.dumps(str(model))}"]
    expected = {}

    def observe(label, microseconds, leds=None):
        commands.append(f'sysbus.fpga Report "{label}"')
        expected[label] = microseconds * CYCLES_PER_US, leds

    def advance(microseconds):
        commands.append(f'emulation RunFor "{microseconds // 1_000_000}.{microseconds % 1_000_000:06d}"')

    if args.example == "pwm":
        pwm.renode_plan(advance, observe, commands, CYCLES_PER_US)
    else:
        chaser_plan(advance, observe, commands)
    commands.append("sysbus.fpga UnloadModel")

    # Keep the runnable Monitor inputs with their logs.
    platform = out / "platform"
    platform.mkdir()
    for name in ("setup.resc", "papilio-pro.repl", "Spartan6Replay.cs"):
        shutil.copyfile(ASSETS / name, platform / name)
    script.write_text("\n".join(commands) + "\n", encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="s6-renode-") as work:
        scratch = Path(work)
        env = dict(os.environ, TMPDIR=work, TMP=work, TEMP=work)
        log = out / "renode.log"
        command([executable(args.renode), "--disable-gui", "--plain", "--console",
                 "--config", scratch / "renode.config", "--execute", "include @run.resc; quit"],
                log, args.timeout, cwd=out, env=env)

    text = log.read_text(encoding="utf-8")
    samples = re.findall(r"spartan-test (\w+) cycles=(\d+) leds=(\d+) led0_high=(\d+)", text)
    if ([label for label, *_ in samples] != list(expected)
            or "[ERROR]" in text or "There was an error" in text):
        raise ValueError(f"Incomplete FPGA-only Renode run. See {log}.")
    result = {}
    for label, cycle, leds, high_count in samples:
        cycle, leds = int(cycle), int(leds)
        expected_cycle, expected_mask = expected[label]
        if expected_mask is None:
            elapsed = cycle - result["reset_held"]["cycle"] if label == "restart_window" else cycle
            expected_mask = pwm.led_mask(max(0, elapsed))
        result[label] = {"label": label, "cycle": cycle, "expected_cycle": expected_cycle,
                         "expected_leds": expected_mask, "decoded_leds": leds,
                         "led0_high_cycles": int(high_count),
                         "passed": abs(cycle - expected_cycle) <= SYNC_CYCLES and leds == expected_mask}
    return list(result.values()), pwm.renode_duty(result) if args.example == "pwm" else []


def chaser_plan(advance, observe, commands):
    observe("boot", 0, 128)
    commands.append("sysbus.fpga SetReset false")
    previous = 0
    for i in range(1, TRANSITIONS + 1):
        # Leave room for one scheduler quantum on either side of the edge.
        edge = i * INTERVAL
        before = (edge - 1) // SYNC_CYCLES * SYNC_US - 2 * SYNC_US
        after = before + 5 * SYNC_US
        advance(before - previous)
        observe(f"before_{i}", before, expected_leds(before * CYCLES_PER_US))
        advance(after - before)
        observe(f"after_{i}", after, expected_leds(after * CYCLES_PER_US))
        previous = after
    commands.append("sysbus.fpga SetReset true")
    observe("reset_midrun", previous, 128)
    advance(20)
    previous += 20
    observe("reset_held", previous, 128)
    commands.append("sysbus.fpga SetReset false")
    before_first_edge = INTERVAL // SYNC_CYCLES * SYNC_US - 2 * SYNC_US
    advance(before_first_edge)
    previous += before_first_edge
    observe("restart_before", previous, 128)
    advance(5 * SYNC_US)
    observe("restart_after", previous + 5 * SYNC_US, 64)


def replay(args):
    top, example_files = EXAMPLES[args.example]
    bit_name, rtl_name = example_files
    image = args.image or EXAMPLE / bit_name
    hashes = {**example_files, "papilio-pro.ucf": CONSTRAINT_SHA}
    for name, expected in hashes.items():
        path = image if name == bit_name else EXAMPLE / name
        if digest(path) != expected:
            raise ValueError(f"{path.name} differs from the published example at {SOURCE_COMMIT}.")
    out = (args.out or ROOT / "build" / ("bitstream-replay" if args.example == "chaser" else "pwm-replay")).resolve()
    out.mkdir(parents=True, exist_ok=False)
    decoded_hdl, evidence = decode(args, out, image)
    print(f"Decoded {evidence['reachable_flip_flops']} reachable registers from the original .bit", flush=True)
    decoded = build_model(args, out / "decoded-model", [decoded_hdl])
    adapter = out / "reference_adapter.v"
    adapter.write_text(
        "module s6_design(input wire clk, input wire reset_n, output wire [7:0] led);\n"
        f"  {top} reference_design (.clk(clk), .reset_(reset_n), .led(led));\nendmodule\n",
        encoding="utf-8",
    )
    reference = build_model(args, out / "rtl-model", [adapter, EXAMPLE / rtl_name], reference=True)
    native = []
    for image_row, rtl_row in zip(native_samples(decoded, args.example), native_samples(reference, args.example)):
        label, cycle, expected, actual = image_row
        native.append({"label": label, "cycle": cycle, "expected_leds": expected,
                       "decoded_leds": actual, "rtl_leds": rtl_row[3],
                       "passed": image_row == rtl_row and expected == actual})
    print(f"Running {args.example} and a reset in Renode", flush=True)
    renode, duty = renode_samples(args, out, decoded)
    passed = all(row["passed"] for row in [*native, *renode, *duty])
    behavior = ({"cycles_per_transition": INTERVAL,
                 "transition_cycle_numbers": [i * INTERVAL for i in range(1, TRANSITIONS + 1)]}
                if args.example == "chaser" else
                {"pwm_period_cycles": pwm.PERIOD, "duty_step_cycles": pwm.DUTY_STEP,
                 "renode_pwm_duty": duty})
    result = out / "replay.json"
    result.write_text(json.dumps({
        "schema": 2, "board": "Papilio Pro with LogicStart MegaWing", "part": "XC6SLX9-TQG144",
        "source_commit": SOURCE_COMMIT, "input_sha256": hashes, "fpgatools_commit": FPGATOOLS_COMMIT,
        "example": args.example, "clock_hz": CLOCK_HZ, **behavior,
        "reset_is_active_low": True, "renode_sync_us": SYNC_US,
        "renode_sample_cycle_tolerance": SYNC_CYCLES,
        "reconstruction": evidence, "native_samples": native, "renode_samples": renode, "passed": passed,
    }, indent=2) + "\n", encoding="utf-8")
    if not passed:
        raise ValueError(f"LED behavior differs from the original RTL. See {result}.")
    print(f"PASS {len(native)} native reference comparisons, {len(renode)} Renode samples. {result}")
    if duty:
        print(f"PASS {len(duty)} Renode PWM duty measurements")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--example", choices=EXAMPLES, default="chaser")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--image", type=Path,
                        help="local copy of the exact published image")
    parser.add_argument("--fpgatools", type=Path, help="existing checkout of the pinned decoder")
    parser.add_argument("--cc", default=os.environ.get("CC", "gcc"))
    parser.add_argument("--renode", default=os.environ.get("RENODE", "renode"))
    parser.add_argument("--verilator", default=os.environ.get("VERILATOR", "verilator"))
    parser.add_argument("--timeout", type=int, default=120, help="wall-clock seconds per tool invocation")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    try:
        replay(args)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Spartan-6 replay: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
