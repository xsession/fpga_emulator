#!/usr/bin/env python3
"""Write the phase-clock cases from images of hdl/phase_clocks.v.

    python3 tools/phase_clock_cases.py --tang phase.fs --basys3 phase.bit

Each case drives four clocks: the board clock and three PLL outputs that the decoded image
names (twice the board clock at phase 0, the same at 90 degrees, and a slower one; on the
Basys 3 the slow one has a 25 % duty cycle). The expected LEDs come from the edge times of
those clocks, computed here from the PLL settings of the source (not from the decoder or the
runtime): c0 counts o0, s90 holds c0 as it was just before each o90 edge, cd counts od and cn
counts falling edges of the board clock, four bits each.

Images are built with the open flows (Yosys synth_gowin / synth_xilinx, nextpnr-himbaechel /
nextpnr-xilinx --seed 1, gowin_pack / fasm2frames + xc7frames2bit), as the case files say.
"""
import argparse
import gzip
import json
from fractions import Fraction
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import clockplan  # noqa: E402

TANG_PINS = [15, 16, 17, 18, 19, 20, 25, 26, 27, 28, 29, 30, 31, 41, 42, 48]
BASYS3_PINS = ['U16', 'E19', 'U19', 'V19', 'W18', 'U15', 'U14', 'V14', 'V13', 'V3', 'W3', 'U3', 'P3', 'N3', 'P1', 'L1']

BOARDS = {
    'tang': dict(
        case='tang-phase-clocks', part='GW2AR-LV18QN88C8/I7', frontend='gowin-apicula', module='gowin_design',
        image='phase.fs.gz', constraints='tang.cst', board_hz=27000000,
        ports=['pll_clkout', 'pll_clkoutp', 'pll_clkoutd'],
        # what the source asks for: (multiply, divide, phase in degrees, duty) of o0, o90, od
        source=[(2, 1, 0, Fraction(1, 2)), (2, 1, 90, Fraction(1, 2)), (2, 4, 0, Fraction(1, 2))],
        title='Tang Nano 20K (GW2AR-18): three rPLL outputs (CLKOUT, CLKOUTP at 90 degrees, CLKOUTD) and a falling-edge counter',
        flow='Yosys synth_gowin -family gw2a, nextpnr-himbaechel --seed 1 and gowin_pack (OSS CAD Suite 2026-11-27)'),
    'basys3': dict(
        case='artix7-basys3-phase-clocks', part='xc7a35tcpg236-1', frontend='7series-xray', module='xc7_design',
        image='phase.bit.gz', constraints='basys3.xdc', board_hz=100000000,
        ports=['pll_clkout0', 'pll_clkout1', 'pll_clkout2'],
        source=[(8, 4, 0, Fraction(1, 2)), (8, 4, 90, Fraction(1, 2)), (8, 32, 0, Fraction(1, 4))],
        title='Artix-7 XC7A35T on a Basys 3: three PLLE2 outputs (200 MHz, 200 MHz at 90 degrees, 25 MHz at 25 % duty) '
              'and a falling-edge counter',
        flow='Yosys synth_xilinx -arch xc7 (XC7 defined), nextpnr-xilinx --seed 1, fasm2frames and xc7frames2bit '
             '(openXC7 package upstream-2026-12-07)'),
}


def constraints(board):
    if board == 'tang':
        return 'IO_LOC "clk" 4;\nIO_PORT "clk" IO_TYPE=LVCMOS33;\n' + ''.join(
            f'IO_LOC "led[{i}]" {pin};\nIO_PORT "led[{i}]" IO_TYPE=LVCMOS33;\n' for i, pin in enumerate(TANG_PINS))
    return ('set_property PACKAGE_PIN W5 [get_ports {clk}]\nset_property IOSTANDARD LVCMOS33 [get_ports {clk}]\n' + ''.join(
        f'set_property PACKAGE_PIN {pin} [get_ports {{led[{i}]}}]\nset_property IOSTANDARD LVCMOS33 [get_ports {{led[{i}]}}]\n'
        for i, pin in enumerate(BASYS3_PINS)))


def wrapper(spec):
    leds = ', '.join(f'.\\led[{i}] (led[{i}])' for i in range(16))
    pll = ', '.join(f'.{port}({clock})' for port, clock in zip(spec['ports'], ('clk_b', 'clk_c', 'clk_d')))
    return ('// Clock A is the board clock; B, C and D are the PLL outputs the image names, clocked by the\n'
            '// emulator at the frequency, phase and duty cycle the decoded settings give. Lanes 0 to 15 are the LEDs.\n'
            'module fpga_top(input wire clk_a, clk_b, clk_c, clk_d, input wire [31:0] pins_in,\n'
            '                output wire [31:0] pins_out, pins_oe);\n'
            '    wire [15:0] led;\n'
            f"    {spec['module']} fabric(.clk(clk_a), {pll}, {leds});\n"
            "    assign pins_out = {16'd0, led};\n"
            "    assign pins_oe = 32'hffff;\nendmodule\n")


