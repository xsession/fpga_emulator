"""Stand-alone checks of the 7-series block models, and of image features no case covers.

The block cases compare a decoded image with a reference that uses the same models for the clock buffers
and serialisers. These tests hold the models themselves against what UG471 and UG472 say they do.
"""
import gzip
import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from xilinx import xray

ROOT = Path(__file__).resolve().parents[1]
IMAGES = Path(__file__).with_name('images')
LARGE = bool(xray.has_family('artix7') and (xray.database('artix7') / 'xc7a100t/tilegrid.json').is_file())


def simulate(bench):
    with tempfile.TemporaryDirectory() as temp:
        (Path(temp) / 'bench.v').write_text('`timescale 1ns/1ps\n' + bench)
        subprocess.run(['iverilog', '-g2012', '-s', 'bench', '-o', f'{temp}/bench.vvp', f'{temp}/bench.v', str(xray.BLOCKS)],
                       check=True)
        return subprocess.run(['vvp', '-n', f'{temp}/bench.vvp'], check=True, stdout=subprocess.PIPE, text=True).stdout


@unittest.skipUnless(shutil.which('iverilog'), 'Icarus Verilog is missing')
class ModelTests(unittest.TestCase):
    def serial_loop(self, width, ddr):
        """Send one word over and over; print what the receiver holds after each BITSLIP."""
        half = width * (1 if ddr else 2)                       # half a CLKDIV period in quarters of a CLK period
        pattern = 0b1011 if width == 4 else 0b1101 if width < 4 else 0b01101011 & (1 << width) - 1 | 1 << width - 1
        pattern &= (1 << width) - 1
        out = simulate(f"""module bench;
  reg clk = 0, clkdiv = 0, slip = 0, rst = 1; integer tick = 0, n;
  wire line; wire [13:0] q;
  always #1 begin
    tick = tick + 1;
    clk = tick % 4 < 2;
    clkdiv = tick % {half * 2} < {half};
  end
  xc7_oserdes #(.WIDTH({width}), .DDR({int(ddr)})) tx(.clk(clk), .clkdiv(clkdiv), .oce(1'b1), .rst(rst),
    .d({width}'d{pattern}), .oq(line));
  wire #1 late = line;                                         // a quarter period later, in the middle of the bit
  xc7_iserdes #(.WIDTH({width}), .DDR({int(ddr)})) rx(.clk(clk), .clkdiv(clkdiv), .ce(1'b1), .rst(rst), .bitslip(slip),
    .d(late), .q(q));
  initial begin
    repeat (4) @(posedge clkdiv); #1 rst = 0;
    for (n = 0; n <= {width}; n = n + 1) begin
      repeat (8) @(posedge clkdiv); #1 $display("%0d", q);
      slip = 1; @(posedge clkdiv); #1 slip = 0;
    end
    $finish(0);
  end
endmodule""")
        return pattern, [int(line) for line in out.split() if line.isdigit()]

    def test_a_word_returns_after_as_many_bitslips_as_it_has_bits(self):
        for ddr, widths in ((False, (2, 3, 4, 5, 6, 7, 8)), (True, (4, 6, 8))):
            for width in widths:
                pattern, words = self.serial_loop(width, ddr)
                with self.subTest(ddr=ddr, width=width):
                    # D1 is sent first and the first bit received ends on the highest output
                    mirrored = int(f'{pattern:0{width}b}'[::-1], 2)
                    turned = {(mirrored << n | mirrored >> width - n) & (1 << width) - 1 for n in range(width)}
                    self.assertEqual(set(words), turned)
                    self.assertEqual(words[0], words[width])

    def test_clock_switch_makes_no_short_pulse(self):
        out = simulate("""module bench;
  reg a = 0, b = 0, s = 0; real rose = 0, fell = 0, high = 1000, low = 1000; integer n = 0;
  wire o;
  always #5 a = ~a;
  always #7.3 b = ~b;
  xc7_bufgctrl mux(.i0(a), .i1(b), .ce0(~s), .s0(1'b1), .ce1(s), .s1(1'b1), .ignore0(1'b0), .ignore1(1'b0), .o(o));
  always @(posedge o) begin if (n > 0 && $realtime - fell < low) low = $realtime - fell; rose = $realtime; n = n + 1; end
  always @(negedge o) begin if (n > 0 && $realtime - rose < high) high = $realtime - rose; fell = $realtime; end
  always #61.7 s = ~s;
  initial #20000 begin $display("%0d %0d %0d", $rtoi(high * 1000 + 0.5), $rtoi(low * 1000 + 0.5), n); $finish(0); end
endmodule""")
        high, low, pulses = map(int, out.split()[:3])
        self.assertGreaterEqual(high, 4999)
        self.assertGreaterEqual(low, 4999)
        self.assertGreater(pulses, 1000)

    def test_regional_divider_ratio_and_duty(self):
        for ratio in range(2, 9):
            out = simulate(f"""module bench;
  reg i = 0; wire o; integer in = 0, up = 0, out = 0;
  always #5 i = ~i;
  xc7_bufr #(.DIVIDE({ratio})) divider(.i(i), .ce(1'b1), .clr(1'b0), .o(o));
  always @(negedge i) begin in = in + 1; up = up + o; end
  always @(posedge o) out = out + 1;
  initial #{ratio * 1000 + 1} begin $display("%0d %0d %0d", in, up, out); $finish(0); end
endmodule""")
            periods, high, rises = map(int, out.split()[:3])
            self.assertEqual((periods // ratio, high), (rises, rises * (ratio // 2)), ratio)


def compress(raw, part):
    """The same image with every distinct frame written once, as write_bitstream makes it with COMPRESS."""
    _, frames = xray.read_frames(raw, part)
    start = raw.find(xray.SYNC)
    words = [struct.unpack('>I', xray.SYNC)[0], 0x20000000]
    idcode = raw.find(struct.pack('>I', 0x30018001), start)
    words += struct.unpack('>2I', raw[idcode:idcode + 8])
    groups = {}
    for address, frame in sorted(frames.items()):
        groups.setdefault(frame, []).append(address)
    for frame, (first, *others) in groups.items():
        words += [0x30002001, first, 0x30008001, 1, 0x30004000 | 2 * 101, *frame, *[0] * 101]
        if others:
            words += [0x30008001, 2]
            for address in others:
                words += [0x30002001, address, 0x30014000 | 8, *[0] * 8]
    words += [0x30008001, 13]
    return struct.pack(f'>{len(words)}I', *words), frames


@unittest.skipUnless(LARGE, 'XRAY_DB does not point at a Project X-Ray database with the XC7A100T')
class ImageTests(unittest.TestCase):
    PART = 'xc7a100tfgg484-2'

    def build(self, name, **options):
        with tempfile.TemporaryDirectory() as work:
            sources, _, report = xray.build(IMAGES / f'{name}.bit.gz', IMAGES / f'{name}.xdc', Path(work), self.PART, **options)
            return Path(sources[0]).read_text(), report

    def test_compressed_image_gives_the_same_frames(self):
        raw = gzip.decompress((IMAGES / 'xc7-startup.bit.gz').read_bytes())
        part = json.loads((xray.database('artix7') / self.PART / 'part.json').read_text())
        small, frames = compress(raw, part)
        self.assertLess(len(small), len(raw) // 4)
        idcode, again = xray.read_frames(small, part)
        self.assertEqual(idcode, xray.read_frames(raw, part)[0])
        self.assertEqual(again, frames)

    def test_fractional_multiplier_and_divider_are_read(self):
        _, report = self.build('xc7-mmcm-fraction')
        (synthesiser,) = report['clock_synthesisers']
        self.assertEqual((synthesiser['multiply'], synthesiser['divide'], synthesiser['outputs']['CLKOUT0']['divide']),
                         (9.125, 1, 36.5))
        with self.assertRaisesRegex(xray.Unsupported, 'FRAC_EN'):
            self.build('xc7-mmcm-fraction', timed=True)

    def test_configuration_clock_pin_becomes_a_port(self):
        text, report = self.build('xc7-startup')
        self.assertIn('output cfg_cclk;', text)
        self.assertEqual((report['unnamed_bits'], report['inputs_assumed_high']), (0, 0))
        self.assertNotRegex(text, r"if \(1'b0\)")               # EOS is high once the design runs


if __name__ == '__main__':
    unittest.main()
