#!/usr/bin/env python3
"""Cases and board runs for hdl/uart_selftest.v and hdl/uart_blocks.v, the designs checked on real boards.

Each board entry names the part, clock, pins and build of one image. Three actions:

  --make DIR    copy NAME.bit or NAME.fs from DIR into the case, write the wrapper,
                case.json and vectors.csv (the vectors come from the source in Icarus Verilog)
  --check N     decode the case image and compare its replies with the source for N bytes
  --board PORT  load the case image into the board's SRAM with openFPGALoader (nothing is
                written to flash), send N bytes over the board's UART and compare the replies

The replies depend only on the bytes sent, so the board, the decoded image and the
source can be compared byte for byte without any timing agreement.
"""
import argparse
import gzip
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BAUD = 115200
BOARDS = {
    'artix7-basys3-selftest': dict(
        title='Artix-7 XC7A35T on a Basys 3: UART self-test, checked on the board',
        part='XC7A35T-1CPG236', hz=100000000, div=868, aw=10, image='basys3.bit', pins='basys3.xdc',
        frontend='7series-xray', frontend_part='xc7a35tcpg236-1', module='xc7_design', loader='basys3',
        cells='block RAM (RAMB18E1), LUT RAM, a DSP48E1 multiplier, CARRY4 adders',
        flow='Yosys 0.71 synth_xilinx -arch xc7, nextpnr-xilinx 15176c33 (openXC7 package upstream-2026-12-07, '
             '--seed 1), fasm2frames and xc7frames2bit; packed with gzip.',
        ports={'clk': 'W5', 'rx': 'B18', 'tx': 'A18', 'led[0]': 'U16', 'led[1]': 'E19', 'led[2]': 'U19',
               'led[3]': 'V19'}),
    'artix7-basys3-clocks': dict(
        title='Artix-7 XC7A35T on a Basys 3: a PLL clock, a clock made by logic and two crossings, checked on the board',
        part='XC7A35T-1CPG236', hz=100000000, div=868, design='clock_hazards', image='basys3clk.bit', pins='basys3.xdc',
        frontend='7series-xray', frontend_part='xc7a35tcpg236-1', module='xc7_design', loader='basys3',
        pll=(4, 5), parameters='-set FBDIV 8 -set IDIV 1 -set ODIV 10', data=bytes([0x10, 0, 1, 2, 3] * 3),
        stable=lambda sent, index: sent & 3 < 2,
        accept=[r'clock clb\w+ ', r'crossing clb\w+ -> clk', 'crossing pll_clkout -> clk'],
        hardware='This image was loaded into the SRAM of the real board. Its error count stopped at the few results '
                 'that go wrong while the PLL locks; the comparison count and the divided-clock counter depend on the '
                 'phase of the real PLL and are not compared (tools/uart_selftest_cases.py --board).',
        cells='a PLLE2 that makes 80 MHz from the 100 MHz board clock, a register clocked by a divided clock, a '
              'two-register synchroniser and an eight-bit crossing without one',
        flow='Yosys 0.71 synth_xilinx -arch xc7 (with XC7 defined), nextpnr-xilinx 15176c33 (openXC7 package upstream-2026-12-07, '
             '--seed 1), fasm2frames and xc7frames2bit, as tools/clock_sweep.py --target basys3 runs them; packed with gzip.',
        ports={'clk': 'W5', 'rx': 'B18', 'tx': 'A18', 'led[0]': 'U16', 'led[1]': 'E19', 'led[2]': 'U19',
               'led[3]': 'V19'}),
    'artix7-basys3-clocks-late': dict(
        title='Artix-7 XC7A35T on a Basys 3: the same design with its PLL clock past the longest path, late data acted out',
        part='XC7A35T-1CPG236', hz=100000000, div=868, design='clock_hazards', image='basys3late.bit', pins='basys3.xdc',
        frontend='7series-xray', frontend_part='xc7a35tcpg236-1', module='xc7_design', loader='basys3',
        pll=(12, 5), parameters='-set FBDIV 12 -set IDIV 1 -set ODIV 5', data=bytes([0x10, 0, 1, 2, 3]),
        stable=lambda sent, index: False,
        # one real board was at 0.53 of the slow-corner figures on the single-period path
        derate=0.53, act_out=True, growing=True,
        accept=[r'clock clb\w+ ', r'crossing clb\w+ -> clk', 'crossing pll_clkout -> clk',
                'setup: \\d+ endpoints of pll_clkout -> pll_clkout'],
        hardware='This image was loaded into the SRAM of the real board, which counts wrong results at this clock as '
                 'the emulated design does. The counts themselves differ: they depend on the delays of the one device '
                 '(tools/uart_selftest_cases.py --board).',
        cells='a PLLE2 that makes 240 MHz (4.17 ns) for a single-period path of 8.1 ns on the slow figures, 4.3 ns on '
              'this board. The expected pad levels come from the decoded design with late data acted out, not from '
              'the source, which has no delays',
        flow='Yosys 0.71 synth_xilinx -arch xc7 (with XC7 defined), nextpnr-xilinx 15176c33 (openXC7 package upstream-2026-12-07, '
             '--seed 1), fasm2frames and xc7frames2bit, as tools/clock_sweep.py --target basys3 runs them; packed with gzip.',
        ports={'clk': 'W5', 'rx': 'B18', 'tx': 'A18', 'led[0]': 'U16', 'led[1]': 'E19', 'led[2]': 'U19',
               'led[3]': 'V19'}),
    'zynq7-selftest': dict(
        title='Zynq-7010 (XC7Z010, programmable logic only): UART self-test from the image',
        part='XC7Z010-1CLG400', hz=125000000, div=1085, aw=10, image='zynq.bit', pins='zynq.xdc',
        frontend='7series-xray', frontend_part='xc7z010clg400-1', module='xc7_design', accept=[],
        hardware='Not loaded into a device: no Zynq board was at hand. The decoded image answers as the source does in '
                 'simulation (tools/uart_selftest_cases.py --check). The pins are those of a Zybo Z7-10: the 125 MHz '
                 'clock, two pins of Pmod JE and the four LEDs.',
        cells='block RAM (RAMB18E1), LUT RAM, a DSP48E1 multiplier, CARRY4 adders. The processor system is not part of '
              'the image and is not emulated',
        flow='Yosys 0.71 synth_xilinx -arch xc7, nextpnr-xilinx 15176c33 (openXC7 package upstream-2026-12-07, '
             '--seed 1), fasm2frames and xc7frames2bit with the zynq7 database of that package; packed with gzip.',
        ports={'clk': 'K17', 'rx': 'V12', 'tx': 'W16', 'led[0]': 'M14', 'led[1]': 'M15', 'led[2]': 'G14',
               'led[3]': 'D18'}),
    'artix7-100t-selftest': dict(
        title='Artix-7 XC7A100T in the 484-ball package: UART self-test from the image',
        part='XC7A100T-2FGG484', hz=100000000, div=868, aw=10, image='a100t.bit', pins='a100t.xdc',
        frontend='7series-xray', frontend_part='xc7a100tfgg484-2', module='xc7_design', accept=[],
        hardware='No board with this part was tried: the image comes from the open tools and the reader uses the same '
                 'Project X-Ray database.',
        cells='block RAM (RAMB18E1), LUT RAM, a DSP48E1 multiplier, CARRY4 adders',
        flow='tools/xc7_flow.py: Yosys 0.71 synth_xilinx -arch xc7, nextpnr-xilinx 15176c33 (openXC7 package upstream-2026-12-07, '
             '--seed 1), fasm2frames and xc7frames2bit; packed with gzip.',
        ports={'clk': 'R4', 'rx': 'T1', 'tx': 'U1', 'led[0]': 'U2', 'led[1]': 'V2', 'led[2]': 'W2', 'led[3]': 'Y2'}),
    'spartan7-50-selftest': dict(
        title='Spartan-7 XC7S50 in the 324-ball package: UART self-test from the image',
        part='XC7S50-2CSGA324', hz=100000000, div=868, aw=10, image='s50.bit', pins='s50.xdc',
        frontend='7series-xray', frontend_part='xc7s50csga324-2', module='xc7_design', accept=[],
        hardware='No board with this part was tried: the image comes from the open tools and the reader uses the same '
                 'Project X-Ray database.',
        cells='block RAM (RAMB18E1), LUT RAM, a DSP48E1 multiplier, CARRY4 adders',
        flow='tools/xc7_flow.py: Yosys 0.71 synth_xilinx -arch xc7, nextpnr-xilinx 15176c33 (openXC7 package upstream-2026-12-07, '
             '--seed 1), fasm2frames and xc7frames2bit; packed with gzip.',
        ports={'clk': 'R2', 'rx': 'V12', 'tx': 'R12', 'led[0]': 'E18', 'led[1]': 'F13', 'led[2]': 'E13', 'led[3]': 'H15'}),
    'artix7-100t-riscv': dict(
        title='Artix-7 XC7A100T in the 484-ball package: a RISC-V processor in the FPGA runs firmware',
        part='XC7A100T-2FGG484', hz=100000000, div=868, design='riscv_soc', image='a100t.bit', pins='a100t.xdc',
        frontend='7series-xray', frontend_part='xc7a100tfgg484-2', module='xc7_design', accept=[],
        hardware='No board with this part was tried: the image comes from the open tools and the reader uses the same '
                 'Project X-Ray database.',
        cells='a RISC-V processor (PicoRV32: registers in LUT RAM, multiplier, divider, shifter), its firmware in block '
              'RAM with byte enables, a UART and the LEDs. The firmware is firmware/selftest.c; it sorts, multiplies, '
              'divides, calculates checksums and calls itself',
        flow='tools/soft_mcu.py and tools/xc7_flow.py: xPack RISC-V GCC 15.2.0, Yosys 0.71 synth_xilinx -arch xc7, nextpnr-xilinx 15176c33 '
             '(openXC7 package upstream-2026-12-07, --seed 1), fasm2frames and xc7frames2bit; packed with gzip.',
        ports={'clk': 'R4', 'rx': 'T1', 'tx': 'U1', 'led[0]': 'U2', 'led[1]': 'V2', 'led[2]': 'W2', 'led[3]': 'Y2'}),
    'spartan7-50-riscv': dict(
        title='Spartan-7 XC7S50 in the 324-ball package: a RISC-V processor in the FPGA runs firmware',
        part='XC7S50-2CSGA324', hz=100000000, div=868, design='riscv_soc', image='s50.bit', pins='s50.xdc',
        frontend='7series-xray', frontend_part='xc7s50csga324-2', module='xc7_design', accept=[],
        hardware='No board with this part was tried: the image comes from the open tools and the reader uses the same '
                 'Project X-Ray database.',
        cells='a RISC-V processor (PicoRV32: registers in LUT RAM, multiplier, divider, shifter), its firmware in block '
              'RAM with byte enables, a UART and the LEDs. The firmware is firmware/selftest.c; it sorts, multiplies, '
              'divides, calculates checksums and calls itself',
        flow='tools/soft_mcu.py and tools/xc7_flow.py: xPack RISC-V GCC 15.2.0, Yosys 0.71 synth_xilinx -arch xc7, nextpnr-xilinx 15176c33 '
             '(openXC7 package upstream-2026-12-07, --seed 1), fasm2frames and xc7frames2bit; packed with gzip.',
        ports={'clk': 'R2', 'rx': 'V12', 'tx': 'R12', 'led[0]': 'E18', 'led[1]': 'F13', 'led[2]': 'E13', 'led[3]': 'H15'}),
    'tang-selftest': dict(
        title='Tang Nano 20K (GW2AR-18): UART self-test, checked on the board',
        part='GW2AR-LV18QN88C8/I7', hz=27000000, div=234, aw=10, image='tang.fs', pins='tang.cst',
        frontend='gowin-apicula', frontend_part='GW2AR-LV18QN88C8/I7', module='gowin_design', loader='tangnano20k',
        cells='one block RAM with its content, a MULT18X18 in a DSP block, LUT RAM (RAM16SDP4) and carry cells',
        flow='Yosys 0.71 synth_gowin -family gw2a, nextpnr-himbaechel (OSS CAD Suite 2026-11-27, --seed 1) and '
             'gowin_pack; packed with gzip.',
        ports={'clk': '4', 'rx': '70', 'tx': '69', 'led[0]': '15', 'led[1]': '16', 'led[2]': '19', 'led[3]': '20'}),
    'tang-blocks': dict(
        title='Tang Nano 20K (GW2AR-18): block RAM shapes and DSP multipliers, checked on the board',
        part='GW2AR-LV18QN88C8/I7', hz=27000000, div=234, design='uart_blocks', image='tangblk.fs', pins='tang.cst',
        frontend='gowin-apicula', frontend_part='GW2AR-LV18QN88C8/I7', module='gowin_design', loader='tangnano20k',
        cells='seven block RAMs (two ports at 1, 4, 9 and 18 bits, with byte enables, and one port in read-before-write '
              'and write-through mode), two MULT18X18 (one signed) and a MULT9X9',
        flow='Yosys 0.71 synth_gowin -family gw2a, nextpnr-himbaechel (OSS CAD Suite 2026-11-27, --seed 1) and '
             'gowin_pack; packed with gzip.',
        ports={'clk': '4', 'rx': '70', 'tx': '69', 'led[0]': '15', 'led[1]': '16', 'led[2]': '19', 'led[3]': '20'}),
    'tang-clocks': dict(
        title='Tang Nano 20K (GW2AR-18): a PLL clock, a clock made by logic and two crossings, checked on the board',
        part='GW2AR-LV18QN88C8/I7', hz=27000000, div=234, design='clock_hazards', image='tangclk.fs', pins='tang.cst',
        frontend='gowin-apicula', frontend_part='GW2AR-LV18QN88C8/I7', module='gowin_design', loader='tangnano20k',
        pll=(2, 1), parameters='-set FBDIV 1 -set IDIV 0 -set ODIV 16', data=bytes([0x10, 0, 1, 2, 3] * 3),
        stable=lambda sent, index: sent & 3 < 2,
        # what the design holds on purpose; each entry is a regular expression for the start of an issue
        accept=[r'clock R\d+C\d+_DFFE_\d ', r'crossing R\d+C\d+_DFFE_\d -> clk', 'crossing pll_clkout -> clk'],
        hardware='This image was loaded into the SRAM of the real board. Its error count stayed at zero, as in the '
                 'source; the comparison count and the divided-clock counter depend on the phase of the real PLL '
                 'and are not compared (tools/uart_selftest_cases.py --board).',
        cells='an rPLL that doubles the 27 MHz board clock, a register clocked by a divided clock, a two-register '
              'synchroniser and an eight-bit crossing without one',
        flow='Yosys 0.71 synth_gowin -family gw2a, nextpnr-himbaechel (OSS CAD Suite 2026-11-27, --seed 1) and '
             'gowin_pack; packed with gzip.',
        ports={'clk': '4', 'rx': '70', 'tx': '69', 'led[0]': '15', 'led[1]': '16', 'led[2]': '19', 'led[3]': '20'}),
    'tang-clocks-late': dict(
        title='Tang Nano 20K (GW2AR-18): the same design with its PLL clock past the longest path, late data acted out',
        part='GW2AR-LV18QN88C8/I7', hz=27000000, div=234, design='clock_hazards', image='tanglate.fs', pins='tang.cst',
        frontend='gowin-apicula', frontend_part='GW2AR-LV18QN88C8/I7', module='gowin_design', loader='tangnano20k',
        pll=(6, 1), parameters='-set FBDIV 5 -set IDIV 0 -set ODIV 4', data=bytes([0x10, 0, 1, 2, 3]),
        stable=lambda sent, index: False,
        # one real board was at 0.97 of the delay tables on the single-period path; inputs that then miss setup read old data
        derate=0.97, act_out=True,
        accept=[r'clock R\d+C\d+_DFFE_\d ', r'crossing R\d+C\d+_DFFE_\d -> clk', 'crossing pll_clkout -> clk',
                'setup: \\d+ endpoints of pll_clkout -> pll_clkout'],
        hardware='This image was loaded into the SRAM of the real board, which counts wrong results at this clock as '
                 'the emulated design does. The counts themselves differ: they depend on the delays of the one device '
                 '(tools/uart_selftest_cases.py --board).',
        cells='an rPLL that makes 162 MHz (6.17 ns) for a single-period path of 6.8 ns in the delay tables. The expected pad levels come from '
              'the decoded design with late data acted out, not from the source, which has no delays',
        flow='Yosys 0.71 synth_gowin -family gw2a, nextpnr-himbaechel (OSS CAD Suite 2026-11-27, --seed 1) and '
             'gowin_pack; packed with gzip.',
        ports={'clk': '4', 'rx': '70', 'tx': '69', 'led[0]': '15', 'led[1]': '16', 'led[2]': '19', 'led[3]': '20'}),
    'tang-selftest-fabric': dict(
        title='Tang Nano 20K (GW2AR-18): UART self-test in logic cells only, checked on the board',
        part='GW2AR-LV18QN88C8/I7', hz=27000000, div=234, aw=6, image='tangfab.fs', pins='tang.cst',
        frontend='gowin-apicula', frontend_part='GW2AR-LV18QN88C8/I7', module='gowin_design', loader='tangnano20k',
        cells='18 LUT RAMs (RAM16SDP4), carry cells and LUT5 to LUT8 muxes; the multiplier and a 64-word memory are '
              'built from LUTs, which fills enough of the fabric to use the long wires and six repaired select inputs',
        flow='Yosys 0.71 synth_gowin -family gw2a -nobram -nodsp, nextpnr-himbaechel (OSS CAD Suite 2026-11-27, '
             '--seed 1) and gowin_pack; packed with gzip.',
        ports={'clk': '4', 'rx': '70', 'tx': '69', 'led[0]': '15', 'led[1]': '16', 'led[2]': '19', 'led[3]': '20'}),
}


