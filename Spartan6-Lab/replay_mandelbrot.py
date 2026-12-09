#!/usr/bin/env python3
"""Stress the XC6SLX9 decoder and replay the Mandelbrot Explorer palette ROMs."""

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from lab import ROOT, executable
from bitstream.hardblocks import decode_blocks, gclk12_path, grid_y
from bitstream.mandelbrot_clock import decode_clock
from replay_bitstream import (
    ASSETS, FPGATOOLS_COMMIT, build_decoder, build_model, command, digest, native_model,
)


SOURCE_URL = "https://github.com/elkayem/Mandelbrot-Explorer.git"
SOURCE_COMMIT = "264d275543c7eb54e194099491bbfbe7d7740ba6"
IMAGE_NAME = "mandlebrottop.bit"
IMAGE_SHA256 = "ff774939f0e6814e089e2634825924b5ca0661e10ab63a872f1cf5186248d8c4"
ROM_DEPTH = 256
PALETTES = (
    # Logical palette order from VgaSram.vhd. Locations are configuration row,
    # BRAM block index within that row, and first 18-bit word within the block.
    ("rainbow", 2, 4, 0), ("roygold", 2, 5, 512), ("polar", 2, 5, 0),
    ("wild", 2, 4, 512), ("tropic", 2, 7, 512), ("stargate", 2, 6, 512),
    ("rosewht", 2, 6, 0), ("rose1", 2, 7, 0), ("flowers3", 1, 5, 0),
    ("candy", 1, 5, 512), ("candy1", 1, 6, 512), ("anet", 1, 6, 0),
    ("caramel", 1, 7, 512),
)


def source_checkout(args, out):
    source = args.source
    if source is None:
        source = out / "Mandelbrot-Explorer"
        log = out / "source.log"
        command(["git", "clone", "--no-checkout", SOURCE_URL, source], log, args.timeout)
        command(["git", "-C", source, "checkout", "--detach", SOURCE_COMMIT], log, args.timeout)
    if digest(source / IMAGE_NAME) != IMAGE_SHA256:
        raise ValueError(f"{IMAGE_NAME} differs from the published image at {SOURCE_COMMIT}.")
    return source.resolve()


def vhdl_palette(source, name, timeout):
    # Read the reference table from the pinned commit, independent of the BRAM
    # dump and any working-copy edits.
    path = f"VHDL/colormap_{name}.vhd"
    text = subprocess.check_output(
        ["git", "-C", source, "show", f"{SOURCE_COMMIT}:{path}"], text=True, timeout=timeout,
    )
    match = re.search(r"constant\s+colormap\s*:[^=]+:=\s*\((.*?)\);", text, re.I | re.S)
    if match is None:
        raise ValueError(f"Missing ROM definition in {path}.")
    values = tuple(int(word, 16) for word in re.findall(r'x"([0-9a-f]{3})"', match[1], re.I))
    if len(values) != ROM_DEPTH:
        raise ValueError(f"Unexpected ROM depth in {path}.")
    return values


def decode_bram(args, out, image):
    decoder = build_decoder(args, out)
    log = out / "full-decode.log"
    with log.open("wb") as stream:
        attempt = subprocess.run(
            [decoder, image, out / "floorplan.json", out / "connected-pins.txt"],
            stdout=stream, stderr=subprocess.STDOUT, timeout=args.timeout, check=False,
        )
    dump = out / "bram-words.txt"
    command([decoder, image, "--bram", dump], out / "bram-decode.log", args.timeout)
    brams, missing, idcode = {}, [], None
    for line in dump.read_text().splitlines():
        kind, *items = line.split()
        if kind == "idcode":
            idcode = items[0]
        elif kind == "strict_bit":
            *bit, enabled = map(int, items)
            if not enabled:
                missing.append(bit)
        elif kind == "bram":
            row, block, *words = items
            site = (int(row), int(block))
            if site in brams or len(words) != 1024:
                raise ValueError(f"Invalid BRAM dump for block {site}.")
            brams[site] = tuple(int(word, 16) for word in words)
    if idcode != "04001093" or set(brams) != {(row, block) for row in range(4) for block in range(8)}:
        raise ValueError("Incomplete XC6SLX9 BRAM dump.")
    diagnostics = [line for line in log.read_text().splitlines() if line.startswith("#E")]
    full_decode = {
        "exit_code": attempt.returncode,
        "floorplan_written": (out / "floorplan.json").is_file(),
        "required_bits_clear_row_major_minor_bit": missing,
        "errors": diagnostics,
    }
    if attempt.returncode and missing and "#E Internal error in bit_frames.c:2647" in diagnostics:
        full_decode["first_blocker"] = "Pinned fpgatools default-bit check before routing extraction"
    return brams, full_decode


