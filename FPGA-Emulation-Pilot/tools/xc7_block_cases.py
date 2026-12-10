#!/usr/bin/env python3
"""Cases for the 7-series hard blocks: wrappers, vectors and a cross-check.

Each case is a design from hdl/xc7_block_designs.v, placed and routed for the XC7A35T.
For every case this tool writes the lane wrapper (top.sv) and case.json, and simulates
the reference with Icarus Verilog to make vectors.csv. With `--check` it also decodes
the image and compares the decoded design with the reference for many more cycles
than the vectors hold. `--images DIR` copies freshly built NAME.bit and NAME.xdc in.

The reference is the design's own source wherever that is plain Verilog. Vendor
primitives are simulated with the Yosys simulation library (DSP48E1) or with the
models in hdl/xc7_block_refs.v.
"""
import argparse
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PART = 'xc7a35tcsg324-1'
FLOW = ('Yosys 0.71 synth_xilinx -arch xc7, nextpnr-xilinx 15176c33 (openXC7 package upstream-2026-12-07, '
        '--seed 1), fasm2frames and xc7frames2bit; packed with gzip.')
ASSUMED = ['Registers and memories start at their configured value.',
           'Clock buffers are enabled. Pad and routing delays are zero.']

# inputs and outputs are (name, width), width 0 for a single wire. pads are read and
# driven; released are outputs with a drive enable. Lanes are given out in that order.
CASES = {
    'artix7-bram': dict(
        design='prim', reference='prim_gold', title='Artix-7 XC7A35T block RAM primitive',
        scope='One RAMB18E1 from the image: a write-first 18-bit port with an output register, a no-change 9-bit '
              'port, byte enables, both resets, initial content and the initial and reset values of the output '
              'latches.',
        inputs=[('aa', 7), ('ab', 8), ('din', 8), ('wea', 2), ('web', 0), ('ena', 0), ('enb', 0), ('rsta', 0),
                ('rstb', 0), ('regce', 0), ('rstreg', 0)],
        outputs=[('qa', 18), ('qb', 9)],
        stimulus='aa=$random(seed); ab=(i%5==0)?{aa,1\'b0}:$random(seed); if(i%3==0) begin aa[6:3]=0; ab[7:4]=0; end '
                 'din=$random(seed); wea=$random(seed)&$random(seed); web=($random(seed)&3)==0; if(ab[7:1]==aa) web=0; '
                 'ena=($random(seed)&7)!=0; enb=($random(seed)&7)!=0; rsta=($random(seed)&15)==0; '
                 'rstb=($random(seed)&15)==0; regce=($random(seed)&3)!=0; rstreg=($random(seed)&31)==0;'),
    'artix7-bram-shapes': dict(
        design='shapes', reference='shapes', title='Artix-7 XC7A35T block RAM shapes',
        scope='Five memories inferred from arrays: true dual port 1024 x 18 with a read-first and a write-first '
              'port, simple dual port 512 x 36 with read enable, 2048 x 18 and 8192 x 4 in a full RAMB36, and '
              '2048 x 9.',
        inputs=[('addr', 13), ('turn', 0), ('din', 8), ('we', 4), ('en', 0)],
        outputs=[('o1', 8), ('o2', 8), ('o3', 8), ('o45', 8)],
        stimulus='addr=$random(seed); if(i%4==0) addr[12:5]=0; turn=$random(seed); din=$random(seed); '
                 'we=$random(seed)&$random(seed); en=($random(seed)&3)!=0; '
                 'if({addr[5:0],addr[12:6]}^{13{turn}}==addr) we=0;',
        settle=2),
    'artix7-lutram': dict(
        design='lutmem', reference='lutmem', title='Artix-7 XC7A35T LUT RAM and shift registers',
        scope='SLICEM LUTs used as memory: RAM32M, RAM64M and RAM128X1D with their write address decoding, and '
              'SRL16E and SRLC32E shift registers with fixed and addressed taps.',
        inputs=[('a', 8), ('b', 6), ('din', 4), ('we', 0), ('ce', 0)],
        outputs=[('o1', 4), ('o2', 4), ('o3', 4), ('o4', 4), ('o5', 2)],
        stimulus='a=$random(seed); b=$random(seed); din=$random(seed); we=$random(seed); ce=$random(seed);'),
    'artix7-tristate': dict(
        design='tri_pads', reference='tri_pads_ref', title='Artix-7 XC7A35T tristate and bidirectional pads',
        scope='Four pads that are driven and read, two of them from registers, and one output that is released.',
        inputs=[('d', 4), ('oe', 2)], pads=[('io', 4)], outputs=[('back', 4)], released=[('t_only', 0)],
        stimulus='d=$random(seed); oe=$random(seed); io=$random(seed);'),
    'artix7-ddr': dict(
        design='ddr', reference='ddr', title='Artix-7 XC7A35T double data rate pad registers',
        scope='Two ODDR and two IDDR in the pad logic, in the opposite-edge, same-edge and pipelined modes, with '
              'clock enables and initial values. Their resets are tied off in this design.',
        inputs=[('d', 2), ('ce', 0), ('rst', 0), ('pin', 2)], outputs=[('q', 2), ('cap', 4), ('rq', 0)],
        stimulus='d=$random(seed); pin=$random(seed); ce=($random(seed)&7)!=0; rst=($random(seed)&15)==0;',
        both_edges=True),
    'artix7-dsp': dict(
        design='dspp', reference='dspp', title='Artix-7 XC7A35T DSP slices',
        scope='Two DSP48E1: one with two-stage input registers, the pre-adder, a registered multiplier and an '
              'accumulator whose operation, subtraction and input modes change at run time; the second adds its '
              'product to the first through the PCIN cascade.',
        inputs=[('a', 8), ('b', 8), ('c', 4), ('op', 2), ('sub', 0), ('inm', 3), ('ce', 0), ('rst', 0), ('cin', 0)],
        outputs=[('p1', 16), ('p2', 16)], library=True,
        stimulus='a=$random(seed); b=$random(seed); c=$random(seed); op=$random(seed); sub=$random(seed); '
                 'inm=$random(seed); cin=$random(seed); ce=($random(seed)&3)!=0; rst=($random(seed)&31)==0;'),
    'artix7-pll': dict(
        design='pllsync', reference='pllsync_ref', title='Artix-7 XC7A35T PLL with divided outputs',
        scope='A PLLE2_ADV multiplying by 8 with outputs divided by 8, 16 and 32: the input clock and its half and '
              'quarter. Lock is modelled as the eighth input edge after reset.',
        inputs=[('rst', 0), ('d', 2)], outputs=[('c0', 4), ('c1', 4), ('c2', 4), ('locked', 0)],
        stimulus='rst=(i%97)>93; d=$random(seed);',
        assumptions=['The PLL locks on the eighth input edge after reset and every output rises on that edge.',
                     'Outputs that are not the input or an even division of it are refused without simulated time.']),
}


