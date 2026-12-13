#!/usr/bin/env python3
"""Verilog to a 7-series bitstream with open tools: Yosys, nextpnr-xilinx, fasm2frames, xc7frames2bit.

    python3 tools/xc7_flow.py --part xc7a100tfgg484-2 --top blinky --xdc blinky.xdc -o out blinky.v

Writes OUT/TOP.bit (and the .xdc used). Without --xdc the ports get pads of the part in order, with a port named
`clk` (or --clock) on a clock-capable pad: good enough to try a design, not to load it into a board.

Yosys comes from the path; the other three from the openXC7 package (OPENXC7, the folder that holds bin/).
XRAY_DB is the Project X-Ray database, as for the reader.
"""
import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from xilinx import xray  # noqa: E402


def part_folder(part):
    for family in xray.DIRECTORIES:
        folder = xray.has_family(family)
        if folder and (folder / part).is_dir():
            return family, folder / part
    raise ValueError(f'No part {part} in the database (a name looks like xc7a100tfgg484-2)')


def pads(part):
    """User I/O of a part in the order of the package file: {ball: function}."""
    with open(part_folder(part)[1] / 'package_pins.csv', newline='') as file:
        return {row['pin']: row['pin_function'] for row in csv.DictReader(file) if re.match(r'IO_', row['pin_function'])}


def port_bits(netlist, top):
    """Port bits of a Yosys JSON netlist, in order."""
    ports = json.loads(Path(netlist).read_text())['modules'][top]['ports']
    return [name if len(port['bits']) == 1 and not port.get('offset') else f'{name}[{index + port.get("offset", 0)}]'
            for name, port in ports.items() for index in range(len(port['bits']))]


def make_constraints(part, ports, clock='clk', standard='LVCMOS33', fixed=None, pairs=()):
    """XDC text that gives every port a pad; `fixed` = {port: ball} for those that matter.

    `pairs` = (positive port, negative port) of differential signals, which get LVDS_25 and the two pads of a pair.
    """
    function = pads(part)
    fixed = dict(fixed or {})
    differential = set()
    for positive, negative in pairs:
        side = {re.sub(r'(_L\d+)N', r'\1P', name): ball for ball, name in function.items() if re.search(r'_L\d+N_', name)}
        ball = next(b for b, name in function.items() if name in side and 'CC_' not in name and 'VREF' not in name
                    and not {b, side[name]} & set(fixed.values()))
        fixed[positive], fixed[negative] = ball, side[function[ball]]
        differential |= {positive, negative}
    free = [ball for ball in function if ball not in fixed.values()]
    if clock in ports and clock not in fixed:
        fixed[clock] = next(b for b in free if re.search(r'_L\d+P_.*MRCC', function[b]))
        free.remove(fixed[clock])
    plain = iter([b for b in free if 'CC_' not in function[b] and 'VREF' not in function[b]])
    lines = []
    for port in ports:
        name = f'{{{port}}}' if '[' in port else port
        lines += [f'set_property PACKAGE_PIN {fixed.get(port) or next(plain)} [get_ports {name}]',
                  f'set_property IOSTANDARD {"LVDS_25" if port in differential else standard} [get_ports {name}]']
    return '\n'.join(lines) + '\n'


def tool(name):
    home = os.environ.get('OPENXC7')
    path = Path(home) / 'bin' / name if home else shutil.which(name)
    if not path or not Path(path).exists():
        raise RuntimeError(f'{name} not found: set OPENXC7 to the folder of the openXC7 package')
    return str(path)


def step(command, log, cwd=None):
    with open(log, 'w') as file:
        done = subprocess.run([str(c) for c in command], stdout=file, stderr=subprocess.STDOUT, cwd=cwd)
    if done.returncode:
        text = Path(log).read_text(errors='replace')
        errors = [line for line in text.splitlines() if re.search(r'error', line, re.I)]
        raise RuntimeError(f'{Path(command[0]).name} failed: ' + ('\n'.join(errors[:8]) or text[-1500:]))


def build(sources, top, part, out, xdc=None, clock='clk', defines=(), parameters=None, options='', seed=1, freq=100,
          fixed=None, pairs=(), without=None, edit=None):
    """Returns the path of the bitstream.

    `without` is a pattern of settings to leave out of the image (connections the database has no bits for), `edit`
    a function from the list of settings to another: for test images of things the place and route tool cannot make itself.
    """
    family, folder = part_folder(part)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    netlist = out / f'{top}.json'
    reads = '; '.join(f'read_verilog -sv {" ".join("-D" + d for d in defines)} "{Path(s).resolve()}"' for s in sources)
    changes = ''.join(f'chparam -set {name} {value} {top}; ' for name, value in (parameters or {}).items())
    script = f'{reads}; {changes}synth_xilinx -arch xc7 -flatten {options} -top {top}; write_json "{netlist.resolve()}"'
    step(['yosys', '-p', script], out / 'yosys.log')
    pins = out / f'{top}.xdc'
    if xdc:
        if Path(xdc).resolve() != pins.resolve():
            shutil.copyfile(xdc, pins)
    else:
        pins.write_text(make_constraints(part, port_bits(netlist, top), clock, fixed=fixed, pairs=pairs))
    fasm, frames, image = out / f'{top}.fasm', out / f'{top}.frames', out / f'{top}.bit'
    step([tool('nextpnr-xilinx'), '--device', part, '--json', netlist, '-o', f'xdc={pins}', '-o', f'fasm={fasm}', '--seed', seed,
          '--freq', freq, '--timing-allow-fail'], out / 'nextpnr.log')
    if without or edit:
        lines = [line for line in fasm.read_text().splitlines() if not (without and re.search(without, line))]
        fasm.write_text('\n'.join(edit(lines) if edit else lines) + '\n')
    with open(frames, 'w') as file, open(out / 'frames.log', 'w') as log:
        done = subprocess.run([tool('fasm2frames'), '--db-root', str(folder.parent), '--part', part, str(fasm)], stdout=file, stderr=log)
    if done.returncode:
        raise RuntimeError('fasm2frames failed: ' + (out / 'frames.log').read_text()[-1500:])
    step([tool('xc7frames2bit'), '--part_file', folder / 'part.yaml', '--part_name', part, '--frm_file', frames, '--output_file', image],
         out / 'bit.log')
    return image


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('sources', nargs='+')
    parser.add_argument('--part', required=True, help='for example xc7a100tfgg484-2 or xc7s50csga324-2')
    parser.add_argument('--top', required=True)
    parser.add_argument('--xdc', help='pin constraints; without it the ports get pads in order')
    parser.add_argument('--clock', default='clk', help='port that needs a clock-capable pad (without --xdc)')
    parser.add_argument('-o', '--out', default='build')
    parser.add_argument('-D', dest='defines', action='append', default=[])
    parser.add_argument('--seed', type=int, default=1)
    args = parser.parse_args()
    print(build(args.sources, args.top, args.part, args.out, args.xdc, args.clock, args.defines, seed=args.seed))


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, ValueError) as error:
        sys.exit(f'error: {error}')
