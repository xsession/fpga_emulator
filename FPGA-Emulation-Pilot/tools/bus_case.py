#!/usr/bin/env python3
"""Build the Arria 10 HPS bridge demo as a Renode bus model (runtime/bus_model.cpp, bus ABI 1).

Synthesises hdl/a10_hps_demo.v to Arria 10 atoms (tools/intel_netlist.py), checks the netlist against the RTL
with Icarus Verilog under random Avalon-MM traffic (tests/hdl/tb_a10_hps_demo.v), and Verilates the netlist
with the atom models into <out>/fpga_bus.so. runtime/FpgaBus.cs loads that library behind the lightweight
HPS-to-FPGA bridge (see the Renode tree's tools/arria10).

    python3 tools/bus_case.py -o /tmp/a10-bus [--rtl] [--no-check]
"""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(command, cwd, log):
    with open(log, 'a') as out:
        out.write('$ ' + ' '.join(map(str, command)) + '\n')
        out.flush()
        result = subprocess.run([str(c) for c in command], cwd=cwd, stdout=out, stderr=subprocess.STDOUT)
    if result.returncode:
        sys.exit(f'failed: {command[0]} (see {log})')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('-o', '--output', required=True)
    parser.add_argument('--rtl', action='store_true', help='Verilate the RTL instead of the atom netlist')
    parser.add_argument('--no-check', action='store_true', help='skip the RTL/netlist comparison')
    parser.add_argument('--verilator', default=os.environ.get('VERILATOR', 'verilator'))
    parser.add_argument('--iverilog', default='iverilog')
    args = parser.parse_args()
    out = Path(args.output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    log = out / 'build.log'
    log.write_text('')
    rtl = ROOT / 'hdl' / 'a10_hps_demo.v'
    netlist = out / 'a10_hps_demo.vo'
    cells = ROOT / 'intel' / 'twentynm_cells.v'
    run([sys.executable, ROOT / 'tools' / 'intel_netlist.py', rtl, '--top', 'a10_hps_demo', '-o', netlist], out, log)

    if not args.no_check:
        bench = ROOT / 'tests' / 'hdl' / 'tb_a10_hps_demo.v'
        traces = []
        for name, sources in (('rtl', [rtl]), ('net', [netlist, cells])):
            run([args.iverilog, '-g2012', '-o', out / f'{name}.vvp', bench, *sources], out, log)
            trace = out / f'{name}.txt'
            with open(trace, 'w') as handle:
                subprocess.run(['vvp', '-n', out / f'{name}.vvp'], stdout=handle, check=True)
            traces.append([l for l in trace.read_text().splitlines() if l.startswith('R ')])
        if not traces[0] or traces[0] != traces[1]:
            sys.exit(f'netlist and RTL differ under random traffic (see {out}/rtl.txt and net.txt)')
        print(f'netlist matches RTL on {len(traces[0])} reads')

    sources = [rtl] if args.rtl else [netlist, cells]
    model = out / 'obj' / 'fpga_bus.so'
    run([args.verilator, '--cc', '--exe', '--build', '-j', '2', '--top-module', 'fpga_bus_top',
         '--Mdir', model.parent, '-CFLAGS', '-std=c++17 -fPIC', '-LDFLAGS', '-shared',
         '-Wno-fatal', '-Wno-PINMISSING', '-Wno-PINCONNECTEMPTY', '-Wno-WIDTH', '-o', model.name,
         ROOT / 'hdl' / 'fpga_bus_top.v', *sources, ROOT / 'runtime' / 'bus_model.cpp'], out, log)
    shutil.copyfile(model, out / 'fpga_bus.so')
    shutil.copyfile(ROOT / 'runtime' / 'FpgaBus.cs', out / 'FpgaBus.cs')
    print(out / 'fpga_bus.so')


if __name__ == '__main__':
    main()
