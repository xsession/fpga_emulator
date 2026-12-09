"""Read-only chain discovery and IEEE 1149.1 boundary capture."""

import re
from pathlib import Path

from .common import BOARD, IDCODE, PART, TAP_IR_LENGTH, digest, run_logged, tool, write_json


def parse_chain(transcript):
    devices = {}
    current = None
    for line in transcript.splitlines():
        if match := re.fullmatch(r"\s*index\s+(\d+):\s*", line, re.I):
            current = devices.setdefault(int(match[1]), {"index": int(match[1])})
        elif current is not None and (match := re.fullmatch(
                r"\s*(idcode|manufacturer|family|model|irlength)\s*[:=]?\s+(.+?)\s*", line, re.I)):
            name, value = match[1].lower(), match[2]
            current[name] = int(value, 16) if name == "idcode" else int(value) if name == "irlength" else value
        elif match := re.fullmatch(r"\s*-\s*(\d+)\s*->\s*(0x[0-9a-f]+)\s*", line, re.I):
            idcode = int(match[2], 16)
            if idcode not in (0, 0xFFFFFFFF):
                devices.setdefault(int(match[1]), {"index": int(match[1]), "idcode": idcode})
    result = []
    for _, device in sorted(devices.items()):
        if "idcode" not in device:
            continue
        device["matching_family"] = (device["idcode"] & 0x0FFFFFFF) == IDCODE
        device["idcode_hex"] = f"0x{device['idcode']:08x}"
        result.append(device)
    return result


def detect(binary, frequency, directory, timeout):
    directory.mkdir(parents=True, exist_ok=True)
    args = [tool(binary), "-b", BOARD, "--detect", "--freq", str(frequency)]
    log = directory / "jtag-detect.log"
    code, transcript = run_logged(args, log, timeout, check=False)
    chain = parse_chain(transcript)
    write_json(directory / "jtag-chain.json",
               {"schema": 1, "board": BOARD, "target_part": PART, "expected_family_idcode": f"0x{IDCODE:08x}",
                "command": args, "exit_code": code, "devices": chain, "log_sha256": digest(log)})
    if code or not any(device["matching_family"] for device in chain):
        raise ValueError(f"No matching GW2A(R)-18 family IDCODE. See {log}.")
    return directory / "jtag-chain.json"


def parse_bsdl(path):
    txt = re.sub(r"--[^\r\n]*", "", path.read_text(encoding="utf-8-sig", errors="replace"))
    entity = re.search(r"\bentity\s+(\w+)\s+is\b", txt, re.I)
    if entity is None:
        raise ValueError("BSDL entity declaration is missing.")

    def attribute(name, required=True):
        match = re.search(r"\battribute\s+" + name + r"\s+of\s+\w+\s*:\s*entity\s+is\s+([^;]+);",
                          txt, re.I)
        if match is None:
            if required:
                raise ValueError(f"BSDL attribute {name} is missing.")
            return ""
        raw = match[1].strip()
        literals = re.findall(r'"([^"]*)"', raw)
        return "".join(literals) if literals else raw

    width = int(attribute("BOUNDARY_LENGTH"))
    ir_width = int(attribute("INSTRUCTION_LENGTH"))
    if not 1 <= width <= 65536 or not 1 <= ir_width <= 32:
        raise ValueError("Invalid BSDL register length.")
    opcodes = {}
    for match in re.finditer(r"([\w /]+?)\s*\(\s*([01]+)\s*\)", attribute("INSTRUCTION_OPCODE")):
        if len(match[2]) != ir_width:
            raise ValueError(f"Opcode width mismatch in {match[0]}.")
        for mnemonic in match[1].upper().split("/"):
            opcodes[mnemonic.strip()] = int(match[2], 2)

    idcode_pattern = re.sub(r"\s+", "", attribute("IDCODE_REGISTER", required=False)).upper()
    if idcode_pattern and re.fullmatch(r"[01X]{32}", idcode_pattern) is None:
        raise ValueError("Invalid BSDL IDCODE_REGISTER.")
    raw_boundary = attribute("BOUNDARY_REGISTER")
    pinmap = {}
    default_map = re.search(r'PHYSICAL_PIN_MAP\s*:\s*STRING\s*:=\s*"([^"]+)"', txt, re.I)
    maps = dict((m[1].upper(), "".join(re.findall(r'"([^"]*)"', m[2]))) for m in re.finditer(
        r"\bconstant\s+(\w+)\s*:\s*PIN_MAP_STRING\s*:=\s*([^;]+);", txt, re.I))
    selected = maps.get(default_map[1].upper()) if default_map else None
    if selected is None and len(maps) == 1:
        selected = next(iter(maps.values()))
    if selected:
        patterns = r"([\w()]+)\s*:\s*(\([^()]+\)|[A-Za-z]*\d+)"
        for match in re.finditer(patterns, selected):
            name, pins = match[1].upper(), match[2]
            if not pins.startswith("("):
                pinmap[name] = pins
                continue
            vector = re.search(
                r"\b" + re.escape(name) + r"\s*:\s*(?:inout|in|out|buffer)\s+bit_vector"
                r"\s*\(\s*(\d+)\s+(downto|to)\s+(\d+)\s*\)", txt, re.I)
            if vector:
                step = -1 if vector[2].lower() == "downto" else 1
                indices = range(int(vector[1]), int(vector[3]) + step, step)
                numbers = [pin.strip() for pin in pins[1:-1].split(",")]
                if len(indices) == len(numbers):
                    pinmap.update((f"{name}({index})", pin) for index, pin in zip(indices, numbers))
    cells = []
    for cell in re.finditer(r"(\d+)\s*\(\s*([^,()]+),\s*([^,]+?),\s*([^,()]+),([^)]*)\)", raw_boundary):
        bit, cell_type, port, function, attributes = cell.groups()
        port = port.strip()
        cells.append({"bit": int(bit), "type": cell_type.strip(), "port": port,
                      "function": function.strip().lower(), "pin": pinmap.get(port.upper()),
                      "other": [value.strip() for value in attributes.split(",")]})
    if sorted(cell["bit"] for cell in cells) != list(range(width)):
        raise ValueError(f"Boundary register declared {width} bits but entries are incomplete or duplicated.")
    return {"entity": entity[1], "ir_bits": ir_width, "boundary_bits": width,
            "opcodes": opcodes, "idcode_pattern": idcode_pattern, "pinmap_parsed": bool(pinmap),
            "cells": sorted(cells, key=lambda cell: cell["bit"])}