def source_clocks(spec):
    """The four clocks as the source asks for them, in clockplan's form (no decoder involved)."""
    board = dict(port='clk_a', hz=spec['board_hz'])
    plan = clockplan.plan({'clocks': [board]})
    base = plan[0]
    out = [base]
    for port, (multiply, divide, phase, duty) in zip(('clk_b', 'clk_c', 'clk_d'), spec['source']):
        fake = {'clock_synthesisers': [dict(port='x', multiply=multiply, divide=divide, phase_degrees=phase, duty=duty)]}
        made = clockplan.plan({'clocks': [board, dict(port=port, pll='x', **{'from': 'clk_a'})]}, fake)[1]
        out.append(made)
    return out


def expected(clocks, t):
    """LED value at time t from the edge times (ns, exact)."""
    board, o0, o90, od = clocks
    rises0 = clockplan.edge_times(o0, t)
    last90 = clockplan.edge_times(o90, t)
    c0 = len(rises0) % 16
    s90 = sum(1 for r in rises0 if last90 and r < last90[-1]) % 16 if last90 else 0
    cd = len(clockplan.edge_times(od, t)) % 16
    cn = len(clockplan.edge_times(board, t, falling=True)) % 16
    return cn << 12 | cd << 8 | s90 << 4 | c0


def vectors(clocks):
    rows = ['label,time_ns,drive,outputs,enable', 's0,0,0x0,,']
    times = [7, 13, 29, 53, 97, 163, 251, 401, 613, 1009, 1597, 2591, 4177, 6763, 10949]   # primes, off the edges
    edges = {t for c in clocks for t in clockplan.edge_times(c, 11000)} | \
            {t for c in clocks for t in clockplan.edge_times(c, 11000, falling=True)}
    for n, t in enumerate(times, 1):
        if t in edges:
            raise ValueError(f'sample time {t} ns falls on a clock edge; pick another')
        rows.append(f's{n},{t},,0x{expected(clocks, t):04x},0xffff')
    return '\n'.join(rows) + '\n'


def write(board, image):
    spec = BOARDS[board]
    case = ROOT / 'cases' / spec['case']
    case.mkdir(exist_ok=True)
    with image.open('rb') as raw, (case / spec['image']).open('wb') as out, \
            gzip.GzipFile(fileobj=out, mode='wb', mtime=0) as packed:
        shutil.copyfileobj(raw, packed)
    (case / spec['constraints']).write_text(constraints(board))
    (case / 'top.sv').write_text(wrapper(spec))
    clocks = source_clocks(spec)
    (case / 'vectors.csv').write_text(vectors(clocks))
    names = ['clk_b', 'clk_c', 'clk_d']
    manifest = dict(
        title=spec['title'], part=spec['part'],
        scope='The placed and routed design from the image alone. Four emulator clocks: the board clock and the three '
              'PLL outputs, whose frequency, phase and duty cycle the runner derives from the decoded PLL settings; '
              'every sample also checks the rising-edge count of each clock. A 4-bit register on the 90 degree clock '
              'takes a counter of the 0 degree clock (a crossing a quarter period long), another counts the board '
              'clock\'s falling edges. The timing report shows the edge relation of that crossing.',
        clocks=[dict(port='clk_a', hz=spec['board_hz'])] + [dict(port=n, pll=p, **{'from': 'clk_a'}) for n, p in zip(names, spec['ports'])],
        hdl=['top.sv'],
        timing=dict(clocks=dict(clk=spec['board_hz']), accept=[]),
        bitstream=dict(frontend=spec['frontend'], image=spec['image'], part=spec['part'], constraints=spec['constraints']),
        origin=f"hdl/phase_clocks.v{' with XC7 defined' if board == 'basys3' else ''}, built with {spec['flow']}; packed with gzip. "
               'Written by tools/phase_clock_cases.py.',
        assumptions=['Registers start at their configured value.', 'Pad and routing delays are zero in the run.',
                     'The PLL outputs run from time 0 (the design does not wait for LOCK).'])
    old = case / 'case.json'
    if old.exists():
        manifest['timing'] = json.loads(old.read_text()).get('timing', manifest['timing'])
    old.write_text(json.dumps(manifest, indent=2) + '\n')
    return case


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--tang', type=Path)
    parser.add_argument('--basys3', type=Path)
    args = parser.parse_args()
    for board in ('tang', 'basys3'):
        image = getattr(args, board)
        if image:
            print(write(board, image))


if __name__ == '__main__':
    main()
