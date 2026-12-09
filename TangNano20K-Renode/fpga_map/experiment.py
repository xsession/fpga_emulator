"""Controlled routed-netlist experiments for GW2A-18C LUT configuration bits."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import re
import shutil

from .common import FAMILY, PART, digest, run_logged, tool, write_json
from .fabric import FrameGeometry, apicula_version, compare, database, read_bitmap

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "mapping-fixtures"
PROBE_PINS = (42, 48, 87, 88)
HOLDOUT = 0x8421


def top_module(netlist):
    modules = netlist["modules"]
    if len(modules) != 1:
        raise ValueError("Expected one placed-and-routed module.")
    return next(iter(modules.values()))


def probe_cell(netlist, name=None):
    candidates = [(cell_name, cell) for cell_name, cell in top_module(netlist)["cells"].items()
                  if cell["type"] == "LUT4" and (name is None or name == cell_name)]
    if len(candidates) != 1:
        raise ValueError("Choose exactly one placed LUT4 using --cell with an existing routed netlist.")
    cell_name, cell = candidates[0]
    initial = cell.get("parameters", {}).get("INIT", "")
    site = cell.get("attributes", {}).get("NEXTPNR_BEL", "")
    match = re.fullmatch(r"X(\d+)Y(\d+)/LUT([0-7])", site)
    if not match or re.fullmatch(r"[01]{16}", initial) is None:
        raise ValueError(f"{cell_name} does not carry a placed LUT site and a 16-bit binary INIT.")
    return cell_name, int(initial, 2), site, [int(match[2]), int(match[1])]


def strict_lut_result(results, samples, tile):
    claimed = {}
    controls_ok = not results["control"]["changed_bits"] and not results["control"]["changed_slots"]
    for bit, entry in enumerate(samples):
        diff = results[entry["name"]]
        if (diff["changed_bits"] == 1 and not diff["changed_slots"]
                and diff["bits"][0].get("tile") == tile):
            claimed[bit] = tuple(diff["bits"][0]["frame_bit"])
    distinct = len(set(claimed.values())) == 16
    expected_holdout = {site for bit, site in claimed.items() if HOLDOUT & (1 << bit)}
    holdout = results["holdout"]
    observed_holdout = {tuple(change["frame_bit"]) for change in holdout["bits"]}
    holdout_ok = (expected_holdout == observed_holdout and holdout["changed_bits"] == HOLDOUT.bit_count()
                  and not holdout["changed_slots"])
    return controls_ok, distinct and holdout_ok


def sweep(directory, seed, jobs, timeout, yosys, nextpnr, packer, routed=None, cell_name=None, fixed_site=None):
    if fixed_site and (routed is not None or not re.fullmatch(r"X\d+Y\d+/LUT[0-7]", fixed_site)):
        raise ValueError("A fixed site for the built-in probe must be named X<num>Y<num>/LUT<0–7>.")
    directory.mkdir(parents=True, exist_ok=False)
    directory = directory.resolve()
    packer = tool(packer, "gowin_pack") if packer is None else tool(packer)
    if routed is None:
        yosys = tool(yosys, "yosys", "yowasp-yosys") if yosys is None else tool(yosys)
        nextpnr = (tool(nextpnr, "nextpnr-himbaechel", "yowasp-nextpnr-himbaechel-gowin")
                   if nextpnr is None else tool(nextpnr))
        for filename in ("lut_probe.v", "lut_probe.cst"):
            shutil.copyfile(FIXTURES / filename, directory / filename)
        run_logged([yosys, "-Q", "-p", "read_verilog lut_probe.v; synth_gowin -top lut_probe -family gw2a -json synth.json"],
                   directory / "yosys.log", timeout, directory)
        if fixed_site:
            synth = json.loads((directory / "synth.json").read_text(encoding="utf-8"))
            synth["modules"]["lut_probe"]["cells"]["u_probe"]["attributes"]["BEL"] = fixed_site
            write_json(directory / "synth.json", synth)
        run_logged([nextpnr, "--json", "synth.json", "--write", "routed.json", "--device", PART,
                    "--vopt", f"family={FAMILY}", "--vopt", "cst=lut_probe.cst", "--seed", str(seed)],
                   directory / "nextpnr.log", timeout, directory)
    else:
        shutil.copyfile(routed, directory / "routed.json")
    routed_data = json.loads((directory / "routed.json").read_text(encoding="utf-8"))
    cell_name, initial, site, tile = probe_cell(routed_data, cell_name)
    if fixed_site and site != fixed_site:
        raise ValueError(f"nextpnr placed the probe at {site} instead of the requested {fixed_site}.")
    configs = [{"name": "baseline", "xor": 0}, {"name": "control", "xor": 0}]
    inputs = [{"name": f"init-bit-{bit:02}", "xor": 1 << bit} for bit in range(16)]
    configs += inputs + [{"name": "holdout", "xor": HOLDOUT}]

    def pack(entry):
        name = entry["name"]
        data = deepcopy(routed_data)
        lut = top_module(data)["cells"][cell_name]
        lut["parameters"]["INIT"] = f"{initial ^ entry['xor']:016b}"
        write_json(directory / f"{name}.json", data)
        run_logged([packer, "-d", FAMILY, "-o", f"{name}.fs", f"{name}.json"],
                   directory / f"{name}.pack.log", timeout, directory)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(pack, configs))

    device, hash_value = database()
    geometry = FrameGeometry(device)
    baseline = read_bitmap(directory / "baseline.fs")
    results = {entry["name"]: compare(baseline, read_bitmap(directory / f"{entry['name']}.fs"),
                                      geometry, 128)
               for entry in configs[1:]}
    controls_ok, mapping_ok = strict_lut_result(results, inputs, tile)
    evidence = {
        "schema": 1, "part": PART, "family": FAMILY,
        "provenance": "controlled offline packer experiment",
        "apycula": apicula_version(), "database_sha256": hash_value,
        "seed": seed if routed is None else None, "routed_sha256": digest(directory / "routed.json"),
        "cell": cell_name, "bel": site, "requested_bel": fixed_site, "tile": tile, "baseline_init": initial,
        "unchanged_baseline_passed": controls_ok, "unique_fuses_and_holdout_passed": mapping_ok,
        "variants": [{"name": entry["name"], "xor": entry["xor"],
                      "bitstream_sha256": digest(directory / f"{entry['name']}.fs"),
                      **results.get(entry["name"], {})} for entry in configs],
    }
    destination = directory / "lut-fuse-map.json"
    write_json(destination, evidence)
    if not controls_ok or not mapping_ok:
        raise ValueError(f"The LUT experiment did not isolate 16 distinct bits. See {destination}.")
    return destination


def decoded_ports(netlist, inputs=("a",), output="led"):
    module = top_module(netlist)
    cells = module["cells"]
    result = {}
    for port in (*inputs, output):
        direction = "input" if port in inputs else "output"
        pad_cell = "IBUF" if direction == "input" else "OBUF"
        buffer_port = "I" if direction == "input" else "O"
        names = []
        for bit in module["ports"][port]["bits"]:
            candidates = [cell for cell in cells.values() if cell["type"] == pad_cell
                          and cell["connections"][buffer_port] == [bit]]
            if len(candidates) != 1:
                raise ValueError(f"Expected a single {pad_cell} for {port}.")
            site = candidates[0]["attributes"]["NEXTPNR_BEL"]
            match = re.fullmatch(r"X(\d+)Y(\d+)/IOB([AB])", site)
            if not match:
                raise ValueError(f"Unsupported I/O site in routed netlist: {site}")
            pfx = "I" if direction == "input" else "O"
            names.append(f"R{int(match[2]) + 1}C{int(match[1]) + 1}_{pfx}{match[3]}")
        result[port] = names
    return result


def make_probe_adapter(routed, destination):
    ports = decoded_ports(json.loads(routed.read_text(encoding="utf-8")))
    return write_pad_adapter(destination, zip(ports["a"], PROBE_PINS), ports["led"][0])


def write_pad_adapter(destination, pin_inputs, output_port):
    pin_connections = [f"        .{port}(pads[{pin}])" for port, pin in pin_inputs]
    pin_connections.append(f"        .{output_port}(led)")
    destination.write_text(
        "module tangnano20k_design (input logic sim_reset, input logic [88:1] pads, "
        "output logic [88:1] drive, output logic [88:1] enable);\n"
        "    wire led;\n"
        "    top decoded_fabric (\n" + ",\n".join(pin_connections) + "\n    );\n"
        "    always_comb begin\n"
        "        drive = '0;\n"
        "        enable = '0;\n"
        "        drive[15] = !sim_reset && led;\n"
        "        enable[15] = 1;\n"
        "    end\n"
        "endmodule\n", encoding="utf-8",
    )
    return destination


def compile_model(image, adapter, directory, verilator, yosys, unpacker, timeout, decoded=None):
    import tang
    from .fabric import unpack

    directory.mkdir(parents=True, exist_ok=False)
    directory = directory.resolve()
    gate_netlist = directory / "decoded.v"
    if decoded is None:
        unpack(image, gate_netlist, unpacker, timeout)
    else:
        shutil.copyfile(decoded, gate_netlist)
    local_adapter = directory / "adapter.sv"
    shutil.copyfile(adapter, local_adapter)
    yosys = tool(yosys) if yosys else tool(None, "yosys", "yowasp-yosys")
    run_logged(
        [yosys, "-Q", "-p",
         "read_verilog +/gowin/cells_sim.v; read_verilog -sv decoded.v adapter.sv; "
         "hierarchy -check -top tangnano20k_design; proc; flatten; opt; techmap; opt; splitnets; clean -purge; "
         "check -assert; write_verilog -noattr compact.v"],
        directory / "model-yosys.log", timeout, directory,
    )
    model = directory / "libdecoded.so"
    tang.build(verilator, [directory / "compact.v"], model)
    write_json(directory / "model.json", {
        "schema": 1, "part": PART, "apycula": apicula_version(),
        "bitstream_sha256": digest(image), "adapter_sha256": digest(local_adapter),
        "decoded_verilog_sha256": digest(gate_netlist), "simulation_verilog_sha256": digest(directory / "compact.v"),
        "library_sha256": digest(model),
    })
    return model


def replay(sweep_dir, destination, renode, verilator, yosys, unpacker, timeout):
    import tang

    sweep_dir = sweep_dir.resolve()
    report = json.loads((sweep_dir / "lut-fuse-map.json").read_text(encoding="utf-8"))
    routed = sweep_dir / "routed.json"
    if (report.get("part") != PART or report.get("baseline_init") != 0x6996
            or not report.get("unique_fuses_and_holdout_passed") or report.get("seed") is None
            or digest(routed) != report.get("routed_sha256")):
        raise ValueError("This regression expects an intact, successful built-in parity LUT sweep.")
    destination.mkdir(parents=True, exist_ok=False)
    destination = destination.resolve()
    adapter = make_probe_adapter(routed, destination / "probe_adapter.sv")
    routed_data = top_module(json.loads(routed.read_text(encoding="utf-8")))
    lut_cell = routed_data["cells"][report["cell"]]
    input_sources = {
        cell["connections"]["O"][0]: routed_data["ports"]["a"]["bits"].index(cell["connections"]["I"][0])
        for cell in routed_data["cells"].values() if cell["type"] == "IBUF"
    }
    pad_for_lut_bit = [input_sources[lut_cell["connections"][f"I{bit}"][0]] for bit in range(4)]
    results = []
    for case in ("baseline", "holdout"):
        evidence = next(entry for entry in report["variants"] if entry["name"] == case)
        image = sweep_dir / f"{case}.fs"
        if digest(image) != evidence["bitstream_sha256"]:
            raise ValueError(f"{case}.fs differs from the measured artifact.")
        build_dir = destination / case
        model = compile_model(image, adapter, build_dir, verilator, yosys, unpacker, timeout)
        commands = []
        expected = {}
        for vector in range(16):
            commands.extend(f"sysbus.fpga DrivePin {pin} {(vector >> bit) & 1}"
                            for bit, pin in enumerate(PROBE_PINS))
            commands.append('emulation RunFor "0.00002"')
            commands.append(f'sysbus.fpga Report "vector-{vector:02}"')
            physical = sum(((vector >> pad) & 1) << index for index, pad in enumerate(pad_for_lut_bit))
            baseline_level = vector.bit_count() & 1
            expected[vector] = baseline_level ^ ((evidence["xor"] >> physical) & 1)
        commands.append("sysbus.fpga UnloadModel")
        run_dir = tang.run(renode, model, timeout, commands, trace=False)
        log_path = run_dir / "renode.log"
        transcript = log_path.read_text(encoding="utf-8", errors="replace")
        shutil.copyfile(log_path, build_dir / "renode.log")
        observed = {int(vector): 1 - (int(leds) & 1) for vector, leds in re.findall(
            r"tang-test vector-(\d+) cycles=\d+ leds=(\d+) .*?errors=0 conflict=0", transcript)}
        if observed != expected or "[ERROR]" in transcript or "There was an error" in transcript:
            raise ValueError(f"Decoded Renode results differ for {case}. Expected {expected}, "
                             f"measured {observed}. See {log_path}.")
        results.append({"case": case, "bitstream_sha256": digest(image), "vectors": [
            {"input": vector, "expected_pin15": expected[vector], "observed_pin15": observed[vector]}
            for vector in range(16)
        ]})
    output = destination / "renode-replay.json"
    write_json(output, {"schema": 1, "part": PART, "evidence": "decoded structural simulation",
                        "input_pins_lsb_first": PROBE_PINS, "renode_cases": results})
    return output
