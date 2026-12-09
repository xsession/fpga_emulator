#!/usr/bin/env python3
"""Exercise JTAG parsing and pad correlation with synthetic captures."""

import argparse
import contextlib
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fpga_map import correlation, jtag
from fpga_map.common import IDCODE, write_json

SAMPLE = 0x02
BIT_LENGTH = 39
PINS = (42, 48, 87, 88, 15)


def bsdl_fixture(path):
    bits = ['"0 (BC_1, signal_vec(1), input, X),"', '"1 (BC_1, signal_vec(0), input, X),"']
    for index in range(2, BIT_LENGTH):
        name = f"signal{index}" if index < len(PINS) else "*"
        bits.append(f'"{index} (BC_1, {name}, input, X){"," if index < BIT_LENGTH - 1 else ""}"')
    path.write_text(
        """-- Synthetic BSDL for the tests. This is not a hardware profile.
entity mock_gowin is
    generic (PHYSICAL_PIN_MAP : string := "QN88");
    port (signal_vec : inout bit_vector(1 downto 0); signal2, signal3, signal4 : inout bit);
    constant QN88 : PIN_MAP_STRING := "signal_vec:(42, 48), signal2:87, signal3:88, signal4:15";
    attribute INSTRUCTION_LENGTH of mock_gowin : entity is 8;
    attribute INSTRUCTION_OPCODE of mock_gowin : entity is
        "BYPASS (11111111), IDCODE (00010001), " &
        "EXTEST (00000000), SAMPLE/PRELOAD (00000010)";
    attribute IDCODE_REGISTER of mock_gowin : entity is "XXXX0000000000000000100000011011";
    attribute BOUNDARY_LENGTH of mock_gowin : entity is 39;
    attribute BOUNDARY_REGISTER of mock_gowin : entity is
        """ + " &\n        ".join(bits) + ";\nend mock_gowin;\n",
        encoding="utf-8",
    )
    return path


class VirtualTap:
    # Each tuple identifies the destination when TMS is 0 or 1.
    transitions = {
        "reset": ("idle", "reset"), "idle": ("idle", "select-dr"),
        "select-dr": ("capture-dr", "select-ir"), "select-ir": ("capture-ir", "reset"),
        "capture-dr": ("shift-dr", "exit1-dr"), "shift-dr": ("shift-dr", "exit1-dr"),
        "exit1-dr": ("pause-dr", "update-dr"), "pause-dr": ("pause-dr", "exit2-dr"),
        "exit2-dr": ("shift-dr", "update-dr"), "update-dr": ("idle", "select-dr"),
        "capture-ir": ("shift-ir", "exit1-ir"), "shift-ir": ("shift-ir", "exit1-ir"),
        "exit1-ir": ("pause-ir", "update-ir"), "pause-ir": ("pause-ir", "exit2-ir"),
        "exit2-ir": ("shift-ir", "update-ir"), "update-ir": ("idle", "select-dr"),
    }

    def __init__(self, stimulus):
        self.stimulus = iter(stimulus)
        self.state = "reset"
        self.tck = 0
        self.tdo = 0
        self.shift = 0
        self.width = 32
        self.opcode = 0x11
        self.instructions = []

    def rising_edge(self, tms, tdi):
        destination = self.transitions[self.state][tms]
        if self.state == "capture-ir":
            self.shift, self.width = 1, 8
        elif self.state == "capture-dr":
            if self.opcode == SAMPLE:
                self.shift, self.width = next(self.stimulus), BIT_LENGTH
            elif self.opcode == 0x11:
                self.shift, self.width = IDCODE, 32
            else:
                self.shift, self.width = 0, 1
        elif self.state in ("shift-dr", "shift-ir"):
            self.shift = (self.shift >> 1) | (tdi << (self.width - 1))
        if destination == "update-ir":
            self.opcode = self.shift
            self.instructions.append(self.opcode)
        elif destination == "reset":
            self.opcode = 0x11
        self.state = destination

    def serve(self, server):
        connection, _ = server.accept()
        with connection:
            while incoming := connection.recv(4096):
                output = bytearray()
                for token in incoming:
                    if ord("0") <= token <= ord("7"):
                        mode = token - ord("0")
                        tck, tms, tdi = mode >> 2, (mode >> 1) & 1, mode & 1
                        if tck and not self.tck:
                            self.rising_edge(tms, tdi)
                        if not tck:
                            self.tdo = self.shift & 1 if self.state in ("shift-dr", "shift-ir") else 0
                        self.tck = tck
                    elif token == ord("R"):
                        output.append(ord("0") + self.tdo)
                    elif token in b"tu":
                        self.state, self.opcode = "reset", 0x11
                    elif token == ord("Q"):
                        return
                if output:
                    connection.sendall(output)


