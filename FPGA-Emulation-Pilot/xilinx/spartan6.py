"""Spartan-6 configuration images through the Project Combine database.

The database (databases/spartan6.txt of prjcombine) describes every tile class of the
family: the configuration bits of its routing multiplexers and cell attributes, the
wires each cell pin sits on and how wires continue from one cell to the next.
"""
import gzip
import hashlib
import os
import re
import struct
from pathlib import Path

FRONTEND = 'spartan6-combine'
MODULE = 's6_design'
DATABASE_SHA256 = '013c6f0d3a3b7c1be6a345e522f8e0ad1f23ae1d5627b40c89dfb066358e46d9'
FRAME_WORDS = 65
# Frames each kind of column takes in the logic block of the image.
COLUMN_FRAMES = {'io': 30, 'clexl': 30, 'clexm': 31, 'clexl_clk': 31, 'bram': 25, 'dsp': 24, 'dsp_plus_gtp': 24}


class Unsupported(ValueError):
    pass


# --- database text -------------------------------------------------------------
class Block:
    """One `head { ... }` of the database text: its statements and nested blocks."""

    def __init__(self, head):
        self.head, self.lines, self.blocks = head, [], []

    def find(self, prefix):
        return [b for b in self.blocks if b.head.startswith(prefix)]

    def one(self, head):
        return next(b for b in self.blocks if b.head == head)


def parse_text(text):
    root = Block('')
    stack = [root]
    for raw in text.splitlines():
        line = raw.split('//', 1)[0].strip()
        if not line:
            continue
        if line.endswith('{') and not line.startswith('}'):
            block = Block(line[:-1].strip())
            stack[-1].blocks.append(block)
            stack.append(block)
        elif line.startswith('}'):
            closed = stack.pop()
            if line.endswith('{'):                          # `} {`: a second body of the same block
                block = Block(closed.head + ' (second body)')
                stack[-1].blocks.append(block)
                stack.append(block)
        else:
            stack[-1].lines.append(line.rstrip(';,'))
    return root


BIT = re.compile(r'(!?)(\w+(?:\[\d+\])?)\[(\d+)\]\[(\d+)\]')


def bit_list(text):
    """`@[A[1][2], !A[3][4]]` or `@A[1][2]` as a list of (rect, frame, bit, inverted), first is bit 0."""
    return [(rect, int(frame), int(bit), bool(inv)) for inv, rect, frame, bit in BIT.findall(text)]


class TileClass:
    def __init__(self, slot, block):
        self.slot, self.name = slot, block.head.split()[1]
        self.cells, self.rects, self.muxes, self.buffers, self.fixed, self.bels = [], {}, {}, {}, {}, {}
        for line in block.lines:
            words = line.split()
            if words[0] == 'cell':
                self.cells.append(words[1])
            elif words[0] == 'bitrect':
                match = re.match(r'bitrect ([\w\[\]]+): (\w+) \((rev )?(\d+), (rev )?(\d+)\)', line)
                self.rects[match[1]] = (match[2], int(match[4]), bool(match[3]), int(match[6]), bool(match[5]))
        for box in block.find('switchbox'):
            for line in box.lines:
                words = line.split()
                if words[0] == 'permabuf':
                    self.fixed[words[1]] = words[3]
                elif words[0] == 'progbuf':
                    self.buffers[words[1]] = (words[3], bit_list(line.split('@', 1)[1]))
            for mux in box.find('mux '):
                destination, bits = mux.head[4:].split(' @', 1)
                sources = {}
                for line in mux.lines:
                    source, value = line.split(' = ')
                    sources[int(value[2:], 2)] = source
                self.muxes[destination] = (bit_list(bits), sources)
        for box in block.find('test_mux '):
            # Outside test mode an interface output follows the cell output wire.
            if box.head.endswith('(second body)'):
                for line in box.lines:
                    destination, _, source = line.split()[:3]
                    self.fixed[destination] = source
        for block_ in block.find('bel '):
            inputs, outputs, attributes = {}, {}, {}
            for line in block_.lines:
                words = line.split()
                if words[0] == 'input':
                    inputs[words[1]] = (words[3].lstrip('^'), bit_list(line.split('@', 1)[1]) if '@' in line else [])
                elif words[0] == 'output':
                    outputs[words[1]] = [w.strip(',') for w in words[3:]]
                elif words[0] == 'attribute' and '@' in line:
                    attributes[words[1]] = (bit_list(line.split('@', 1)[1]), None)
            for attribute in block_.find('attribute '):
                name, bits = attribute.head[10:].split(' @', 1)
                values = {}
                for line in attribute.lines:
                    value, pattern = line.split(' = ')
                    values[int(pattern[2:], 2)] = value
                attributes[name] = (bit_list(bits), values)
            self.bels[block_.head[4:]] = (inputs, outputs, attributes)


