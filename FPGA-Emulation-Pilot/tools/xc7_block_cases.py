#!/usr/bin/env python3
"""Cases for the 7-series hard blocks: wrappers, vectors and a cross-check.

Each case is a design from hdl/xc7_block_designs.v, placed and routed for the part the case names.
For every case this tool writes the lane wrapper (top.sv) and case.json, and simulates
the reference with Icarus Verilog to make vectors.csv. With `--check` it also decodes
the image and compares the decoded design with the reference for many more cycles
than the vectors hold. `--images DIR` copies freshly built NAME.bit and NAME.xdc in;
`--build DIR` makes them first (tools/xc7_flow.py; needs OPENXC7 and Yosys), and with
`--part` for another device than the case's own, which is then checked but not stored.

The reference is the design's own source wherever that is plain Verilog. Vendor
primitives are simulated with the Yosys simulation library (DSP48E1) or with the
models in hdl/xc7_block_refs.v.
"""
import argparse
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PART = 'xc7a35tcsg324-1'
DESIGNS = 'hdl/xc7_block_designs.v'
ARTIX, SPARTAN = 'xc7a100tfgg484-2', 'xc7s50csga324-2'


def into_latches(lines):
    """Settings that turn the asynchronous registers of an image into latches."""
    slices = {m[1] for line in lines if (m := re.match(r'(CLBL\w+\.SLICE\w_X\d)\.[A-D]5?FF', line))}
    slices -= {m[1] for line in lines if (m := re.match(r'(CLBL\w+\.SLICE\w_X\d)\.FFSYNC', line))}
    if any(re.match(re.escape(name) + r'\.[A-D]5FF', line) for name in slices for line in lines):
        raise ValueError('a register sits where no latch can be')
    swap = {'CLKINV': 'NOCLKINV', 'NOCLKINV': 'CLKINV'}
    return [f'{head}.{swap[last]}' if head in slices and last in swap else line
            for line in lines for head, _, last in [line.rpartition('.')]] + [f'{name}.LATCH' for name in sorted(slices)]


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
    'artix7-latches': dict(
        part=ARTIX, design='latches', reference='latches', title='Artix-7 XC7A100T latches',
        scope='Four latches: open on a high and on a low gate, with a gate enable, cleared and preset. The image was placed '
              'with registers and its slices switched to latches afterwards, because the open tools cannot place latches.',
        inputs=[('g', 0), ('d', 4), ('ge', 0), ('clr', 0)], outputs=[('q', 4), ('r', 0)], both_edges=True,
        build=dict(defines=['LATCH_FF'], edit=into_latches),
        # the gate moves alone: data that changes with it would be a race
        stimulus='if($random(seed)&1) g=~g; else begin d=$random(seed); ge=($random(seed)&3)!=0; clr=($random(seed)&15)==0; end'),
    'spartan7-falling-edge': dict(
        part=SPARTAN, design='negclk', reference='negclk', title='Spartan-7 XC7S50 registers on the falling edge',
        scope='Registers on the falling clock edge with synchronous and asynchronous set and reset.',
        inputs=[('d', 4), ('rst', 0)], outputs=[('q', 4)], both_edges=True,
        stimulus='d=$random(seed); rst=($random(seed)&7)==0;'),
    'artix7-clock-gates': dict(
        part=ARTIX, design='gates', reference='gates_ref', title='Artix-7 XC7A100T clock buffers that switch and gate',
        scope='BUFGMUX, BUFGCE and BUFGCTRL: switching between two clocks and stopping one without a short pulse.',
        inputs=[('clk2', 0), ('s', 0), ('ce', 0), ('d', 4)], outputs=[('q0', 4), ('q1', 4), ('q2', 4)], both_edges=True,
        # data and controls stay put while the second clock moves
        stimulus='if($random(seed)&1) clk2=~clk2; else begin s=($random(seed)&3)==0 ? ~s : s; ce=($random(seed)&3)!=0; d=$random(seed); end'),
    'artix7-clock-divider': dict(
        part=ARTIX, design='rclk', reference='rclk_ref', title='Artix-7 XC7A100T regional clock divided by four',
        scope='A BUFR that divides the clock by four, with enable and clear. Two settings the database has no bits for were '
              'left out of the image.',
        inputs=[('ce', 0), ('clr', 0), ('d', 4)], outputs=[('q', 4)], build=dict(without='ENABLE_BUFFER|IO_PLL_CLK._DMUX'),
        stimulus='ce=($random(seed)&3)!=0; clr=($random(seed)&63)==0; d=$random(seed);'),
    'artix7-bram-thin': dict(
        part=ARTIX, source='hdl/xc7_thin_memory.v', design='thin', reference='thin', title='Artix-7 XC7A100T block RAM one bit wide',
        scope='A 32K x 1 memory in one RAMB36 and a 32K x 8 memory in eight of them, with content.',
        inputs=[('a', 15), ('turn', 6), ('d', 2), ('we', 0)], outputs=[('q', 0), ('q2', 8)], settle=2,
        stimulus='a=$random(seed); if(i%3!=0) a[14:3]=i[16:5]; turn=$random(seed); d=$random(seed); we=$random(seed); if(turn==0) we=0;'),
    'artix7-dsp-lanes': dict(
        part=ARTIX, design='lanes', reference='lanes', title='Artix-7 XC7A100T DSP slices: lanes, carries, cascade and pattern',
        scope='A DSP48E1 as four 12-bit adders and subtracters with carry outputs, and one fed over the A and B cascade whose '
              'product is compared with a pattern.',
        inputs=[('a', 8), ('b', 8), ('c', 4), ('ce', 0), ('sub', 0)], library=True, settle=5,
        outputs=[('co', 4), ('pd', 0), ('pbd', 0), ('p1', 12), ('p2', 12)],
        stimulus='a=$random(seed); b=$random(seed); c=$random(seed); ce=($random(seed)&3)!=0; sub=$random(seed);'),
    'artix7-serdes': dict(
        part=ARTIX, design='serdes', reference='serdes_ref', title='Artix-7 XC7A100T serialisers and deserialisers',
        scope='OSERDESE2 and ISERDESE2 with four bits at single rate (behind an IDELAYE2) and eight bits at double rate, with '
              'BITSLIP and reset.',
        inputs=[('clkdiv', 0), ('rst', 0), ('d', 8), ('pin', 2), ('slip', 0)], outputs=[('q', 2), ('r', 12)], both_edges=True,
        build=dict(without='OLOGIC._OFB'),
        stimulus='clkdiv=i[1]; rst=i<6; pin=$random(seed); if(i[1:0]==0) begin d=$random(seed); slip=($random(seed)&3)==0; end',
        assumptions=['The delay line has no delay; a deserialised word starts at an arbitrary bit until BITSLIP moves it.']),
    'spartan7-differential': dict(
        part=SPARTAN, design='diffio', reference='diffio_ref', title='Spartan-7 XC7S50 differential pads and an input delay line',
        scope='An LVDS input and output pair, and an IDELAYE2 whose tap is loaded and read back, with its IDELAYCTRL.',
        inputs=[('p', 0), ('n', 0), ('d', 0), ('late', 0), ('tap', 5), ('ld', 0)],
        outputs=[('op', 0), ('on', 0), ('q', 0), ('l', 0), ('count', 5), ('ready', 0)],
        build=dict(pairs=[('p', 'n'), ('op', 'on')]),
        stimulus='p=$random(seed); n=~p; d=$random(seed); late=$random(seed); tap=$random(seed); ld=$random(seed);',
        assumptions=['The delay line has no delay. The second pad of an input pair is not looked at.']),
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
    sources = [ROOT / spec.get('source', DESIGNS), ROOT / 'hdl/xc7_block_refs.v', ROOT / 'xilinx/xc7_blocks.v']
    if spec.get('library'):
        data = subprocess.run(['yosys-config', '--datdir'], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()
        sources.append(Path(data) / 'xilinx/cells_sim.v')
    return sources


def part_of(name):
    return CASES[name].get('part', PART)


def build(name, part, folder):
    """Image and constraints of a case, made for a part."""
    import xc7_flow
    options = dict(CASES[name].get('build', {}))
    return xc7_flow.build([ROOT / CASES[name].get('source', DESIGNS)], CASES[name]['design'], part, folder, **options)


def decode(name, image=None, part=None):
    """Verilog the reader makes from a case's image, or from another image of its design."""
    from xilinx import xray
    case = image.parent if image else ROOT / 'cases' / name
    db, frames, pins = xray.load(image or case / f"{CASES[name]['design']}.bit.gz", part or part_of(name))
    netlist = xray.Netlist(db, xray.features(db, frames))
    return netlist.verilog(pins, xray.read_constraints(image.with_suffix('.xdc') if image else case / 'pins.xdc'))


def run_reference(name, cycles, compare, image=None, part=None):
    """Simulate a case's reference: the vector rows, or the outcome of comparing the decoded image with it."""
    spec = CASES[name]
    lanes = Lanes(spec)
    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as folder:
        work = Path(folder)
        (work / 'ref_top.v').write_text(lanes.wrapper('ref_top', spec['reference'], False))
        (work / 'bench.v').write_text(lanes.bench(cycles, compare))
        sources = reference_sources(spec) + [work / 'ref_top.v', work / 'bench.v']
        if compare:
            (work / 'decoded.v').write_text(decode(name, image, part))
            (work / 'top.sv').write_text(lanes.wrapper('fpga_top', 'xc7_design', True))
            sources += [work / 'decoded.v', work / 'top.sv']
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
        'title': spec['title'], 'part': re.sub(r'(xc7[as]\d+t?)(\w+)-(\w+)', r'\1-\3\2', part_of(name)).upper(), 'scope': spec['scope'], 'clock_hz': [100000000, 0],
        'hdl': ['top.sv'],
        'bitstream': {'frontend': '7series-xray', 'image': image, 'part': part_of(name), 'constraints': 'pins.xdc'},
        'origin': f"Module {spec['design']} of {spec.get('source', DESIGNS)}, built with {FLOW}",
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
    parser.add_argument('--build', metavar='DIR', help='build the images there and copy them in')
    parser.add_argument('--part', help='with --build: only check the designs on this device')
    args = parser.parse_args()
    failed = False
    for name in args.cases:
        images = args.images
        if args.build:
            images = Path(args.build) / (args.part or part_of(name)) / CASES[name]['design']
            built = build(name, args.part or part_of(name), images)
            if args.part:
                outcome = run_reference(name, args.check or 5000, True, built, args.part).strip().splitlines()[-1]
                failed |= outcome != 'mismatches 0'
                print(f'{name} on {args.part}: {outcome}', flush=True)
                continue
        outcome = make(name, images, args.cycles, args.check)
        failed |= args.check > 0 and outcome != 'mismatches 0'
        print(f'{name}: {outcome}')
    return int(failed)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except RuntimeError as error:
        sys.exit(f'error: {error}')