def decode_routing(args, out, image, constraints):
    decoder = build_decoder(args, out, routing=True)
    log = out / "routing-decode.log"
    plan_path, wires = out / "routing-floorplan.json", out / "routing-pins.txt"
    command([decoder, image, plan_path, wires], log, args.timeout)
    diagnostic = log.read_text().splitlines()
    errors = [line for line in diagnostic if line.startswith("#E") and "BIDIR not supported yet" not in line]
    if errors:
        raise ValueError(f"Unexpected extraction error. See {log}.")
    plan = json.loads(plan_path.read_text())
    switches = [sw for net in plan["nets"] for sw in net]
    bidirectional = sum(bool(sw.get("bidir")) for sw in switches)
    if bidirectional != sum("BIDIR not supported yet" in line for line in diagnostic):
        raise ValueError(f"Bidirectional switch count disagrees with {log}.")
    if not any((sw["y"], sw["x"], sw["from"], sw["to"]) == (2, 7, "VCC_WIRE", "LOGICIN_B15")
               for sw in switches):
        raise ValueError("The INT_IOI tie-high switch at y2 x7 was not recovered.")

    packages = {}
    for line in wires.read_text().splitlines():
        if line.startswith("package "):
            _, pin, *site = line.split()
            packages[pin] = tuple(map(int, site))
        elif line.startswith("switches ") and int(line.split()[1]) != len(switches):
            raise ValueError("Routing floorplan and connectivity switch counts disagree.")

    sites = defaultdict(dict)
    for entry in plan["devices"]:
        if entry["dev"] == "IOB":
            sites[entry["y"], entry["x"], entry["dev_idx"]].update(entry)
    sram_data_pins = {}
    for index, pin in re.findall(r'(?im)^NET\s+DIO\((\d+)\)\s+LOC="(P\d+)"', constraints):
        site = sites[packages[pin]]
        if not (site.get("istd") and site.get("O_used") and site.get("imux") == "I"):
            raise ValueError(f"SRAM data pin {pin} lacks a decoded receiver or output driver.")
        sram_data_pins[f"DIO[{index}]"] = pin
    if len(sram_data_pins) != 8:
        raise ValueError("Missing SRAM data pins in the UCF.")
    if packages.get("P94") != (32, 44, 1) or sites[packages["P94"]].get("imux") != "I":
        raise ValueError("The P94 oscillator input site was not recovered.")
    evidence = {
        "programmed_switches": len(switches),
        "bidirectional_switches": bidirectional,
        "floorplan_sha256": digest(plan_path),
        "routing_patch_sha256": digest(ASSETS / "fpgatools-routing.patch"),
        "sram_data_pins_with_decoded_input_and_output": sram_data_pins,
        "palette_clock_routes": palette_clock_routes(switches),
        "remaining_diagnostics": [line for line in diagnostic if line.startswith("#W")],
    }
    return evidence, switches


