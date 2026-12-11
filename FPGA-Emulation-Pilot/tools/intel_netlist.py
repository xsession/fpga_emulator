#!/usr/bin/env python3
"""Build an Arria 10 atom netlist (.vo) from Verilog with Yosys, for the netlist entry and bus cases.

Yosys's synth_intel_alm targets Cyclone V; this script stops it before block-RAM mapping, maps memories to
M20K blocks with intel/bram_m20k.txt, lets it finish (MLAB, ALMs, registers, DSP), then renames every cell
to its Arria 10 atom with intel/alm_to_twentynm.v. The result is not a Quartus fit: it has no placement,
routing or timing, and its atoms are checked only against the RTL (see --check).

    python3 tools/intel_netlist.py hdl/a10_hps_demo.v --top a10_hps_demo -o cases/arria10-hps-bridge/demo.vo
"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INTEL = ROOT / 'intel'


def script(sources, top, output, iopads):
    pads = '' if iopads else ' -noiopad'
    reads = '\n'.join(f'read_verilog -sv {Path(s).resolve()}' for s in sources)
    return f'''{reads}
read_verilog -lib {INTEL / 'twentynm_cells.v'}
synth_intel_alm -family cyclonev -top {top}{pads} -run begin:map_bram
memory_bram -rules {INTEL / 'bram_m20k.txt'}
techmap -map {INTEL / 'alm_to_twentynm.v'}
synth_intel_alm -family cyclonev -top {top}{pads} -run map_lutram:
techmap -map {INTEL / 'alm_to_twentynm.v'}
opt_clean -purge
stat
write_verilog -noattr {Path(output).resolve()}
'''



def compact_init(text):
    """Drop all-zero memory contents and write the rest in hex. Yosys writes a M20K's content as one binary
    literal of up to 20480 bits (unused bits as x), a token too long for Icarus Verilog's lexer."""
    def shorten(match):
        width, bits = int(match.group(1)), match.group(2).replace('x', '0')
        if '1' not in bits:
            return ''
        return f".mem_init_bits({width}'h{int(bits, 2):x}){match.group(3)}"
    return re.sub(r"\.mem_init_bits\((\d+)'b([01x]+)\)(,?\s*)", shorten, text)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('sources', nargs='+')
    parser.add_argument('--top', required=True)
    parser.add_argument('-o', '--output', required=True)
    parser.add_argument('--iopads', action='store_true', help='add pad buffers on the top ports')
    parser.add_argument('--yosys', default='yosys')
    args = parser.parse_args()
    log = Path(args.output).with_suffix('.yosys.log')
    result = subprocess.run([args.yosys, '-q', '-l', str(log), '-p', script(args.sources, args.top, args.output, args.iopads)],
                            capture_output=True, text=True)
    if result.returncode != 0:
        sys.stderr.write(result.stderr[-4000:] + f'(full log: {log})\n')
        return 1
    text = compact_init(Path(args.output).read_text())
    Path(args.output).write_text(text)
    leftovers = sorted(set(re.findall(r'^\s*(MISTRAL_\w+|\\?\$__\w+)\s', text, re.M)))
    if leftovers:
        sys.stderr.write(f'cells without an Arria 10 atom: {", ".join(leftovers)}\n')
        return 1
    atoms = {}
    for name in re.findall(r'^\s*(twentynm_\w+|dffeas)\s', text, re.M):
        atoms[name] = atoms.get(name, 0) + 1
    print(' '.join(f'{k}={v}' for k, v in sorted(atoms.items())))
    return 0


if __name__ == '__main__':
    sys.exit(main())
