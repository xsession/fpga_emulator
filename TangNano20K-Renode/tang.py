#!/usr/bin/env python3
"""Build a Tang Nano 20K RTL model and connect it to an FPGA-only Renode machine."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
DEFAULT_MODEL = BUILD / "libtangnano20k.so"


def resolve_executable(command):
    path = shutil.which(command)
    if path is None:
        raise ValueError(f"Executable not found: {command}")
    return str(Path(path).resolve())


def build(verilator, sources, output, includes=(), defines=()):
    verilator = resolve_executable(verilator)
    sources = [Path(source).resolve(strict=True) for source in sources]
    include_paths = dict.fromkeys([source.parent for source in sources] +
                                 [Path(directory).resolve(strict=True) for directory in includes])
    for directory in include_paths:
        if not directory.is_dir():
            raise ValueError(f"RTL include path is not a directory: {directory}")
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tang20k-build-") as directory:
        work = Path(directory)
        shutil.copytree(ROOT / "native", work / "native")
        shutil.copy2(ROOT / "rtl/board_top.sv", work / "board_top.sv")
        compile_sources = []
        for index, source in enumerate(sources):
            filename = f"design_{index}{source.suffix}"
            shutil.copyfile(source, work / filename)
            compile_sources.append(filename)
        subprocess.run(
            [verilator, "--cc", "--exe", "--build", "--trace", "--top-module", "board_top",
             "--prefix", "Vboard_top", "--timescale", "1ns/1ps",
             "--Mdir", "obj", "-j", "2", "-CFLAGS", "-fPIC -std=c++20",
             "-LDFLAGS", "-shared", "-o", "libtangnano20k.so", "board_top.sv",
             *(f"-I{directory}" for directory in include_paths),
             *(f"-D{definition}" for definition in defines), *compile_sources, "../native/board.cpp"],
            cwd=work, check=True,
        )
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as pending:
            temporary_output = Path(pending.name)
            with (work / "obj/libtangnano20k.so").open("rb") as model:
                shutil.copyfileobj(model, pending)
        try:
            temporary_output.replace(output)
        finally:
            temporary_output.unlink(missing_ok=True)
    print(f"Built {output}")


def renode_string(path):
    return json.dumps(str(path), ensure_ascii=False)


def run(renode, model, timeout, commands, interactive=False, trace=True):
    renode = resolve_executable(renode)
    model = Path(model).resolve(strict=True)
    runs = BUILD / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="renode-", dir=runs))
    waveform = directory / "board.vcd" if trace else ""
    log = directory / "renode.log"
    script = directory / "run.resc"
    prefix = "include @renode/setup.resc\n"
    prefix += f"sysbus.fpga LoadModel {renode_string(model)} {renode_string(waveform)}\n"
    script.write_text(prefix + "\n".join(commands) + "\n", encoding="utf-8")
    config = directory / "renode.config"
    command = [renode, "--plain", "--console", "--disable-gui", "--config", str(config),
               "--execute", f"include @{script.relative_to(ROOT).as_posix()}" +
               ("" if interactive else "; quit")]
    print(f"Run files: {directory}", flush=True)
    environment = dict(os.environ, TMPDIR=str(directory), TMP=str(directory), TEMP=str(directory))
    if interactive:
        subprocess.run(command, cwd=ROOT, env=environment, check=True)
    else:
        with log.open("wb") as stream:
            subprocess.run(command, cwd=ROOT, env=environment, stdout=stream, stderr=subprocess.STDOUT,
                           timeout=timeout, check=True)
        return directory


def test(renode, model, timeout):
    BUILD.mkdir(parents=True, exist_ok=True)
    # Use an isolated fixture file so simultaneous tests cannot replace each other's input.
    with tempfile.TemporaryDirectory(prefix="flash-", dir=BUILD) as directory:
        flash = Path(directory) / "flash.bin"
        flash.write_bytes(b"TANG")
        commands = [
            f"sysbus.fpga LoadFlash {renode_string(flash)}",
            'emulation RunFor "0.001"',
            'sysbus.fpga Report "boot"',
            'sysbus.fpga SetButton 1 true',
            'sysbus.fpga SetButton 2 true',
            'sysbus.fpga DrivePin 42 1',
            'sysbus.fpga SendUart "Tang20K"',
            'emulation RunFor "0.002"',
            'sysbus.fpga Report "io"',
            'sysbus.fpga SetButton 1 false',
            'sysbus.fpga SetButton 2 false',
            'sysbus.fpga DrivePin 42 -1',
            'emulation RunFor "0.001"',
            'sysbus.fpga Report "release"',
            'sysbus.fpga Reset',
            'emulation RunFor "0.001"',
            'sysbus.fpga Report "reset"',
            'sysbus.fpga DrivePin 48 1',
            'emulation RunFor "0.001"',
            'sysbus.fpga Report "contention"',
            'sysbus.fpga UnloadModel',
        ]
        directory = run(renode, model, timeout, commands)
    log = (directory / "renode.log").read_text(encoding="utf-8", errors="replace")
    state = {}
    pattern = r"tang-test (\w+) cycles=(\d+) leds=(\d+) pin48=(\d+) errors=(\d+) conflict=(\d+) uart=([0-9A-F]*)"
    for label, cycles, leds, pin48, errors, conflict, uart in re.findall(pattern, log):
        state[label] = (int(cycles), int(leds) & 0x37, int(pin48), int(errors), int(conflict), uart)
    expected = {
        "boot": (27000, 0x14, 0, 0, 0, ""),
        "io": (81000, 0x37, 1, 0, 0, b"Tang20K".hex().upper()),
        "release": (108000, 0x14, 0, 0, 0, ""),
        "reset": (27000, 0x14, 0, 0, 0, ""),
        "contention": (54000, 0x14, 1, 0, 1, ""),
    }
    if state != expected or "[ERROR]" in log or "There was an error" in log:
        for label, wanted in expected.items():
            if state.get(label) != wanted:
                print(f"{label}: expected {wanted!r}, got {state.get(label)!r}", file=sys.stderr)
        raise ValueError(f"Board regression failed. See {directory / 'renode.log'}.")
    waveform = directory / "board.vcd"
    if not waveform.is_file() or waveform.stat().st_size < 4096:
        raise ValueError("Board waveform was not captured.")
    print("PASS 27 MHz clock, LEDs, both buttons, GPIO and contention, UART, SPI NOR image, and reset")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build_parser = commands.add_parser("build")
    build_parser.add_argument("--verilator", default=os.environ.get("VERILATOR", "verilator"))
    build_parser.add_argument("--rtl", action="append", help="replacement RTL source, repeat in dependency order")
    build_parser.add_argument("--include", action="append", default=[], help="additional Verilog include directory")
    build_parser.add_argument("--define", action="append", default=[], help="additional Verilog preprocessor symbol")
    build_parser.add_argument("--output", default=DEFAULT_MODEL)
    for name in ("run", "test"):
        runner = commands.add_parser(name)
        runner.add_argument("--renode", default=os.environ.get("RENODE", "renode"))
        runner.add_argument("--model", default=DEFAULT_MODEL)
        runner.add_argument("--timeout", type=int, default=60)
        if name == "run":
            runner.add_argument("--trace", action="store_true", help="capture a VCD while Renode runs")

    args = parser.parse_args()
    try:
        if args.command != "build" and args.timeout <= 0:
            parser.error("--timeout must be positive")
        if args.command == "build":
            build(args.verilator, args.rtl or [ROOT / "rtl/uart.sv", ROOT / "rtl/demo.sv"],
                  args.output, args.include, args.define)
        elif args.command == "test":
            test(args.renode, args.model, args.timeout)
        else:
            run(args.renode, args.model, args.timeout, [], interactive=True, trace=args.trace)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"Tang Nano 20K: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
