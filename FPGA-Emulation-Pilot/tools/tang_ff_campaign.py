#!/usr/bin/env python3
"""Reproduce the Tang register and pull experiments through the common Renode runner."""
import argparse
import itertools
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from generate_vectors import write_vectors
from run import program, run_case

EVIDENCE = ROOT.parent / 'TangNano20K-Renode/mapping-evidence'
CASE = ROOT / 'cases/tang-ff'


def requested_modes():
    modes = {}
    for edge, timing, level in itertools.product(('rise', 'fall'), ('sync', 'async'), ('reset', 'set')):
        name = f'ff-{edge}-{timing}-{level}' if (edge, timing, level) != ('rise','sync','reset') else 'baseline'
        modes[name] = (edge, timing, level, 'NONE')
    modes['control'] = modes['baseline']
    modes['pull-up'] = (*modes['baseline'][:3], 'UP')
    modes['pull-down'] = (*modes['baseline'][:3], 'DOWN')
    modes['holdout'] = ('fall', 'async', 'set', 'UP')
    return modes


def waveform(mode, recorded):
    edge, timing, level, pull = mode
    suffix = {('sync','reset'):'R', ('sync','set'):'S', ('async','reset'):'C', ('async','set'):'P'}
    primitive = 'DFF' + ('N' if edge == 'fall' else '') + suffix[timing, level] + 'E'
    by_primitive = {case['requested_primitive']: case['checks'] for case in recorded['cases']}
    published = {entry['step']: entry for entry in by_primitive[primitive]}

    # Reuse the board drive schedule and observed Q from the independently
    # unpacked structural design. Its first row starts after the initial low clock.
    original = [(0, 0, 0, 1)] + [tuple(row['clk_d_control_ce']) for row in by_primitive['DFFRE']]
    inputs = [(f'original_{i}', *signals, 1) for i, signals in enumerate(original)]
    # Exercise both external values, all control/CE pairs, high impedance,
    # clock edges and changes while the clock is stable.
    for drive, control, enable, data in itertools.product((0, 1), repeat=4):
        for phase, clk in enumerate((0, 1, 1, 0)):
            label = f'pad_{drive}{control}{enable}{data}_{phase}'
            inputs.append((label, clk, data, control, enable, drive))
    previous_clk = 0
    q = None
    rows = []
    for step, (label, clk, data, control, enable, drive) in enumerate(inputs):
        pad = data if drive else {'UP':1, 'DOWN':0, 'NONE':None}[pull]
        active_edge = (previous_clk, clk) == ((0, 1) if edge == 'rise' else (1, 0))
        if control and (timing == 'async' or active_edge):
            q = int(level == 'set')
        elif enable and active_edge:
            q = pad
        if step in published:
            record = published[step]
            if list((clk,data,control,enable)) != record['clk_d_control_ce'] or q != record['observed']:
                raise ValueError(f'Independent structural replay differs for {primitive} at step {step}')
        drive_word = clk | data << 1 | control << 2 | enable << 3 | drive << 4
        mask = 28 | int(pad is not None) << 1 | int(q is not None)
        value = 16 | int(q is not None) << 3 | int(pad is not None) << 2 | (pad or 0) << 1 | (q or 0)
        rows.append((label, step*7, drive_word, value, mask))
        previous_clk = clk
    return rows, len(published)


def main():
    modes = requested_modes()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=sorted(modes), help='default covers all twelve files')
    parser.add_argument('--out', type=Path, default=ROOT / 'build')
    parser.add_argument('--simulate', action='store_true', help='also compile and replay each image in Renode')
    parser.add_argument('--renode', default=os.environ.get('RENODE', 'renode'))
    parser.add_argument('--verilator', default=os.environ.get('VERILATOR', 'verilator'))
    parser.add_argument('--timeout', type=int, default=150)
    args = parser.parse_args()
    executables = (program(args.verilator), program(args.renode)) if args.simulate else ()
    args.out.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix='tang-ff-', dir=args.out.resolve()))
    print(f'Results in {output}', flush=True)
    recorded = json.loads((EVIDENCE / 'feature-replay.json').read_bytes())
    report = []
    for name in ([args.variant] if args.variant else modes):
        mode = modes[name]
        rows, previous = waveform(mode, recorded)
        vectors = output / (name + '.csv')
        write_vectors(vectors, rows)
        item = dict(variant=name, edge=mode[0], control_timing=mode[1], control_action=mode[2],
                    data_pull=mode[3], vectors=len(rows), structural_reference_checks=previous)
        if args.simulate:
            image = EVIDENCE / 'feature-sweep' / (name + '.fs')
            actual = run_case(CASE, output / name, *executables, args.timeout, image, vectors)
            recovered = json.loads((output / name / 'result.json').read_bytes())['bitstream']
            expected = dict(falling=mode[0] == 'fall', asynchronous=mode[1] == 'async',
                            set_high=mode[2] == 'set', pull=mode[3])
            if recovered['controls'] != expected:
                raise ValueError(f'The recovered bitstream settings differ for {name}')
            item.update(passed=actual['passed'], image_sha256=recovered['image_sha256'],
                        decoded_controls=recovered['controls'])
        report.append(item)
    (output/'summary.json').write_text(json.dumps(report, indent=2)+'\n')


if __name__ == '__main__':
    main()
