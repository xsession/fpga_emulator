"""Controlled CFU flip-flop and input pull configuration experiments."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from itertools import product
import json
import re
import shutil

from .common import FAMILY, PART, digest, run_logged, tool, write_json
from .experiment import FIXTURES, compile_model, decoded_ports, top_module, write_pad_adapter
from .fabric import FrameGeometry, apicula_version, compare, database, read_bitmap

PINS = {"clk": 42, "d": 48, "control": 87, "ce": 88}
OUT_PIN = 15
BASE_MODE = "DFFRE"
CONTROL_PORTS = {
    (False, False): ("R", "RESET"), (False, True): ("S", "SET"),
    (True, False): ("C", "CLEAR"), (True, True): ("P", "PRESET"),
}


def variant(name, falling=False, asynchronous=False, set_high=False, pull="NONE"):
    suffix, control_port = CONTROL_PORTS[asynchronous, set_high]
    return {"name": name, "primitive": f"DFF{'N' if falling else ''}{suffix}E",
            "control_port": control_port, "falling": falling, "asynchronous": asynchronous,
            "set_high": set_high, "pull": pull}


VARIANTS = [
    variant("baseline"), variant("control"),
    *(variant(f"ff-{edge}-{timing}-{value}", falling, asynchronous, set_high)
      for (edge, falling), (timing, asynchronous), (value, set_high) in product(
          (("rise", False), ("fall", True)), (("sync", False), ("async", True)),
          (("reset", False), ("set", True))) if any((falling, asynchronous, set_high))),
    variant("pull-up", pull="UP"), variant("pull-down", pull="DOWN"),
    variant("holdout", True, True, True, "UP"),
]
BASIS = {
    "falling": "ff-fall-sync-reset", "asynchronous": "ff-rise-async-reset",
    "set_high": "ff-rise-sync-set", "pull_up": "pull-up", "pull_down": "pull-down",
}


def find_pad(module, name):
    pad_bit = module["ports"][name]["bits"]
    pads = [
        cell for cell in module["cells"].values()
        if cell["type"] == "IBUF" and cell["connections"]["I"] == pad_bit
    ]
    if len(pads) != 1:
        raise ValueError(f"{name} must enter exactly one routed IBUF.")
    return pads[0]


def locate_sites(module):
    register = module["cells"]["u_probe"]
    bel = register["attributes"]["NEXTPNR_BEL"]
    pad_bel = find_pad(module, "d")["attributes"]["NEXTPNR_BEL"]
    reg_site = re.fullmatch(r"X(\d+)Y(\d+)/DFF([0-7])", bel)
    pad_site = re.fullmatch(r"X(\d+)Y(\d+)/IOB[AB]", pad_bel)
    if register["type"] != BASE_MODE or not (reg_site and pad_site):
        raise ValueError("The fixed-route probe requires a placed DFFRE and a data input pad.")
    reg_col, reg_row, index = map(int, reg_site.groups())
    pad_col, pad_row = map(int, pad_site.groups())
    return {"register_bel": bel, "register_tile": [reg_row, reg_col], "register_index": index,
            "pull_bel": pad_bel, "pull_tile": [pad_row, pad_col]}


def apply_variant(routed, case):
    result = deepcopy(routed)
    module = top_module(result)
    register = module["cells"]["u_probe"]
    register["type"] = case["primitive"]
    for field in ("connections", "port_directions"):
        register[field][case["control_port"]] = register[field].pop("RESET")
    if case["pull"] != "NONE":
        attributes = find_pad(module, "d")["attributes"]
        attributes[f"&PULL_MODE={case['pull']}"] = attributes.pop("&PULL_MODE=NONE")
    return result


def signatures(results, register_tile, pull_tile):
    def changes(name):
        return {tuple(bit["frame_bit"]): (bit["from"], bit["to"]) for bit in results[name]["bits"]}

    def clean(name):
        result = results[name]
        return not any((result["changed_slots"], result["coordinates_truncated"]))

    axes = {}
    seen = set()
    for feature, name in BASIS.items():
        tile = pull_tile if feature.startswith("pull_") else register_tile
        measured = changes(name)
        if (not measured or not clean(name) or seen.intersection(measured)
                or any(bit.get("tile") != tile for bit in results[name]["bits"])):
            return axes, False
        axes[feature] = measured
        seen.update(measured)
    for case in VARIANTS[1:]:
        features = [feature for feature in ("falling", "asynchronous", "set_high") if case[feature]]
        if case["pull"] != "NONE":
            features.append(f"pull_{case['pull'].lower()}")
        expected = {point: state for feature in features for point, state in axes[feature].items()}
        if not clean(case["name"]) or changes(case["name"]) != expected:
            return axes, False
    return axes, True


def sweep(directory, seed, jobs, timeout, yosys, nextpnr, packer, site):
    if site and not re.fullmatch(r"X\d+Y\d+/DFF[0-7]", site):
        raise ValueError("Use a nextpnr site such as X54Y31/DFF1.")
    yosys = tool(yosys) if yosys else tool(None, "yosys", "yowasp-yosys")
    nextpnr = tool(nextpnr) if nextpnr else tool(None, "nextpnr-himbaechel", "yowasp-nextpnr-himbaechel-gowin")
    packer = tool(packer or "gowin_pack")
    directory.mkdir(parents=True, exist_ok=False)
    directory = directory.resolve()
    for name in ("feature_probe.v", "feature_probe.cst"):
        shutil.copyfile(FIXTURES / name, directory / name)
    run_logged([yosys, "-Q", "-p",
                "read_verilog feature_probe.v; synth_gowin -top feature_probe -family gw2a -json synth.json"],
               directory / "yosys.log", timeout, directory)
    if site:
        synth = directory / "synth.json"
        data = json.loads(synth.read_text(encoding="utf-8"))
        data["modules"]["feature_probe"]["cells"]["u_probe"]["attributes"]["BEL"] = site
        write_json(synth, data)
    # Keep the manually driven clock on a local path the structural decoder can reconstruct.
    run_logged([nextpnr, "--json", "synth.json", "--write", "routed.json", "--device", PART,
                "--vopt", f"family={FAMILY}", "--vopt", "cst=feature_probe.cst",
                "--vopt", "disable_gp_clock_routing", "--seed", str(seed)],
               directory / "nextpnr.log", timeout, directory)
    routed_file = directory / "routed.json"
    routed = json.loads(routed_file.read_text(encoding="utf-8"))
    sites = locate_sites(top_module(routed))
    if site and sites["register_bel"] != site:
        raise ValueError("The routed probe did not use the requested DFF placement.")

    def pack(case):
        name = case["name"]
        write_json(directory / f"{name}.json", apply_variant(routed, case))
        run_logged([packer, "-d", FAMILY, "-o", f"{name}.fs", f"{name}.json"],
                   directory / f"{name}.pack.log", timeout, directory)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(pack, VARIANTS))

    device, database_hash = database()
    geometry = FrameGeometry(device)
    baseline = read_bitmap(directory / "baseline.fs")
    results = {
        case["name"]: compare(baseline, read_bitmap(directory / f"{case['name']}.fs"), geometry, 128)
        for case in VARIANTS[1:]
    }
    axes, passed = signatures(results, sites["register_tile"], sites["pull_tile"])
    destination = directory / "feature-fuse-map.json"
    write_json(destination, {
        "schema": 1, "part": PART, "family": FAMILY, "apycula": apicula_version(),
        "database_sha256": database_hash, "routed_sha256": digest(routed_file),
        "provenance": "fixed placement and routing, controlled packer experiment",
        "seed": seed, "clock_route": "general-purpose routing", "pins": {**PINS, "q": OUT_PIN}, **sites,
        "controls_and_predicted_combinations_passed": passed,
        "basis": {feature: [{"frame_bit": p, "from": change[0], "to": change[1]}
                            for p, change in measured.items()] for feature, measured in axes.items()},
        "variants": [{**case, "bitstream_sha256": digest(directory / f"{case['name']}.fs"),
                      **results.get(case["name"], {})} for case in VARIANTS],
    })
    if not passed:
        raise ValueError(f"The single-factor signatures did not predict all cases. See {destination}.")
    return destination


# clock, data, dedicated control, clock enable
STIMULUS = [
    (0, 0, 0, 1),
    (1, 0, 0, 1),
    (0, 0, 0, 1),
    (0, 1, 0, 1),
    (1, 1, 0, 1),
    (1, 0, 0, 1),
    (0, 0, 0, 1),
    (0, 0, 0, 0),
    (1, 0, 0, 0),
    (0, 0, 0, 0),
    (0, 0, 1, 0),
    (1, 0, 1, 0),
    (0, 0, 1, 0),
    (0, 1, 0, 1),
    (1, 1, 0, 1),
    (0, 1, 0, 1),
    (0, 1, 1, 1),
    (1, 1, 1, 1),
    (0, 1, 1, 1),
    (0, 0, 0, 1),
    (1, 0, 0, 1),
    (0, 0, 0, 1),
]


def expected_levels(case):
    previous_clock = 0
    q = None
    expected = {}
    for step, (clock, data, control, enable) in enumerate(STIMULUS):
        edge = previous_clock != clock and clock != int(case["falling"])
        if control and (case["asynchronous"] or edge):
            q = int(case["set_high"])
        elif edge and enable:
            q = data
        if q is not None:
            expected[step] = q
        previous_clock = clock
    return expected


def decoder_kind(netlist, evidence):
    path = netlist.read_text(encoding="utf-8")
    row, col = evidence["register_tile"]
    site = rf"R{row + 1}C{col + 1}_D(?:FF|L)E_{evidence['register_index']}"
    found = re.findall(rf"^\s*(\w+)\s+{site}\s*\(", path, re.M)
    return found[0] if len(found) == 1 else None


def replay(campaign, destination, renode, verilator, yosys, unpacker, timeout):
    import tang
    from .fabric import unpack

    evidence_file = campaign / "feature-fuse-map.json"
    evidence = json.loads(evidence_file.read_text(encoding="utf-8"))
    routed = campaign / "routed.json"
    if (evidence["part"] != PART or digest(routed) != evidence["routed_sha256"]
            or not evidence["controls_and_predicted_combinations_passed"]):
        raise ValueError("Replay requires an intact passing feature experiment.")
    destination.mkdir(parents=True, exist_ok=False)
    ports = decoded_ports(json.loads(routed.read_text(encoding="utf-8")), tuple(PINS), "q")
    adapter = write_pad_adapter(destination / "feature_adapter.sv",
                                ((ports[name][0], pin) for name, pin in PINS.items()), ports["q"][0])
    cases = []
    for case in evidence["variants"]:
        if case["name"] == "control" or case["pull"] != "NONE":
            continue
        name = case["name"]
        image = campaign / f"{name}.fs"
        if digest(image) != case["bitstream_sha256"]:
            raise ValueError(f"The image digest changed for {name}.")
        decoded_file = destination / f"{name}.v"
        unpack(image, decoded_file, unpacker, timeout)
        emitted = decoder_kind(decoded_file, evidence)
        result = {"variant": name, "requested_primitive": case["primitive"], "decoded_primitive": emitted,
                  "bitstream_sha256": case["bitstream_sha256"], "decoded_sha256": digest(decoded_file)}
        cases.append(result)
        if emitted != case["primitive"]:
            result["status"] = "decoder_mismatch"
            continue
        model = compile_model(image, adapter, destination / name, verilator, yosys, unpacker, timeout,
                              decoded=decoded_file)
        commands = []
        expected = expected_levels(case)
        for step, levels in enumerate(STIMULUS):
            commands.extend(f"sysbus.fpga DrivePin {pin} {level}" for pin, level in zip(PINS.values(), levels))
            commands.append('emulation RunFor "0.000020"')
            if step in expected:
                commands.append(f'sysbus.fpga SnapshotPins "step-{step:02}" "{OUT_PIN}"')
        commands.append("sysbus.fpga UnloadModel")
        run_dir = tang.run(renode, model, timeout, commands, trace=False)
        path = run_dir / "renode.log"
        transcript = path.read_text(encoding="utf-8", errors="replace")
        shutil.copyfile(path, destination / name / "renode.log")
        observed = {int(step): int(level) for step, level in re.findall(
            r"tang-pins step-(\d+) ([01])(?:\r?\n|$)", transcript)}
        result["status"] = ("passed" if observed == expected and not any(
            error in transcript for error in ("[ERROR]", "There was an error")) else "replay_mismatch")
        result["checks"] = [{"step": i, "clk_d_control_ce": STIMULUS[i], "expected": answer,
                             "observed": observed.get(i)} for i, answer in expected.items()]
    output = destination / "feature-replay.json"
    write_json(output, {"schema": 1, "part": PART, "sweep_sha256": digest(evidence_file),
                        "pins": evidence["pins"], "cases": cases})
    passed = sum(entry["status"] == "passed" for entry in cases)
    if passed != len(cases):
        raise ValueError(f"{passed}/{len(cases)} sequential modes passed. See {output}.")
    print(f"{passed} modes, {sum(len(entry['checks']) for entry in cases)} Renode checks passed.")
    return output
