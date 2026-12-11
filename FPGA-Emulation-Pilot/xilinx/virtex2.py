"""Virtex-II and Virtex-II Pro configuration images through the Project Combine database.

The database (databases/virtex2.txt of prjcombine) has the same text form as the Spartan-6
one, so the text reader of xilinx/spartan6.py is used again. What differs is the frame
layout of the image, the tile grid with its PowerPC and transceiver holes, the long lines
that several tiles can drive, and the slice (two 4-input LUTs with their carry and wide
multiplexers).
"""
import gzip
import hashlib
import os
import re
import struct
from pathlib import Path

from xilinx import spartan6
from xilinx.spartan6 import Unsupported, bit_list, inverted, read_constraints

FRONTEND = 'virtex2-combine'
MODULE = 'v2_design'
SYNC = b'\xaa\x99\x55\x66'
MAIN_FRAMES, ROW_BITS, EDGE_FRAMES, MEMORY_FRAMES = 22, 80, 4, 64
OPPOSITE = {'W': 'E', 'E': 'W', 'S': 'N', 'N': 'S'}
STEP = {'E': (1, 0), 'W': (-1, 0), 'N': (0, 1), 'S': (0, -1)}
HIGH, LOW = "1'b1", "1'b0"


# --- database ----------------------------------------------------------------------
class TileClass(spartan6.TileClass):
    def __init__(self, slot, block):
        super().__init__(slot, block)
        self.inverters = {}
        for box in block.find('switchbox'):
            for line in box.lines:
                words = line.split()
                if words[0] == 'proginv':
                    self.inverters[words[1]] = (words[3], bit_list(line.split('@', 1)[1]))


class Database:
    def __init__(self, path=None, name='virtex2.txt'):
        path = Path(path or os.environ.get('PRJCOMBINE', ''))
        if path.is_dir():
            path = path / name
        if not path.is_file():
            raise Unsupported(f'Set PRJCOMBINE to the directory with the Project Combine file databases/{name}')
        data = path.read_bytes()
        self.sha256, self.text = hashlib.sha256(data).hexdigest(), data.decode()
        root = spartan6.parse_text(self.text)
        self.chips = {b.head.split()[1]: b for b in root.find('chip ')}
        self.bonds = {b.head.split()[1]: b for b in root.find('bond ')}
        self.devices = {b.head.split()[1]: b for b in root.find('device ')}
        interconnect = root.one('intdb')
        self.wires = {}
        for line in interconnect.lines:
            if line.startswith('wire '):
                name, _, kind = line[5:].partition(': ')
                self.wires[name] = kind
        self.classes = {}
        for slot in interconnect.find('tile_slot '):
            for block in slot.find('tile_class '):
                tile = TileClass(slot.head.split()[1], block)
                self.classes[tile.name] = tile
        self.connectors = {}
        for slot in interconnect.find('connector_slot '):
            for block in slot.find('connector_class '):
                self.connectors[block.head.split()[1]] = {
                    line.split()[1]: (line.split()[0], line.split()[3]) for line in block.lines}

    device = spartan6.Database.device


# --- configuration stream ----------------------------------------------------------
def configuration(raw):
    """Identification code and the frame writes of a Virtex-II image: [(address, words or None)].

    A write of None repeats the frame written last (the compressed form of the vendor tools)."""
    if raw[:2] == b'\x1f\x8b':
        raw = gzip.decompress(raw)
    start = raw.find(SYNC)
    if start < 0:
        raise Unsupported('No synchronisation word in the image')
    position, idcode, address, register, writes = start + 4, None, 0, None, []
    while position + 4 <= len(raw):
        header, = struct.unpack_from('>I', raw, position)
        position += 4
        kind = header >> 29
        if kind == 1:
            operation, register, count = header >> 27 & 3, header >> 13 & 0x1f, header & 0x7ff
        elif kind == 2:
            operation, count = header >> 27 & 3, header & 0x7ffffff
        else:
            continue
        if operation != 2:
            continue
        words = struct.unpack_from(f'>{count}I', raw, position) if position + 4 * count <= len(raw) else ()
        position += 4 * count
        if register == 14 and words:
            idcode = words[0]
        elif register == 1 and words:
            address = words[0]
        elif register == 2 and count:
            writes.append((address, words))
            position += 4                                  # the device checks every data write with one more word
        elif register == 10:
            writes.append((address, None))
        elif register == 12:
            raise Unsupported('The image is encrypted')
        elif register == 4 and words and words[0] == 13:    # the stream ends here
            break
    if idcode is None or not writes:
        raise Unsupported('The image has no identification code or no frame data')
    return idcode, writes


# --- the device grid -----------------------------------------------------------------
class Tile:
    def __init__(self, kind, cells, rects):
        self.kind, self.cells, self.rects = kind, cells, rects      # cells: name -> (x, y); rects: name -> (frame, bit)

    def place(self, wire):
        if '.' in wire:
            cell, wire = wire.split('.', 1)
            return (wire,) + self.cells[cell]
        return (wire,) + next(iter(self.cells.values()))


