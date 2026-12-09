#!/usr/bin/env python3
"""Replay Sipeed's published Tang Nano 20K LED configuration and compare it to its RTL."""

import argparse
import ctypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.request

import tang
from fpga_map.common import FAMILY, PART, digest, write_json
from fpga_map.experiment import compile_model
from fpga_map.fabric import apicula_version, database, read_bitmap, unpack


COMMIT = "e23949a0a77381b94960cbc4e97a7c5e5ba8d222"
URL = f"https://raw.githubusercontent.com/sipeed/TangNano-20K-example/{COMMIT}/led/blink_led/"
FILES = {
    "blink_led.fs": "3df3ada7d53e1541f6268b18a9081d0846e76244266dacac8af014538229d13e",
    "src/blink_led.v": "06a14dd1e5d8f8451eb58cf03a933e44df0a1db7cdc844dcbdc731aa8bd32376",
    "src/blink_led.cst": "83975dd555fd18cb3bf23344ec7bdc3e687b7d5bc1016e51accf4c2703a5d9f0",
}
CLOCK_HZ = 27_000_000
CLOCK_PIN = 4
LED_PIN = 15
# (tap row, column, ambiguous decoder choice, enabled spine, spine mux column).
CLOCK_TAPS = [(11, 27, 11, 9, 27), (11, 31, 3, 1, 30), (47, 27, 19, 17, 28)]
CLOCK_ROUTE = [
    "R7C1_F6", "R7C1_SN10", "R8C1_S81", "R16C1_S81", "R24C1_S21",
    "R26C1_S24", "R28C1_CLK0",
]
ALU = re.compile(
    r"^ALU (?P<name>R(?P<row>\d+)C(?P<col>\d+)_ALU_(?P<index>\d+)) \(\n"
    r".*?^\);\ndefparam (?P=name)\.ALU_MODE = (?P<mode>\d+);", re.MULTILINE | re.DOTALL,
)
# The source counter runs through 13,500,000, then registers the terminal-count flag.
PERIOD = CLOCK_HZ // 2 + 1
EDGES = [PERIOD * i + 1 for i in range(1, 4)]
NATIVE_CYCLES = [0, 1, *(edge + offset for edge in EDGES for offset in range(-2, 3))]
RENODE_US = [10, 499_990, 500_010, 999_990, 1_000_010, 1_499_990, 1_500_010]


def acquire(directory, source, timeout):
    for name, sha256 in FILES.items():
        dest = directory / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if source:
            shutil.copyfile(source / name, dest)
        else:
            with urllib.request.urlopen(URL + name, timeout=timeout) as response, dest.open("wb") as file:
                shutil.copyfileobj(response, file)
        if digest(dest) != sha256:
            raise ValueError(f"{name} differs from the published example at {COMMIT}.")


def replace_once(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"Unexpected decoder output at {before!r}.")
    return text.replace(before, after, 1)


