#!/usr/bin/env python3
"""Replay unmodified upstream VHDL in GHDL to rebuild both video expectations."""
import argparse
import csv
import gzip
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from video_fixture import CASE, ARM_NS, PERIOD_NS, SAMPLES, stimulus


def generate(ghdl, work, destination):
    source = CASE / 'upstream'
    command = [[ghdl, '-a', '--std=08', *sorted(source.glob('colormap_*.vhd')),
                source/'VgaSram.vhd', Path(__file__).with_name('video_reference.vhd').resolve()],
               [ghdl, '-r', '--std=08', 'video_reference', '--asserts=enable', '--ieee-asserts=disable']]
    events = stimulus()
    (work/'drives.txt').write_text(''.join(f'{edge} {value:08x}\n' for edge, _, value in events))
    shutil.copyfile(CASE/'frame.hex', work/'frame.hex')
    for args in command:
        subprocess.run(args,cwd=work,check=True)
    records = (work/'pins.txt').read_text().splitlines()
    if len(records) != len(events):
        raise ValueError('GHDL did not complete all directed samples')
    with (destination/'vectors.csv').open('w',newline='') as stream:
        writer=csv.writer(stream, lineterminator='\n')
        writer.writerow(['label','time_ns','drive','outputs','enable'])
        for (edge,label,drive),line in zip(events,records):
            timestamp, value, mask = line.split()
            if int(timestamp) != edge:
                raise ValueError(f'Unexpected GHDL sample at edge {timestamp}')
            writer.writerow([label,5*edge,hex(drive),hex(int(value,16)),hex(int(mask,16))])
    first=ARM_NS+PERIOD_NS
    pixels=0
    with (work/'frame.txt').open() as raw, (destination/'frame.golden.gz').open('wb') as out:
        with gzip.GzipFile(filename='',fileobj=out,mode='wb',mtime=0) as gz:
            gz.write(struct.pack('<8sQQQ',b'FPGAPIN1',first,PERIOD_NS,SAMPLES))
            for line in raw:
                gz.write(struct.pack('<II',int(line,16),0x3fff))
                pixels+=1
    if pixels!=SAMPLES:
        raise ValueError(f'Expected {SAMPLES} raster samples, got {pixels}')
    return dict(arm_ns=ARM_NS, period_ns=PERIOD_NS, count=SAMPLES, golden_gzip='frame.golden.gz')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ghdl',default='ghdl')
    parser.add_argument('--out',type=Path,default=CASE)
    args=parser.parse_args()
    args.out.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory() as work:
        print(json.dumps(generate(args.ghdl,Path(work),args.out),indent=2))


if __name__ == '__main__':
    main()