class Design:
    def __init__(self, db, raw):
        self.db = db
        self.idcode, writes = configuration(raw)
        self.part, chip, self.device = db.device(self.idcode)
        self.kind = next(line.split()[1] for line in chip.lines if line.startswith('kind '))
        if self.kind not in ('virtex2', 'virtex2p', 'virtex2px'):
            raise Unsupported(f'{self.part}: device kind {self.kind} is not read')
        self.columns = [[w.strip() for w in line.split('+')] for line in chip.one('columns').lines]
        self.rows = [line.strip() for line in chip.one('rows').lines]
        self.width, self.height = len(self.columns), len(self.rows)
        number = lambda text: int(re.search(r'\d+', text)[0])
        self.clock_column = next(number(line) for line in chip.lines if line.startswith('col_clk'))
        self.clock_rows = [tuple(int(n) for n in re.findall(r'Y(\d+)', line)) for line in chip.lines
                           if line.startswith('row_hclk')]       # (row of the buffers, first row, row after the last)
        self.holes, self.processors = [], []
        for line in chip.lines:
            if line.startswith('ppc '):
                x0, x1, y0, y1 = (int(n) for n in re.findall(r'\d+', line))
                self.processors.append((x0, y0))
                self.holes.append((x0, x1, y0, y1))
        self.memory = [x for x, column in enumerate(self.columns) if column[0] == 'bram']
        self.transceiver = [x for x in self.memory if any(w.startswith('gt') for w in self.columns[x])]
        deep = 9 if self.kind == 'virtex2px' else 5
        for x in self.transceiver:
            self.holes += [(x, x + 1, 0, deep), (x, x + 1, self.height - deep, self.height)]
        self.frames(writes)
        self.tiles, self.cell_tiles, self.links = [], {}, {}
        self.drivers, self.outputs, self.long = {}, {}, {}
        self.layout()
        self.connect()
        self.decode()

    def hole(self, x, y):
        return any(x0 <= x < x1 and y0 <= y < y1 for x0, x1, y0, y1 in self.holes)

    # --- frames --------------------------------------------------------------------
    def frames(self, writes):
        """Lay the written frames out in device order; a frame is kept as one number, bit 0 at the south end."""
        self.frame_bits = 32 + self.height * ROW_BITS
        words = -(-self.frame_bits // 32)
        order, self.column_frame, self.memory_frame = {}, {}, {}

        def block(kind, major, count):
            first = len(order)
            for minor in range(count):
                order[kind << 25 | major << 17 | minor << 9] = len(order)
            return first
        self.spine_frame = block(0, 0, EDGE_FRAMES)
        self.west_frame = block(0, 1, EDGE_FRAMES)
        major = 2
        for x, column in enumerate(self.columns):
            if column[0] != 'bram':
                self.column_frame[x] = block(0, major, MAIN_FRAMES)
                major += 1
        self.east_frame = block(0, major, EDGE_FRAMES)
        for major, x in enumerate(self.memory):
            self.memory_frame[x] = block(1, major, MEMORY_FRAMES)
        for major, x in enumerate(self.memory):
            self.column_frame[x] = block(2, major, MAIN_FRAMES)
        self.frame = [0] * len(order)
        last = None
        for address, data in writes:
            if address not in order:
                raise Unsupported(f'The image writes frames at {address:08x}, which {self.part} does not have')
            index = order[address]
            if data is None:
                if last is None:
                    raise Unsupported('The image repeats a frame before writing one')
                self.frame[index] = last
                continue
            if len(data) % words:
                raise Unsupported(f'A frame write of {len(data)} words does not fit frames of {words} words')
            count = len(data) // words
            for n in range(count):
                value = 0
                for i, word in enumerate(data[n * words:(n + 1) * words]):
                    if i == words - 1 and self.frame_bits % 32:
                        value |= word >> (32 - self.frame_bits % 32)
                    else:
                        value |= word << (self.frame_bits - (i + 1) * 32)
                if n == count - 1:
                    last = value                             # the last frame of a write only pushes the others in
                elif index + n < len(self.frame):
                    self.frame[index + n] = value

    def bit(self, rect, frame, bit):
        if len(rect) > 2:                                  # (first frame, first bit, height): the rows count downwards
            return self.frame[rect[0] + frame] >> (rect[1] + rect[2] - 1 - bit) & 1
        return self.frame[rect[0] + frame] >> (rect[1] + bit) & 1

    def value(self, tile, bits):
        """The bits as a number, first listed bit highest, as the database writes its patterns."""
        value = 0
        for rect, frame, bit, inverted_ in bits:
            value = value << 1 | self.bit(tile.rects[rect], frame, bit) ^ inverted_
        return value

    # Where the bits of a cell sit, as (first frame, first bit).
    def main(self, x, y):
        return self.column_frame[x], 16 + ROW_BITS * y

    def edge_h(self, x, y):
        return (self.west_frame if x == 0 else self.east_frame), 16 + ROW_BITS * y

    def edge_v(self, x, y):
        return self.column_frame[x], (4 if y == 0 else 16 + ROW_BITS * self.height)

    def spine(self, y):
        return self.spine_frame, 16 + ROW_BITS * y

    def spine_end(self, y):
        return self.spine_frame, (0 if y == 0 else 16 + ROW_BITS * self.height)

    # --- tiles ---------------------------------------------------------------------
    def add(self, kind, cells, rects):
        names = self.db.classes[kind]
        if not isinstance(cells, dict):
            cells = dict(zip(names.cells, cells))
        tile = Tile(kind, cells, dict(zip(names.rects, rects)))
        self.tiles.append(tile)
        for cell in cells.values():
            self.cell_tiles.setdefault(cell, []).append(tile)
        return tile

    def routing(self, x, y, kind):
        self.add(kind, [(x, y)], [self.main(x, y)])
        self.links[(x, y)] = {}

    def layout(self):
        east, top, pro = self.width - 1, self.height - 1, self.kind != 'virtex2'
        suffix = 'V2P' if pro else 'V2'
        for x, y, name in ((0, 0, 'SW'), (east, 0, 'SE'), (0, top, 'NW'), (east, top, 'NE')):
            self.routing(x, y, 'INT_CNR')
            self.add(f'CNR_{name}_{suffix}', [(x, y)], [self.edge_h(x, y), self.edge_v(x, y)])
        for x, column in enumerate(self.columns):
            if column[0] == 'clb':
                clock = 'io double e clock 1' in column
                for y, side in ((0, 'S'), (top, 'N')):
                    self.routing(x, y, f'INT_IOI_CLK_{side}' if clock else 'INT_IOI')
                    self.add(f'IOI_CLK_{side}' if clock else 'IOI', [(x, y)], [self.main(x, y)])
                for y in range(1, top):
                    if not self.hole(x, y):
                        self.routing(x, y, 'INT_CLB')
                        self.add('CLB', [(x, y)], [self.main(x, y)])
            elif column[0] == 'bram':
                for y in range(1, top):
                    if not self.hole(x, y):
                        self.routing(x, y, 'INT_BRAM')
                        if (y - 1) % 4 == 0:
                            self.add('BRAM', [(x, y + i) for i in range(4)],
                                     [self.main(x, y + i) for i in range(4)] + [(self.memory_frame[x], 16 + ROW_BITS * y)])
                for y in (0, top):
                    if x in self.transceiver:
                        self.routing(x, y, 'INT_GT_CLKPAD')
                    else:
                        self.routing(x, y, f'INT_DCM_{suffix}')
                        self.add(f'DCM_{suffix}', [(x, y)], [self.main(x, y), self.edge_v(x, y)])
                if x in self.transceiver:
                    deep = 8 if self.kind == 'virtex2px' else 4
                    for y in list(range(1, 1 + deep)) + list(range(top - deep, top)):
                        self.routing(x, y, 'INT_PPC')
        for x in (0, east):
            for y in range(1, top):
                self.routing(x, y, 'INT_IOI')
                self.add('IOI', [(x, y)], [self.main(x, y)])
        for x0, y0 in self.processors:
            ring = [(x0, y0 + d) for d in range(16)] + [(x0 + 9, y0 + d) for d in range(16)]
            ring += [(x0 + d, y0) for d in range(1, 9)] + [(x0 + d, y0 + 15) for d in range(1, 9)]
            for x, y in ring:
                self.routing(x, y, 'INT_PPC')
            for d in range(1, 15):
                west, far = (x0, y0 + d), (x0 + 9, y0 + d)
                self.add('PPC_TERM_E', [west, far], [self.main(*west), self.main(*far)])
                self.add('PPC_TERM_W', [far, west], [self.main(*far), self.main(*west)])
                self.links[west]['E'], self.links[far]['W'] = ('PPC_E', far), ('PPC_W', west)
            for d in range(1, 9):
                south, far = (x0 + d, y0), (x0 + d, y0 + 15)
                self.add('PPC_TERM_N', [south, far], [self.main(south[0], south[1] + 1)])
                self.add('PPC_TERM_S', [far, south], [self.main(far[0], far[1] - 1)])
                self.links[south]['N'], self.links[far]['S'] = ('PPC_N', far), ('PPC_S', south)
        for x in range(self.width):
            self.add('TERM_S', [(x, 0)], [self.edge_v(x, 0)])
            self.add('TERM_N', [(x, top)], [self.edge_v(x, top)])
            self.links[(x, 0)]['S'], self.links[(x, top)]['N'] = ('TERM_S', None), ('TERM_N', None)
        for y in range(self.height):
            self.add('TERM_W', [(0, y)], [self.edge_h(0, y)])
            self.add('TERM_E', [(east, y)], [self.edge_h(east, y)])
            self.links[(0, y)]['W'], self.links[(east, y)]['E'] = ('TERM_W', None), ('TERM_E', None)
        c = self.clock_column
        self.add('CLK_S', [(c - 1, 0), (c, 0)], [self.spine(0), self.spine_end(0)])
        self.add('CLK_N', [(c - 1, top), (c, top)], [self.spine(top), self.spine_end(top)])
        self.leaf = {}
        for middle, first, after in self.clock_rows:
            for x in range(self.width):
                index = [m for m, _, _ in self.clock_rows].index(middle)
                if middle <= self.height // 2:
                    at = index
                else:
                    at = 16 + ROW_BITS * self.height + 12 + len(self.clock_rows) - index - 1
                self.add('HCLK', [(x, middle - 1), (x, middle)], [(self.column_frame[x], at)])
            for y in range(first, after):
                self.leaf[y] = (middle - 1 if y < middle else middle, middle)
            if middle == 1:
                kind, rects = 'HROW_S', [self.spine_end(0), self.spine(0), self.spine(1), self.spine(2)]
            elif middle == top:
                kind, rects = 'HROW_N', [self.spine(top - 2), self.spine(top - 1), self.spine(top), self.spine_end(top)]
            else:
                kind, rects = 'HROW', [self.spine(middle + d) for d in (-2, -1, 0, 1)]
            self.add(kind, [(c - 1, middle), (c, middle)], rects)

    def connect(self):
        """Which cell a wire continues in on each side: the next cell with routing, holes skipped."""
        def run(cells, forward, back):
            previous = None
            for cell in cells:
                if cell not in self.links:
                    continue
                if previous is not None and back not in self.links[cell]:
                    self.links[previous][forward] = (f'PASS_{forward}', cell)
                    self.links[cell][back] = (f'PASS_{back}', previous)
                previous = cell if forward not in self.links[cell] else None
        for y in range(self.height):
            run([(x, y) for x in range(self.width)], 'E', 'W')
        for x in range(self.width):
            run([(x, y) for y in range(self.height)], 'N', 'S')

    # --- nets ----------------------------------------------------------------------
    def root(self, slot, x, y):
        """Cell that holds the driver of a clock wire shared by a region."""
        c = self.clock_column
        if slot == 'LEAF':
            return x, self.leaf[y][0]
        if slot == 'HCLK':
            return (c - 1 if x < c else c), self.leaf[y][1]
        if slot == 'GLOBAL':
            return c, self.height // 2
        if slot in ('DCM_BUS', 'DCM_CLKPAD'):
            return (c - 1 if x < c else c), y
        raise Unsupported(f'Unresolved active resource: clock region {slot} at X{x}Y{y}')

    def step(self, wire, x, y, side):
        """The same wire one cell further on a side, or None at its end."""
        link = self.links.get((x, y), {}).get(side)
        entry = self.db.connectors[link[0]].get(wire) if link else None
        if entry is None:
            return None
        return (entry[1], x, y) if entry[0] == 'reflect' else (entry[1],) + link[1]

    def key(self, wire, x, y):
        """One name for a wire: region clocks by the cell of their driver, long lines by their far end."""
        kind = self.db.wires.get(wire, '')
        if kind.startswith('regional'):
            return (wire,) + self.root(kind.split()[1], x, y)
        for _ in range(self.width + self.height):
            if not kind.startswith('multi_branch'):
                break
            further = self.step(wire, x, y, kind.split()[1])
            if further is None:
                break
            wire, x, y = further
            kind = self.db.wires.get(wire, '')
        return wire, x, y

    def decode(self):
        for tile in self.tiles:
            kind = self.db.classes[tile.kind]

            def drive(destination, source, flip=False):
                key = self.key(*tile.place(destination))
                entry = (self.key(*tile.place(source)), flip) if isinstance(source, str) else source
                if self.db.wires.get(key[0], '').startswith('multi_'):
                    self.long.setdefault(key, []).append(entry)
                else:
                    self.drivers[key] = entry
            for destination, (bits, sources) in kind.muxes.items():
                value = self.value(tile, bits)
                source = sources.get(value)
                if source != 'off':
                    drive(destination, source if source else (('?', tile, value), False))
            for destination, (source, bits) in kind.buffers.items():
                if self.value(tile, bits):
                    drive(destination, source)
            for destination, (source, bits) in kind.inverters.items():
                drive(destination, source, bool(self.value(tile, bits)))
            for destination, source in kind.fixed.items():
                if self.key(*tile.place(destination)) not in self.drivers:
                    drive(destination, source)
            for bel, (_, outputs, _) in kind.bels.items():
                for pin, wires in outputs.items():
                    for wire in wires:
                        self.outputs[self.key(*tile.place(wire))] = (tile, bel, pin)

    def source(self, wire, x, y):
        """What drives a wire: ('bel', tile, bel, pin), ('const', text) or ('open', key), and whether inverted."""
        flipped = False
        for _ in range(400):
            wire, x, y = key = self.key(wire, x, y)
            kind = self.db.wires.get(wire, '')
            if key in self.outputs:
                return ('bel',) + self.outputs[key], flipped
            if key in self.long:
                drivers = self.long[key]
                if len(drivers) > 1:
                    raise Unsupported(f'Unresolved active resource: long line {wire} at X{x}Y{y} has {len(drivers)} drivers')
                (wire, x, y), flip = drivers[0]
                flipped ^= flip
                continue
            if key in self.drivers:
                (wire, x, y), flip = self.drivers[key]
                if wire == '?':
                    raise Unsupported(f'Unresolved active resource: {key[0]} at X{key[1]}Y{key[2]} has setting {y:#x} '
                                      'the database does not list')
                flipped ^= flip
                continue
            if kind in spartan6.CONSTANT:
                return ('const', spartan6.CONSTANT[kind]), flipped
            if kind.startswith('branch'):
                further = self.step(wire, x, y, kind.split()[1])
                if further is not None:
                    wire, x, y = further
                    continue
            return ('open', key), flipped
        raise Unsupported(f'Unresolved active resource: routing loop at {wire} X{x}Y{y}')


# --- netlist -------------------------------------------------------------------------
PAD = re.compile(r'IOB_([WESN])(\d+)_(\d+)')
# The wide multiplexer of a slice joins these two (slice, output) of its own block.
WIDE = {0: ((0, 'f5'), (1, 'f5')), 2: ((2, 'f5'), (3, 'f5')), 1: ((0, 'fx'), (2, 'fx'))}
# The carry chains run through slices 0 and 1, and through 2 and 3, then into the block above.
CARRY_FROM = {1: (0, 0), 3: (2, 0), 0: (1, -1), 2: (3, -1)}


class Netlist:
    """The used part of one image, lowered to Verilog on demand from the pads inwards."""

    module = MODULE

    def __init__(self, design):
        self.design, self.db = design, design.db
        self.memo, self.names, self.lines, self.registers, self.pending = {}, {}, [], [], []
        self.inputs, self.assumed_high, self.cells = {}, set(), dict(lut=0, carry=0, ff=0)
        self.unverified = set()

    def wire(self, name):
        self.lines.append(f'wire {name};')
        return name

    def tile_at(self, cell, kinds):
        return next((t for t in self.design.cell_tiles.get(cell, ()) if t.kind in kinds), None)

    @staticmethod
    def where(tile):
        x, y = next(iter(tile.cells.values()))
        return f'{tile.kind} X{x}Y{y}'

    def attribute(self, tile, bel, name):
        bits, options = self.db.classes[tile.kind].bels[bel][2][name]
        value = self.design.value(tile, bits)
        if options is None:
            return value
        if value not in options:
            raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel}.{name} has setting {value:#x} '
                              'the database does not list')
        return options[value]

    def connected(self, tile, bel, name):
        wire = self.db.classes[tile.kind].bels[bel][0][name][0]
        return self.design.source(*tile.place(wire))[0][0] != 'open'

    def pin(self, tile, bel, name):
        wire, bits = self.db.classes[tile.kind].bels[bel][0][name]
        source, flipped = self.design.source(*tile.place(wire))
        value = self.expression(source)
        if bool(bits and self.design.value(tile, bits)) ^ flipped:
            return inverted(value)
        return value

    def expression(self, source):
        if source[0] == 'const':
            return source[1]
        if source[0] == 'open':
            self.assumed_high.add(source[1])                    # a wire nothing drives reads high
            return HIGH
        _, tile, bel, pin = source
        key = (id(tile), bel, pin)
        if key not in self.memo:
            self.memo[key] = self.output(tile, bel, pin)
        return self.memo[key]

    def output(self, tile, bel, pin):
        x, y = next(iter(tile.cells.values()))
        if bel.startswith('SLICE'):
            return self.slice_output(tile, bel, pin)
        if bel.startswith('IOI') and pin in ('I', 'CLKPAD'):
            index = int(bel[4])
            name = self.wire(f'x{x}y{y}_pad{index}')
            self.inputs[(x, y, index)] = name
            return name
        if bel.startswith('IOI') and pin in ('IQ1', 'IQ2'):
            return self.input_register(tile, bel, pin[-1])
        if bel == 'BRAM' and pin.startswith('DO'):
            port, index = pin[-1 if '[' not in pin else pin.index('[') - 1], int(pin[pin.index('[') + 1:-1])
            return f"{self.memory(tile, port)}_{'p' if pin.startswith('DOP') else 'd'}[{index}]"
        if bel.startswith('BUFGMUX'):
            select = self.pin(tile, bel, 'S')
            if select in (LOW, HIGH):
                return self.pin(tile, bel, 'I1' if select == HIGH else 'I0')
            name = self.wire(f'bufgmux_{tile.kind[-1].lower()}{bel[8:-1]}')
            self.lines.append(f"assign {name} = {select} ? {self.pin(tile, bel, 'I1')} : {self.pin(tile, bel, 'I0')};")
            return name
        raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel}.{pin}')

    # --- slices ----------------------------------------------------------------------
    def tag(self, tile, bel):
        x, y = tile.cells['CELL']
        return f'x{x}y{y}_s{bel[6]}'

    def slice_output(self, tile, bel, pin):
        if pin in ('XQ', 'YQ'):
            name = f'{self.tag(tile, bel)}_{pin.lower()}'
            self.pending.append((tile, bel, pin[0], name))
            return name
        return self.internal(tile, bel, pin.lower())

    def other(self, tile, index, up=0):
        """(tile, bel) of another slice of the block, or of the block `up` rows above."""
        if up:
            x, y = tile.cells['CELL']
            tile = self.tile_at((x, y + up), ('CLB',))
        return tile, f'SLICE[{index}]'

    def internal(self, tile, bel, what):
        key = (id(tile), bel, what)
        if key in self.names:
            return self.names[key]
        index = int(bel[6])
        for half in 'FG':
            for mode in ('RAM', 'SHIFT'):
                if self.attribute(tile, bel, f'{half}_{mode}_ENABLE'):
                    raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} uses its {half} table as '
                                      f'{"memory" if mode == "RAM" else "a shift register"}')
        name = self.names[key] = self.wire(f'{self.tag(tile, bel)}_{what}')
        choice = lambda attribute: self.attribute(tile, bel, attribute)
        own = lambda item: self.internal(tile, bel, item)
        if what in ('f', 'g'):
            init = self.design.value(tile, self.db.classes[tile.kind].bels[bel][2][what.upper()][0])
            fixed, pins = {}, []
            for position in (3, 2, 1, 0):
                # A pin the table does not depend on is written as a constant and never traced.
                if not any((init >> i & 1) != (init >> (i ^ 1 << position) & 1) for i in range(16)
                           if all((i >> p & 1) == v for p, v in fixed.items())):
                    fixed[position] = 0
                    pins.append(LOW)
                    continue
                value = self.pin(tile, bel, f'{what.upper()}{position + 1}')
                if value in (LOW, HIGH):
                    fixed[position] = int(value[-1])
                pins.append(value)
            self.lines.append(f"assign {name} = lut4(16'h{init:04x}, {{{', '.join(pins)}}});")
            self.cells['lut'] += 1
        elif what == 'f5':
            self.lines.append(f"assign {name} = {self.pin(tile, bel, 'BX')} ? {own('f')} : {own('g')};")
        elif what == 'fx':
            if index not in WIDE:
                raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} eight-input multiplexer')
            (first, a), (second, b) = WIDE[index]
            # A high select takes the slice's own side. Seen on slice 0 of a vendor image; slice 2 is its twin.
            high, low = self.internal(*self.other(tile, first), a), self.internal(*self.other(tile, second), b)
            if index == 1:
                self.unverified.add('Seven-input multiplexers (slice 1): wired as Project Combine documents them, not compared')
            self.lines.append(f"assign {name} = {self.pin(tile, bel, 'BY')} ? {high} : {low};")
        elif what == 'cin':
            if choice('CYINIT') == 'BX':
                value = self.pin(tile, bel, 'BX')
            else:
                below, up = CARRY_FROM[index]
                source = self.other(tile, below, up)
                if source[0] is None:
                    raise Unsupported(f'Unresolved active resource: {self.where(tile)} carry enters from outside the fabric')
                value = self.internal(*source, 'cyg')
            self.lines.append(f'assign {name} = {value};')
        elif what in ('cyf', 'cyg'):
            half = what[-1].upper()
            self.cells['carry'] += what == 'cyf'
            before = own('cin') if half == 'F' else own('cyf')
            select = own(what[-1]) if choice(f'CYSEL{half}') == half else HIGH
            data = choice(f'CY0{half}')
            if data.startswith('CONST'):
                data = f"1'b{data[-1]}"
            elif data == 'PROD':
                data = f"({self.pin(tile, bel, half + '1')} & {self.pin(tile, bel, half + '2')})"
            else:
                data = self.pin(tile, bel, data)
            self.lines.append(f'assign {name} = {select} ? {before} : {data};')
        elif what in ('fxor', 'gxor'):
            self.lines.append(f"assign {name} = {own(what[0])} ^ {own('cin') if what == 'fxor' else own('cyf')};")
        elif what == 'x':
            self.lines.append(f"assign {name} = {own(choice('FXMUX').lower())};")
        elif what == 'y':
            selected = choice('GYMUX')
            if selected == 'SOPOUT':
                raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} sum-of-products chain')
            self.lines.append(f'assign {name} = {own(selected.lower())};')
        elif what in ('xb', 'yb'):
            if choice(f'{what[0].upper()}BMUX') != ('FCY' if what == 'xb' else 'GCY'):
                raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} shift register output')
            self.lines.append(f"assign {name} = {own('cyf' if what == 'xb' else 'cyg')};")
        else:
            raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel}.{what.upper()}')
        return name

    def register(self, tile, bel, letter, out):
        choice = lambda attribute: self.attribute(tile, bel, attribute)
        start = f"1'b{choice(f'FF{letter}_INIT')}"
        self.registers.append(f'reg {out} = {start};')
        self.cells['ff'] += 1
        bypass = 'BX' if letter == 'X' else 'BY'
        data = self.pin(tile, bel, bypass) if choice(f'D{letter}MUX') == bypass else self.internal(tile, bel, letter.lower())
        clock = self.wire(f'{out}_clk')
        self.lines.append(f"assign {clock} = {self.pin(tile, bel, 'CLK')};")
        enable = self.pin(tile, bel, 'CE')
        if choice('FF_LATCH'):
            if choice('FF_SR_ENABLE') and self.pin(tile, bel, 'SR') != LOW or choice('FF_REV_ENABLE'):
                raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} latch with set or reset')
            self.lines.append(f'always @* if ({clock} && {enable}) {out} = {data};')
            return
        resets = []
        if choice('FF_SR_ENABLE') and self.pin(tile, bel, 'SR') != LOW:
            resets.append((self.pin(tile, bel, 'SR'), f"1'b{choice(f'FF{letter}_SRVAL')}"))
        if choice('FF_REV_ENABLE') and self.pin(tile, bel, 'BY') != LOW:
            resets.append((self.pin(tile, bel, 'BY'), f"1'b{1 - choice(f'FF{letter}_SRVAL')}"))
        edges, action = '', f'if ({enable}) {out} <= {data};'
        for n, (signal, value) in reversed(list(enumerate(resets))):
            reset = self.wire(f'{out}_sr{n}')
            self.lines.append(f'assign {reset} = {signal};')
            if not choice('FF_SR_SYNC'):
                edges += f', posedge {reset}'
            action = f'if ({reset}) {out} <= {value}; else {action}'
        self.lines.append(f'always @(posedge {clock}{edges}) {action}')

    # --- block RAM -------------------------------------------------------------------
    def memory(self, tile, port):
        """Output register name of one port of a 16 kbit block RAM; the block is written out on first use."""
        x, y = tile.cells['CELL[0]']
        name = f'x{x}y{y}_ram'
        key = (id(tile), 'ram')
        if key not in self.names:
            self.names[key] = name
            attributes = self.db.classes[tile.kind].bels['BRAM'][2]
            self.registers.append(f"reg [16383:0] {name} = 16384'h{self.design.value(tile, attributes['DATA'][0]):x};")
            self.registers.append(f"reg [2047:0] {name}_par = 2048'h{self.design.value(tile, attributes['DATAP'][0]):x};")
            self.cells['block_ram'] = self.cells.get('block_ram', 0) + 1
        out = f'{name}_{port.lower()}'
        if (id(tile), port) in self.names:
            return out
        self.names[(id(tile), port)] = out
        width = int(self.attribute(tile, 'BRAM', f'DATA_WIDTH_{port}')[1:])
        data, parity = width - width // 9, width // 9
        low = data.bit_length() - 1                              # address pins below this are not used
        start, reset = (self.attribute(tile, 'BRAM', f'{kind}_{port}') for kind in ('INIT', 'SRVAL'))
        if (start or reset) and parity:
            self.unverified.add('Block RAM output start and reset values of ports with parity bits: bit order assumed')
        self.registers.append(f"reg [31:0] {out}_d = 32'h{start & (1 << data) - 1:x};")
        self.registers.append(f"reg [3:0] {out}_p = 4'h{start >> 32 & 15:x};")
        if not self.connected(tile, 'BRAM', f'CLK{port}'):
            return out
        clock, address = self.wire(f'{out}_clk'), f'{out}_at'
        self.lines.append(f"assign {clock} = {self.pin(tile, 'BRAM', f'CLK{port}')};")
        pins = [self.pin(tile, 'BRAM', f'ADDR{port}[{n}]') for n in range(13, low - 1, -1)]
        self.lines.append(f"wire [13:0] {address} = {{{', '.join(pins + [LOW] * low)}}};")
        write = self.pin(tile, 'BRAM', f'WE{port}[0]')
        body, mode = [], self.attribute(tile, 'BRAM', f'WRITE_MODE_{port}')
        read_d, read_p = f'{name}[{address} +: {data}]', f'{name}_par[{address}[13:3] +: {parity}]'
        if write != LOW:
            given = [self.pin(tile, 'BRAM', f'DI{port}[{n}]') for n in range(data - 1, -1, -1)]
            self.lines.append(f"wire [{data - 1}:0] {out}_in = {{{', '.join(given)}}};")
            store = f'{name}[{address} +: {data}] <= {out}_in;'
            if parity:
                given = [self.pin(tile, 'BRAM', f'DIP{port}[{n}]') for n in range(parity - 1, -1, -1)]
                self.lines.append(f"wire [{parity - 1}:0] {out}_pin = {{{', '.join(given)}}};")
                store += f' {name}_par[{address}[13:3] +: {parity}] <= {out}_pin;'
            body.append(f'if ({write}) begin {store} end')
            if mode == 'WRITE_FIRST':
                read_d, read_p = f'({write} ? {out}_in : {read_d})', f'({write} ? {out}_pin : {read_p})'
        load = f'{out}_d[{data - 1}:0] <= {read_d};' + (f' {out}_p[{parity - 1}:0] <= {read_p};' if parity else '')
        if mode == 'NO_CHANGE' and write != LOW:
            load = f'if (!{write}) begin {load} end'
        clear = self.pin(tile, 'BRAM', f'RST{port}')
        if clear != LOW:
            load = (f"if ({clear}) begin {out}_d <= 32'h{reset & (1 << data) - 1:x}; {out}_p <= 4'h{reset >> 32 & 15:x}; end "
                    f'else begin {load} end')
        body.append(load)
        self.lines.append(f"always @(posedge {clock}) if ({self.pin(tile, 'BRAM', f'EN{port}')}) begin {' '.join(body)} end")
        return out

    # --- pads ------------------------------------------------------------------------
    def pad_cell(self, name):
        side, where, index = PAD.fullmatch(name).groups()
        where, design = int(where), self.design
        x, y = {'W': (0, where), 'E': (design.width - 1, where), 'S': (where, 0), 'N': (where, design.height - 1)}[side]
        return x, y, int(index)

    def input_register(self, logic, bel, number):
        choice = lambda attribute: self.attribute(logic, bel, attribute)
        x, y = logic.cells['CELL']
        out = f'x{x}y{y}_i{bel[4]}_q{number}'
        self.registers.append(f"reg {out} = 1'b{choice(f'FFI{number}_INIT')};")
        self.cells['ff'] += 1
        clock = self.wire(f'{out}_clk')
        self.lines.append(f"assign {clock} = {self.pin(logic, bel, f'ICLK{number}')};")
        data, enable = self.expression(('bel', logic, bel, 'I')), self.pin(logic, bel, 'ICE')
        if choice('FFI_LATCH'):
            if choice('FFI_SR_ENABLE') and self.pin(logic, bel, 'SR') != LOW or choice('FFI_REV_ENABLE'):
                raise Unsupported(f'Unresolved active resource: {self.where(logic)} {bel} input latch with set or reset')
            self.lines.append(f'always @* if ({clock} && {enable}) {out} = {data};')
            return out
        action = f'if ({enable}) {out} <= {data};'
        if choice('FFI_REV_ENABLE') and self.pin(logic, bel, 'REV') != LOW:
            raise Unsupported(f'Unresolved active resource: {self.where(logic)} {bel} input register with two resets')
        if choice('FFI_SR_ENABLE') and self.pin(logic, bel, 'SR') != LOW:
            reset = self.wire(f'{out}_sr')
            self.lines.append(f"assign {reset} = {self.pin(logic, bel, 'SR')};")
            edge = '' if choice('FFI_SR_SYNC') else f', posedge {reset}'
            action = f"if ({reset}) {out} <= 1'b{choice(f'FFI{number}_SRVAL')}; else {action}"
            self.lines.append(f'always @(posedge {clock}{edge}) {action}')
        else:
            self.lines.append(f'always @(posedge {clock}) {action}')
        return out

    def pad_signal(self, logic, bel, which):
        """Data (O) or release (T) of a pad: straight from the fabric or through its register."""
        choice = self.attribute(logic, bel, f'MUX_{which}')
        if choice == 'NONE':
            return None
        if choice in ('O1', 'O2', 'T1', 'T2'):
            return self.pin(logic, bel, choice)
        if choice.endswith('DDR') or self.attribute(logic, bel, f'FF{choice[2:]}_LATCH'):
            raise Unsupported(f'Unresolved active resource: {self.where(logic)} {bel} latch or double data rate output')
        x, y = logic.cells['CELL']
        number = choice[-1]
        start = f"1'b{self.attribute(logic, bel, f'FF{which}_INIT')}"
        out = f'x{x}y{y}_o{bel[4]}_{which.lower()}q'
        self.registers.append(f'reg {out} = {start};')
        self.cells['ff'] += 1
        clock = self.wire(f'{out}_clk')
        self.lines.append(f"assign {clock} = {self.pin(logic, bel, f'OTCLK{number}')};")
        action = f"if ({self.pin(logic, bel, 'OCE' if which == 'O' else 'TCE')}) {out} <= {self.pin(logic, bel, which + number)};"
        if self.attribute(logic, bel, f'FF{which}_SR_ENABLE') and self.pin(logic, bel, 'SR') != LOW:
            reset = self.wire(f'{out}_sr')
            self.lines.append(f"assign {reset} = {self.pin(logic, bel, 'SR')};")
            edge = '' if self.attribute(logic, bel, f'FF{which}_SR_SYNC') else f', posedge {reset}'
            value = self.attribute(logic, bel, f'FF{which}{number}_SRVAL')
            self.lines.append(f"always @(posedge {clock}{edge}) if ({reset}) {out} <= 1'b{value}; else {action}")
        else:
            self.lines.append(f'always @(posedge {clock}) {action}')
        return out

    def verilog(self, package, constraints):
        bond = next((line.split()[-1] for line in self.design.device.lines if line.split()[:2] == ['bond', package]), None)
        if bond is None:
            raise ValueError(f'{self.design.part} has no package {package}')
        pads = dict(re.findall(r'pin (\w+) = (IOB_\w+)', '\n'.join(self.db.bonds[bond].lines)))
        ports, outputs = [], []
        for name, ball in constraints:
            if ball not in pads:
                raise ValueError(f'No pad {ball} in package {package}')
            x, y, index = self.pad_cell(pads[ball])
            logic, bel = self.tile_at((x, y), ('IOI', 'IOI_CLK_S', 'IOI_CLK_N')), f'IOI[{index}]'
            escaped = name if re.fullmatch(r'\w+', name) else f'\\{name} '
            drives = self.attribute(logic, bel, 'MUX_O') != 'NONE'
            if not drives:
                self.lines.append(f'wire x{x}y{y}_pad{index} = {escaped};')
                for pin in ('I', 'CLKPAD'):
                    self.memo[(id(logic), bel, pin)] = f'x{x}y{y}_pad{index}'
                ports.append(('input', escaped))
                continue
            outputs.append((escaped, logic, bel))
            ports.append(('output', escaped))
            release = self.pad_signal(logic, bel, 'T')
            if release not in (None, LOW):
                enable = escaped.rstrip() + '__oe ' if escaped.startswith('\\') else escaped + '__oe'
                ports.append(('output', enable))
                self.lines.append(f'assign {enable} = {inverted(release)};')
        for port, logic, bel in outputs:
            self.lines.append(f"assign {port} = {self.pad_signal(logic, bel, 'O')};")
        return self.finish(ports)

    def finish(self, ports):
        while self.pending:
            item = self.pending.pop()
            if item[3] not in self.names:
                self.names[item[3]] = True
                self.register(*item)
        if self.inputs:
            unnamed = ', '.join(f'X{x}Y{y} pad {i}' for x, y, i in sorted(self.inputs))
            raise Unsupported(f'Outputs depend on pads without a name in the constraints: {unnamed}')
        header = f"module {self.module} ({', '.join(name for _, name in ports)});\n"
        header += ''.join(f'{direction} {name};\n' for direction, name in ports)
        header += 'function lut4(input [15:0] init, input [3:0] pins); lut4 = init[pins]; endfunction\n'
        return header + '\n'.join(self.registers + self.lines) + '\nendmodule\n'


def build(image, constraints, output, part, database=None):
    db = Database(database)
    design = Design(db, image.read_bytes())
    device, _, package = part.lower().partition('-')
    if device != design.part:
        raise ValueError(f'The image is for {design.part}, the case names {device}')
    netlist = Netlist(design)
    source = output / f'{MODULE}.v'
    source.write_text(netlist.verilog(package, read_constraints(constraints)))
    report = dict(frontend=FRONTEND, part=design.part, package=package, sha256=hashlib.sha256(image.read_bytes()).hexdigest(),
                  database_sha256=db.sha256, luts=netlist.cells['lut'], carry_chains=netlist.cells['carry'],
                  flip_flops=netlist.cells['ff'], block_rams=netlist.cells.get('block_ram', 0),
                  inputs_assumed_high=len(netlist.assumed_high))
    if netlist.unverified:
        report['unverified'] = sorted(netlist.unverified)
    return [source], [], report
