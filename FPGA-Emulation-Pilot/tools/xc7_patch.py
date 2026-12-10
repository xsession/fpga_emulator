#!/usr/bin/env python3
"""Make a small 7-series test image from the Project X-Ray database alone.

No vendor tool is involved: the script places one slice, finds routes through the
interconnect with a breadth-first search and sets the database bits of the features
it needs. The result exercises the reader in xilinx/xray.py end to end on parts for
which no vendor-made image is at hand. It shares the database with the reader, so it
cannot show that the database or the slice model match silicon, and the file has no
checksums: do not load it into a device.

The design, on five pads:  y = a ^ b;  q <= rst ? 0 : q ^ en  on the rising clock edge.
"""
import argparse
from collections import deque
import json
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xilinx import xray                                   # noqa: E402

IN = ('LVCMOS12_LVCMOS15_LVCMOS18_LVCMOS25_LVCMOS33_LVDS_25_LVTTL_SSTL135_SSTL15_TMDS_33.IN_ONLY',
      'LVCMOS25_LVCMOS33_LVTTL.IN', 'PULLTYPE.NONE')
OUT = ('LVCMOS12_LVCMOS15_LVCMOS18_LVCMOS25_LVCMOS33_LVTTL_SSTL135_SSTL15.SLEW.SLOW',
       'LVCMOS33_LVTTL.DRIVE.I12_I16', 'PULLTYPE.NONE')
PORTS = (('clk', 'in'), ('a', 'in'), ('b', 'in'), ('en', 'in'), ('rst', 'in'), ('y', 'out'), ('q', 'out'))
REACH = 8                                                 # tiles around the design the router may use