class Database:
    def __init__(self, path=None):
        path = Path(path or os.environ.get('PRJCOMBINE_SPARTAN6', ''))
        if path.is_dir():
            path = path / 'spartan6.txt'
        if not path.is_file():
            raise Unsupported('Set PRJCOMBINE_SPARTAN6 to the Project Combine file databases/spartan6.txt')
        data = path.read_bytes()
        self.sha256 = hashlib.sha256(data).hexdigest()
        root = parse_text(data.decode())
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
                passes = {}
                for line in block.lines:
                    kind, here, _, there = line.split()
                    passes[here] = (kind, there)
                self.connectors[block.head.split()[1]] = passes

    def device(self, idcode):
        """(name, chip block) of the device with this identification code, revision bits ignored."""
        for name, block in self.devices.items():
            for line in block.lines:
                if line.startswith('device_data IDCODE') and int(line.split('0b')[1], 2) & 0x0fffffff == idcode & 0x0fffffff:
                    return name, self.chips[next(l.split()[1] for l in block.lines if l.startswith('chip '))], block
        raise Unsupported(f'No Spartan-6 device with identification code {idcode:08x}')


# --- configuration stream --------------------------------------------------------
def configuration(raw):
    """Identification code and frame data words of a Spartan-6 `.bit` or raw image."""
    if raw[:2] == b'\x1f\x8b':
        raw = gzip.decompress(raw)
    start = raw.find(b'\xaa\x99\x55\x66')
    if start < 0:
        raise Unsupported('No Spartan-6 synchronisation word in the image')
    position, idcode, data, address, patches = start + 4, None, None, None, []
    while position + 2 <= len(raw):
        header, = struct.unpack_from('>H', raw, position)
        position += 2
        kind, operation, register, count = header >> 13, header >> 11 & 3, header >> 5 & 63, header & 31
        if kind == 2:
            count, = struct.unpack_from('>I', raw, position)
            position += 4
        elif kind != 1:
            continue
        if operation == 2 and register == 14:
            idcode, = struct.unpack_from('>I', raw, position)
        elif operation == 2 and register == 1 and count == 2:
            address = struct.unpack_from('>2H', raw, position)
        elif operation == 2 and register == 3 and kind == 2:
            words = struct.unpack_from(f'>{count}H', raw, position)
            if data is None:
                data = list(words)
            else:
                patches.append((address, words))               # a later write replaces single frames
            position += 4                                  # automatic check word
        elif operation == 2 and register == 27:
            raise Unsupported('The image repeats frames (compressed images are not read)')
        position += 2 * count
    if idcode is None or data is None:
        raise Unsupported('The image has no identification code or no frame data')
    return idcode, data, patches


# --- one image on the device grid ------------------------------------------------
STEP = {'E': (1, 0), 'W': (-1, 0), 'N': (0, 1), 'S': (0, -1)}
CONSTANT = {'tie 0': "1'b0", 'tie 1': "1'b1", 'pullup': "1'b1"}


class Tile:
    def __init__(self, kind, cells, rects):
        self.kind, self.cells, self.rects = kind, cells, rects      # cells: name -> (x, y); rects: name -> (base, frame step)

    def place(self, wire):
        """(wire, x, y) of a wire name as the tile class writes it."""
        if '.' in wire:
            cell, wire = wire.split('.', 1)
            return (wire,) + self.cells[cell]
        return (wire,) + next(iter(self.cells.values()))


