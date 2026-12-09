#!/usr/bin/env python3
"""Export an 800 x 600 RGB image from one complete Renode SVGA pin trace."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import struct
import sys
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import TRACE_HEADER, TRACE_WORD
from video_fixture import WIDTH, HEIGHT, LINE, LINES, PERIOD_NS


def decode_frame(data):
    count = LINE * LINES
    if len(data) != TRACE_HEADER.size + count * TRACE_WORD.size:
        raise ValueError(f'Expected exactly {count} pin samples')
    magic, first_ns, period, samples = TRACE_HEADER.unpack_from(data)
    if (magic, period, samples) != (b'FPGAPIN1', PERIOD_NS, count):
        raise ValueError('Expected one complete 40 MHz SVGA frame')
    words = []
    for i, (value, mask) in enumerate(TRACE_WORD.iter_unpack(memoryview(data)[TRACE_HEADER.size:])):
        if mask & 0x3fff != 0x3fff:
            raise ValueError(f'Unknown VGA output at sample {i}')
        words.append(value)
    # VSYNC deasserts at x=0 on the first line of the 23-line back porch.
    rising = [i for i in range(count) if (words[i] & 0x2000) and not (words[i-1] & 0x2000)]
    if len(rising) != 1:
        raise ValueError(f'Expected one VSYNC rising edge per frame, found {len(rising)}')
    origin = (rising[0] + 23 * LINE) % count
    pixels = bytearray()
    colors = set()
    for y in range(LINES):
        for x in range(LINE):
            i = (origin + y * LINE + x) % count
            word = words[i]
            hs, vs = not (840 <= x < 968), not (601 <= y < 605)
            if bool(word & 0x1000) != hs or bool(word & 0x2000) != vs:
                raise ValueError(f'Sync timing differs at sample {i}, raster ({x}, {y})')
            if x < WIDTH and y < HEIGHT:
                color = word & 0xfff
                colors.add(color)
                pixels.extend((((color >> 8) & 15)*17, ((color >> 4) & 15)*17, (color & 15)*17))
    report = dict(width=WIDTH, height=HEIGHT, visible_pixels=WIDTH*HEIGHT, distinct_rgb444=len(colors),
                  first_sample_ns=first_ns, period_ns=period, active_origin_sample=origin,
                  trace_sha256=hashlib.sha256(data).hexdigest(),
                  rgb888_sha256=hashlib.sha256(pixels).hexdigest())
    return pixels, report


def encode_png(pixels):
    def chunk(tag, body):
        return struct.pack('>I', len(body)) + tag + body + struct.pack('>I', zlib.crc32(tag + body))
    rows = bytearray()
    for offset in range(0, len(pixels), WIDTH*3):
        rows.append(0)  # PNG filter type 0
        rows.extend(pixels[offset:offset+WIDTH*3])
    layout = struct.pack('>IIBBBBB', WIDTH, HEIGHT, 8, 2, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', layout) +
            chunk(b'IDAT', zlib.compress(rows, 9)) + chunk(b'IEND', b''))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace', type=Path)
    parser.add_argument('png', type=Path)
    args = parser.parse_args()
    opener = gzip.open if args.trace.suffix == '.gz' else open
    with opener(args.trace, 'rb') as stream:
        raw = stream.read(TRACE_HEADER.size + LINE*LINES*TRACE_WORD.size + 1)
    pixels, report = decode_frame(raw)
    args.png.write_bytes(encode_png(pixels))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