def sample_opcode(profile):
    if profile["ir_bits"] != TAP_IR_LENGTH:
        raise ValueError("BSDL instruction length does not match the Tang Nano 20K TAP.")
    pattern = profile["idcode_pattern"]
    if not pattern or any(bit != "X" and bit != expected
                          for bit, expected in zip(pattern, f"{IDCODE:032b}")):
        raise ValueError("BSDL IDCODE does not match the GW2A(R)-18 profile.")
    if "SAMPLE" not in profile["opcodes"]:
        raise ValueError("BSDL does not declare SAMPLE.")
    opcode = profile["opcodes"]["SAMPLE"]
    for forbidden in ("EXTEST", "INTEST", "HIGHZ", "CLAMP", "BYPASS", "IDCODE"):
        if profile["opcodes"].get(forbidden) == opcode:
            raise ValueError(f"SAMPLE unexpectedly aliases {forbidden}.")
    return opcode


def decode_boundary(profile, samples):
    width = profile["boundary_bits"]
    decoded = []
    for number, bits in enumerate(samples):
        if bits < 0 or bits.bit_length() > width:
            raise ValueError("TDO data does not fit the BSDL boundary register.")
        decoded.append({"sample": number, "tdo_hex": f"0x{bits:0{(width + 3) // 4}x}",
                        "cells": [{**cell, "value": (bits >> cell["bit"]) & 1}
                                  for cell in profile["cells"]]})
    return decoded


def sample_script(profile, count, speed):
    opcode = sample_opcode(profile)
    remaining = profile["boundary_bits"]
    widths = []
    while remaining:
        widths.append(min(32, remaining))
        remaining -= widths[-1]
    chunks = " ".join(f"{size} 0" for size in widths)
    program = [
        "gdb_port disabled", "tcl_port disabled", "telnet_port disabled",
        "transport select jtag",
        f"adapter speed {speed}",
        f"jtag newtap tang20k fpga -irlen {TAP_IR_LENGTH} -expected-id 0x{IDCODE:08x} -ignore-version",
        "init",
        "set actual [jtag cget tang20k.fpga -idcode]",
        f"if {{($actual & 0x0fffffff) != 0x{IDCODE:08x}}} {{ error {{Unexpected FPGA IDCODE}} }}",
        "puts [format {TANG_ID 0x%08x} $actual]",
        f"irscan tang20k.fpga 0x{opcode:x}",
        f"for {{set i 0}} {{$i < {count}}} {{incr i}} {{",
        f'    puts "TANG_TDO [drscan tang20k.fpga {chunks}]"',
        "}",
        "pathmove RESET",
        "shutdown",
    ]
    return "\n".join(program) + "\n", widths


def parse_sample(transcript, widths, count):
    capture = re.search(r"^TANG_ID\s+0x([0-9a-f]{8})\s*$", transcript, re.I | re.M)
    if not capture or (int(capture[1], 16) & 0x0FFFFFFF) != IDCODE:
        raise ValueError("OpenOCD did not return the expected TAP ID.")
    values = []
    for payload in re.findall(r"^TANG_TDO[ \t]+([^\r\n]*)", transcript, re.M):
        parts = payload.split()
        if len(parts) != len(widths):
            raise ValueError("Unexpected number of DR fields.")
        offset = value = 0
        for size, field in zip(widths, parts):
            if re.fullmatch(r"(?:0x)?[0-9a-f]+", field, re.I) is None:
                raise ValueError("Invalid DR field.")
            octets = int(field, 16)
            if octets.bit_length() > size:
                raise ValueError("DR field exceeds its declared width.")
            value |= octets << offset
            offset += size
        values.append(value)
    if len(values) != count:
        raise ValueError(f"Expected {count} captures, found {len(values)}.")
    return values, int(capture[1], 16)


def capture(bsdl, adapter, binary, count, speed, directory, timeout):
    profile = parse_bsdl(bsdl)
    script, widths = sample_script(profile, count, speed)
    directory.mkdir(parents=True, exist_ok=True)
    config = directory / "sample.cfg"
    config.write_text(script, encoding="utf-8")
    log = directory / "openocd-sample.log"
    _, transcript = run_logged([tool(binary), "-f", str(adapter.resolve(strict=True)), "-f", str(config)],
                               log, timeout)
    try:
        samples, measured_id = parse_sample(transcript, widths, count)
    except ValueError as error:
        raise ValueError(f"{error} See {log}.") from error
    destination = directory / "boundary-capture.json"
    write_json(destination, {"schema": 1, "artifact": "jtag-sample", "part": PART,
                             "idcode": f"0x{measured_id:08x}", "bsdl_sha256": digest(bsdl),
                             "log_sha256": digest(log), "bsdl": profile,
                             "samples": decode_boundary(profile, samples)})
    return destination