def normalize(image, raw, destination):
    from apycula import chipdb, gowin_unpack

    db, db_hash = database()
    bitmap, *_ = read_bitmap(image)
    tiles = chipdb.tile_bitmap(db, bitmap, empty=True)
    text = raw.read_text(encoding="utf-8")
    aliases = dict(re.findall(r"^`define (\w+) (\w+)$", text, re.MULTILINE))
    connections = {(aliases.get(sink, sink), aliases.get(source, source))
                   for sink, source in re.findall(r"^assign `?(\w+) = `?(\w+);$", text, re.MULTILINE)}
    for start, end in zip(CLOCK_ROUTE, CLOCK_ROUTE[1:]):
        if (end, start) not in connections:
            raise ValueError(f"Missing decoded oscillator route into {end}.")

    clocks = []
    for row, col, old, spine, mux in CLOCK_TAPS:
        pips = {}
        for r, c, sink, driver in [(row, col, "GT00", f"SPINE{spine}"),
                                   (28, mux, f"SPINE{spine}", "TLBDCLK2")]:
            options = db[r - 1, c - 1].clock_pips[sink]
            tile = tiles[r - 1, c - 1]
            actual = {(y, x) for y, x in set().union(*options.values()) if tile[y][x]}
            if not actual or actual != options[driver]:
                raise ValueError(f"Clock fuse mismatch at R{r}C{c}_{sink}.")
            pips[sink] = {"tile_row_col_1_based": [r, c], "source": driver,
                          "set_fuses_in_tile_0_based": sorted(actual),
                          "matching_sources": sorted(source for source, bits in options.items()
                                                     if bits == actual)}
        if aliases.get(f"R28C{mux}_TLBDCLK2") != CLOCK_ROUTE[-1]:
            raise ValueError(f"Missing TLBDCLK2 connection at R28C{mux}.")
        tap = f"R{row}C{col}_GT00"
        old_source = f"R{row}C{col}_SPINE{old}"
        correct_source = f"R28C{mux}_SPINE{spine}"
        # Apicula may choose a different alias root across Python processes.
        lhs, previous = (f"`{wire}" if wire in aliases else wire for wire in (tap, old_source))
        spine_signal = f"`{correct_source}" if correct_source in aliases else correct_source
        text = replace_once(text, f"assign {lhs} = {previous};", f"assign {lhs} = {spine_signal};")
        clocks.append(pips)

    # The physical LSR mux has its own polarity, separate from the DFF clock edge.
    tile_type = db[28, 26].ttyp
    attrs = gowin_unpack.parse_attrvals(
        tiles[28, 26], db.rev_logicinfo("SLICE"), db.shortval[tile_type]["CLS0"],
        gowin_unpack.attrids.cls_attrids, "CLS",
    )
    if attrs.get("LSR_MUX_LSR") != gowin_unpack.attrids.cls_attrvals["INV"]:
        raise ValueError("Expected inverted local set/reset in R29C27 CLS0.")
    text = replace_once(text, "assign R29C27_LSR0 = VCC;", "assign R29C27_LSR0 = ~VCC;")

    alus = {}

    def lower_alu(match):
        row, col, i = (int(match[key]) for key in ("row", "col", "index"))
        if match["mode"] != "0":
            raise ValueError(f"Unexpected ALU mode in {match['name']}.")
        tile = tiles[row - 1, col - 1]
        lut = db[row - 1, col - 1].bels[f"LUT{i}"]
        init = 0xFFFF ^ sum(1 << bit for bit, coords in lut.flags.items()
                            if all(tile[y][x] for y, x in coords))
        cell = match["name"]
        alus[cell] = f"0x{init:04x}"
        site = f"R{row}C{col}"
        cout = f"{site}_CIN{i + 1}" if i < 5 else f"R{row}C{col + 1}_CIN0"
        return (
            f"wire {cell}_P, {cell}_G;\n"
            f"LUT4 #(.INIT(16'h{init:04x})) {cell}_LUT4 (.I0({site}_A{i}), .I1({site}_B{i}), "
            f".I2({site}_C{i}), .I3({site}_D{i}), .F({cell}_P));\n"
            f"LUT2 #(.INIT(4'h{init & 0xF:x})) {cell}_LUT2 "
            f"(.I0({site}_A{i}), .I1({site}_B{i}), .F({cell}_G));\n"
            f"assign {site}_F{i} = {cell}_P ^ {site}_CIN{i};\n"
            f"assign {cout} = {cell}_P ? {site}_CIN{i} : {cell}_G;"
        )

    text = ALU.sub(lower_alu, text)
    if len(alus) != 22 or set(alus.values()) != {"0xf000"}:
        raise ValueError("Unexpected counter ALU fuse signatures.")
    if ("defparam R26C26_ALU_0_P.INIT = 16'h0000;" not in text
            or "defparam R26C26_ALU_1_P.INIT = 16'h30cc;" not in text):
        raise ValueError("Unexpected decoded carry-chain head.")
    # These three unwired inputs are part of the behavioral model for this image.
    ties = {"R26C26_X04": 1, "R26C26_X08": 1, "R26C26_CIN0": 0}
    assignments = "".join(f"assign {wire} = 1'b{level};\n" for wire, level in ties.items())
    destination.write_text(replace_once(text, "endmodule", assignments + "endmodule"), encoding="utf-8")
    return {"database_sha256": db_hash, "clock_route": CLOCK_ROUTE, "clock_muxes": clocks,
            "inverted_lsr": "R29C27_LSR0", "carry_lut_init": alus, "simulation_input_ties": ties}


def adapter(path, clock, output):
    path.write_text(
        f"""module tangnano20k_design (input logic sim_reset, input logic [88:1] pads,
                         output logic [88:1] drive, output logic [88:1] enable);
    wire led;
    top example (.{clock}(pads[{CLOCK_PIN}] && !sim_reset), .{output}(led));
    always_comb begin
        drive = '0;
        enable = '0;
        drive[{LED_PIN}] = sim_reset ? 1'b1 : led;
        enable[{LED_PIN}] = 1'b1;
    end
endmodule
""", encoding="utf-8",
    )


def native_observations(model):
    lib = ctypes.CDLL(str(model))
    pointer = ctypes.c_void_p
    lib.tang_create.argtypes = [ctypes.c_char_p]
    lib.tang_create.restype = pointer
    lib.tang_destroy.argtypes = [pointer]
    lib.tang_destroy.restype = None
    lib.tang_step.argtypes = [pointer, ctypes.c_uint32]
    lib.tang_step.restype = None
    lib.tang_cycles.argtypes = [pointer]
    lib.tang_cycles.restype = ctypes.c_uint64
    lib.tang_leds.argtypes = [pointer]
    lib.tang_leds.restype = ctypes.c_int
    instance = lib.tang_create(None)
    if not instance:
        raise ValueError(f"Could not start {model}.")
    rows = []
    try:
        previous = 0
        for cycle in NATIVE_CYCLES:
            lib.tang_step(instance, cycle - previous)
            rows.append((lib.tang_cycles(instance), lib.tang_leds(instance)))
            previous = cycle
    finally:
        lib.tang_destroy(instance)
    return rows


