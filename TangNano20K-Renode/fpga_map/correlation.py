"""Correlate sampled hardware pads against manually stepped Renode RTL."""

import json
from pathlib import Path
import re

from .common import PART, digest, write_json


def sample_levels(sample, pins):
    observed = {}
    for pin in pins:
        states = {cell["value"] for cell in sample["cells"] if str(cell.get("pin")) == str(pin)
                  and cell["function"] in ("input", "observe_only", "clock")}
        if len(states) != 1 or not states <= {0, 1}:
            raise ValueError(f"Sample {sample['sample']} has no unambiguous pad level for QN88 pin {pin}.")
        observed[pin] = states.pop()
    return observed


def correlate(capture, model, input_pins, output_pins, duration, destination, renode, timeout):
    import tang

    if (len(set(input_pins + output_pins)) != len(input_pins + output_pins)
            or not all(1 <= pin <= 88 for pin in input_pins + output_pins)):
        raise ValueError("Inputs and outputs must be distinct QN88 pin numbers from 1 to 88.")
    if duration < 10 or duration % 10:
        raise ValueError("Renode settle time must be a positive multiple of 10 microseconds.")
    record = json.loads(capture.read_text(encoding="utf-8"))
    indices = set()
    commands = []
    expected = []
    for sample in record["samples"]:
        index = sample["sample"]
        if not isinstance(index, int) or index < 0 or index in indices:
            raise ValueError("Capture sample indices must be unique nonnegative integers.")
        indices.add(index)
        state = sample_levels(sample, input_pins + output_pins)
        commands.extend(f"sysbus.fpga DrivePin {pin} {state[pin]}" for pin in input_pins)
        commands.append(f'emulation RunFor "{duration / 1e6:.6f}"')
        commands.append(f'sysbus.fpga SnapshotPins "sample-{index}" "{",".join(map(str, output_pins))}"')
        expected.append({"sample": index, "inputs": {pin: state[pin] for pin in input_pins},
                         "captured_outputs": {pin: state[pin] for pin in output_pins}})
    if not expected:
        raise ValueError("The capture contains no samples.")
    commands.append("sysbus.fpga UnloadModel")
    run_dir = tang.run(renode, model, timeout, commands, trace=False)
    log = run_dir / "renode.log"
    text = log.read_text(encoding="utf-8", errors="replace")
    observed = {int(index): [int(level) for level in levels] for index, levels in
                re.findall(r"tang-pins sample-(\d+) ([01]+)$", text, re.M)}
    for entry in expected:
        levels = observed.get(entry["sample"], [])
        entry["renode_outputs"] = dict(zip(output_pins, levels))
        entry["matches"] = len(levels) == len(output_pins) and entry["captured_outputs"] == entry["renode_outputs"]
    valid_run = not any(error in text for error in ("[ERROR]", "There was an error"))
    passed = valid_run and len(observed) == len(expected) and all(case["matches"] for case in expected)
    write_json(destination, {"schema": 1, "part": PART, "capture_sha256": digest(capture),
                             "capture_kind": record.get("artifact"), "simulation_sha256": digest(model),
                             "log_sha256": digest(log), "settle_us": duration,
                             "passed": passed, "comparisons": expected})
    if not passed:
        raise ValueError(f"Pad correlation differs or is incomplete. See {destination} and {log}.")
    return destination
