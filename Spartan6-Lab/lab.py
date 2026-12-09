#!/usr/bin/env python3
"""Build or run the Spartan6 Lab reference firmware."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from regression import check, collect_trace, input_hashes


ROOT = Path(__file__).resolve().parent
FIRMWARE = ROOT / "firmware"
ELF = FIRMWARE / "reference.elf"
CASES = {
    "normal": 0,
    "retry-timeout": 1,
    "persistent-timeout": 2,
    "retry-config-error": 3,
    "ready-before-deadline": 4,
    "ready-after-deadline": 5,
    "reset-during-command": 6,
}


def executable(name):
    found = shutil.which(name)
    if found is None:
        raise ValueError(f"Executable not found: {name}")
    return str(Path(found).resolve())


def build(compiler):
    with tempfile.TemporaryDirectory(prefix="build-", dir=FIRMWARE) as temp:
        output = Path(temp) / ELF.name
        subprocess.run(
            [
                executable(compiler),
                "-mcpu=cortex-m3", "-mthumb", "-Os", "-g3",
                "-ffreestanding", "-fno-builtin",
                "-ffile-prefix-map=" + str(ROOT) + "=.",
                "-fdebug-prefix-map=" + str(ROOT) + "=.",
                "-ffunction-sections", "-fdata-sections", "-Wall", "-Wextra", "-Werror",
                "-nostdlib", "-Wl,--gc-sections", "-Wl,--build-id=none",
                "-T", "firmware/reference.ld",
                "firmware/startup.S", "firmware/reference.c", "-o", str(output),
            ],
            cwd=ROOT,
            check=True,
        )
        output.replace(ELF)
    print(f"Built {ELF.relative_to(ROOT)}")
    return 0


def run(renode, case, wall_timeout):
    renode = executable(renode)
    if not ELF.is_file():
        raise ValueError("firmware/reference.elf is missing. Run the build command first.")
    hashes = input_hashes(ROOT)

    runs = ROOT / "build" / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    run_directory = Path(tempfile.mkdtemp(prefix=f"{case}-", dir=runs))
    uart = run_directory / "uart.log"
    monitor = run_directory / "renode.log"
    script = run_directory / "run.resc"
    uart_path = json.dumps(uart.as_posix(), ensure_ascii=False)
    relative_script = script.relative_to(ROOT).as_posix()
    script.write_text(
        'include @renode/setup.resc\n'
        f'sysbus.fpga SetStartupFault {CASES[case]}\n'
        f'sysbus.usart2 CreateFileBackend {uart_path} true\n'
        'emulation RunFor "0.025"\n'
        f'sysbus.usart2 CloseFileBackend {uart_path}\n',
        encoding="utf-8",
    )

    print(f"Running {case}. Logs: {run_directory.relative_to(ROOT)}", flush=True)
    with tempfile.TemporaryDirectory(prefix="renode-", dir=run_directory) as work:
        # Isolate the temporary C# assembly and settings from other Renode runs.
        environment = os.environ.copy()
        environment.update(TMPDIR=work, TMP=work, TEMP=work)
        config = Path(work) / "renode.config"
        runner_error = None
        with monitor.open("wb") as output:
            try:
                result = subprocess.run(
                    [renode, "--disable-gui", "--plain", "--console", "--config",
                     str(config), "--execute", f"include @{relative_script}; quit"],
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    cwd=ROOT,
                    env=environment,
                    timeout=wall_timeout,
                    check=False,
                )
                if result.returncode:
                    runner_error = f"Renode exited with status {result.returncode}"
            except subprocess.TimeoutExpired:
                runner_error = f"Renode exceeded the {wall_timeout}s host timeout"

    if runner_error is None and input_hashes(ROOT) != hashes:
        runner_error = "A simulation input changed during the run"
    trace = collect_trace(case, monitor, uart, runner_error, hashes)
    (run_directory / "trace.json").write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8")
    if trace["uart_lines"]:
        print("\n".join(trace["uart_lines"]))
    if trace["runner_error"]:
        print(f"{trace['runner_error']}. See {monitor.relative_to(ROOT)}.", file=sys.stderr)
    return trace["exit_code"], trace


def test(renode, cases, wall_timeout):
    fixtures_path = ROOT / "fixtures" / "renode.json"
    fixtures = json.loads(fixtures_path.read_text(encoding="utf-8"))
    if fixtures["schema_version"] != 1 or set(fixtures["cases"]) != set(CASES):
        raise ValueError(f"Fixture schema or case list does not match the runner: {fixtures_path}")
    failures = 0
    runner_errors = 0
    for case in cases:
        status, trace = run(renode, case, wall_timeout)
        problems = check(trace, fixtures["cases"][case])
        if problems:
            failures += 1
            runner_errors += status == 2
            print(f"FAIL {case}")
            for problem in problems:
                print(f"  {problem}")
        else:
            print(f"PASS {case}")
    print(f"{len(cases) - failures}/{len(cases)} scenarios passed")
    return 2 if runner_errors else int(failures != 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build_args = commands.add_parser("build", help="rebuild the included Cortex-M3 ELF")
    build_args.add_argument("--cc", default=os.environ.get("ARM_GCC", "arm-none-eabi-gcc"))
    run_args = commands.add_parser("run", help="run a reference scenario and capture UART")
    run_args.add_argument("case", choices=CASES, nargs="?", default="normal")
    test_args = commands.add_parser("test", help="check reference scenarios against their fixtures")
    test_args.add_argument("--case", action="append", choices=CASES, help="repeat to select multiple scenarios")
    for run_command in (run_args, test_args):
        run_command.add_argument("--renode", default=os.environ.get("RENODE", "renode"))
        run_command.add_argument("--wall-timeout", type=int, default=60, help="host timeout in seconds per run")
    args = parser.parse_args()
    try:
        if args.command == "build":
            return build(args.cc)
        if args.wall_timeout <= 0:
            parser.error("--wall-timeout must be positive")
        if args.command == "test":
            return test(args.renode, args.case or list(CASES), args.wall_timeout)
        status, _ = run(args.renode, args.case, args.wall_timeout)
        return status
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Spartan6 Lab: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
