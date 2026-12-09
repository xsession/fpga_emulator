"""Verify that the palette replay uses the captured modes and routed ties."""

import json
from pathlib import Path
import re
import tempfile
import unittest

from bitstream.hardblocks import decode_blocks, grid_y
from replay_mandelbrot import PALETTES


FIXTURE = Path(__file__).resolve().parent / "validation" / "bitstream" / "mandelbrot"


class MandelbrotBlocksTest(unittest.TestCase):
    def setUp(self):
        source = json.loads((FIXTURE / "stress-report.json").read_text())
        path_records = source["routing_export"]["palette_clock_routes"]
        path_records += source["hard_blocks"]["dsp48a1_sites"]
        pips = {tuple(pip) for record in path_records
                for key in ("switches_y_x_from_to", "clock_switches_y_x_from_to")
                for pip in record.get(key, [])}
        self.switches = [{"y": y, "x": x, "from": start, "to": end}
                         for y, x, start, end in sorted(pips)]
        self.raw = FIXTURE / "block-words.txt"
        self.nets = FIXTURE / "hardblock-nets.txt"

    def test_published_ports_and_dsp_profiles(self):
        result = decode_blocks(self.raw, self.nets, PALETTES, self.switches)
        self.assertEqual(len(result["palette_ports"]), 13)
        first = result["palette_ports"][0]
        self.assertEqual(first["read_width"], 18)
        self.assertEqual(first["port_b_width"], 0)
        self.assertFalse(first["port_a_output_register"])
        self.assertEqual(len(first["address_nets_lsb_first"]), 8)
        self.assertEqual(result["dsp_sites_with_mreg"], 12)
        self.assertEqual(result["dsp_sites_with_cascaded_b"], 6)
        self.assertEqual([x["constant_opmode"] for x in result["dsp48a1_sites"]
                          if x["constant_opmode"] is not None], [1, 5, 1, 5, 1, 5])

    def test_rejects_an_extra_output_register(self):
        lines = self.raw.read_text().splitlines()
        line = next(i for i, row in enumerate(lines) if row.startswith("bram1 32 24 "))
        words = lines[line].split()
        words[4] = f"{int(words[4], 16) ^ (1 << 2):04x}"  # Bit 18 of DOA_REG.
        lines[line] = " ".join(words)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "block-words.txt"
            path.write_text("\n".join(lines))
            with self.assertRaisesRegex(ValueError, "rainbow BRAM field output_register_a"):
                decode_blocks(path, self.nets, PALETTES, self.switches)

    def test_rejects_missing_write_disable(self):
        text = self.nets.read_text()
        # WEA[0] of rainbow is CELL[3].IMUX_LOGICIN[10] at tile row 32.
        pin = re.search(rf"(?m)^hardwire {grid_y(35)} 33 LOGICIN_B10 (\d+)$", text)
        self.assertIsNotNone(pin)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "hardblock-nets.txt"
            path.write_text(re.sub(rf"(?m)^tie {pin[1]} 0\n", "", text))
            with self.assertRaisesRegex(ValueError, "rainbow write_enable_a0"):
                decode_blocks(self.raw, path, PALETTES, self.switches)

    def test_rejects_mismatched_address_bus(self):
        text = self.nets.read_text()
        pin = rf"(?m)^(hardwire {grid_y(33)} 33 LOGICIN_B58) \d+$"
        changed, count = re.subn(pin, r"\g<1> -1", text)
        self.assertEqual(count, 1)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "hardblock-nets.txt"
            path.write_text(changed)
            with self.assertRaisesRegex(ValueError, "does not share the verified palette address bus"):
                decode_blocks(self.raw, path, PALETTES, self.switches)