def stimulus(count, board=None):
    if board and 'data' in board:
        return (board['data'] * (count // len(board['data']) + 1))[:count]
    source = random.Random(20261210)
    return bytes(source.randrange(256) for _ in range(count))


def pin_file(board):
    if board['pins'].endswith('.xdc'):
        return ''.join(f'set_property PACKAGE_PIN {pin} [get_ports {{{name}}}]\n'
                       f'set_property IOSTANDARD LVCMOS33 [get_ports {{{name}}}]\n' for name, pin in board['ports'].items())
    return ''.join(f'IO_LOC "{name}" {pin};\nIO_PORT "{name}" IO_TYPE=LVCMOS33{" PULL_MODE=UP" if name == "rx" else ""};\n'
                   for name, pin in board['ports'].items())


def bench(board, data, dut, trace):
    """A bench that sends the bytes at whole-nanosecond times and prints either pad changes or reply bytes."""
    period = 1e9 / board['hz']
    bit = round(board['div'] * period)
    lines = ['`timescale 1ns/1fs', 'module bench;', 'reg clk = 0, rx = 1; wire tx; wire [3:0] led;', 'reg fast = 0;', dut]
    if 'pll' in board:
        # Both clocks come from one counter, so that edges which coincide do so exactly, as in the emulator.
        multiply, divide = board['pll']
        lines += ['integer ticks = 0;', f'always #{period / 2 / multiply:.6f} begin', '  ticks = ticks + 1;',
                  f'  if (ticks % {divide} == 0) fast = ~fast;', f'  if (ticks % {multiply} == 0) clk = ~clk;', 'end']
    else:
        lines += [f'always #{period / 2:.6f} clk = ~clk;']
    lines += ['integer b; reg [7:0] r;']
    if trace:
        lines += ['always @(tx or led) $display("out %0d %0d", $time, {led, tx});']
    else:
        lines += [f'always begin @(negedge tx); #{bit * 3 // 2}; for (b = 0; b < 8; b = b + 1) begin r[b] = tx; #{bit}; end',
                  '$display("%02x", r); end']
    lines.append('initial begin')
    at, events = 0, []
    for value in data:
        for level in [0] + [value >> i & 1 for i in range(8)] + [1]:
            at += bit
            events.append((at, level))
        at += 12 * bit
    last = 0
    for when, level in events:
        lines.append(f'#{when - last} rx = {level};' + (f' $display("in {when} {level}");' if trace else ''))
        last = when
    lines += [f'#{14 * bit} $finish;', 'end', 'endmodule']
    return '\n'.join(lines) + '\n', last + 14 * bit


def simulate(text, sources):
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        (work / 'bench.v').write_text(text)
        built = subprocess.run(['iverilog', '-g2012', '-DSIMULATION', '-s', 'bench', '-o', str(work / 'bench.vvp'), str(work / 'bench.v')]
                               + [str(s) for s in sources], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if built.returncode:
            raise RuntimeError(built.stdout[-2000:])
        return subprocess.run(['vvp', '-n', str(work / 'bench.vvp')], check=True, stdout=subprocess.PIPE, text=True).stdout


def source(board):
    return ROOT / 'hdl' / (board.get('design', 'uart_selftest') + '.v')


def sources(board):
    """All Verilog files of the design."""
    extra = {'riscv_soc': ('picorv32.v', 'riscv_memory.v')}
    return [source(board), *(ROOT / 'hdl' / name for name in extra.get(board.get('design'), ()))]


def source_dut(board):
    if 'design' in board:
        return f"{board['design']} #(.DIV({board['div']})) dut(clk, rx, tx, led{', fast' if 'pll' in board else ''});"
    return f"uart_selftest #(.DIV({board['div']}), .AW({board['aw']})) dut(clk, rx, tx, led);"


def decoded_dut(board):
    ports = ', '.join(f'.\\led[{i}] (led[{i}])' for i in range(4))
    return (f"{board['module']} dut(.clk(clk), {'.pll_clkout(fast), ' if 'pll' in board else ''}"
            f".rx(rx), .tx(tx), {ports});")


def reference(board, count, trace):
    """What the pads should do: the source in simulation, or for a case that acts late data out
    the decoded design itself, because the source has no delays to be late with."""
    if not board.get('act_out'):
        text, end = bench(board, stimulus(count, board), source_dut(board), trace)
        return simulate(text, sources(board)), end
    name = next(key for key, value in BOARDS.items() if value is board)
    with tempfile.TemporaryDirectory() as temp:
        files = decoded(name, Path(temp))
        text, end = bench(board, stimulus(count, board), decoded_dut(board), trace)
        return simulate(text, files), end


def expected(board, count):
    return [line for line in reference(board, count, False)[0].split() if re.fullmatch('[0-9a-fxz]{2}', line)]


def vectors(board, count):
    """Drive rows at every change of rx; a check row in the middle of every stretch where no pad changes."""
    printed, end = reference(board, count, True)
    drives, changes = [(0, 1)], [(0, 1)]
    for line in printed.splitlines():
        kind, *numbers = line.split()
        if numbers[0] == '0' and not numbers[1].isdigit():
            continue  # the decoded design before its wires have settled
        if kind == 'in' and int(numbers[1]) != drives[-1][1]:
            drives.append((int(numbers[0]), int(numbers[1])))
        elif kind == 'out' and int(numbers[1]) != changes[-1][1]:
            changes.append((int(numbers[0]), int(numbers[1])))
    rows = {when: [f'0x{level:x}', '', ''] for when, level in drives}
    margin = round(1e9 / BAUD / 4)
    for (start, value), (stop, _) in zip(changes, changes[1:] + [(end, 0)]):
        if stop - start > 2 * margin:
            row = rows.setdefault((start + stop) // 2 if start else 0, ['', '', ''])
            row[1:] = [f'0x{value:02x}', '0x1f']
    out = ['label,time_ns,drive,outputs,enable']
    out += [f's{index},{when},{",".join(rows[when])}' for index, when in enumerate(sorted(rows))]
    return '\n'.join(out) + '\n'


def wrapper(board):
    ports = ', '.join(f'.\\led[{i}] (led[{i}])' for i in range(4))
    return ('// Input lane 0 is the UART receive pad. Output lane 0 is the transmit pad, lanes 1 to 4 are the LEDs\n'
            '// as the design drives them.\n'
            + ('// Clock B is the PLL output: the case states its frequency and the importer checks the ratio.\n'
               if 'pll' in board else '') +
            'module fpga_top(input wire clk_a, clk_b, input wire [31:0] pins_in,\n'
            '                output wire [31:0] pins_out, pins_oe);\n    wire tx;\n    wire [3:0] led;\n'
            f"    {board['module']} fabric(.clk(clk_a), {'.pll_clkout(clk_b), ' if 'pll' in board else ''}"
            f".rx(pins_in[0]), .tx(tx), {ports});\n"
            "    assign pins_out = {27'd0, led, tx};\n    assign pins_oe = 32'h1f;\nendmodule\n")


def make(name, images, count):
    board, case = BOARDS[name], ROOT / 'cases' / name
    case.mkdir(exist_ok=True)
    image = board['image'] + '.gz'
    if images:
        (case / image).write_bytes(gzip.compress((Path(images) / board['image']).read_bytes(), 9, mtime=0))
    (case / board['pins']).write_text(pin_file(board))
    (case / 'top.sv').write_text(wrapper(board))
    (case / 'case.json').write_text(json.dumps({
        'title': board['title'], 'part': board['part'],
        'scope': f"The whole placed and routed design from the image alone, with {board['cells']}. The vectors send "
                 f'{count} bytes at {BAUD} baud on the receive pad and check the transmit pad and the LEDs between '
                 'their changes.',
        'clock_hz': [board['hz'], board['hz'] * board['pll'][0] // board['pll'][1] if 'pll' in board else 0],
        'hdl': ['top.sv'],
        **({'timing': {'clocks': {'clk': board['hz']}, 'accept': board.get('accept', []),
                       **({'derate': board['derate'], 'act_out': True} if board.get('act_out') else {})}}
           if board['frontend'] == 'gowin-apicula' or 'accept' in board else {}),
        'bitstream': {'frontend': board['frontend'], 'image': image, 'part': board['frontend_part'],
                      'constraints': board['pins']},
        'origin': f"hdl/{source(board).name} with DIV = {board['div']}" + (f" and AW = {board['aw']}" if 'aw' in board else '')
                  + f", built with {board['flow']}",
        'hardware': board.get('hardware', 'This image was loaded into the SRAM of the real board and answered 256 bytes '
                              'exactly as the source does in simulation (tools/uart_selftest_cases.py --board).'),
        'assumptions': ['Registers and memories start at their configured value.', 'Pad and routing delays are zero.'],
    }, indent=2) + '\n')
    rows = vectors(board, count)
    (case / 'vectors.csv').write_text(rows)
    return f'{rows.count(chr(10)) - 1} rows'


def decoded(name, work, faults=True):
    board, case = BOARDS[name], ROOT / 'cases' / name
    spec = json.loads((case / 'case.json').read_text())['bitstream']
    if spec['frontend'] == '7series-xray':
        from xilinx import xray
        sources = xray.build(case / spec['image'], case / spec['constraints'], work, spec['part'])[0]
        if board.get('act_out') and faults:
            from xilinx import timing
            timing.act_out(work, {'clk': board['hz']}, board['derate'])
        return sources
    from gowin import apicula
    sources = apicula.build(case / spec['image'], case / spec['constraints'], work, spec['part'])[0]
    if board.get('act_out') and faults:
        from gowin import timing
        timing.act_out(work, {'clk': board['hz']}, board['derate'])
    return sources


def errors(replies, board, count):
    """The last error count a reply stream holds (select 0 is the low byte, 1 the high byte)."""
    sent = stimulus(count, board)
    low = [reply for value, reply in zip(sent, replies) if value == 0]
    high = [reply for value, reply in zip(sent, replies) if value == 1]
    return int(high[-1] + low[-1], 16) if low and high and '-' not in high[-1] + low[-1] else None


def check(name, count):
    board = BOARDS[name]
    with tempfile.TemporaryDirectory() as temp:
        files = decoded(name, Path(temp), False)
        text, _ = bench(board, stimulus(count, board), decoded_dut(board), False)
        got = [line for line in simulate(text, files).split() if re.fullmatch('[0-9a-fxz]{2}', line)]
    text, _ = bench(board, stimulus(count, board), source_dut(board), False)
    want = [line for line in simulate(text, sources(board)).split() if re.fullmatch('[0-9a-fxz]{2}', line)]
    passed, said = compare(got, want)
    if passed and board.get('act_out'):
        counted = errors(expected(board, count), board, count)
        return bool(counted), f'{said}; with late data acted out it counts {counted} wrong results'
    return passed, said


def compare(got, want):
    wrong = [index for index, (a, b) in enumerate(zip(got, want)) if a != b]
    if wrong or len(got) != len(want):
        at = wrong[0] if wrong else min(len(got), len(want))
        return False, f'{len(got)} of {len(want)} replies, first difference at byte {at}'
    return True, f'{len(got)} replies match the source'


def on_board(name, port, count, device):
    import serial
    board, case = BOARDS[name], ROOT / 'cases' / name
    with tempfile.TemporaryDirectory() as temp:
        image = Path(temp) / board['image']
        image.write_bytes(gzip.decompress((case / (board['image'] + '.gz')).read_bytes()))
        subprocess.run(['openFPGALoader', '-b', board['loader']] + (['--busdev-num', device] if device else [])
                       + [str(image)], check=True, stdout=subprocess.DEVNULL)
    got = []
    with serial.Serial(port, BAUD, timeout=0.5) as link:
        link.reset_input_buffer()
        for index, value in enumerate(stimulus(count, board)):
            if board.get('growing') and index == len(board['data']):
                time.sleep(2)                         # between the first reading and the later ones
            link.write(bytes([value]))
            reply = link.read(1)
            got.append(reply.hex() if reply else '--')
    if board.get('act_out'):
        counted = errors(got, board, count)
        if board.get('growing'):
            # this PLL miscounts a little while it locks; only a count that keeps rising shows a late path
            first = errors(got[:len(board['data'])], board, len(board['data']))
            return counted > first, f'the board counts wrong results at this clock: {first}, then {counted}'
        return bool(counted), f'the board counts {counted} wrong results at this clock'
    want = expected(board, count)
    if 'stable' in board:
        # Replies that depend on when the byte arrives are left out; a real PLL has its own phase.
        keep = [index for index, sent in enumerate(stimulus(count, board)) if board['stable'](sent, index)]
        got, want = [got[index] for index in keep], [want[index] for index in keep]
    return compare(got, want)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('cases', nargs='*', default=list(BOARDS))
    parser.add_argument('--make', metavar='DIR', nargs='?', const='', help='write the case files; with DIR also copy the image')
    parser.add_argument('--bytes', type=int, default=12, help='bytes in vectors.csv (default 12)')
    parser.add_argument('--check', type=int, default=0, metavar='N', help='compare the decoded image with the source')
    parser.add_argument('--board', metavar='PORT', help='serial port of the real board (one case only)')
    parser.add_argument('--device', metavar='BUS:DEV', help='USB address of the board for openFPGALoader')
    parser.add_argument('--count', type=int, default=256, help='bytes sent to the board (default 256)')
    args = parser.parse_args()
    os.environ.setdefault('TMPDIR', tempfile.gettempdir())
    failed = False
    for name in args.cases:
        if args.make is not None:
            print(name, 'made:', make(name, args.make, args.bytes))
        if args.check:
            passed, text = check(name, args.check)
            print(name, 'decoded image:', text)
            failed |= not passed
        if args.board:
            if len(args.cases) != 1:
                parser.error('--board takes exactly one case')
            passed, text = on_board(name, args.board, args.count, args.device)
            print(name, 'real board:', text)
            failed |= not passed
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
