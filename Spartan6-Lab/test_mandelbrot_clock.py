"""Check clock reconstruction from the captured configuration words."""

import json
from pathlib import Path
import re
import tempfile
import unittest

from bitstream.mandelbrot_clock import decode_clock
from replay_mandelbrot import palette_clock_routes


FIXTURE = Path(__file__).resolve().parent / "validation" / "bitstream" / "mandelbrot"
CONSTRAINT = 'NET CLK LOC="P94" | PERIOD=31.25ns;'


class MandelbrotClockTest(unittest.TestCase):
    def test_published_clock_ratio(self):
        clock = decode_clock(FIXTURE / "clock-words.txt", CONSTRAINT)
        self.assertEqual(clock["board_clock_hz"], 32_000_000)
        self.assertEqual((clock["multiply"], clock["input_divide"], clock["output0_divide"]), (25, 1, 4))
        self.assertEqual(clock["output0_hz"], 200_000_000)

    def test_divider_bit_controls_the_result(self):
        # CLKOUT0 high count bit 0 is bit 51 in this tile word.
        with tempfile.TemporaryDirectory() as work:
            words = self.modify_word(work, "main 59 30", 3, 1 << (51 % 16))
            self.assertEqual(decode_clock(words, CONSTRAINT)["output0_hz"], 160_000_000)

    def test_disconnected_pll_forwarding_is_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            words = self.modify_word(work, "spine 57 3", 0, 1 << 5)
            with self.assertRaisesRegex(ValueError, "pll_forward_11"):
                decode_clock(words, CONSTRAINT)

    def test_missing_palette_clock_tap_is_rejected(self):
        report = json.loads((FIXTURE / "stress-report.json").read_text())
        paths = report["routing_export"]["palette_clock_routes"]
        programmed = sorted({tuple(switch) for path in paths for switch in path["switches_y_x_from_to"]})
        switches = [dict(y=y, x=x, **{"from": source, "to": target}) for y, x, source, target in programmed]
        self.assertEqual(len(palette_clock_routes(switches)), 13)
        y, x, source, target = paths[0]["switches_y_x_from_to"][-1]
        switches.remove(dict(y=y, x=x, **{"from": source, "to": target}))
        with self.assertRaisesRegex(ValueError, "rainbow is missing"):
            palette_clock_routes(switches)

    def modify_word(self, work, tile, word, bit):
        data = (FIXTURE / "clock-words.txt").read_text()

        def mutate(match):
            fields = match[1].split()
            fields[word] = f"{int(fields[word], 16) ^ bit:04x}"
            return f"{tile} {' '.join(fields)}"

        data, matches = re.subn(rf"(?m)^{tile} ([0-9a-f ]+)$", mutate, data)
        self.assertEqual(matches, 1)
        path = Path(work) / "clock-words.txt"
        path.write_text(data)
        return path
