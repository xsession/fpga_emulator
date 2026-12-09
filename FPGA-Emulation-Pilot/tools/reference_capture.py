#!/usr/bin/env python3
"""Build the pin sweep expectation from the bus schedule and original VHDL palette tables."""
import argparse
import csv
import gzip
from pathlib import Path
import re
import struct

CASES = Path(__file__).resolve().parents[1] / 'cases'
SLOTS = 16 * 256 * 4
PERIOD_NS = 5
# Physical register encodings for the five bus phases. Transition timing and
# the read/write/idle behavior below follow the original VgaSram protocol.
READ = (3, 8, 10, 6, 5)
WRITE = (9, 11, 4, 6, 5)
IDLE = (0, 2, 1, 6, 5)
ORDER = (READ, WRITE, READ, IDLE)


def vhdl_palettes(source):
    selection = (source / 'VgaSram.vhd').read_text()
    names = {int(bank): name for name, bank in re.findall(
        r'else rgb_(\w+)\s+when current_colormap = (\d+)', selection)}
    fallback = re.search(r'else rgb_(\w+);', selection).group(1)
    if sorted(names) != list(range(13)) or fallback != names[0]:
        raise ValueError('Unexpected upstream palette selection')
    palettes = []
    for bank in sorted(names):
        rom = (source / f'colormap_{names[bank]}.vhd').read_text()
        table = re.search(r'constant\s+colormap\s*:[^=]+:=\s*\((.*?)\);', rom, re.I | re.S)
        values = [int(w, 16) for w in re.findall(r'x"([0-9a-f]{3})"', table[1], re.I)]
        if len(values) != 256:
            raise ValueError(f'Unexpected palette depth in {names[bank]}')
        palettes.append(values)
    return palettes


def sample(edge, address, rgb):
    slot, phase = divmod(edge, 5)
    sequence = ORDER[slot % 4]
    state = sequence[phase]
    following = sequence[phase + 1] if phase < 4 else ORDER[(slot + 1) % 4][0]
    known = (sequence == READ and phase <= 2) or (sequence == WRITE and 1 <= phase <= 3)
    return (following << 28 | state << 24 | int(phase == 2) << 23 | int(known) << 22
            | address << 12 | rgb)


def reference(palettes):
    address = 0
    yield sample(0, address, 0)
    for edge in range(1, SLOTS * 5 + 1):
        # All BRAMs sample the old address. The bank mux changes immediately
        # when the test fixture advances, including at the bank wrap.
        bank = (edge // 5 // 1024) % 16
        rgb = palettes[bank if bank < 13 else 0][address]
        previous_slot, previous_phase = divmod(edge - 1, 5)
        if previous_phase == 2:
            kind = previous_slot % 4
            byte = (previous_slot // 4) % 256
            if kind == 0:
                address = byte ^ 0x96
            elif kind == 2:
                address = 255 - (byte ^ 0x96)
            else:
                address = 0
        yield sample(edge, address, rgb)


def generate(destination):
    destination.mkdir(parents=True, exist_ok=True)
    values = reference(vhdl_palettes(CASES / 'mandelbrot-video/upstream'))
    labels = {0:'startup', 2:'read_enable', 3:'read_latched', 4:'clocked_color',
              8:'write_cleared', 13:'complement_latched', 18:'idle_cleared',
              5120:'bank_switch', 66560:'rainbow_fallback', SLOTS*5:'wrapped'}
    mask = 0xffffffff
    with (destination / 'sweep.golden.gz').open('wb') as raw, \
            gzip.GzipFile(filename='', fileobj=raw, mode='wb', mtime=0) as trace, \
            (destination / 'vectors.csv').open('w', newline='') as vectors:
        trace.write(struct.pack('<8sQQQ', b'FPGAPIN1', PERIOD_NS, PERIOD_NS, SLOTS*5))
        writer = csv.writer(vectors, lineterminator='\n')
        writer.writerow(['label', 'time_ns', 'drive', 'outputs', 'enable'])
        for edge, value in enumerate(values):
            if edge:
                trace.write(struct.pack('<II', value, mask))
            if edge in labels:
                writer.writerow([labels[edge], edge*PERIOD_NS, '', hex(value), hex(mask)])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=CASES / 'mandelbrot-capture')
    generate(parser.parse_args().out)