def tests(directory, profile_path):
    profile = jtag.parse_bsdl(profile_path)
    assert jtag.sample_opcode(profile) == SAMPLE
    assert [int(cell["pin"]) for cell in profile["cells"][:5]] == list(PINS)

    fixture = """Raw IDCODE:
     - 0 -> 0x0000081b
     - 1 -> 0xffffffff
    found 1 devices
    index 0:
        idcode 0x81b
        manufacturer Gowin
        family GW2A
        model GW2A(R)-18(C)
        irlength 8
    """
    assert len(jtag.parse_chain(fixture)) == 1
    assert jtag.parse_chain(fixture)[0]["matching_family"]
    def write_detect_log(command, log, timeout, check):
        assert command[1:4] == ["-b", "tangnano20k", "--detect"]
        log.write_text(fixture, encoding="utf-8")
        return 0, fixture

    with patch.object(jtag, "tool", return_value="/mock/openFPGALoader"), patch.object(
            jtag, "run_logged", side_effect=write_detect_log):
        result = jtag.detect("openFPGALoader", 2500000, directory, 4)
    assert json.loads(result.read_text())["devices"][0]["idcode_hex"] == "0x0000081b"

    script, sections = jtag.sample_script(profile, 1, 500)
    assert sections == [32, 7] and "32 0 7 0" in script
    assert jtag.parse_sample("TANG_ID 0x0000081b\nTANG_TDO 01020304 45\n", sections, 1)[0] == [0x4501020304]
    with contextlib.suppress(ValueError):
        jtag.parse_sample("TANG_ID 0x0000281b\nTANG_TDO 01020304 45\n", sections, 1)
        raise AssertionError("Mismatched hardware IDCODE accepted")
    print("PASS openFPGALoader chain parsing, BSDL vector pin maps, segmented TDO, mismatched TAP rejection")


def openocd_test(directory, path, executable):
    samples = [0x4501020304, 0x101003002E]
    tap = VirtualTap(samples)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        server.settimeout(10)
        listener = threading.Thread(target=tap.serve, args=(server,), daemon=True)
        listener.start()
        adapter = directory / "virtual-adapter.cfg"
        adapter.write_text(
            "adapter driver remote_bitbang\nremote_bitbang host 127.0.0.1\n"
            f"remote_bitbang port {server.getsockname()[1]}\n", encoding="utf-8",
        )
        output = jtag.capture(path, adapter, executable, len(samples), 500, directory / "loopback", 20)
        listener.join(10)
    data = json.loads(output.read_text())
    assert [int(sample["tdo_hex"], 16) for sample in data["samples"]] == samples
    assert set(tap.instructions) <= {SAMPLE, 0xFF}
    print("PASS OpenOCD SAMPLE over a simulated 39-bit TAP, including multiword scan order")


def correlation_test(directory, path, model, renode):
    profile = jtag.parse_bsdl(path)
    words = [vector | ((vector.bit_count() & 1) << 4) for vector in range(16)]
    capture = directory / "synthetic-parity.json"
    write_json(capture, {"artifact": "synthetic-parity-fixture",
                         "samples": jtag.decode_boundary(profile, words)})
    output = directory / "correlation.json"
    correlation.correlate(capture, model, list(PINS[:4]), [PINS[4]], 20, output, renode, 30)
    assert len(json.loads(output.read_text())["comparisons"]) == len(words)
    print("PASS 16 captured-pad vectors replayed into the decoded Renode parity model")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openocd")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--renode", default="renode")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tang-mapping-test-") as scratch:
        directory = Path(scratch)
        profile = bsdl_fixture(directory / "synthetic.bsdl")
        tests(directory, profile)
        if args.openocd:
            openocd_test(directory, profile, args.openocd)
        if args.model:
            correlation_test(directory, profile, args.model, args.renode)


if __name__ == "__main__":
    main()