def bits(name, width):
    return [f'{name}[{index}]' for index in range(width)] if width else [name]


def padding(count):
    return f"{count}'d0, " if count else ''


def port(name):
    """Port name as the reader writes it: bus bits are escaped identifiers."""
    return f'\\{name} ' if '[' in name else name


class Lanes:
    def __init__(self, spec):
        self.spec = spec
        self.inputs = [b for name, width in spec['inputs'] for b in bits(name, width)]
        self.pads = [b for name, width in spec.get('pads', ()) for b in bits(name, width)]
        self.outputs = [b for name, width in spec['outputs'] for b in bits(name, width)]
        self.released = [b for name, width in spec.get('released', ()) for b in bits(name, width)]
        self.driven = self.pads + self.outputs + self.released
        if len(self.inputs) + len(self.pads) > 32 or len(self.driven) > 32:
            raise ValueError('More than 32 lanes')

    def comment(self):
        def run(names, first):
            return ', '.join(f'{name} from lane {first + index}' for index, name in enumerate(names))
        groups = []
        position = 0
        for name, width in self.spec['inputs'] + self.spec.get('pads', []):
            groups.append((name, position))
            position += max(width, 1)
        text = '// Input lanes: ' + ', '.join(f'{name} at {at}' for name, at in groups) + '.\n'
        groups, position = [], 0
        for name, width in self.spec.get('pads', []) + self.spec['outputs'] + self.spec.get('released', []):
            groups.append((name, position))
            position += max(width, 1)
        return text + '// Output lanes: ' + ', '.join(f'{name} at {at}' for name, at in groups) + '.\n'

    def wrapper(self, module, instance, decoded):
        """fpga_top-style wrapper around the decoded design or around the reference."""
        count = len(self.driven)
        lines = [f'module {module}(input wire clk_a, clk_b, input wire [31:0] pins_in,',
                 '                output wire [31:0] pins_out, pins_oe);',
                 f'    wire [{count - 1}:0] value, enable;']
        links = ['.clk(clk_a)']
        first_pad = len(self.inputs)
        level = [f'(enable[{k}] ? value[{k}] : pins_in[{first_pad + k}])' for k in range(len(self.pads))]
        if decoded:
            links += [f'.{port(name)}(pins_in[{k}])' for k, name in enumerate(self.inputs)]
            for k, name in enumerate(self.pads):
                links += [f'.{port(name)}({level[k]})', f'.{port(name + "__out")}(value[{k}])',
                          f'.{port(name + "__oe")}(enable[{k}])']
            base = len(self.pads)
            links += [f'.{port(name)}(value[{base + k}])' for k, name in enumerate(self.outputs)]
            base += len(self.outputs)
            for k, name in enumerate(self.released):
                links += [f'.{port(name)}(value[{base + k}])', f'.{port(name + "__oe")}(enable[{base + k}])']
        else:
            at = 0
            for name, width in self.spec['inputs']:
                links.append(f'.{name}(pins_in[{at + max(width, 1) - 1}:{at}])')
                at += max(width, 1)
            at = 0
            for name, width in self.spec.get('pads', ()):
                size = max(width, 1)
                links += [f'.{name}_in({{{", ".join(reversed(level[at:at + size]))}}})',
                          f'.{name}_out(value[{at + size - 1}:{at}])', f'.{name}_oe(enable[{at + size - 1}:{at}])']
                at += size
            for name, width in self.spec['outputs']:
                links.append(f'.{name}(value[{at + max(width, 1) - 1}:{at}])')
                at += max(width, 1)
            for name, width in self.spec.get('released', ()):
                size = max(width, 1)
                links += [f'.{name}(value[{at + size - 1}:{at}])', f'.{name}_oe(enable[{at + size - 1}:{at}])']
                at += size
        body = ',\n        '.join(links)
        lines.append(f'    {instance} fabric({body});')
        first, last = len(self.pads), len(self.pads) + len(self.outputs)
        if last > first:
            lines.append(f"    assign enable[{last - 1}:{first}] = {{{last - first}{{1'b1}}}};")
        lines += [f"    assign pins_out = {{{padding(32 - count)}value}};", f"    assign pins_oe = {{{padding(32 - count)}enable}};",
                  'endmodule', '']
        return '\n'.join(lines)

    def bench(self, cycles, compare):
        """Test bench: prints the vector rows, or compares the decoded design with the reference."""
        spec = self.spec
        declared = ''.join(f"reg {f'[{w - 1}:0] ' if w else ''}{n} = 0;\n"
                           for n, w in spec['inputs'] + spec.get('pads', []))
        packed = ', '.join(n for n, _ in reversed(spec['inputs'] + spec.get('pads', [])))
        used = len(self.inputs) + len(self.pads)
        settle = spec.get('settle', 0)
        text = ('`timescale 1ns/1ps\nmodule bench;\nreg clk = 0; integer i, seed = 1, bad = 0;\n' + declared +
                f"wire [31:0] pins_in = {{{padding(32 - used)}{packed}}};\nwire [31:0] expected, expected_oe;\n"
                'ref_top golden(clk, 1\'b0, pins_in, expected, expected_oe);\n')
        if compare:
            text += ('wire [31:0] got, got_oe;\nfpga_top decoded(clk, 1\'b0, pins_in, got, got_oe);\n'
                     'task check; begin #1 if (got_oe !== expected_oe || ((got ^ expected) & expected_oe) !== 32\'d0) begin '
                     'bad = bad + 1; if (bad < 6) $display("mismatch cycle %0d clk %b: %h/%h, expected %h/%h", i, clk, '
                     'got, got_oe, expected, expected_oe); end end endtask\n')
            sample_low = sample_high = 'check;'
        else:
            sample_low = '#1 $display("c%0d_low,%0d,,0x%h,0x%h", i, $time, expected, expected_oe);'
            sample_high = '#1 $display("c%0d_high,%0d,,0x%h,0x%h", i, $time, expected, expected_oe);'
        drive, turn = (spec['stimulus'] + ('' if compare else f' #0 $display("c%0d_{label},%0d,0x%h,,", i, $time, pins_in);')
                       for label in ('drive', 'turn'))
        quiet = f'if (i >= {settle}) begin '
        both = spec.get('both_edges')
        text += ('initial begin\n' + ('' if compare else '$display("label,time_ns,drive,outputs,enable");\n') +
                 f'for (i = 0; i < {cycles}; i = i + 1) begin\n'
                 + (f'  {quiet}{sample_low} end else #1;\n' if both else '  #1;\n') +
                 f'  #1 {drive}\n  #3 clk = 1;\n  #1 {quiet}{sample_high} end else #1;\n'
                 + (f'  #1 {turn}\n  #2 clk = 0;\n' if both else '  #3 clk = 0;\n') +
                 'end\n' + ('$display("mismatches %0d", bad);\n' if compare else '') + '$finish;\nend\nendmodule\n')
        return text


