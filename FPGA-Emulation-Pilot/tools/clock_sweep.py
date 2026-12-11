#!/usr/bin/env python3
"""Raise the PLL clock of hdl/clock_hazards.v step by step and compare prediction with a board.

For every setting the design is built for the Tang Nano 20K with the open flow, its image is
decoded and checked by gowin/timing.py, and, with --board, loaded into the SRAM of the real
board (nothing is written to flash) and asked how many of its single-period results were wrong.

  tools/clock_sweep.py --work DIR 1,0,16 3,0,8 7,0,4 [--board PORT --device BUS:DEV]

A setting is FBDIV,IDIV,ODIV. On the Tang the output is 27 MHz * (FBDIV + 1) / (IDIV + 1) and the
VCO runs ODIV times faster. With --target basys3 (Artix-7, openXC7 flow, XRAY_DB set) it is
100 MHz * FBDIV / (IDIV * ODIV) with the VCO at 100 MHz * FBDIV / IDIV, which must lie between
800 and 1600 MHz. The table shows where the delay tables stop guaranteeing the path
and where the device at hand really starts to fail.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PART, FAMILY = 'GW2AR-LV18QN88C8/I7', 'GW2A-18C'
PADS = {'tang': (('clk', 4), ('rx', 70), ('tx', 69), ('led[0]', 15), ('led[1]', 16), ('led[2]', 19), ('led[3]', 20)),
        'basys3': (('clk', 'W5'), ('rx', 'B18'), ('tx', 'A18'), ('led[0]', 'U16'), ('led[1]', 'E19'), ('led[2]', 'U19'),
                   ('led[3]', 'V19'))}
PINS = ''.join(f'IO_LOC "{name}" {pin};\nIO_PORT "{name}" IO_TYPE=LVCMOS33;\n' for name, pin in PADS['tang'])
XDC = ''.join(f'set_property PACKAGE_PIN {pin} [get_ports {{{name}}}]\nset_property IOSTANDARD LVCMOS33 [get_ports {{{name}}}]\n'
              for name, pin in PADS['basys3'])
XC7_PART = 'xc7a35tcpg236-1'
BOARD_HZ = {'tang': 27e6, 'basys3': 100e6}


def run(command, log):
    done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    log.write_text(done.stdout)
    if done.returncode:
        raise RuntimeError(f'{command[0]} failed, see {log}')


def build(work, setting, target='tang'):
    fbdiv, idiv, odiv = setting
    name = f'sweep_{fbdiv}_{idiv}_{odiv}'
    if target == 'basys3':
        image = work / f'{name}.bit'
        if not image.exists():
            (work / 'sweep.xdc').write_text(XDC)
            run(['yosys', '-q', '-p', f'read_verilog -DXC7 {ROOT / "hdl/clock_hazards.v"}; chparam -set DIV 868 -set FBDIV {fbdiv} '
                 f'-set IDIV {idiv} -set ODIV {odiv} clock_hazards; synth_xilinx -arch xc7 -top clock_hazards; '
                 f'write_json {work / name}.json'], work / f'{name}.syn.log')
            run(['nextpnr-xilinx', '--device', XC7_PART, '--json', f'{work / name}.json', '-o', f'xdc={work / "sweep.xdc"}',
                 '-o', f'fasm={work / name}.fasm', '--freq', '100', '--seed', '1', '--timing-allow-fail'],
                work / f'{name}.pnr.log')
            from xilinx import xray
            base = xray.database('artix7')
            run(['fasm2frames', '--db-root', str(base), '--part', XC7_PART, f'{work / name}.fasm', f'{work / name}.frm'],
                work / f'{name}.frames.log')
            run(['xc7frames2bit', '--part_file', str(base / XC7_PART / 'part.yaml'), '--part_name', XC7_PART,
                 '--frm_file', f'{work / name}.frm', '--output_file', str(image)], work / f'{name}.pack.log')
        return image
    image = work / f'{name}.fs'
    if not image.exists():
        (work / 'sweep.cst').write_text(PINS)
        run(['yosys', '-q', '-p', f'read_verilog {ROOT / "hdl/clock_hazards.v"}; chparam -set FBDIV {fbdiv} -set IDIV {idiv} '
             f'-set ODIV {odiv} clock_hazards; synth_gowin -family gw2a -top clock_hazards -json {work / name}.json'],
            work / f'{name}.syn.log')
        run(['nextpnr-himbaechel', '--json', f'{work / name}.json', '--write', f'{work / name}.pnr.json', '--device', PART,
             '--vopt', f'family={FAMILY}', '--vopt', f'cst={work / "sweep.cst"}', '--freq', '27', '--seed', '1'],
            work / f'{name}.pnr.log')
        run(['gowin_pack', '-d', FAMILY, '-o', str(image), f'{work / name}.pnr.json'], work / f'{name}.pack.log')
    return image


def predict(work, image, target='tang'):
    """The report of the decoded image, with the longest path of each kind of endpoint of the PLL clock.

    The check times every path against one period. In this design the enables of the error counter
    read values that stand still for three periods; only the data inputs (y) have a single one."""
    import clocking
    folder = work / (image.stem + '.decoded')
    folder.mkdir(exist_ok=True)
    board = {'clk': BOARD_HZ[target]}
    if target == 'basys3':
        from xilinx import xray, timing
        xray.build(image, work / 'sweep.xdc', folder, XC7_PART)
        tables = json.loads((folder / 'xc7_timing.json').read_text())
        net = timing.graph(tables)
        enable = lambda pin: pin.endswith('.CE')
    else:
        from gowin import apicula, timing
        apicula.build(image, work / 'sweep.cst', folder, PART)
        tables = json.loads((folder / 'gowin_timing.json').read_text())
        net = timing.graph((folder / 'gowin_design.v').read_text(), tables)
        enable = lambda pin: '_CE' in pin
    report = timing.analyse(folder, board)
    clocks = clocking.synthesised(net, tables, board)[0]
    made = next(name for name in clocks if name not in board)
    # at a thousand times the frequency every input is late, by its whole path less the period
    points = clocking.late_points(net, {made: clocks[made] * 1e3})
    period = 1e6 / clocks[made]
    for key, wanted in (('single_period_ns', False), ('enable_ns', True)):
        report[key] = round(max((point['over_ns'] + period for point in points if enable(point['pin']) == wanted), default=0.0), 3)
    return report


def measure(image, port, device, seconds, target='tang'):
    import serial
    subprocess.run(['openFPGALoader', '-b', 'tangnano20k' if target == 'tang' else 'basys3'] + (['--busdev-num', device] if device else []) + [str(image)],
                   check=True, stdout=subprocess.DEVNULL)
    time.sleep(0.5)
    def snapshot(link):
        link.reset_input_buffer()
        link.write(b'\x10')
        link.read(1)
        values = []
        for select in (0, 1, 2, 3):
            link.write(bytes([select]))
            reply = link.read(1)
            values.append(reply[0] if reply else None)
        return values
    with serial.Serial(port, 115200, timeout=0.5) as link:
        first = snapshot(link)
        time.sleep(seconds)
        second = snapshot(link)
    if None in first + second:
        return dict(answered=False)
    errors = [low | high << 8 for low, high, _, _ in (first, second)]
    return dict(answered=True, locked=bool(second[3] & 0x80), running=first[2] != second[2] or errors[0] != errors[1],
                errors_first=errors[0], errors_second=errors[1])


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('settings', nargs='+', help='FBDIV,IDIV,ODIV')
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--target', choices=sorted(PADS), default='tang', help='board (default tang)')
    parser.add_argument('--measure-only', action='store_true', help='skip the check of the decoded image')
    parser.add_argument('--board', metavar='PORT')
    parser.add_argument('--device', metavar='BUS:DEV')
    parser.add_argument('--seconds', type=float, default=1.0, help='time between the two error readings')
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    rows = []
    for text in args.settings:
        setting = tuple(int(part) for part in text.split(','))
        image = build(args.work, setting, args.target)
        row = dict(setting=text)
        if not args.measure_only:
            report = predict(args.work, image, args.target)
            path = next(item for item in report['setup'] if item['launch'] == item['capture'] and 'pll' in item['launch'])
            synth = report['synthesisers'][0]
            row.update(mhz=synth['output_mhz'], vco_mhz=synth['vco_mhz'], longest_ns=path['longest_ns'],
                       single_period_ns=report['single_period_ns'],
                       slack_ns=path['slack_ns'], failing_endpoints=path['failing_endpoints'],
                       pll_issues=[issue for issue in report['issues'] if issue.startswith('PLL')])
        if args.board:
            row['board'] = measure(image, args.board, args.device, args.seconds, args.target)
        rows.append(row)
        print(json.dumps(row), flush=True)
    (args.work / 'sweep.json').write_text(json.dumps(rows, indent=2) + '\n')


if __name__ == '__main__':
    main()
