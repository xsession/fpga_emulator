"""Normalize Renode evidence and compare it with the reference contract."""

import hashlib
from itertools import zip_longest
import re


EVENT = re.compile(r"\bfpga: fpga\.(\w+) t_us=(\d+\.\d+) (.+)$")
VERSION = re.compile(r"Renode, version ([^\r\n]+)")
INPUTS = ("firmware/reference.elf", "renode/reference.repl", "renode/Spartan6Reference.cs", "renode/setup.resc")


def input_hashes(root):
    return {path: hashlib.sha256((root / path).read_bytes()).hexdigest() for path in INPUTS}


def collect_trace(case, monitor, uart, runner_error, hashes):
    log = monitor.read_text(encoding="utf-8", errors="replace")
    uart_lines = uart.read_text(encoding="utf-8", errors="replace").splitlines() if uart.is_file() else []
    version = VERSION.search(log)
    events = []
    diagnostics = []
    for line in log.splitlines():
        match = EVENT.search(line)
        if match:
            name, time_us, details = match.groups()
            events.append({"event": name, "time_us": float(time_us), "details": details})
        elif "[ERROR]" in line or "fpga: fpga." in line or "[WARNING] fpga:" in line:
            diagnostics.append(line.strip())

    verdicts = [line for line in uart_lines if line == "LAB-OK" or line.startswith("LAB-FAIL ")]
    if runner_error is None and (len(verdicts) != 1 or not uart.is_file()):
        runner_error = "Expected one firmware verdict" if uart.is_file() else "No UART capture"
    elif runner_error is None and not version:
        runner_error = "Renode version missing from the monitor log"

    return {
        "schema_version": 1,
        "scenario": case,
        "renode_version": version.group(1).strip() if version else None,
        "input_sha256": hashes,
        "fpga_time_domain": "Renode machine virtual time (microseconds)",
        "fpga_events": events,
        "uart_lines": uart_lines,
        "diagnostics": diagnostics,
        "runner_error": runner_error,
        "exit_code": 2 if runner_error else int(verdicts[0] != "LAB-OK"),
    }


def check(trace, expected):
    if trace["runner_error"]:
        return [trace["runner_error"]]
    problems = list(trace["diagnostics"])
    events = trace["fpga_events"]
    event_text = [f"{event['event']} {event['details']}" for event in events]
    if trace["exit_code"] != expected["exit_code"]:
        problems.append(f"Firmware exit code {trace['exit_code']}, expected {expected['exit_code']}")
    for label, actual, wanted in (
        ("UART line", trace["uart_lines"], expected["uart"]),
        ("FPGA event", event_text, expected["fpga"]),
    ):
        for index, (seen, goal) in enumerate(zip_longest(actual, wanted), 1):
            if seen != goal:
                problems.append(f"{label} {index}: expected {goal!r}, got {seen!r}")
                break

    if any(left["time_us"] > right["time_us"] for left, right in zip(events, events[1:])):
        problems.append("FPGA virtual timestamps went backwards")
    if event_text == expected["fpga"]:
        for start, end, lower, upper in expected.get("timing_us", []):
            elapsed = events[event_text.index(end)]["time_us"] - events[event_text.index(start)]["time_us"]
            if not lower <= elapsed <= upper:
                problems.append(f"{start!r} to {end!r}: {elapsed:.3f} us, expected {lower}–{upper} us")
    return problems
