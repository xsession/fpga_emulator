#!/usr/bin/env python3
"""Reference model and vector generator for hdl/family_probe.v.

The model is written from the design description, independently of every
importer. `--write` regenerates vectors.csv for each family case from its
clock frequency.
"""
import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NS = 10**9
CASES = ('ice40-probe', 'ecp5-probe', 'artix7-probe', 'arria10-probe', 'spartan6-probe',
         'artix7-routed', 'spartan7-routed')
RAM_CASES = ('ice40-ram', 'artix7-regfile')


class Probe:
    def __init__(self):
        self.count, self.chase, self.rst_n, self.sel = 0, 1, 1, 0

    def edge(self):
        if not self.rst_n:
            self.count, self.chase = 0, 1
            return
        if self.count & 3 == 3:
            self.chase = ((self.chase << 1) | (self.chase >> 4)) & 31
        self.count = (self.count + 1) & 255

    def pins(self):
        led = (self.chase, self.count & 31, self.count >> 3, ~self.chase & 31)[self.sel]
        parity = (bin(self.count).count('1') + self.sel) & 1
        return led | parity << 5


def edges_by(ns, hz):
    return (ns * hz + NS // 2) // NS


def first_ns_of_edge(edge, hz):
    return ((2 * edge - 1) * NS + 2 * hz - 1) // (2 * hz)


def vectors(hz):
    """Yield (label, time_ns, drive, outputs, enable). Drive bit 0 is rst_n, bits 1-2 are sel."""
    model, done = Probe(), 0

    def at(ns):
        nonlocal done
        target = edges_by(ns, hz)
        for _ in range(target - done):
            model.edge()
        done = target

    def drive(label, ns, rst_n, sel):
        at(ns)
        model.rst_n, model.sel = rst_n, sel
        return label, ns, rst_n | sel << 1, model.pins(), 63

    def sample(label, ns):
        at(ns)
        return label, ns, None, model.pins(), 63

    yield drive('power_up', 0, 1, 0)
    for edge in (1, 2, 3, 4, 5, 8, 9, 16, 17, 20):
        t = first_ns_of_edge(edge, hz)
        yield sample(f'before_edge_{edge}', t - 1)
        yield sample(f'after_edge_{edge}', t)
    t = first_ns_of_edge(21, hz)
    for index, sel in enumerate((1, 2, 3, 0)):
        yield drive(f'select_{sel}', t + 2 * index + 1, 1, sel)
    for index, edge in enumerate((37, 64, 129, 255, 256, 257, 300)):
        t = first_ns_of_edge(edge, hz)
        yield drive(f'run_{edge}_sel', t - 2, 1, (index + 1) & 3)
        yield sample(f'run_{edge}_before', t - 1)
        yield sample(f'run_{edge}_after', t)
    t = first_ns_of_edge(310, hz)
    yield drive('reset_asserted', t + 3, 0, 1)
    yield sample('reset_not_yet', first_ns_of_edge(311, hz) - 1)
    yield sample('reset_taken', first_ns_of_edge(311, hz))
    yield sample('reset_held', first_ns_of_edge(315, hz))
    t = first_ns_of_edge(316, hz)
    yield drive('reset_released', t + 3, 1, 1)
    for edge in (317, 318, 321, 325, 400):
        yield sample(f'restart_{edge}', first_ns_of_edge(edge, hz))
    for index, sel in enumerate((2, 3, 0)):
        yield drive(f'final_select_{sel}', first_ns_of_edge(400, hz) + index + 1, 1, sel)


def ram_vectors(hz):
    """Vectors for hdl/family_ram.v. Drive bits 0-7 are addr, bit 8 is we, bits 9-12 are din."""
    memory = [(7 * i) & 15 for i in range(256)]
    state = dict(addr=0, we=0, din=0, dout=0, done=0)

    def at(ns):
        for _ in range(edges_by(ns, hz) - state['done']):
            old = memory[state['addr']]
            if state['we']:
                memory[state['addr']] = state['din']
            state['dout'] = old
        state['done'] = edges_by(ns, hz)

    def step(label, edge, addr, we=0, din=0):
        """Set the inputs ahead of `edge`, then look just before and just after it."""
        t = first_ns_of_edge(edge, hz)
        at(t - 3)
        state.update(addr=addr, we=we, din=din)
        yield f'{label}_setup', t - 3, addr | we << 8 | din << 9, None, None
        at(t - 1)
        yield f'{label}_before', t - 1, None, state['dout'], 15
        at(t)
        yield f'{label}_after', t, None, state['dout'], 15

    edge = 2
    for addr in (0, 1, 2, 3, 15, 16, 37, 128, 200, 255):
        yield from step(f'read_{addr}', edge, addr)
        edge += 1
    for addr, din in ((5, 0xa), (5, 0x5), (255, 0x0), (0, 0xf), (129, 0x6)):
        yield from step(f'write_{addr}_{din:x}', edge, addr, 1, din)
        yield from step(f'readback_{addr}_{din:x}', edge + 1, addr)
        edge += 2
    for addr in (4, 5, 6, 0, 129, 130, 255, 254):
        yield from step(f'final_{addr}', edge, addr)
        edge += 1


def write(case, generator=vectors):
    hz = json.loads((case / 'case.json').read_text())['clock_hz'][0]
    with (case / 'vectors.csv').open('w', newline='') as stream:
        out = csv.writer(stream, lineterminator='\n')
        out.writerow(['label', 'time_ns', 'drive', 'outputs', 'enable'])
        for label, ns, pins, value, enable in generator(hz):
            out.writerow([label, ns, '' if pins is None else hex(pins), '' if value is None else hex(value),
                          '' if enable is None else hex(enable)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write', action='store_true', help='rewrite vectors.csv in the family cases')
    args = parser.parse_args()
    for names, generator in ((CASES, vectors), (RAM_CASES, ram_vectors)):
        for name in names:
            case = ROOT / 'cases' / name
            if not (case / 'case.json').is_file():
                continue
            if args.write:
                write(case, generator)
            hz = json.loads((case / 'case.json').read_text())['clock_hz'][0]
            print(name, sum(1 for _ in generator(hz)), 'vectors')


if __name__ == '__main__':
    main()