def renode_observations(model, renode, timeout, log):
    previous = 0
    commands = []
    for i, current in enumerate(RENODE_US):
        elapsed = current - previous
        commands.extend([f'emulation RunFor "{elapsed // 1_000_000}.{elapsed % 1_000_000:06d}"',
                         f'sysbus.fpga Report "blink_{i}"'])
        previous = current
    run = tang.run(renode, model, timeout, [*commands, "sysbus.fpga UnloadModel"], trace=False)
    shutil.copyfile(run / "renode.log", log)
    content = log.read_text(encoding="utf-8", errors="replace")
    matches = re.findall(r"tang-test blink_(\d+) cycles=(\d+) leds=(\d+)", content)
    if ([int(i) for i, _, _ in matches] != list(range(len(RENODE_US)))
            or "[ERROR]" in content or "There was an error" in content):
        raise ValueError(f"Incomplete Renode LED trace. See {log}.")
    return [(int(cycles), int(leds)) for _, cycles, leds in matches]


def compare_rows(cycles, decoded, reference=None):
    rows = []
    if len(decoded) != len(cycles) or (reference is not None and len(reference) != len(cycles)):
        raise ValueError("Unexpected number of observed samples.")
    for i, cycle in enumerate(cycles):
        expected = sum(edge <= cycle for edge in EDGES) % 2
        image_cycle, image_leds = decoded[i]
        row = {"cycle": cycle, "source_expected_led_on": bool(expected),
               "image_observed_cycle": image_cycle, "image_observed_leds": image_leds}
        passed = (image_cycle, image_leds) == (cycle, expected)
        if reference is not None:
            ref_cycle, ref_leds = reference[i]
            row.update(rtl_observed_cycle=ref_cycle, rtl_observed_leds=ref_leds)
            passed = passed and (ref_cycle, ref_leds) == (cycle, expected)
        rows.append(dict(row, passed=passed))
    return rows


def replay(args):
    if apicula_version() != "0.36":
        raise ValueError("Run with the Apicula environment from decoder-requirements.txt.")
    directory = args.out.resolve()
    directory.mkdir(parents=True, exist_ok=False)
    source = directory / "upstream"
    acquire(source, args.example_dir, args.timeout)
    image = source / "blink_led.fs"
    raw = unpack(image, directory / "original_decode.v", args.unpacker, args.timeout)
    repaired = directory / "fabric.v"
    evidence = normalize(image, raw, repaired)

    image_adapter = directory / "image_adapter.sv"
    adapter(image_adapter, "R7C1_IA", "R47C1_OA")
    decoded = compile_model(image, image_adapter, directory / "image-model", args.verilator,
                            args.yosys, args.unpacker, args.timeout, decoded=repaired)
    reference_adapter = directory / "rtl_adapter.sv"
    adapter(reference_adapter, "clk", "led")
    # Keep upstream RTL byte-for-byte, including its unsized comparison literal.
    lint = directory / "reference.vlt"
    lint.write_text("`verilator_config\nlint_off -rule WIDTH\n", encoding="utf-8")
    reference = directory / "librtl.so"
    tang.build(args.verilator, [lint, source / "src/blink_led.v", reference_adapter], reference)

    native = compare_rows(NATIVE_CYCLES, native_observations(decoded), native_observations(reference))
    renode = compare_rows([us * (CLOCK_HZ // 1_000_000) for us in RENODE_US],
                          renode_observations(decoded, args.renode, args.timeout, directory / "renode.log"))
    passed = all(row["passed"] for row in [*native, *renode])
    report = directory / "replay.json"
    write_json(report, {
        "schema": 1, "part": PART, "decoder_family": FAMILY, "apycula": apicula_version(),
        "upstream_commit": COMMIT, "upstream_url": URL, "upstream_sha256": FILES,
        "clock_hz": CLOCK_HZ, "clock_pin": CLOCK_PIN, "led_pin": LED_PIN, "led_active_low": True,
        "source_expected_transition_cycles": EDGES,
        "original_decode_sha256": digest(raw), "normalized_decode_sha256": digest(repaired),
        "reconstruction": evidence, "native_samples": native, "renode_samples": renode,
        "passed": passed,
    })
    if not passed:
        raise ValueError(f"LED behavior differs from the source expectation. See {report}.")
    print(f"PASS {len(native)} native RTL and bitstream comparisons, {len(renode)} Renode samples. {report}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=tang.BUILD / "vendor-blink")
    parser.add_argument("--example-dir", type=Path, help="local upstream led/blink_led directory")
    parser.add_argument("--unpacker", default="gowin_unpack")
    parser.add_argument("--yosys", default=os.environ.get("YOSYS"))
    parser.add_argument("--verilator", default=os.environ.get("VERILATOR", "verilator"))
    parser.add_argument("--renode", default=os.environ.get("RENODE", "renode"))
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    try:
        replay(args)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Vendor replay: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