def simulate(sources, work):
    binary = work / 'bench.vvp'
    built = subprocess.run(['iverilog', '-g2005-sv', '-s', 'bench', '-o', str(binary)] + [str(s) for s in sources],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if built.returncode:
        raise RuntimeError(built.stdout[-2000:])
    printed = subprocess.run(['vvp', str(binary)], check=True, stdout=subprocess.PIPE, text=True).stdout
    return ''.join(line + '\n' for line in printed.splitlines() if '$finish' not in line)


def reference_sources(spec):
    sources = [ROOT / 'hdl/xc7_block_designs.v', ROOT / 'hdl/xc7_block_refs.v', ROOT / 'xilinx/xc7_blocks.v']
    if spec.get('library'):
        data = subprocess.run(['yosys-config', '--datdir'], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()
        sources.append(Path(data) / 'xilinx/cells_sim.v')
    return sources


def decode(name):
    """Verilog the reader makes from a case's image."""
    from xilinx import xray
    case = ROOT / 'cases' / name
    db, frames, pins = xray.load(case / f"{CASES[name]['design']}.bit.gz", PART)
    netlist = xray.Netlist(db, xray.features(db, frames))
    return netlist.verilog(pins, xray.read_constraints(case / 'pins.xdc'))


def run_reference(name, cycles, compare):
    """Simulate a case's reference: the vector rows, or the outcome of comparing the decoded image with it."""
    spec = CASES[name]
    lanes = Lanes(spec)
    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as folder:
        work = Path(folder)
        (work / 'ref_top.v').write_text(lanes.wrapper('ref_top', spec['reference'], False))
        (work / 'bench.v').write_text(lanes.bench(cycles, compare))
        sources = reference_sources(spec) + [work / 'ref_top.v', work / 'bench.v']
        if compare:
            (work / 'decoded.v').write_text(decode(name))
            sources += [work / 'decoded.v', ROOT / 'cases' / name / 'top.sv']
        return simulate(sources, work)


def make(name, images=None, cycles=300, check=0):
    spec = CASES[name]
    lanes = Lanes(spec)
    case = ROOT / 'cases' / name
    case.mkdir(exist_ok=True)
    image = f"{spec['design']}.bit.gz"
    if images:
        (case / image).write_bytes(gzip.compress((Path(images) / f"{spec['design']}.bit").read_bytes(), 9, mtime=0))
        shutil.copyfile(Path(images) / f"{spec['design']}.xdc", case / 'pins.xdc')
    (case / 'top.sv').write_text(lanes.comment() + lanes.wrapper('fpga_top', 'xc7_design', True))
    (case / 'case.json').write_text(json.dumps({
        'title': spec['title'], 'part': 'XC7A35T-1CSG324', 'scope': spec['scope'], 'clock_hz': [100000000, 0],
        'hdl': ['top.sv'],
        'bitstream': {'frontend': '7series-xray', 'image': image, 'part': PART, 'constraints': 'pins.xdc'},
        'origin': f"Module {spec['design']} of hdl/xc7_block_designs.v, built with {FLOW}",
        'assumptions': spec.get('assumptions', ASSUMED)}, indent=2) + '\n')
    rows = run_reference(name, cycles, False)
    if 'x' in rows.split('\n', 1)[1].replace('0x', ''):
        raise ValueError(f'{name}: the reference leaves an output undefined')
    (case / 'vectors.csv').write_text(rows)
    if check:
        return run_reference(name, check, True).strip().splitlines()[-1]
    return f'{rows.count(chr(10)) - 1} rows'


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('cases', nargs='*', default=list(CASES))
    parser.add_argument('--images', help='folder with freshly built NAME.bit and NAME.xdc to copy in')
    parser.add_argument('--cycles', type=int, default=300, help='clock cycles in vectors.csv')
    parser.add_argument('--check', type=int, default=0, metavar='CYCLES',
                        help='also compare the decoded image with the reference for this many cycles (needs XRAY_DB)')
    args = parser.parse_args()
    failed = False
    for name in args.cases:
        outcome = make(name, args.images, args.cycles, args.check)
        failed |= args.check > 0 and outcome != 'mismatches 0'
        print(f'{name}: {outcome}')
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
