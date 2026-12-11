#!/usr/bin/env python3
"""Measure on a real board the phase and duty cycle of the clocks of hdl/phase_clocks.v.

hdl/phase_probe.v has the same PLL settings, toggles a flop on every rising and every falling
edge of each clock and samples the toggles with a second PLL. This tool builds the probe with the
open flow, decodes the image with the emulator's reader (what the emulator would run), loads it
into the SRAM of the board (nothing is written to flash), reads the samples from the UART and
rebuilds where each edge lies. Sample m is taken at m * N / f_s; for a toggle of frequency f its
place in the toggle period is frac(m * N * f / f_s), exact. The level seen at each of those
places, averaged over all samples that fall on it, crosses one half where the toggle changes:
an edge of the clock.

  tools/phase_probe.py tang   --work DIR --port /dev/ttyUSB3 --device 1:26
  tools/phase_probe.py basys3 --work DIR --port /dev/ttyUSB1 --device 1:27

The edges reach the sampler through routing of their own, so the measured times carry the
difference of those delays (a few hundred ps; at 200 MHz that is tens of degrees). A second build
with CAL defined has no phase shift and 50 % duty on every output and, as the tool checks, the
same placement and routing: what it measures is that routing, and the report subtracts it.
"""
import argparse
from fractions import Fraction
import json
import math
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.clock_sweep import run  # noqa: E402

HDL = ROOT / 'hdl/phase_probe.v'
BITS = ('board rising', 'o0 rising', 'o90 rising', 'od rising', 'board falling', 'o0 falling', 'o90 falling', 'od falling')
BOARDS = {
    'tang': dict(board_hz=27_000_000, sample_hz=Fraction(27_000_000 * 61, 9), div=1589, n=64000, loader='tangnano20k',
                 part='GW2AR-LV18QN88C8/I7', family='GW2A-18C', pins={'clk': 4, 'tx': 69}, image='probe.fs',
                 # o0, o90, od as multiply/divide of the board clock
                 ratio={'o0': Fraction(2), 'o90': Fraction(2), 'od': Fraction(1, 2)}),
    'basys3': dict(board_hz=100_000_000, sample_hz=Fraction(100_000_000 * 61, 48), div=1103, n=11100, loader='basys3',
                   part='xc7a35tcpg236-1', pins={'clk': 'W5', 'tx': 'A18'}, image='probe.bit',
                   ratio={'o0': Fraction(2), 'o90': Fraction(2), 'od': Fraction(1, 4)}),
}


def build(board, work, calibrate=False):
    spec = BOARDS[board]
    image = work / spec['image']
    params = f"chparam -set DIV {spec['div']} -set N {spec['n']} phase_probe"
    HDL_ = f'{"-DCAL " if calibrate else ""}{HDL}'

    if board == 'tang':
        (work / 'probe.cst').write_text(''.join(f'IO_LOC "{k}" {v};\nIO_PORT "{k}" IO_TYPE=LVCMOS33;\n' for k, v in spec['pins'].items()))
        run(['yosys', '-q', '-p', f'read_verilog {HDL_}; {params}; synth_gowin -family gw2a -top phase_probe -json {work}/probe.json'],
            work / 'syn.log')
        run(['nextpnr-himbaechel', '--json', f'{work}/probe.json', '--write', f'{work}/probe.pnr.json', '--device', spec['part'],
             '--vopt', f"family={spec['family']}", '--vopt', f'cst={work}/probe.cst', '--freq', '183', '--seed', '1'], work / 'pnr.log')
        run(['gowin_pack', '-d', spec['family'], '-o', str(image), f'{work}/probe.pnr.json'], work / 'pack.log')
        return image
    from xilinx import xray
    (work / 'probe.xdc').write_text(''.join(f'set_property PACKAGE_PIN {v} [get_ports {{{k}}}]\n'
                                            f'set_property IOSTANDARD LVCMOS33 [get_ports {{{k}}}]\n' for k, v in spec['pins'].items()))
    run(['yosys', '-q', '-p', f'read_verilog -DXC7 {HDL_}; {params}; synth_xilinx -arch xc7 -top phase_probe; write_json {work}/probe.json'],
        work / 'syn.log')
    run(['nextpnr-xilinx', '--device', spec['part'], '--json', f'{work}/probe.json', '-o', f'xdc={work}/probe.xdc',
         '-o', f'fasm={work}/probe.fasm', '--freq', '127', '--seed', '1', '--timing-allow-fail'], work / 'pnr.log')
    base = xray.database('artix7')
    run(['fasm2frames', '--db-root', str(base), '--part', spec['part'], f'{work}/probe.fasm', f'{work}/probe.frm'], work / 'frames.log')
    run(['xc7frames2bit', '--part_file', str(base / spec['part'] / 'part.yaml'), '--part_name', spec['part'],
         '--frm_file', f'{work}/probe.frm', '--output_file', str(image)], work / 'bit.log')
    return image


