#!/usr/bin/env python3
"""Regenerate the deterministic external SRAM contents and directed board stimulus."""
import argparse
from pathlib import Path

CASE = Path(__file__).resolve().parents[1] / 'cases' / 'mandelbrot-video'
WIDTH, HEIGHT = 800, 600
LINE, LINES = 1056, 628
FRAME = LINE * LINES
ARM_NS, PERIOD_NS, SAMPLES = FRAME * 25, 25, FRAME
BANK, CURSOR, FIFO = 2 << 28, 3 << 28, 1 << 28
BUS, REGISTER = 1 << 30, 2 << 30


def framebuffer():
    # Q24 integer reference image. It is an initial board stimulus and is
    # independent of the FPGA multiplier/FIFO that generated pixels in hardware.
    q = 1 << 24
    data = bytearray(1 << 19)
    for y in range(HEIGHT):
        ci = ((2*y - HEIGHT) * 3*q) // (2*WIDTH)
        for x in range(WIDTH):
            cr = -2*q + (3*q*x) // WIDTH
            zr = zi = 0
            for iteration in range(1, 256):
                r2, i2 = zr*zr, zi*zi
                if r2+i2 >= 4*q*q:
                    data[y*WIDTH+x] = iteration-1
                    break
                zi = ((2*zr*zi) >> 24) + ci
                zr = ((r2-i2) >> 24) + cr
    return data


def write_hex(path, data):
    with path.open('w', newline='\n') as stream:
        for i in range(0, len(data), 32):
            stream.write(data[i:i+32].hex(' ') + '\n')


def stimulus():
    # Drives occur after the selected number of clock edges. Clock A is 200 MHz.
    events = {}
    def put(edge, label, value):
        if edge in events:
            raise ValueError(f'Two stimuli at edge {edge}')
        events[edge] = (label, value)

    # Power up with the original RAM address initially unspecified. The
    # comparison starts after the controller has loaded its first address.
    put(5, 'read_x1', BUS)
    put(6, 'fifo_ack_pending', FIFO | BUS | (12<<18) | (1<<8) | 0xa5)
    put(10, 'fifo_on_read_boundary', FIFO | BUS | (12<<18) | (1<<8) | 0xa5)
    put(11, 'fifo_read_enable', FIFO | REGISTER | (12<<18) | (1<<8) | 0xa5)
    put(12, 'fifo_latched', BUS)
    for edge, label in [(15,'write_setup'),(16,'write_pulse'),(17,'write_second'),
                        (18,'write_hold'),(19,'write_release'),(20,'read_resume')]:
        put(edge, label, BUS)
    put(23,'captured_read_data',REGISTER)
    put(25,'first_color',0)

    # Switch all banks during live reads, including the upstream fallback.
    for i, bank in enumerate([*range(13), 13, 16, 255]):
        start = 32 + 11*i
        put(start,f'bank_{bank}_setup',BANK | bank)
        put(start+3,f'bank_{bank}_rgb',0)

    # Read the byte written at (12,1), check both sides of the read strobe,
    # check active/blank transitions and both crosshair axes.
    p = LINE + 12
    for phase in range(5):
        put(5*p+phase,f'writeback_phase_{phase}',BUS)
    put(5*p+5,'writeback_address',REGISTER)
    put(5*p+6,'writeback_color',0)
    for i, p in enumerate([798,799,800,839,840,966,967,968,1055,1056,
                           LINE*599+799, LINE*600, LINE*601, LINE*605]):
        put(5*p+4,f'timing_{i}',0)
    put(800*5+2,'horizontal_blank_bus',BUS)
    put(800*5+3,'horizontal_blank_clear',REGISTER)
    put(5*1080,'select_frame_palette',BANK | 3)
    put(5*1081,'place_cursor',CURSOR | (257<<11) | 576)
    put(5*1082,'frame_configured',0)
    for i,p in enumerate([LINE*257+575,LINE*257+576,LINE*257+577,
                          LINE*258+576,LINE*258+577]):
        put(5*p+5,f'cursor_{i}',0)
    put(FRAME*5,'arm_frame',0)
    put(FRAME*10,'frame_finished',0)
    return sorted((n,label,d) for n,(label,d) in events.items())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=CASE / 'frame.hex')
    args = parser.parse_args()
    write_hex(args.out, framebuffer())


if __name__ == '__main__':
    main()