class Patch:
    def __init__(self, part):
        base = Path(xray.os.environ['XRAY_DB'])
        family = next(f for f in ('artix7', 'spartan7') if (base / f / part / 'part.json').is_file())
        self.root = base / family
        self.part = json.loads((self.root / part / 'part.json').read_text())
        fabric = xray.FAMILIES[self.part['idcode'] & 0x0fffffff][1]
        self.db = xray.Database(family, fabric)
        self.net = xray.Netlist(self.db, {})
        self.pins = [line.split(',') for line in (self.root / part / 'package_pins.csv').read_text().splitlines()[1:]]
        self.active, self.owner, self.forward = {}, {}, {}

    def set(self, tile, feature):
        if feature not in self.db.bits(self.db.grid[tile]['type']):
            raise ValueError(f'No feature {feature} for {tile}')
        self.active.setdefault(tile, set()).add(feature)

    def moves(self, tile_type):
        """Wire -> [(next wire, feature or None)] for programmable and fixed connections."""
        if tile_type not in self.forward:
            table, wires = {}, self.db.tile_type(tile_type)['wires']
            for feature in self.db.bits(tile_type):
                parts = feature.split('.')
                if len(parts) == 2 and parts[0] in wires and parts[1] in wires:
                    table.setdefault(parts[1], []).append((parts[0], feature))
            for destination, source in self.net.fixed_pips(tile_type)[0].items():
                table.setdefault(source, []).append((destination, None))
            self.forward[tile_type] = table
        return self.forward[tile_type]

    def route(self, name, source, target, box):
        """Join target to the net that starts at source; both are (tile, wire)."""
        start, goal = self.net.node(*source), self.net.node(*target)
        self.owner.setdefault(start, name)
        queue = deque(node for node, net in self.owner.items() if net == name)
        came = {node: None for node in queue}
        while queue:
            node = queue.popleft()
            if node == goal:
                break
            for tile, wire in self.net.members[node]:
                entry = self.db.grid[tile]
                if not (box[0] <= entry['grid_x'] <= box[1] and box[2] <= entry['grid_y'] <= box[3]):
                    continue
                for following, feature in self.moves(entry['type']).get(wire, ()):
                    reached = self.net.node(tile, following)
                    if reached not in came and self.owner.get(reached, name) == name:
                        came[reached] = (node, tile, feature)
                        queue.append(reached)
        if goal not in came:
            raise ValueError(f'No route for {name} to {target[0]}/{target[1]}')
        node = goal
        while came[node]:
            self.owner[node] = name
            node, tile, feature = came[node]
            if feature:
                self.set(tile, feature)

    def image(self):
        order = xray.frame_order(self.part)
        frames = {address: [0] * xray.WORDS for address in order if address is not None}
        for tile, names in self.active.items():
            entry = self.db.grid[tile]
            block, table = entry['bits']['CLB_IO_CLK'], self.db.bits(entry['type'])
            base = int(block['baseaddr'], 16)
            for name in names:
                for frame, bit, wanted in table[name]:
                    if wanted:
                        frames[base + frame][block['offset'] + bit // 32] |= 1 << bit % 32
        data = []
        for address in order:
            data += frames[address] if address is not None else [0] * xray.WORDS
        data += [0] * xray.WORDS
        words = [0xffffffff] * 8 + [0xaa995566, 0x20000000, 0x30018001, self.part['idcode'], 0x30002001, 0,
                                    0x30008001, 1, 0x30004000, 0x50000000 | len(data)] + data
        words += [0x30008001, 13, 0x20000000, 0x20000000]
        return struct.pack(f'>{len(words)}I', *words)


def make(part, side='L'):
    patch = Patch(part)
    db, net = patch.db, patch.net
    # Pads: the first free two-pad tiles on one side that sit next to each other.
    pads = sorted((db.grid[tile]['grid_y'], int(site.split('Y')[-1]), ball, site, tile)
                  for ball, _, site, tile, _ in patch.pins if db.grid[tile]['type'] == f'{side}IOB33')
    middle = len(pads) // 2
    chosen = pads[middle:middle + len(PORTS)]
    home_x, home_y = db.grid[chosen[0][4]]['grid_x'], chosen[0][0]
    clb = min((name for name, e in db.grid.items() if e['type'] in ('CLBLL_L', 'CLBLL_R', 'CLBLM_L', 'CLBLM_R')),
              key=lambda name: (abs(db.grid[name]['grid_x'] - home_x) + abs(db.grid[name]['grid_y'] - home_y), name))
    xs = [db.grid[clb]['grid_x'], home_x]
    ys = [db.grid[clb]['grid_y']] + [row for row, *_ in chosen]
    box = (min(xs) - REACH, max(xs) + REACH, min(ys) - REACH, max(ys) + REACH)
    site = next(s for s in db.tile_type(db.grid[clb]['type'])['sites'] if s['type'] == 'SLICEL')
    x = int(xray.SITE_NAME.search(site['name'])[1])
    prefix = f'SLICEL_X{x}'

    def slice_pin(pin):
        return clb, net.pin_wire(clb, 'SLICE', x, 0, pin)

    sources, sinks, constraints = {}, {}, []
    for (name, direction), (_, _, ball, pad_site, tile) in zip(PORTS, chosen):
        entry = db.grid[tile]
        ioi = net.at[(entry['grid_x'] + (1 if side == 'L' else -1), entry['grid_y'])]
        sites = sorted(entry['sites'], key=lambda s: int(xray.SITE_NAME.search(s)[2]))
        below = sites.index(pad_site)
        top = len(sites) - 1 - below
        constraints.append(f'set_property PACKAGE_PIN {ball} [get_ports {name}]')
        if direction == 'in':
            for feature in IN:
                patch.set(tile, f'IOB_Y{top}.{feature}')
            patch.set(ioi, f'ILOGIC_Y{top}.ZINV_D')
            sources[name] = (ioi, net.pin_wire(ioi, 'ILOGIC', 0, below, 'O'))
        else:
            for feature in OUT:
                patch.set(tile, f'IOB_Y{top}.{feature}')
            for feature in ('OMUX.D1', 'OQUSED', 'OSERDES.DATA_RATE_TQ.BUF'):
                patch.set(ioi, f'OLOGIC_Y{top}.{feature}')
            sinks[name] = (ioi, net.pin_wire(ioi, 'OLOGIC', 0, below, 'D1'))

    # LUT A: y = A1 ^ A2.  LUT B: next q = B1 ^ B2 with q on B1 and en on B2.
    # Unused LUT pins read high or low depending on routing, so the table repeats.
    for letter in 'AB':
        for index in range(64):
            if (index ^ index >> 1) & 1:
                patch.set(clb, f'{prefix}.{letter}LUT.INIT[{index:02d}]')
    for feature in ('BFFMUX.O6', 'BFF.ZINI', 'BFF.ZRST', 'FFSYNC', 'SRUSEDMUX'):
        patch.set(clb, f'{prefix}.{feature}')
    patch.route('clk', sources['clk'], slice_pin('CLK'), box)
    patch.route('a', sources['a'], slice_pin('A1'), box)
    patch.route('b', sources['b'], slice_pin('A2'), box)
    patch.route('en', sources['en'], slice_pin('B2'), box)
    patch.route('rst', sources['rst'], slice_pin('SR'), box)
    patch.route('y', slice_pin('A'), sinks['y'], box)
    patch.route('q', slice_pin('BQ'), slice_pin('B1'), box)
    patch.route('q', slice_pin('BQ'), sinks['q'], box)
    return patch.image(), '\n'.join(constraints) + '\n', dict(slice=f'{clb} {prefix}', features=sum(map(len, patch.active.values())))


def vectors():
    """(label, time_ns, drive, outputs) for a 100 MHz clock; drive bits are a, b, en, rst; outputs y, q."""
    q, edges, drive = 0, 0, 0
    plan = [('power_up', 0, 0b0000), ('a_high', 1, 0b0001), ('both_high', 2, 0b0011), ('b_high', 3, 0b0010),
            ('enable', 12, 0b0100), ('hold', 42, 0b0001), ('enable_again', 62, 0b0111), ('reset', 71, 0b1100),
            ('release', 92, 0b0100), ('stop', 122, 0b0010)]
    samples = sorted(plan + [(f'{when}_edge_{n}', 5 + 10 * (n - 1) - (when == 'before'), None)
                             for n in range(1, 15) for when in ('before', 'after')], key=lambda row: row[1])
    for label, ns, value in samples:
        while 5 + 10 * edges <= ns:                       # rising edges at 5, 15, 25 ... ns
            q = 0 if drive & 8 else q ^ (drive >> 2 & 1)
            edges += 1
        if value is not None:
            drive = value
        yield label, ns, value, ((drive ^ drive >> 1) & 1) | q << 1


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('part', help='for example xc7s50csga324-1')
    parser.add_argument('image', type=Path)
    parser.add_argument('constraints', type=Path)
    parser.add_argument('--side', choices='LR', default='L')
    parser.add_argument('--vectors', type=Path, help='also write the pin expectations of the design')
    parser.add_argument('--gzip', action='store_true', help='pack the image')
    args = parser.parse_args()
    image, constraints, summary = make(args.part, args.side)
    if args.gzip:
        import gzip
        image = gzip.compress(image, mtime=0)
    args.image.write_bytes(image)
    if args.vectors:
        rows = ['label,time_ns,drive,outputs,enable'] + [
            f"{label},{ns},{'' if drive is None else hex(drive)},{hex(out)},0x3" for label, ns, drive, out in vectors()]
        args.vectors.write_text('\n'.join(rows) + '\n')
    args.constraints.write_text(constraints)
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