def layout(board, work):
    """Placement and routing of a build, without the settings of the PLLs."""
    if board == 'tang':
        net, = json.loads((work / 'probe.pnr.json').read_text())['modules'].values()
        return ({name: cell['attributes'].get('NEXTPNR_BEL') for name, cell in net['cells'].items()},
                {name: n['attributes'].get('ROUTING') for name, n in net['netnames'].items()})
    return sorted(line for line in (work / 'probe.fasm').read_text().splitlines() if not line.startswith('CMT_TOP'))


def decoded(board, work, image):
    """The PLL outputs as the emulator reads them from the image: (phase in degrees, duty) per clock."""
    folder = work / 'decoded'
    folder.mkdir(exist_ok=True)
    if board == 'tang':
        from gowin import apicula
        _, _, report = apicula.build(image, work / 'probe.cst', folder, BOARDS[board]['part'])
        outputs = [s for s in report['clock_synthesisers'] if s['multiply'] * 9 != 61 * s['divide'] or s['input_divide'] != 9]
        by = {s['output_of']: s for s in outputs}
        picked = {'o0': by['CLKOUT'], 'o90': by['CLKOUTP'], 'od': by['CLKOUTD']}
        return {k: dict(phase_deg=float(v['phase_degrees']), duty=float(v['duty']), hz=27e6 * v['multiply'] / v['divide'])
                for k, v in picked.items()}
    from xilinx import xray
    _, _, report = xray.build(image, work / 'probe.xdc', folder, BOARDS[board]['part'])
    pll, = [s for s in report['clock_synthesisers'] if s['kind'] == 'PLLE2_ADV']
    picked = {'o0': 'CLKOUT0', 'o90': 'CLKOUT1', 'od': 'CLKOUT2'}
    return {k: dict(phase_deg=float(pll['outputs'][o]['phase_degrees']), duty=float(pll['outputs'][o]['duty']),
                    hz=100e6 * pll['multiply'] / (pll['divide'] * pll['outputs'][o]['divide'])) for k, o in picked.items()}


