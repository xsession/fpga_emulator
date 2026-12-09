#!/usr/bin/env python3
"""Regenerate the independent golden vectors. Requires the pinned Mandelbrot source checkout."""
import argparse
import csv
from fractions import Fraction
from pathlib import Path
import re
import subprocess

CASES = Path(__file__).resolve().parent / 'cases'
NS = 10**9
MANDELBROT = '264d275543c7eb54e194099491bbfbe7d7740ba6'
PALETTES = 'rainbow roygold polar wild tropic stargate rosewht rose1 flowers3 candy candy1 anet caramel'.split()


def first_ns_of_edge(edge, hz):
    # First integer nanosecond at or after the requested rising edge.
    return ((2 * edge - 1) * NS + 2 * hz - 1) // (2 * hz)


def blink():
    yield 'boot', 0, None, 1, 1
    for index in range(1, 4):
        edge = index * 13500001 + 1  # Inclusive terminal count plus a registered toggle flag.
        t = first_ns_of_edge(edge, 27000000)
        yield f'before_{index}', t - 1, None, index % 2, 1
        yield f'after_{index}', t, None, (index + 1) % 2, 1


def chaser():
    yield 'arm_reset', 0, 1, None, None
    yield 'assert_reset', 0, 0, 128, 255
    yield 'release_reset', 0, 1, 128, 255
    for i in range(1, 16):
        t = first_ns_of_edge(i * 2**21, 32000000)
        yield f'before_{i}', t - 1, None, 1 << abs(7 - ((i - 1) % 14)), 255
        yield f'after_{i}', t, None, 1 << abs(7 - (i % 14)), 255
    yield 'async_reset', t, 0, 128, 255
    yield 'held', t + 100, None, 128, 255
    yield 'release_midrun', t + 100, 1, 128, 255
    edges_at_release = ((t + 100) * 32000000 + NS // 2) // NS
    restart = first_ns_of_edge(edges_at_release + 2**21, 32000000)
    yield 'before_restart', restart - 1, None, 128, 255
    yield 'after_restart', restart, None, 64, 255


def palettes(repo):
    old_address = 0
    base = 0
    for index, name in enumerate(PALETTES):
        raw = subprocess.check_output(['git', '-C', repo, 'show', f'{MANDELBROT}:VHDL/colormap_{name}.vhd'], text=True)
        declaration = re.search(r'constant\s+colormap\s*:[^=]+:=\s*\((.*?)\);', raw, re.I | re.S)
        entries = [int(x, 16) for x in re.findall(r'x"([0-9a-f]{3})"', declaration[1], re.I)]
        if len(entries) != 256:
            raise ValueError(f'Unexpected depth for {name}')
        for addr in (1, 63, 128, 255):
            yield f'{name}_{addr}_setup', base + 1, (index << 8) | addr, None, None
            before = 0 if base == 0 else entries[old_address]
            yield f'{name}_{addr}_before', base + 2, None, before, 0xfff
            yield f'{name}_{addr}_after', base + 3, None, entries[addr], 0xfff
            old_address = addr
            base += 5


def dual():
    # Independent positive-edge reference. Both registers sample the old state
    # on ties, then the fixture's external pin change takes effect.
    actions = [(0, 3), (18, None), (19, None), (33, None), (34, None),
               (166, None), (167, None), (499, None), (500, None), (501, None),
               (700, 2), (799, None), (900, 0), (999, None), (1000, 3),
               (1499, None), (1500, 2), (1501, None), (2000, None)]
    events = {}
    for hz, clock in [(27000000, 'a'), (15000000, 'b')]:
        edge = 1
        while True:
            t = Fraction((2 * edge - 1) * NS, 2 * hz)
            if t > actions[-1][0]:
                break
            events.setdefault(t, set()).add(clock)
            edge += 1
    timeline = iter(sorted(events.items()))
    pending = next(timeline, None)
    count_a = sampled_by_b = drive = 0
    for when, change in actions:
        while pending and pending[0] <= when:
            clocks = pending[1]
            old = count_a
            if 'a' in clocks and drive & 1:
                count_a = (count_a + 1) & 255
            if 'b' in clocks:
                sampled_by_b = old
            pending = next(timeline, None)
        if change is not None:
            drive = change
        yield f't{when}', when, change, (sampled_by_b << 8) | count_a, 0xffff if drive & 2 else 0xff00


def tang_lut(init):
    for step in range(16):
        pads = step ^ (step >> 1)
        yield f'pads_{pads:02d}', step*7, pads, (init >> pads) & 1, 1


def write_vectors(path, rows):
    data = list(rows)
    with path.open('w', newline='') as stream:
        w = csv.writer(stream, lineterminator='\n')
        w.writerow(['label', 'time_ns', 'drive', 'outputs', 'enable'])
        for label, when, *values in data:
            w.writerow([label, when, *(hex(v) if v is not None else '' for v in values)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mandelbrot', required=True, type=Path, help='Mandelbrot-Explorer Git checkout')
    args = parser.parse_args()
    for name, rows in [('tang-blink', blink()), ('spartan-chaser', chaser()),
                       ('mandelbrot-palettes', palettes(args.mandelbrot)), ('dual-clock', dual())]:
        write_vectors(CASES / name / 'vectors.csv', rows)
    # Source LUT4 and the four-bit change requested by the holdout campaign.
    write_vectors(CASES / 'tang-lut/vectors.csv', tang_lut(0x6996 ^ 0x8421))
    write_vectors(CASES / 'tang-lut/baseline.csv', tang_lut(0x6996))


if __name__ == '__main__':
    main()