class Design:
    def __init__(self, db, raw):
        self.db = db
        self.idcode, self.data, patches = configuration(raw)
        self.part, chip, self.device = db.device(self.idcode)
        self.columns = [[w.strip() for w in line.split('+')] for line in chip.one('columns').lines]
        self.rows = [[w.strip() for w in line.split('+')] for line in chip.one('rows').lines]
        self.width, self.height = len(self.columns), len(self.rows)
        if any(kind[0] not in COLUMN_FRAMES for kind in self.columns) or chip.find('gts') or chip.find('holes'):
            raise Unsupported(f'{self.part}: this device has column kinds or transceiver holes the reader does not lay out')
        self.start, frames = [], 4
        for kind in self.columns:
            self.start.append(frames)
            frames += COLUMN_FRAMES[kind[0]]
        self.region_frames = frames + 2                         # two padding frames close every region
        self.regions = self.height // 16
        self.clock_column = next(x for x, kind in enumerate(self.columns) if kind[0] == 'clexl_clk')
        self.clock_row = self.height // 2
        block_rams = sum(kind[0] == 'bram' for kind in self.columns)
        self.pad_words = (self.regions * self.region_frames + block_rams * self.regions * 4 * 18) * FRAME_WORDS
        self.pad_bits = (len(self.data) - self.pad_words) * 16
        for (major, minor), words in patches:
            # Row and column of the frame; the write ends with one frame of padding.
            block, row, column = major >> 12, major >> 8 & 15, major & 255
            if block or len(words) != 2 * FRAME_WORDS or not 0 < column <= self.width or row >= self.regions:
                raise Unsupported(f'The image rewrites frames at {major:04x}:{minor:04x} in a way the reader does not follow')
            at = (row * self.region_frames + self.start[column - 1] + minor) * FRAME_WORDS
            self.data[at:at + FRAME_WORDS] = words[:FRAME_WORDS]
        self.tiles, self.drivers, self.outputs, self.cell_tiles = [], {}, {}, {}
        self.layout()
        self.decode()

    # --- bits ----------------------------------------------------------------------
    def main(self, column_frame, y):
        rd = y % 16
        return ('main', (y // 16 * self.region_frames + column_frame) * FRAME_WORDS * 16, 64 * rd + (16 if rd >= 8 else 0))

    def bit(self, rect, frame, bit):
        if rect[0] == 'main':
            position = rect[1] + frame * FRAME_WORDS * 16 + FRAME_WORDS * 16 - 1 - (rect[2] + bit)
        else:
            position = self.pad_words * 16 + self.pad_section - 1 - (rect[1] + bit)   # the section is stored last bit first
        return self.data[position >> 4] >> (15 - (position & 15)) & 1

    def value(self, tile, bits):
        """The bits as a number, first listed bit highest, as the database writes its patterns."""
        value = 0
        for rect, frame, bit, inverted in bits:
            value = value << 1 | self.bit(tile.rects[rect], frame, bit) ^ inverted
        return value

    # --- tiles ---------------------------------------------------------------------
    def pad_logic(self, x, y):
        if x == 0 and 'io_w' in self.rows[y] or x == self.width - 1 and 'io_e' in self.rows[y]:
            return 'IOI_WE'
        if y < 2 and 'io_s' in self.columns[x] or y >= self.height - 2 and 'io_n' in self.columns[x]:
            return 'IOI_SN'
        return None

    def add(self, kind, cells, rects):
        tile = Tile(kind, cells, rects)
        self.tiles.append(tile)
        for cell in cells.values():
            self.cell_tiles.setdefault(cell, []).append(tile)
        return tile

    def layout(self):
        c, r, east, top = self.clock_column, self.clock_row, self.width - 1, self.height - 1
        pads = self.pad_order()
        for x, column in enumerate(self.columns):
            for y in range(self.height):
                here, rect = {'CELL': (x, y)}, {'MAIN': self.main(self.start[x], y)}
                logic = self.pad_logic(x, y)
                self.add('INT_IOI' if logic else 'INT', here, rect)
                if logic:
                    self.add('INTF_IOI', here, rect)
                    self.add(logic, here, rect)
                    self.add('IOB', here, {'MAIN': ('pads', pads[(x, y)])})
                elif column[0] in ('bram', 'dsp', 'dsp_plus_gtp'):
                    self.add('INTF', here, rect)
                    if y % 4 == 0:
                        names = [f'CELL[{i}]' for i in range(4)]
                        self.add('BRAM' if column[0] == 'bram' else 'DSP', {n: (x, y + i) for i, n in enumerate(names)},
                                 {(f'MAIN[{i}]'): self.main(self.start[x], y + i) for i in range(4)})
                elif column[0].startswith('clex') and (x, y) != (c, r):
                    self.add('CLEXM' if column[0] == 'clexm' else 'CLEXL', here, rect)
                if y % 16 == 8:
                    self.add('HCLK', {'S': (x, y - 1), 'N': (x, y)},
                             {'MAIN': ('main', (y // 16 * self.region_frames + self.start[x]) * FRAME_WORDS * 16, 512)})
        for y in range(8, self.height, 16):
            self.add('HCLK_ROW', {'W': (c, y), 'E': (c + 1, y)}, {'MAIN': self.main(0, y - 1)})
        self.add('CLKC', {'S': (c, r - 1), 'N': (c, r), 'EDGE_W': (0, r), 'EDGE_E': (east, r), 'EDGE_S': (c, 0),
                          'EDGE_N': (c, top)}, {'MAIN': self.main(self.start[c], r)})
        for side, x in (('W', 0), ('E', east)):
            self.add(f'CLK_{side}', {f'CELL[{i}]': (x, r - 2 + i) for i in range(6)}, {'MAIN': ('pads', pads[side])})
        self.add('CLK_S', dict(zip(('CELL[0]', 'CELL[1]', 'CELL[2]', 'CELL[3]'), ((c, 1), (c, 0), (c + 1, 1), (c + 1, 0)))),
                 {'MAIN': ('pads', pads['S'])})
        self.add('CLK_N', dict(zip(('CELL[0]', 'CELL[1]', 'CELL[2]', 'CELL[3]'),
                                   ((c, top), (c, top - 1), (c + 1, top), (c + 1, top - 1)))), {'MAIN': ('pads', pads['N'])})

    PAD_ORDER = dict(clock_first=True, outer_first=False)

    def pad_order(self):
        """Bit offset of every pad cell and clock block in the pad section of the image."""
        order, east, top, c, r = [], self.width - 1, self.height - 1, self.clock_column, self.clock_row
        first, outer = self.PAD_ORDER['clock_first'], self.PAD_ORDER['outer_first']

        def side(cells, clock, at):
            for cell in cells:
                group = [cell] if not isinstance(cell, list) else cell
                marks = at(group[0])
                if marks and first:
                    order.append(clock)
                order.extend(g for g in group if g[1] >= 0 and self.pad_logic(*g))
                if marks and not first:
                    order.append(clock)

        def pair(x, rows):
            if 0 < x < east:
                return [(x, y) for y in (rows if outer else rows[::-1])]
            return [(x, -1)]                                   # the corner columns have no pads on this side
        side([(east, y) for y in range(self.height)], 'E', lambda cell: cell[1] == r)
        side([pair(x, (top, top - 1)) for x in reversed(range(self.width))], 'N', lambda cell: cell[0] == c)
        side([(0, y) for y in reversed(range(self.height))], 'W', lambda cell: cell[1] == r)
        side([pair(x, (0, 1)) for x in range(self.width)], 'S', lambda cell: cell[0] == c)
        offsets, offset = {}, 0
        for entry in order:
            offsets[entry] = offset
            offset += 128 if isinstance(entry, tuple) else 384
        self.pad_section = offset
        if offset > self.pad_bits:
            raise Unsupported(f'{self.part}: the pad section of the image is shorter than the device needs')
        return offsets

    def decode(self):
        for tile in self.tiles:
            kind = self.db.classes[tile.kind]
            for destination, (bits, sources) in kind.muxes.items():
                value = self.value(tile, bits)
                source = sources.get(value)
                if source != 'off':
                    self.drivers[tile.place(destination)] = tile.place(source) if source else ('?', tile, value)
            for destination, (source, bits) in kind.buffers.items():
                if self.value(tile, bits):
                    self.drivers[tile.place(destination)] = tile.place(source)
            for destination, source in kind.fixed.items():
                self.drivers.setdefault(tile.place(destination), tile.place(source))
            for bel, (_, outputs, _) in kind.bels.items():
                for pin, wires in outputs.items():
                    for wire in wires:
                        self.outputs[tile.place(wire)] = (tile, bel, pin)

    # --- nets ----------------------------------------------------------------------
    def root(self, slot, x, y):
        c, r, hclk = self.clock_column, self.clock_row, y // 16 * 16 + 8
        if slot == 'LEAF':
            return x, hclk - 1 if y % 16 < 8 else hclk
        if slot == 'HROW':
            return (c if x <= c else c + 1), hclk
        if slot == 'GLOBAL':
            return c, r
        raise Unsupported(f'Unresolved active resource: clock region {slot} at X{x}Y{y}')

    def source(self, wire, x, y):
        """What drives a wire: ('bel', tile, bel, pin) or ('const', text)."""
        for _ in range(200):
            kind = self.db.wires.get(wire, '')
            if kind.startswith('regional'):
                x, y = self.root(kind.split()[1], x, y)
            key = (wire, x, y)
            if key in self.outputs:
                return ('bel',) + self.outputs[key]
            if key in self.drivers:
                wire, x, y = self.drivers[key]
                if wire == '?':
                    raise Unsupported(f'Unresolved active resource: {key[0]} at X{key[1]}Y{key[2]} has setting {y:#x} '
                                      'the database does not list')
                continue
            if kind in CONSTANT:
                return 'const', CONSTANT[kind]
            if kind.startswith('branch') and kind.split()[1] in STEP:
                side = kind.split()[1]
                dx, dy = STEP[side]
                if 0 <= x + dx < self.width and 0 <= y + dy < self.height:
                    there = self.db.connectors[f'PASS_{side}'].get(wire)
                    x, y = x + dx, y + dy
                else:
                    there = self.db.connectors[f'TERM_{side}'].get(wire)
                if there is None:
                    return 'open', key
                wire = there[1]
                continue
            return 'open', key
        raise Unsupported(f'Unresolved active resource: routing loop at {wire} X{x}Y{y}')


# --- netlist -----------------------------------------------------------------------
LUTS = 'ABCD'
NET = re.compile(r'^\s*NET\s+"?([^"\s]+)"?\s+LOC\s*=\s*"?(\w+)"?', re.I | re.M)
PAD = re.compile(r'IOB_([WESN])(\d+)_(\d+)')


def inverted(value):
    return {"1'b0": "1'b1", "1'b1": "1'b0"}.get(value, f'~{value}')


class Netlist:
    """The used part of one image, lowered to Verilog on demand from the pads inwards."""

    def __init__(self, design):
        self.design, self.db = design, design.db
        self.memo, self.names, self.lines, self.registers, self.pending = {}, {}, [], [], []
        self.inputs, self.assumed_high, self.cells = {}, set(), dict(lut=0, carry=0, ff=0)

    def wire(self, name):
        self.lines.append(f'wire {name};')
        return name

    def tile_at(self, cell, kinds):
        return next((t for t in self.design.cell_tiles.get(cell, ()) if t.kind in kinds), None)

    def attribute(self, tile, bel, name):
        """A cell setting: the option name for a listed choice, else the number."""
        bits, options = self.db.classes[tile.kind].bels[bel][2][name]
        value = self.design.value(tile, bits)
        if options is None:
            return value
        if value not in options:
            raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel}.{name} has setting {value:#x} '
                              'the database does not list')
        return options[value]

    @staticmethod
    def where(tile):
        x, y = next(iter(tile.cells.values()))
        return f'{tile.kind} X{x}Y{y}'

    def pin(self, tile, bel, name):
        wire, bits = self.db.classes[tile.kind].bels[bel][0][name]
        value = self.expression(self.design.source(*tile.place(wire)))
        return inverted(value) if bits and self.design.value(tile, bits) else value

    def expression(self, source):
        if source[0] == 'const':
            return source[1]
        if source[0] == 'open':
            self.assumed_high.add(source[1])                    # a wire nothing drives reads high
            return "1'b1"
        _, tile, bel, pin = source
        key = (id(tile), bel, pin)
        if key not in self.memo:
            self.memo[key] = self.output(tile, bel, pin)
        return self.memo[key]

    def output(self, tile, bel, pin):
        x, y = next(iter(tile.cells.values()))
        if bel.startswith('SLICE'):
            return self.slice_output(tile, bel, pin)
        if bel.startswith('ILOGIC') and pin == 'FABRICOUT' or bel.startswith('IOB') and pin == 'I':
            index = int(bel[-2])
            if bel.startswith('ILOGIC') and self.attribute(tile, bel, 'MUX_D') != 'IOB_I':
                raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} reads the other pad of its pair')
            pad = self.tile_at((x, y), ('IOB',))
            name = self.wire(f'x{x}y{y}_pad{index}')
            self.inputs[(x, y, index)] = name
            return inverted(name) if self.attribute(pad, f'IOB[{index}]', 'I_INV') else name
        if bel.startswith('BUFGMUX'):
            select = self.pin(tile, bel, 'S')
            if select in ("1'b0", "1'b1"):
                return self.pin(tile, bel, 'I1' if select == "1'b1" else 'I0')
            name = self.wire(f'bufgmux{bel[8:-1]}')
            self.lines.append(f"assign {name} = {select} ? {self.pin(tile, bel, 'I1')} : {self.pin(tile, bel, 'I0')};")
            return name
        if bel.startswith('BUFIO2[') and pin == 'DIVCLK' and self.attribute(tile, bel, 'DIVIDE_BYPASS'):
            return self.pin(tile, bel, 'I')
        raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel}.{pin}')

    # --- slices ----------------------------------------------------------------------
    def tag(self, tile, bel):
        x, y = tile.cells['CELL']
        return f'x{x}y{y}_s{bel[6]}'

    def slice_output(self, tile, bel, pin):
        if pin in LUTS:
            return self.internal(tile, bel, f'{pin.lower()}o6')
        if pin.endswith('Q'):
            name = f'{self.tag(tile, bel)}_{pin.lower()}'
            self.pending.append((tile, bel, pin[0], False, name))
            return name
        value = self.selected(tile, bel, pin[0], f'MUX_{pin[0]}OUT')
        if value is None:
            raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel}.{pin} is used but not set up')
        return value

    def has(self, tile, bel, name):
        return name in self.db.classes[tile.kind].bels[bel][2]

    def lut(self, tile, bel, letter):
        bits = self.db.classes[tile.kind].bels[bel][2][f'{letter}6LUT'][0]
        return self.design.value(tile, bits)                    # listed from table entry 63 down

    def lut_memory(self, tile, bel, letter):
        """Register that holds a LUT used as RAM or shift register, or None for plain logic."""
        if not self.has(tile, bel, f'{letter}RAMMODE'):
            return None
        mode = self.attribute(tile, bel, f'{letter}RAMMODE')
        if mode == 'NONE':
            return None
        key = (id(tile), bel, f'{letter}mem')
        if key in self.names:
            return self.names[key]
        name = self.names[key] = f'{self.tag(tile, bel)}_{letter.lower()}mem'
        self.registers.append(f"reg [63:0] {name} = 64'h{self.lut(tile, bel, letter):016x};")
        self.cells['lut_memory'] = self.cells.get('lut_memory', 0) + 1
        shift, small = mode.startswith('SRL'), mode in ('SRL16', 'RAM32')

        def data(of):
            """Data of the half O5 reads (of the whole table when it is not split). The database names two
            choices, the X pin and "ALT"; ALT is read here as the own data pin, or the shift output of the
            next LUT when that pin is left open. Not compared with vendor tools."""
            index = LUTS.index(of)
            own, bypass = self.pin(tile, bel, f'{of}I'), f'{of}X'
            if of == 'D':
                value = self.pin(tile, bel, bypass)
                return own if value in ("1'b0", "1'b1") else value
            if self.attribute(tile, bel, f'MUX_{of}DI1') == bypass:
                return self.pin(tile, bel, bypass)
            if own == "1'b1" and self.attribute(tile, bel, f'{LUTS[index + 1]}RAMMODE').startswith('SRL'):
                return self.internal(tile, bel, f'{LUTS[index + 1].lower()}mc31')
            return own

        clock = self.wire(f'{name}_clk')
        self.lines.append(f"assign {clock} = {self.pin(tile, bel, 'CLK')};")
        enable = self.pin(tile, bel, self.attribute(tile, bel, 'MUX_WE'))
        first = data(letter)
        second = self.pin(tile, bel, f'{letter}I') if small else None     # the half O6 reads takes the data pin
        if shift:
            # Every stage takes two table bits, so the pins A6 to A2 select the stage whatever A1 reads.
            if small:
                step = f'{name} <= {{{name}[61:32], {{2{{{second}}}}}, {name}[29:0], {{2{{{first}}}}}}};'
            else:
                step = f'{name} <= {{{name}[61:0], {{2{{{first}}}}}}};'
            self.lines.append(f'always @(posedge {clock}) if ({enable}) {step}')
            return name
        # RAM: every LUT of the slice is written at the address on the D pins; CX and BX pick the LUT
        # when the wide multiplexers join them.
        address = [self.pin(tile, bel, f'D{n}') for n in (6, 5, 4, 3, 2, 1)]
        chosen = [enable]
        if self.attribute(tile, bel, 'WA7USED'):
            chosen.append(f"({self.pin(tile, bel, 'CX')} == 1'b{int(letter in 'AC')})")
        if self.attribute(tile, bel, 'WA8USED'):
            chosen.append(f"({self.pin(tile, bel, 'BX')} == 1'b{int(letter in 'AB')})")
        if small:
            low = ', '.join(address[1:])
            step = f"begin {name}[{{1'b0, {low}}}] <= {first}; {name}[{{1'b1, {low}}}] <= {second}; end"
        else:
            step = f"{name}[{{{', '.join(address)}}}] <= {first};"
        self.lines.append(f"always @(posedge {clock}) if ({' && '.join(chosen)}) {step}")
        return name

    def internal(self, tile, bel, what):
        key = (id(tile), bel, what)
        if key in self.names:
            return self.names[key]
        tag, letter = self.tag(tile, bel), what[0].upper()
        if what[1:] == '5q':
            self.names[key] = f'{tag}_{what}'
            self.pending.append((tile, bel, letter, True, self.names[key]))
            return self.names[key]
        name = self.names[key] = self.wire(f'{tag}_{what}')
        if what[1:] in ('o6', 'o5'):
            init, memory = self.lut(tile, bel, letter), self.lut_memory(tile, bel, letter)
            # A6 first. A pin the output cannot depend on is written as a constant and never traced.
            fixed, pins = ({5: 0} if what[1:] == 'o5' else {}), []
            for position in (5, 4, 3, 2, 1, 0):
                if position in fixed or memory is None and not any(
                        (init >> index & 1) != (init >> (index ^ 1 << position) & 1) for index in range(64)
                        if all((index >> p & 1) == v for p, v in fixed.items())):
                    fixed.setdefault(position, 0)
                    pins.append("1'b0")
                    continue
                value = self.pin(tile, bel, f'{letter}{position + 1}')
                if value in ("1'b0", "1'b1"):
                    fixed[position] = int(value[-1])
                pins.append(value)
            table = memory or f"64'h{init:016x}"
            self.lines.append(f"assign {name} = lut6({table}, {{{', '.join(pins)}}});")
            self.cells['lut'] += what[1:] == 'o6'
        elif what[1:] == 'mc31':
            memory = self.lut_memory(tile, bel, letter)
            if memory is None:
                raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} shift output without a shift register')
            self.lines.append(f'assign {name} = {memory}[63];')
        elif what.startswith(('cy', 'xor')):
            index = int(what[-1])
            select = self.internal(tile, bel, f'{LUTS[index].lower()}o6')
            if index:
                carry = self.internal(tile, bel, f'cy{index - 1}')
            else:
                self.cells['carry'] += 1
                if self.attribute(tile, bel, 'CYINIT') == 'CIN':
                    x, y = tile.cells['CELL']
                    below = self.tile_at((x, y - 1), ('CLEXL', 'CLEXM'))
                    if below is None:
                        raise Unsupported(f'Unresolved active resource: {self.where(tile)} carry enters from outside the fabric')
                    carry = self.internal(below, bel, 'cy3')
                else:
                    start = self.attribute(tile, bel, 'PRECYINIT')
                    carry = self.pin(tile, bel, 'AX') if start == 'AX' else f"1'b{start[-1]}"
            if what.startswith('xor'):
                self.lines.append(f'assign {name} = {select} ^ {carry};')
            else:
                if self.attribute(tile, bel, f'MUX_{LUTS[index]}CY0') == 'O5':
                    data = self.internal(tile, bel, f'{LUTS[index].lower()}o5')
                else:
                    data = self.pin(tile, bel, f'{LUTS[index]}X')
                self.lines.append(f'assign {name} = {select} ? {carry} : {data};')
        elif what in ('f7a', 'f7b', 'f8'):
            select, high, low = {'f7a': ('AX', 'ao6', 'bo6'), 'f7b': ('CX', 'co6', 'do6'), 'f8': ('BX', 'f7a', 'f7b')}[what]
            self.lines.append(f'assign {name} = {self.pin(tile, bel, select)} ? {self.internal(tile, bel, high)} : '
                              f'{self.internal(tile, bel, low)};')
        else:
            raise ValueError(what)
        return name

    def selected(self, tile, bel, letter, mux):
        index, choice = LUTS.index(letter), self.attribute(tile, bel, mux)
        wide = {'A': 'f7a', 'B': 'f8', 'C': 'f7b'}
        if choice == f'{letter}X':
            return self.pin(tile, bel, choice)
        what = {'O6': f'{letter.lower()}o6', 'O5': f'{letter.lower()}o5', 'XOR': f'xor{index}', 'CY': f'cy{index}',
                'F7': wide.get(letter), 'F8': wide.get(letter), f'{letter}5Q': f'{letter.lower()}5q', 'MC31': 'amc31'}.get(choice)
        if choice == 'NONE':
            return None
        if what is None:
            raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel}.{mux} = {choice}')
        return self.internal(tile, bel, what)

    def register(self, tile, bel, letter, fifth, out):
        if self.attribute(tile, bel, 'FF_LATCH'):
            raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} latch')
        value = f"1'b{self.attribute(tile, bel, f'FF{letter}5_SRINIT' if fifth else f'FF{letter}_SRINIT')}"
        self.registers.append(f'reg {out} = {value};')
        self.cells['ff'] += 1
        data = self.internal(tile, bel, f'{letter.lower()}o5') if fifth else self.selected(tile, bel, letter, f'MUX_FF{letter}')
        clock = self.wire(f'{out}_clk')
        self.lines.append(f"assign {clock} = {self.pin(tile, bel, 'CLK')};")
        enable = self.pin(tile, bel, 'CE') if self.attribute(tile, bel, 'FF_CE_ENABLE') else "1'b1"
        if not self.attribute(tile, bel, 'FF_SR_ENABLE'):
            self.lines.append(f'always @(posedge {clock}) if ({enable}) {out} <= {data};')
            return
        reset = self.wire(f'{out}_sr')
        self.lines.append(f"assign {reset} = {self.pin(tile, bel, 'SR')};")
        edge = '' if self.attribute(tile, bel, 'FF_SR_SYNC') else f', posedge {reset}'
        self.lines.append(f'always @(posedge {clock}{edge}) if ({reset}) {out} <= {value}; '
                          f'else if ({enable}) {out} <= {data};')

    # --- pads ------------------------------------------------------------------------
    def pad_cell(self, name):
        side, where, index = PAD.fullmatch(name).groups()
        where, index = int(where), int(index)
        design = self.design
        if side in 'WE':
            return (0 if side == 'W' else design.width - 1), where, index
        inner, outer = (1, 0) if side == 'S' else (design.height - 2, design.height - 1)
        return where, (inner if index < 2 else outer), index % 2

    def pad_signal(self, logic, bel, which):
        """Data (O) or release (T) of an output cell: straight from the fabric or through its register."""
        pin = f'{"D" if which == "O" else "T"}1'
        if self.attribute(logic, bel, f'MUX_{which}') == pin:
            return self.pin(logic, bel, pin)
        x, y = logic.cells['CELL']
        start = f"1'b{self.attribute(logic, bel, f'FF{which}_INIT')}"
        wire = self.db.classes[logic.kind].bels[bel][0]['CLK'][0]
        if self.design.source(*logic.place(wire))[0] == 'open':
            return start                                        # a register without a clock keeps its start value
        if self.attribute(logic, bel, f'FF{which}_LATCH') or self.pin(logic, bel, f'{pin[0]}2') not in ("1'b0", "1'b1"):
            raise Unsupported(f'Unresolved active resource: {self.where(logic)} {bel} latch or double data rate output')
        out = f'x{x}y{y}_o{bel[7]}_{which.lower()}q'
        self.registers.append(f'reg {out} = {start};')
        self.cells['ff'] += 1
        clock = self.wire(f'{out}_clk')
        self.lines.append(f"assign {clock} = {self.pin(logic, bel, 'CLK')};")
        enable = "1'b1"
        if self.attribute(logic, bel, f'FF{which}_CE_ENABLE'):
            enable = self.pin(logic, bel, 'OCE' if which == 'O' else 'TCE')
        action = f'if ({enable}) {out} <= {self.pin(logic, bel, pin)};'
        if self.attribute(logic, bel, f'FF{which}_SR_ENABLE') and self.attribute(logic, bel, 'MUX_SR') == 'INT':
            reset = self.wire(f'{out}_sr')
            self.lines.append(f"assign {reset} = {self.pin(logic, bel, 'SR')};")
            edge = '' if self.attribute(logic, bel, f'FF{which}_SR_SYNC') else f', posedge {reset}'
            value = self.attribute(logic, bel, f'FF{which}_SRVAL')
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
            pad, logic = self.tile_at((x, y), ('IOB',)), self.tile_at((x, y), ('IOI_WE', 'IOI_SN'))
            escaped = name if re.fullmatch(r'\w+', name) else f'\\{name} '
            drives = self.attribute(pad, f'IOB[{index}]', 'OUTPUT_ENABLE')
            receives = self.attribute(pad, f'IOB[{index}]', 'IBUF_MODE') != 'NONE'
            if receives or not drives:
                self.lines.append(f'wire x{x}y{y}_pad{index} = {escaped};')
                self.memo[(id(logic), f'ILOGIC[{index}]', 'FABRICOUT')] = self.memo[(id(pad), f'IOB[{index}]', 'I')] = (
                    inverted(f'x{x}y{y}_pad{index}') if self.attribute(pad, f'IOB[{index}]', 'I_INV') else f'x{x}y{y}_pad{index}')
                ports.append(('input', escaped))
            if drives:
                bel = f'OLOGIC[{index}]'
                data = (escaped.rstrip() + '__out ' if escaped.startswith('\\') else escaped + '__out') if receives else escaped
                release = self.pad_signal(logic, bel, 'T')
                outputs.append((data, logic, bel))
                ports.append(('output', data))
                if receives or release != "1'b0":
                    enable = escaped.rstrip() + '__oe ' if escaped.startswith('\\') else escaped + '__oe'
                    ports.append(('output', enable))
                    self.lines.append(f'assign {enable} = {inverted(release)};')
        for port, logic, bel in outputs:
            self.lines.append(f"assign {port} = {self.pad_signal(logic, bel, 'O')};")
        while self.pending:
            self.register(*self.pending.pop())
        if self.inputs:
            unnamed = ', '.join(f'X{x}Y{y} pad {i}' for x, y, i in sorted(self.inputs))
            raise Unsupported(f'Outputs depend on pads without a name in the constraints: {unnamed}')
        header = f"module {MODULE} ({', '.join(name for _, name in ports)});\n"
        header += ''.join(f'{direction} {name};\n' for direction, name in ports)
        header += 'function lut6(input [63:0] init, input [5:0] pins); lut6 = init[pins]; endfunction\n'
        return header + '\n'.join(self.registers + self.lines) + '\nendmodule\n'


def read_constraints(path):
    found = NET.findall(path.read_text())
    if not found:
        raise ValueError(f'No NET ... LOC lines in {path}')
    return found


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
                  flip_flops=netlist.cells['ff'], lut_memories=netlist.cells.get('lut_memory', 0),
                  inputs_assumed_high=len(netlist.assumed_high))
    if report['lut_memories']:
        report['unverified'] = ['LUT memories and shift registers: data pin choice and table layout follow the 7 series']
    return [source], [], report
