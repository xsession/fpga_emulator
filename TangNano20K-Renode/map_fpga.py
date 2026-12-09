#!/usr/bin/env python3
"""Identify a Tang Nano 20K over JTAG and map GW2A-18C configuration data offline."""

import argparse
from pathlib import Path
import subprocess
import sys

from fpga_map import correlation, experiment, fabric, features, jtag, routing
from fpga_map.common import PART, digest, write_json

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build" / "mapping"


def positive(value):
    result = int(value)
    if result <= 0:
        raise argparse.ArgumentTypeError("Use a positive integer.")
    return result


def limited(maximum):
    def validate(value):
        result = positive(value)
        if result > maximum:
            raise argparse.ArgumentTypeError(f"Maximum value is {maximum}.")
        return result
    return validate


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="discover the JTAG chain with openFPGALoader")
    scan.add_argument("--loader", default="openFPGALoader")
    scan.add_argument("--frequency", type=positive, default=2500000, help="JTAG frequency in Hz")
    scan.add_argument("--out", type=Path, default=BUILD / "jtag")
    scan.add_argument("--timeout", type=positive, default=30)

    bsdl = sub.add_parser("bsdl", help="decode a vendor BSDL and optional captured TDO words")
    bsdl.add_argument("bsdl", type=Path)
    bsdl.add_argument("--tdo", action="append", default=[], help="one boundary-register value as hexadecimal")
    bsdl.add_argument("--output", type=Path, default=BUILD / "bsdl-map.json")

    capture = sub.add_parser("sample", help="capture BSDL SAMPLE boundary registers with OpenOCD")
    capture.add_argument("bsdl", type=Path)
    capture.add_argument("--adapter", required=True, type=Path, help="adapter-only OpenOCD configuration")
    capture.add_argument("--openocd", default="openocd")
    capture.add_argument("--count", type=limited(1024), default=1)
    capture.add_argument("--speed", type=positive, default=1000, help="JTAG frequency in kHz")
    capture.add_argument("--out", type=Path, default=BUILD / "boundary")
    capture.add_argument("--timeout", type=positive, default=45)

    inventory = sub.add_parser("inventory", help="export the Apicula GW2A-18C fabric database")
    inventory.add_argument("--output", type=Path, default=BUILD / "fabric-map.json.gz")

    lut_map = sub.add_parser("lut-map", help="export the Apicula INIT-fuse coordinates for every known LUT site")
    lut_map.add_argument("--output", type=Path, default=BUILD / "lut-catalog.json.gz")

    diff = sub.add_parser("diff", help="compare two Gowin .fs images at decoded frame and tile coordinates")
    diff.add_argument("baseline", type=Path)
    diff.add_argument("variant", type=Path)
    diff.add_argument("--output", type=Path, default=BUILD / "diff.json")
    diff.add_argument("--max-coordinates", type=limited(1000000), default=4096)

    route = sub.add_parser("route-audit", help="check the required fuses of nextpnr routes against a Gowin .fs")
    route.add_argument("routed", type=Path)
    route.add_argument("image", type=Path)
    route.add_argument("--net", help="inspect only this nextpnr net name")
    route.add_argument("--strict", action="store_true", help="also fail on unresolved route records")
    route.add_argument("--output", type=Path, default=BUILD / "route-audit.json")

    unpack = sub.add_parser("unpack", help="decode a supported .fs into structural Verilog")
    unpack.add_argument("image", type=Path)
    unpack.add_argument("--output", type=Path, default=BUILD / "decoded.v")
    unpack.add_argument("--unpacker", default="gowin_unpack")
    unpack.add_argument("--timeout", type=positive, default=60)

    sweep = sub.add_parser("lut-sweep", help="map all 16 INIT bits of a fixed placed LUT4")
    sweep.add_argument("--out", type=Path, default=BUILD / "lut-sweep")
    sweep.add_argument("--seed", type=positive, default=1)
    sweep.add_argument("--jobs", type=limited(8), default=2)
    sweep.add_argument("--timeout", type=positive, default=120)
    sweep.add_argument("--yosys")
    sweep.add_argument("--nextpnr")
    sweep.add_argument("--packer")
    sweep.add_argument("--routed", type=Path)
    sweep.add_argument("--site", help="place the built-in probe at X<num>Y<num>/LUT<0–7>")
    sweep.add_argument("--cell", help="name of the LUT4 in a custom routed design")

    feature_sweep = sub.add_parser("feature-sweep", help="measure DFF mode and input pull configuration")
    feature_sweep.add_argument("--out", type=Path, default=BUILD / "feature-sweep")
    feature_sweep.add_argument("--seed", type=positive, default=1)
    feature_sweep.add_argument("--jobs", type=limited(8), default=2)
    feature_sweep.add_argument("--timeout", type=positive, default=120)
    feature_sweep.add_argument("--yosys")
    feature_sweep.add_argument("--nextpnr")
    feature_sweep.add_argument("--packer")
    feature_sweep.add_argument("--site", help="place the register at a nextpnr BEL such as X54Y31/DFF1")

    feature_replay = sub.add_parser("replay-features", help="check decoded DFF modes using sequential Renode stimuli")
    feature_replay.add_argument("sweep", type=Path)
    feature_replay.add_argument("--out", type=Path, default=BUILD / "feature-replay")
    feature_replay.add_argument("--verilator", default="verilator")
    feature_replay.add_argument("--renode", default="renode")
    feature_replay.add_argument("--yosys")
    feature_replay.add_argument("--unpacker", default="gowin_unpack")
    feature_replay.add_argument("--timeout", type=positive, default=120)

    model = sub.add_parser("build-model", help="build a decoded bitstream and user adapter into a Renode FPGA model")
    model.add_argument("image", type=Path)
    model.add_argument("--adapter", required=True, type=Path)
    model.add_argument("--out", type=Path, default=BUILD / "custom-model")
    model.add_argument("--yosys")
    model.add_argument("--verilator", default="verilator")
    model.add_argument("--unpacker", default="gowin_unpack")
    model.add_argument("--timeout", type=positive, default=120)

    replay = sub.add_parser("replay-probe", help="simulate the built-in sweep's decoded parity LUT in Renode")
    replay.add_argument("sweep", type=Path)
    replay.add_argument("--out", type=Path, default=BUILD / "lut-replay")
    replay.add_argument("--verilator", default="verilator")
    replay.add_argument("--renode", default="renode")
    replay.add_argument("--yosys")
    replay.add_argument("--unpacker", default="gowin_unpack")
    replay.add_argument("--timeout", type=positive, default=120)
    compare = sub.add_parser("correlate", help="compare selected captured pads against a Renode FPGA model")
    compare.add_argument("capture", type=Path)
    compare.add_argument("--model", required=True, type=Path)
    compare.add_argument("--inputs", nargs="+", required=True, type=limited(88))
    compare.add_argument("--outputs", nargs="+", required=True, type=limited(88))
    compare.add_argument("--settle-us", type=positive, default=20)
    compare.add_argument("--output", type=Path, default=BUILD / "correlation.json")
    compare.add_argument("--renode", default="renode")
    compare.add_argument("--timeout", type=positive, default=120)
    return cli


