"""Check clock reconstruction and its failure cases against the captured decode."""

import json
from pathlib import Path
import re
import tempfile
import unittest

from bitstream.fabric import Fabric


FIXTURES = Path(__file__).resolve().parent / "validation" / "bitstream"


class ClockRouteTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.out = Path(scratch.name)

    def export(self, example="chaser", fields=None, disconnect=None, remove_fold=False):
        fixture = FIXTURES / example
        report = json.loads((fixture / "replay.json").read_text())
        plan = json.loads((fixture / "floorplan.json").read_text())
        if remove_fold:
            plan["nets"] = [
                [switch for switch in net if switch["from"] != "CLKV_GCLKH_MAIN1_FOLD"]
                for net in plan["nets"]
            ]
        plan_path = self.out / "floorplan.json"
        plan_path.write_text(json.dumps(plan))

        wires = (fixture / "connected-pins.txt").read_text()
        for field, value in (fields or {}).items():
            wires, count = re.subn(rf"(?m)^(clockfield {field}) \d+$", rf"\g<1> {value}", wires)
            self.assertEqual(count, 1)
        if disconnect:
            wires, count = re.subn(rf"(?m)^({disconnect}) \d+$", r"\g<1> -1", wires)
            self.assertEqual(count, 1)
        wire_path = self.out / "connected-pins.txt"
        wire_path.write_text(wires)

        hdl = self.out / "decoded.v"
        evidence = Fabric(plan_path, wire_path, report["reconstruction"]["pads"]).export(hdl)
        return evidence, hdl.read_text()

    def test_p94_path_reaches_led_registers_in_both_images(self):
        for example, expected_registers in (("chaser", 30), ("pwm", 28)):
            with self.subTest(example=example):
                evidence, hdl = self.export(example)
                self.assertEqual(evidence["reachable_flip_flops"], expected_registers)
                clock = evidence["clock_route"]
                self.assertEqual(clock["package_pad"], "P94")
                self.assertEqual(clock["selected_input"], "I0")
                self.assertTrue(clock["register_sites_y_x_type_index"])
                self.assertIn("assign bufgmux1_i0 = clk;", hdl)
                self.assertIn("assign gclk1 = bufgmux1_i0;", hdl)
                self.assertEqual(hdl.count("always @(posedge gclk1"), expected_registers)

    def test_incompatible_clock_bits_are_rejected(self):
        for field, value, message in (
            ("right_iob_word", 0x28, "regional clock mux"),
            ("bufgmux1_i0", 8, "bufgmux1_i0"),
            ("bufgmux1_i1", 4, "bufgmux1_i1"),
            ("select_routing_bits", 128, "select_routing_bits"),
            ("select_invert", 0, "select_invert"),
            ("async_select", 1, "async_select"),
            ("init_out", 1, "init_out"),
        ):
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, message):
                    self.export(fields={field: value})

    def test_disconnected_pad_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Clock route is disconnected"):
            self.export(disconnect="clock 32 43 RTERM_IOB_IBUF1")

    def test_disconnected_selector_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Clock route is disconnected"):
            self.export(disconnect="clock 35 21 LOGICIN_B15")

    def test_missing_regional_distribution_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "no supported HCLK branch"):
            self.export(remove_fold=True)

    def test_unclocked_register_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "outside the decoded GCLK1 domain"):
            self.export(disconnect="pin 11 26 LOGIC 0 CLK")


if __name__ == "__main__":
    unittest.main()