def capture(board, image, port, device, count):
    """Load the image with the port already open (the probe sends one burst after configuration)
    and read `count` samples; the first few are dropped, in case configuration upset the line."""
    import serial
    spec = BOARDS[board]
    seconds = (count + 16) * spec['n'] / float(spec['sample_hz']) * 1.2 + 3
    with serial.Serial(port, 115200, timeout=seconds) as link:
        link.reset_input_buffer()
        subprocess.run(['openFPGALoader', '-b', spec['loader']] + (['--busdev-num', device] if device else []) + [str(image)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return link.read(count + 16)[16:]


def edges(samples, bit, toggle_hz, spec):
    """Where the toggle of `bit` changes, as fractions of the toggle period, with the step between sample places."""
    step = Fraction(spec['n']) * toggle_hz / spec['sample_hz']
    places = {}
    for m, value in enumerate(samples):
        place = (m * step) % 1
        high, total = places.get(place, (0, 0))
        places[place] = (high + (value >> bit & 1), total + 1)
    order = sorted(places)
    levels = [places[p][0] / places[p][1] for p in order]
    crossings = []
    for i in range(len(order)):
        a, b = levels[i], levels[(i + 1) % len(order)]
        if (a - 0.5) * (b - 0.5) < 0:
            x0 = float(order[i])
            x1 = float(order[(i + 1) % len(order)]) + (1 if i + 1 == len(order) else 0)
            crossings.append(((x0 + (0.5 - a) / (b - a) * (x1 - x0)) % 1, b > a))
    return crossings, len(order), [round(x, 2) for x in levels]


def circular_mean(values, period):
    angle = math.atan2(sum(math.sin(2 * math.pi * v / period) for v in values), sum(math.cos(2 * math.pi * v / period) for v in values))
    return (angle / (2 * math.pi) * period) % period


def analyse(board, samples):
    spec = BOARDS[board]
    hz = {'board': Fraction(spec['board_hz'])} | {k: spec['board_hz'] * r for k, r in spec['ratio'].items()}
    times, notes, places = {}, [], None
    for bit, label in enumerate(BITS):
        clock, kind = label.split()
        toggle_hz = hz[clock] / 2
        crossings, places_seen, levels = edges(samples, bit, toggle_hz, spec)
        period_ns = 1e9 / float(hz[clock])
        if len(crossings) != 2:
            notes.append(f'{label}: {len(crossings)} changes instead of 2 (levels {levels})')
            continue
        # both changes of the toggle are edges of the clock, one clock period apart
        at = [x * 2 * period_ns for x, _ in crossings]
        times[label] = circular_mean([t % period_ns for t in at], period_ns)
        spread = abs(((at[1] - at[0]) % (2 * period_ns)) - period_ns)
        places = places_seen
        notes.append(f'{label}: {places_seen} sample places, step {2 * period_ns / places_seen:.3f} ns, '
                     f'the two changes are {period_ns:.3f} ns {"+" if spread >= 0 else ""}{spread:.3f} ns apart')
    result = dict(notes=notes)

    def offset(a, b, period_ns):
        return (times[a] - times[b]) % period_ns
    t0 = 1e9 / float(hz['o0'])
    measured = {}
    for clock in ('o0', 'o90', 'od'):
        period = 1e9 / float(hz[clock])
        if f'{clock} rising' in times and f'{clock} falling' in times:
            measured.setdefault(clock, {})['duty'] = round(offset(f'{clock} falling', f'{clock} rising', period) / period, 4)
        if f'{clock} rising' in times and 'o0 rising' in times:
            late = offset(f'{clock} rising', 'o0 rising', t0)
            measured.setdefault(clock, {})['after_o0_deg'] = round(late / t0 * 360, 1)
            measured[clock]['after_o0_ns'] = round(late, 3)
    if 'board rising' in times and 'board falling' in times:
        period = 1e9 / float(hz['board'])
        measured['board'] = dict(duty=round(offset('board falling', 'board rising', period) / period, 4))
        if 'o0 rising' in times:
            measured['board']['o0_after_board_ns'] = round(offset('o0 rising', 'board rising', t0), 3)
    result['measured'] = measured
    return result


def expected(decoded_clocks, ratio):
    """What the emulator does with the decoded settings: every output rises with a rising edge of
    the board clock, then moves by its own phase (clockplan)."""
    t0 = 1 / decoded_clocks['o0']['hz']
    out = {}
    for clock, d in decoded_clocks.items():
        period = 1 / d['hz']
        out[clock] = dict(duty=d['duty'], after_o0_deg=round(((d['phase_deg'] / 360 * period) % t0) / t0 * 360, 1))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('board', choices=sorted(BOARDS))
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--port', required=True)
    parser.add_argument('--device', metavar='BUS:DEV')
    parser.add_argument('--count', type=int, default=30000, help='samples to read')
    args = parser.parse_args()
    runs = {}
    for name, folder in (('probe', args.work), ('calibration', args.work / 'cal')):
        folder.mkdir(parents=True, exist_ok=True)
        image = folder / BOARDS[args.board]['image']
        if not image.exists():
            image = build(args.board, folder, calibrate=name == 'calibration')
        samples = capture(args.board, image, args.port, args.device, args.count)
        (folder / 'samples.bin').write_bytes(samples)
        runs[name] = dict(image=image, samples=len(samples), decoded=decoded(args.board, folder, image)) | analyse(args.board, samples)
    if layout(args.board, args.work) != layout(args.board, args.work / 'cal'):
        raise SystemExit('the calibration build is placed or routed differently; its offsets do not apply')
    want = runs['probe']['decoded']
    report = dict(board=args.board, decoded=want, emulator=expected(want, BOARDS[args.board]['ratio']),
                  same_layout=True)
    raw, cal = runs['probe']['measured'], runs['calibration']['measured']
    corrected = {}
    for clock in ('o0', 'o90', 'od'):
        t0 = 1e9 / (BOARDS[args.board]['board_hz'] * 2)
        late = (raw[clock]['after_o0_ns'] - cal[clock]['after_o0_ns'] + t0 / 2) % t0 - t0 / 2
        corrected[clock] = dict(duty=round(raw[clock]['duty'] - (cal[clock]['duty'] - 0.5), 4),
                                after_o0_ns=round(late, 3), after_o0_deg=round(late / t0 * 360 % 360, 1))
    report |= dict(measured=corrected, raw=raw, routing=cal, notes=runs['probe']['notes'],
                   calibration_notes=runs['calibration']['notes'], samples=[runs[k]['samples'] for k in ('probe', 'calibration')])
    (args.work / 'report.json').write_text(json.dumps(report, indent=2, default=str) + '\n')
    print(json.dumps(report, indent=2, default=str))


if __name__ == '__main__':
    main()
