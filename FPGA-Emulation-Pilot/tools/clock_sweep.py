#!/usr/bin/env python3
"""Raise the PLL clock of hdl/clock_hazards.v step by step and compare prediction with a board.

For every setting the design is built for the Tang Nano 20K with the open flow, its image is
decoded and checked by gowin/timing.py, and, with --board, loaded into the SRAM of the real
board (nothing is written to flash) and asked how many of its single-period results were wrong.

  tools/clock_sweep.py --work DIR 1,0,16 3,0,8 7,0,4 [--board PORT --device BUS:DEV]

A setting is FBDIV,IDIV,ODIV: the output is 27 MHz * (FBDIV + 1) / (IDIV + 1) and the VCO
runs ODIV times faster. The table shows where the delay tables stop guaranteeing the path
and where the device at hand really starts to fail.
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PART, FAMILY = 'GW2AR-LV18QN88C8/I7', 'GW2A-18C'
PINS = ''.join(f'IO_LOC "{name}" {pin};\nIO_PORT "{name}" IO_TYPE=LVCMOS33;\n' for name, pin in (
    ('clk', 4), ('rx', 70), ('tx', 69), ('led[0]', 15), ('led[1]', 16), ('led[2]', 19), ('led[3]', 20)))


def run(command, log):
    done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    log.write_text(done.stdout)
    if done.returncode:
        raise RuntimeError(f'{command[0]} failed, see {log}')


def build(work, setting):
    fbdiv, idiv, odiv = setting
    name = f'sweep_{fbdiv}_{idiv}_{odiv}'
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


def predict(work, image):
    from gowin import apicula, timing
    folder = work / (image.stem + '.decoded')
    folder.mkdir(exist_ok=True)
    apicula.build(image, work / 'sweep.cst', folder, PART)
    return timing.analyse(folder, {'clk': 27e6})


def measure(image, port, device, seconds):
    import serial
    subprocess.run(['openFPGALoader', '-b', 'tangnano20k'] + (['--busdev-num', device] if device else []) + [str(image)],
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
    parser.add_argument('--board', metavar='PORT')
    parser.add_argument('--device', metavar='BUS:DEV')
    parser.add_argument('--seconds', type=float, default=1.0, help='time between the two error readings')
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    rows = []
    for text in args.settings:
        setting = tuple(int(part) for part in text.split(','))
        image = build(args.work, setting)
        report = predict(args.work, image)
        path = next(item for item in report['setup'] if item['launch'] == item['capture'] == 'pll_clkout')
        synth = report['synthesisers'][0]
        row = dict(setting=text, mhz=synth['output_mhz'], vco_mhz=synth['vco_mhz'], longest_ns=path['longest_ns'],
                   slack_ns=path['slack_ns'], failing_endpoints=path['failing_endpoints'],
                   pll_issues=[issue for issue in report['issues'] if issue.startswith('PLL')])
        if args.board:
            row['board'] = measure(image, args.board, args.device, args.seconds)
        rows.append(row)
        print(json.dumps(row), flush=True)
    (args.work / 'sweep.json').write_text(json.dumps(rows, indent=2) + '\n')


if __name__ == '__main__':
    main()