def palette_clock_routes(switches):
    pips = {(sw["y"], sw["x"], sw["from"], sw["to"]) for sw in switches}
    routes = []
    for palette, row, block, offset in PALETTES:
        # XC6SLX9 data frames order four sites bottom to top within each
        # BRAM column. Convert that row to the fpgatools grid, which includes
        # the two top I/O rows, HCLK rows and the central clock row.
        bram_y = grid_y(row * 16 + (block % 4) * 4)
        half = offset // 512
        clock_y = bram_y - 1 - half
        x = (9, 33)[block // 4]
        path = gclk12_path(row, x, clock_y)
        if any(switch not in pips for switch in path):
            raise ValueError(f"{palette} is missing a programmed GCLK12 switch to its BRAM clock input.")
        routes.append({
            "palette": palette, "bram_tile_y_x": [bram_y, x + 2], "bram_half": half,
            "bram_clock_input": f"BRAM_CLK0_INT{1 + half}", "switches_y_x_from_to": path,
        })
    return routes


def match_palettes(brams, references):
    decoded, locations = [], []
    for (name, row, block, base), expected in zip(PALETTES, references):
        bank = brams[row, block][base:base + 512]
        for address, reference in enumerate(expected):
            actual = bank[address] & 0xfff
            if actual != reference:
                raise ValueError(f"BRAM palette {name} address {address}: {actual:#05x} != {reference:#05x}.")
        decoded.append(bank)
        locations.append({
            "palette": name, "configuration_row": row, "bram_block": block,
            "base_word": base, "matching_rgb444_values": len(expected),
        })
    return decoded, locations


def emit_verilog(output, palettes, ports):
    lines = [
        "module s6_design(input wire clk, input wire [7:0] address,",
        "                 input wire [3:0] palette, output logic [11:0] rgb);",
    ]
    for index, (bank, port) in enumerate(zip(palettes, ports)):
        lines.append(f"    localparam logic [17:0] init_{index} [0:511] = '{{")
        for start in range(0, len(bank), 8):
            values = ", ".join(f"18'h{word:05x}" for word in bank[start:start + 8])
            lines.append(f"        {values}" + ("," if start + 8 < len(bank) else ""))
        controls = port["control_levels"]
        lines.extend([
            "    };",
            f"    logic [17:0] data_a_{index} = 18'h{port['init_a']:05x};",
            f"    wire [8:0] address_a_{index} = {{1'b{controls['address_bit_8']}, address}};",
            f"    always @(posedge clk) data_a_{index} <= init_{index}[address_a_{index}];",
        ])
    lines += ["    always @* begin", "        case (palette)"]
    lines.extend(f"        4'd{i}: rgb = data_a_{i}[11:0];" for i in range(len(ports)))
    lines += [
        "        default: rgb = 12'h000;",
        "        endcase",
        "    end",
        "endmodule",
        "",
    ]
    output.write_text("\n".join(lines))


def verify_native(model, references, ports):
    comparisons = 0
    with native_model(model, model_io=True) as (lib, fpga):
        for index, port in enumerate(ports):
            lib.s6_set_inputs(fpga, index * ROM_DEPTH)
            if lib.s6_outputs(fpga) != port["init_a"] & 0xfff:
                raise ValueError(f"Palette {index} did not start at its decoded INIT_A value.")
        prior = 0
        lib.s6_set_inputs(fpga, prior)
        lib.s6_step(fpga, 1)
        for index, words in enumerate(references):
            for i in range(ROM_DEPTH):
                address = (i * 73 + 19) % ROM_DEPTH
                lib.s6_set_inputs(fpga, index * ROM_DEPTH + address)
                before = lib.s6_outputs(fpga)
                lib.s6_step(fpga, 1)
                after = lib.s6_outputs(fpga)
                if (before, after) != (words[prior], words[address]):
                    raise ValueError(f"Palette {index} address {address} failed the clocked read.")
                prior = address
                comparisons += 2
    return comparisons


def verify_renode(args, out, model, references, clock_hz):
    # The Renode peripheral advances the model in 10 us intervals.
    cycles_per_tick, remainder = divmod(clock_hz, 100_000)
    if remainder or not cycles_per_tick:
        raise ValueError("The decoded clock cannot be represented by the Renode timer.")
    platform = out / "platform"
    platform.mkdir()
    shutil.copyfile(ASSETS / "Spartan6Replay.cs", platform / "Spartan6Replay.cs")
    (platform / "palette.repl").write_text(
        f"fpga: Miscellaneous.Spartan6Replay @ sysbus\n    cyclesPerTick: {cycles_per_tick}\n"
    )
    (platform / "setup.resc").write_text(
        'include $ORIGIN/Spartan6Replay.cs\nmach create "Spartan-6 Mandelbrot palettes"\n'
        'machine LoadPlatformDescription $ORIGIN/palette.repl\n'
    )
    commands = [
        "include @platform/setup.resc",
        f"sysbus.fpga LoadModel {json.dumps(str(model))}",
        'emulation RunFor "0.000020"',
    ]
    observations = {}
    prior = 0
    for index, words in enumerate(references):
        for address in (1, 63, 128, 255):
            label = f"p{index}_a{address}"
            commands.extend([
                f"sysbus.fpga SetModelInputs {index * ROM_DEPTH + address}",
                f'sysbus.fpga ReportOutputs "{label}_before"',
                'emulation RunFor "0.000020"',
                f'sysbus.fpga ReportOutputs "{label}_after"',
            ])
            observations[label + "_before"] = words[prior]
            observations[label + "_after"] = words[address]
            prior = address
    commands.append("sysbus.fpga UnloadModel")
    (out / "run.resc").write_text("\n".join(commands) + "\n")
    log = out / "renode.log"
    with tempfile.TemporaryDirectory(prefix="s6-palette-") as work:
        env = dict(os.environ, TMPDIR=work, TMP=work, TEMP=work)
        command([executable(args.renode), "--disable-gui", "--plain", "--console",
                 "--config", Path(work) / "renode.config", "--execute", "include @run.resc; quit"],
                log, args.timeout, cwd=out, env=env)
    text = log.read_text(encoding="utf-8")
    rows = re.findall(r"spartan-output (\w+) cycles=(\d+) value=(\d+)", text)
    if [name for name, *_ in rows] != list(observations) or "[ERROR]" in text or "There was an error" in text:
        raise ValueError(f"Incomplete palette Renode run. See {log}.")
    result, previous = [], 2 * cycles_per_tick
    for index, (label, cycle, value) in enumerate(rows):
        cycle, value = int(cycle), int(value)
        delta = cycle - previous
        if index == 0:
            timing = abs(delta) <= cycles_per_tick
        elif label.endswith("_before"):
            timing = delta == 0
        else:
            timing = cycles_per_tick <= delta <= 3 * cycles_per_tick
        if value != observations[label] or not timing:
            raise ValueError(f"Palette output or clock mismatch at {label}. See {log}.")
        result.append({"label": label, "cycle": cycle, "rgb444": value, "reference": observations[label]})
        previous = cycle
    return result


def stress(args):
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    source = source_checkout(args, out)
    image = source / IMAGE_NAME
    brams, full_decode = decode_bram(args, out, image)
    constraints = subprocess.check_output(
        ["git", "-C", source, "show", f"{SOURCE_COMMIT}:VHDL/constraints.ucf"],
        text=True, timeout=args.timeout,
    )
    routing, switches = decode_routing(args, out, image, constraints)
    clock_words = out / "clock-words.txt"
    command([out / "decode-routing", image, "--clock-words", clock_words],
            out / "clock-decode.log", args.timeout)
    clock = decode_clock(clock_words, constraints)
    print(f"Exported {routing['programmed_switches']} routing switches and decoded PLL CLKOUT0 "
          f"at {clock['output0_hz']:,} Hz", flush=True)
    block_words = out / "block-words.txt"
    command([out / "decode-routing", image, "--block-words", block_words],
            out / "block-decode.log", args.timeout)
    blocks = decode_blocks(block_words, out / "routing-pins.txt", PALETTES, switches)
    ports = blocks["palette_ports"]
    references = [vhdl_palette(source, name, args.timeout) for name, *_ in PALETTES]
    decoded, locations = match_palettes(brams, references)
    print(f"Matched {sum(map(len, references))} BRAM values on {len(ports)} verified read ports", flush=True)
    hdl = out / "decoded-palettes.sv"
    emit_verilog(hdl, decoded, ports)
    model = build_model(args, out / "palette-model", [hdl], runtime="palette-runtime.cpp")
    comparisons = verify_native(model, references, ports)
    rows = verify_renode(args, out, model, references, clock["output0_hz"])
    report = {
        "schema": 3, "board": "Papilio Duo LX9", "package": "XC6SLX9-TQG144",
        "source_url": SOURCE_URL, "source_commit": SOURCE_COMMIT, "fpgatools_commit": FPGATOOLS_COMMIT,
        "image_sha256": IMAGE_SHA256, "full_fabric_decode": full_decode,
        "routing_export": routing, "clock_route": clock,
        "hard_blocks": blocks,
        "full_design_replayed": False,
        "rom_clock_hz": clock["output0_hz"], "rom_clock_source": "Renode clock at decoded PLL output rate",
        "bram_blocks_examined": len(brams), "bram_blocks_with_nonzero_init": sum(map(any, brams.values())),
        "palettes": locations, "decoded_verilog_sha256": digest(hdl),
        "native_rgb_and_clock_hold_checks": comparisons, "native_powerup_checks": len(ports),
        "renode_rom_samples": rows, "palette_replay_passed": True,
    }
    result = out / "stress-report.json"
    result.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Palette replay PASS: {comparisons} native checks, {len(rows)} Renode samples. {result}")
    print(f"Full configuration decode exit: {full_decode['exit_code']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "build" / "mandelbrot")
    parser.add_argument("--source", type=Path, help="existing Mandelbrot Explorer Git checkout")
    parser.add_argument("--fpgatools", type=Path, help="existing checkout of the pinned decoder")
    parser.add_argument("--cc", default=os.environ.get("CC", "gcc"))
    parser.add_argument("--renode", default=os.environ.get("RENODE", "renode"))
    parser.add_argument("--verilator", default=os.environ.get("VERILATOR", "verilator"))
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    try:
        stress(args)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Mandelbrot stress test: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