def main():
    args = parser().parse_args()
    try:
        if args.command == "scan":
            print(jtag.detect(args.loader, args.frequency, args.out, args.timeout))
        elif args.command == "bsdl":
            profile = jtag.parse_bsdl(args.bsdl)
            values = jtag.decode_boundary(profile, [int(word, 16) for word in args.tdo])
            write_json(args.output, {"schema": 1, "artifact": "offline-bsdl", "part_profile": PART,
                                     "bsdl_sha256": digest(args.bsdl), "bsdl": profile, "samples": values})
            print(args.output)
        elif args.command == "sample":
            print(jtag.capture(args.bsdl, args.adapter, args.openocd, args.count, args.speed, args.out, args.timeout))
        elif args.command == "inventory":
            summary = fabric.inventory(args.output)
            print(f"{summary['grid_rows']} × {summary['grid_columns']} tiles, "
                  f"{summary['always_connected_nodes']} routed nodes. {args.output}")
        elif args.command == "lut-map":
            count, incomplete = fabric.lut_catalog(args.output)
            print(f"{count} LUT sites, {incomplete} with incomplete INIT coverage. {args.output}")
        elif args.command == "diff":
            report = fabric.compare_files(args.baseline, args.variant, args.max_coordinates)
            write_json(args.output, report)
            print(f"{report['changed_bits']} changed frame bits. {args.output}")
        elif args.command == "route-audit":
            counts = routing.audit(args.routed, args.image, args.output, args.net, args.strict)
            print(f"{counts['distinct_required_bits']} required routing bits present, "
                  f"{counts['unresolved_records']} unresolved records. {args.output}")
        elif args.command == "unpack":
            print(fabric.unpack(args.image, args.output, args.unpacker, args.timeout))
        elif args.command == "lut-sweep":
            print(experiment.sweep(args.out, args.seed, args.jobs, args.timeout, args.yosys, args.nextpnr,
                                   args.packer, args.routed, args.cell, args.site))
        elif args.command == "feature-sweep":
            print(features.sweep(args.out, args.seed, args.jobs, args.timeout, args.yosys, args.nextpnr,
                                 args.packer, args.site))
        elif args.command == "replay-features":
            print(features.replay(args.sweep, args.out, args.renode, args.verilator, args.yosys,
                                  args.unpacker, args.timeout))
        elif args.command == "build-model":
            print(experiment.compile_model(args.image, args.adapter, args.out, args.verilator,
                                           args.yosys, args.unpacker, args.timeout))
        elif args.command == "replay-probe":
            print(experiment.replay(args.sweep, args.out, args.renode, args.verilator, args.yosys,
                                    args.unpacker, args.timeout))
        elif args.command == "correlate":
            print(correlation.correlate(args.capture, args.model, args.inputs, args.outputs,
                                        args.settle_us, args.output, args.renode, args.timeout))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"FPGA mapping: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
