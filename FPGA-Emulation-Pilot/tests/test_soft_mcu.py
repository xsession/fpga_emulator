"""The microcontroller in the FPGA: its firmware builder, and the source with the monitor program in simulation."""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import soft_mcu  # noqa: E402

BENCH = r"""`timescale 1ns/1ps
module bench;
  reg clk = 0, rx = 1; wire tx; wire [3:0] led; integer i; reg [7:0] r;
  riscv_soc #(.DIV(8)) dut(clk, rx, tx, led);
  always #5 clk = ~clk;
  always begin @(negedge tx); #120; for (i = 0; i < 8; i = i + 1) begin r[i] = tx; #80; end $write("%c", r); end
  task say(input [7:0] v); integer k; begin
    rx = 0; #80; for (k = 0; k < 8; k = k + 1) begin rx = v[k]; #80; end rx = 1; #40080; end endtask
  initial begin
    #150000; say("l"); say("e"); say("d"); say(" "); say("5"); say(13); #100000;
    say("p"); say("r"); say("i"); say("m"); say("e"); say("s"); say(" "); say("9"); say("9"); say(13); #1500000;
    $display("\nleds %b", led); $finish;
  end
endmodule
"""


class SoftMcuTest(unittest.TestCase):
    def test_a_program_becomes_the_initial_memory(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / 'p.bin'
            binary.write_bytes(bytes(range(1, 7)))
            text = soft_mcu.memory(binary, 'p.c')
            self.assertIn("words[0] = 32'h04030201;", text)
            self.assertIn("words[1] = 32'h00000605;", text)
            binary.write_bytes(bytes(8100))
            with self.assertRaisesRegex(RuntimeError, '8100 bytes'):
                soft_mcu.memory(binary, 'p.c')

    def test_the_processor_runs_the_monitor(self):
        try:
            soft_mcu.compiler()
        except RuntimeError as error:
            self.skipTest(str(error))
        if not shutil.which('iverilog'):
            self.skipTest('needs Icarus Verilog')
        with tempfile.TemporaryDirectory() as temp:
            program = soft_mcu.program([ROOT / 'firmware/monitor.c'], temp)
            bench, built = Path(temp) / 'bench.v', Path(temp) / 'bench.vvp'
            bench.write_text(BENCH)
            subprocess.run(['iverilog', '-g2012', '-s', 'bench', '-o', str(built), str(bench), *map(str, soft_mcu.SOURCES), str(program)], check=True)
            said = subprocess.run(['vvp', '-n', str(built)], check=True, stdout=subprocess.PIPE, text=True).stdout
        self.assertEqual(re.sub(r'\s+', ' ', said).split(' leds ')[0], 'RISC-V in the FPGA > led 5 > primes 99 25 >')
        self.assertIn('leds 0101', said)


if __name__ == '__main__':
    unittest.main()
