"""Virtex-4 configuration images through the Project Combine database (databases/virtex4.txt).

The routing model, the netlist writer and the stream reader come from xilinx/virtex2.py.
This file adds what is particular to Virtex-4: frames of 41 words per region of 16 rows,
regions numbered away from the configuration centre, one routing tile class for the whole
device, the clock column in the middle and the slice with its extra outputs.
"""
import gzip
import hashlib
import re
import struct
from pathlib import Path

from xilinx import virtex2
from xilinx.virtex2 import HIGH, LOW, Unsupported, inverted, read_constraints

FRONTEND = 'virtex4-combine'
MODULE = 'v4_design'
ROWS, ROW_BITS, FRAME_BITS = 16, 80, 1312
WIDTH = {'clblm': 22, 'bram': 20, 'dsp': 21, 'io': 30, 'cfg': 30, 'gt': 20}


# The database carries no identification codes for this family; these are the ones of the configuration guide
# (UG071). Only the LX25 code was seen in an image.
IDCODES = {0x1658093: 'xc4vlx15', 0x167c093: 'xc4vlx25', 0x16a4093: 'xc4vlx40', 0x16b4093: 'xc4vlx60',
           0x16d8093: 'xc4vlx80', 0x1700093: 'xc4vlx100', 0x1718093: 'xc4vlx160', 0x1734093: 'xc4vlx200',
           0x2068093: 'xc4vsx25', 0x2088093: 'xc4vsx35', 0x20b0093: 'xc4vsx55',
           0x1e58093: 'xc4vfx12', 0x1e64093: 'xc4vfx20', 0x1e8c093: 'xc4vfx40', 0x1eb4093: 'xc4vfx60',
           0x1ee4093: 'xc4vfx100', 0x1f14093: 'xc4vfx140'}


class Database(virtex2.Database):
    def __init__(self, path=None):
        super().__init__(path, 'virtex4.txt')
        # Outside the logic columns a block reaches the routing through an interface tile: each routing output
        # is its block-side twin unless the tile is in its test mode.
        text = self.text[self.text.index('tile_class INTF {'):]
        text = text[:text.index('\n\t\t}\n')]
        self.classes['INTF'].fixed.update((out, block) for out, block in re.findall(r'(\S+) = (\S+) \|\| \[', text))

    def device(self, idcode):
        name = IDCODES.get(idcode & 0x0fffffff)
        if name not in self.devices:
            raise Unsupported(f'No Virtex-4 device with identification code {idcode:08x}')
        block = self.devices[name]
        return name, self.chips[next(line.split()[1].rstrip(';') for line in block.lines if line.startswith('chip '))], block


def configuration(raw):
    """Identification code and the frame writes of a Virtex-4 image: [(address, words)]."""
    if raw[:2] == b'\x1f\x8b':
        raw = gzip.decompress(raw)
    start = raw.find(virtex2.SYNC)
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
        if register == 12 and words:
            idcode = words[0]
        elif register == 1 and words:
            address = words[0]
        elif register == 2 and count:
            writes.append((address, words))
        elif register == 10 and count:
            raise Unsupported('The image repeats frames (compressed images are not read)')
        elif register == 11 and count:
            raise Unsupported('The image is encrypted')
        elif register == 4 and words and words[0] == 13:
            break
    if idcode is None or not writes:
        raise Unsupported('The image has no identification code or no frame data')
    return idcode, writes


class Design(virtex2.Design):
    def __init__(self, db, raw):
        self.db = db
        self.idcode, writes = configuration(raw)
        self.part, chip, self.device = db.device(self.idcode)
        if any(line.startswith(('ppc', 'cols_vbrk')) for line in chip.lines):
            raise Unsupported(f'{self.part}: devices with PowerPC blocks or transceivers are not laid out')
        # Column kinds in order, from the text: the configuration column is a nested block there.
        text = db.text[db.text.index(f'\n{chip.head} {{'):]
        text = text[text.index('columns {'):text.index('\n\t}\n')]
        self.columns = [None] * len(re.findall(r'// X\d+', text))
        for line in text.splitlines():
            found = re.search(r'// X(\d+)', line)
            if found:
                self.columns[int(found[1])] = 'cfg' if line.strip().startswith('}') else line.split(',')[0].strip()
        self.centre = [(int(re.search(r'Y(\d+)', line)[1]), line.split()[0]) for line in chip.one('columns').blocks[0].lines]
        number = lambda prefix: int(re.search(r'\d+', next(line for line in chip.lines if line.startswith(prefix)))[0])
        self.regions, self.middle, self.buffers = number('regs'), number('reg_cfg'), number('reg_clk') * ROWS
        self.width, self.height = len(self.columns), self.regions * ROWS
        self.clock_column = self.columns.index('cfg')
        self.frames(writes)
        self.tiles, self.cell_tiles, self.links = [], {}, {}
        self.drivers, self.outputs, self.long = {}, {}, {}
        self.layout()
        self.connect()
        self.decode()

    # --- frames --------------------------------------------------------------------
    def frames(self, writes):
        order = {}
        regions = sorted(range(self.regions), key=lambda region: (region < self.middle, abs(region - self.middle)))
        self.column_frame = [{} for _ in range(self.regions)]
        self.spine_frame, self.memory_frame = {}, [{} for _ in range(self.regions)]

        def block(kind, region, major, count):
            away = region - self.middle
            row, bottom = (away, 0) if away >= 0 else (-1 - away, 1)
            first = len(order)
            for minor in range(count):
                order[bottom << 22 | kind << 19 | row << 14 | major << 6 | minor] = len(order)
            return first
        for region in regions:
            major = 0
            for x, kind in enumerate(self.columns):
                if kind == 'bram':
                    continue
                self.column_frame[region][x] = block(0, region, major, WIDTH[kind])
                major += 1
                if kind == 'cfg':
                    self.spine_frame[region] = block(0, region, major, 3)
                    major += 1
        memories = [x for x, kind in enumerate(self.columns) if kind == 'bram']
        for region in regions:
            for major, x in enumerate(memories):
                self.column_frame[region][x] = block(1, region, major, WIDTH['bram'])
        for region in regions:
            for major, x in enumerate(memories):
                self.memory_frame[region][x] = block(2, region, major, 64)
        self.frame, words = [0] * len(order), FRAME_BITS // 32
        group = [address >> 14 for address in order]         # kind, half and region: two filler frames follow each
        for address, data in writes:
            if address not in order or len(data) % words:
                raise Unsupported(f'The image writes {len(data)} words at {address:08x}, which does not fit {self.part}')
            index, skip = order[address], 0
            for n in range(len(data) // words - 1):          # the last frame of a write only pushes the others in
                if skip:
                    skip -= 1
                    continue
                if index >= len(self.frame):
                    raise Unsupported(f'The image has more frames than {self.part}')
                self.frame[index] = sum(word << 32 * i for i, word in enumerate(data[n * words:(n + 1) * words]))
                index += 1
                if index == len(group) or group[index] != group[index - 1]:
                    skip = 2
            self.written = index

    def placed(self, frame, y, step=ROW_BITS, rows=ROWS - 1, height=ROW_BITS):
        region, row = divmod(y, ROWS)
        below = region < self.middle
        position = (rows - row if below else row) * step
        position += 32 if position >= 640 else 0
        return (frame[region], position, height) if below else (frame[region], position)

    def main(self, x, y):
        return self.placed({r: f[x] for r, f in enumerate(self.column_frame)}, y)

    def spine(self, y):
        return self.placed(self.spine_frame, y)

    def clock_row(self, x, y):
        return self.column_frame[y // ROWS][x], 640

    # --- tiles ---------------------------------------------------------------------
    def layout(self):
        c, top = self.clock_column, self.height - 1
        occupied = set(range(self.buffers - 8, self.buffers + 8))
        self.below, self.above = 0, self.height                  # where the pads of the centre column begin and end
        for row, kind in self.centre:
            tall = 8 if kind == 'sysmon' else 4
            occupied.update(range(row, row + tall))
            if row < self.buffers:
                self.below = max(self.below, row + tall)
            else:
                self.above = min(self.above, row)
        for x, kind in enumerate(self.columns):
            for y in range(self.height):
                self.routing(x, y, 'INT')
                if kind != 'clblm':
                    self.add('INTF', [(x, y)], [self.main(x, y)])
                if kind == 'clblm':
                    self.add('CLB', [(x, y)], [self.main(x, y)])
                elif kind == 'io' or kind == 'cfg' and y not in occupied:
                    self.add('IO', [(x, y)], [self.main(x, y)])
                elif kind in ('bram', 'dsp') and y % 4 == 0:
                    rects = [self.main(x, y + i) for i in range(4)]
                    if kind == 'bram':
                        rects.append(self.placed({r: f[x] for r, f in enumerate(self.memory_frame)}, y, rows=12, height=320))
                    self.add(kind.upper(), [(x, y + i) for i in range(4)], rects)
                if y % ROWS == 8:
                    self.add('HCLK', [(x, y)], [self.clock_row(x, y)])
        column = lambda y, count: [(c, y + i) for i in range(count)]
        spines = lambda y, count: [self.spine(y + i) for i in range(count)]
        self.add('CLK_BUFG', column(self.buffers - 8, 16) + [(c + 1, self.buffers - 8), (c + 1, self.buffers)],
                 spines(self.buffers - 8, 16))
        chain = [(self.below, 'CLK_IOB_S', 16), (self.above - 16, 'CLK_IOB_N', 16)]
        for row, kind in self.centre:
            if kind in ('dcm', 'ccm'):
                self.add(kind.upper(), column(row, 4), [self.main(c, row + i) for i in range(4)])
                if row % 8 == 0:
                    chain.append((row, 'CLK_DCM_S' if row < self.buffers else 'CLK_DCM_N', 8))
        for row, kind, count in chain:
            self.add(kind, column(row, count), spines(row, count))
        for y in range(8, self.height, ROWS):
            for x, kind in enumerate(self.columns):
                if kind == 'io':
                    name = 'HCLK_IO_DCI' if y % 32 == 8 else 'HCLK_IO_LVDS'
                elif kind != 'cfg':
                    continue
                elif y < self.below or y > self.above:
                    name = 'HCLK_DCM'
                else:
                    name = {self.below: 'HCLK_IO_DCM_N', self.above: 'HCLK_IO_DCM_S',
                            self.buffers + 8: 'HCLK_IO_CFG_N'}.get(y, 'HCLK_IO_CENTER')
                self.add(name, [(x, y + i) for i in (-2, -1, 0, 1)] + [(x + 1, y)], [self.clock_row(x, y)])
            self.add('CLK_HROW', [(c, y), (c + 1, y)], [self.spine(y - 1), self.spine(y), (self.spine_frame[y // ROWS], 640)])
        # Joins that are not the plain pass to the next cell.
        east = self.width - 1
        for x in range(self.width):
            self.links[(x, 0)]['S'], self.links[(x, top)]['N'] = ('TERM_S', None), ('TERM_N', None)
            for y in range(8, self.height, 8):
                self.links[(x, y - 1)]['N'], self.links[(x, y)]['S'] = ('BRKH_N', (x, y)), ('BRKH_S', (x, y - 1))
        for y in range(self.height):
            self.links[(0, y)]['W'], self.links[(east, y)]['E'] = ('TERM_W', None), ('TERM_E', None)
            self.links[(c, y)]['E'], self.links[(c + 1, y)]['W'] = ('CLB_BUFFER_E', (c + 1, y)), ('CLB_BUFFER_W', (c, y))
        previous, towards, back = None, 'CLK_NEXT', 'CLK_PREV'
        for row in sorted([row for row, _, _ in chain] + [self.buffers]):
            cell = (c, row)
            if row == self.buffers:
                cell = (c, row - 8)
            if previous is not None:
                self.links[previous][towards], self.links[cell][back] = (towards, cell), (back, previous)
            previous = (c, row)
            if row == self.buffers:
                towards, back = back, towards
        for x in (i for i, kind in enumerate(self.columns) if kind == 'io'):
            for y in range(8 + ROWS, self.height, ROWS):
                self.links[(x, y - ROWS)]['IO_N'], self.links[(x, y)]['IO_S'] = ('IO_N', (x, y)), ('IO_S', (x, y - ROWS))

    def root(self, slot, x, y):
        c, middle = self.clock_column, y // ROWS * ROWS + 8
        if slot == 'LEAF':
            return x, middle
        if slot == 'LEAF_DCM':
            return x, (middle - 1 if y % ROWS < 8 else middle)
        if slot == 'HROW':
            return (c if x <= c else c + 1), middle
        if slot == 'GLOBAL':
            return c, self.buffers
        if slot == 'GIOB':
            return c, (self.below if y < self.buffers else self.above - 16)
        raise Unsupported(f'Unresolved active resource: clock region {slot} at X{x}Y{y}')


# --- netlist -------------------------------------------------------------------------
# FX = BY ? first : second, as (slice, output, rows up); carry enters a slice from (slice, rows up).
WIDE = {0: ((0, 'f5', 0), (2, 'f5', 0)), 1: ((1, 'f5', 0), (3, 'f5', 0)),
        2: ((0, 'fx', 0), (1, 'fx', 0)), 3: ((2, 'fx', 0), (2, 'fx', 1))}
CARRY_FROM = {2: (0, 0), 3: (1, 0), 0: (2, -1), 1: (3, -1)}
PAD = re.compile(r'IOB_(\d+)_(\d+)')
WEST = {4: (7, 5), 6: (7, 9, 5), 8: (7, 11, 9, 5), 10: (7, 11, 13, 9, 5), 12: (7, 11, 15, 13, 9, 5)}


class Netlist(virtex2.Netlist):
    module = MODULE

    def __init__(self, design):
        super().__init__(design)
        self.pads = {}
        d, c = design, design.clock_column
        sides = [x for x, kind in enumerate(d.columns) if kind == 'io']
        for y in range(d.height):
            for x, add in zip(sides, (0, 1)):
                bank = WEST[d.regions][y // 32] + add
                for i in (0, 1):
                    self.pads[(bank, y % 32 * 2 + i)] = (x, y, i)
            if self.tile_at((c, y), ('IO',)) is None:
                continue
            if y < d.buffers:
                bank, first = ((4, y % 8 * 2) if y < d.below + 8 else (2, y % 8 * 2) if y >= d.buffers - 16 else
                               (2, y % 16 * 2 + 16) if y < d.below + 24 else (2, y % 16 * 2 + 48))
            else:
                bank, first = ((3, y % 8 * 2) if y >= d.above - 8 else (1, y % 8 * 2) if y < d.buffers + 16 else
                               (1, y % 16 * 2 + 16) if y >= d.above - 24 else (1, y % 16 * 2 + 48))
            for i in (0, 1):
                self.pads[(bank, first + i)] = (c, y, i)

    def has(self, tile, bel, name):
        return name in self.db.classes[tile.kind].bels[bel][2]

    def output(self, tile, bel, pin):
        x, y = next(iter(tile.cells.values()))
        if bel.startswith('SLICE'):
            if pin in ('XQ', 'YQ'):
                name = f'{self.tag(tile, bel)}_{pin.lower()}'
                self.pending.append((tile, bel, pin[0], name))
                return name
            return self.internal(tile, bel, {'X': 'f', 'Y': 'g', 'XB': 'cyf', 'YB': 'cyg'}.get(pin, pin.lower()))
        if bel.startswith('ILOGIC'):
            index = int(bel[7])
            if self.attribute(tile, bel, 'SERDES'):
                raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} as a deserialiser')
            if pin in ('O', 'CLKPAD'):
                if (id(tile), bel, 'O') in self.memo:
                    return self.memo[(id(tile), bel, 'O')]
                name = self.memo[(id(tile), bel, 'O')] = self.wire(f'x{x}y{y}_pad{index}')
                self.inputs[(x, y, index)] = name
                return name
            if pin == 'Q1':
                return self.input_register(tile, bel)
        if bel.startswith('BUFGCTRL'):
            return self.clock_buffer(tile, bel)
        raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel}.{pin}')

    def clock_buffer(self, tile, bel):
        """A global buffer whose select pins are constant passes that input on; a switching one is refused."""
        take = []
        for n in '01':
            pins = [self.pin(tile, bel, f'S{n}'), self.pin(tile, bel, f'CE{n}')]
            if any(value not in (LOW, HIGH) for value in pins):
                raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} switches between its inputs')
            take.append(pins == [HIGH, HIGH])
        if take == [True, False]:
            return self.pin(tile, bel, 'I0')
        if take == [False, True]:
            return self.pin(tile, bel, 'I1')
        if take == [False, False]:
            return f"1'b{self.attribute(tile, bel, 'INIT_OUT')}"
        raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} selects both inputs')

    # --- slices ----------------------------------------------------------------------
    def internal(self, tile, bel, what):
        key = (id(tile), bel, what)
        if key in self.names:
            return self.names[key]
        index = int(bel[6])
        for half in 'FG':
            for mode in ('RAM', 'SHIFT'):
                if self.has(tile, bel, f'{half}_{mode}_ENABLE') and self.attribute(tile, bel, f'{half}_{mode}_ENABLE'):
                    raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} uses its {half} table as '
                                      f'{"memory" if mode == "RAM" else "a shift register"}')
        name = self.names[key] = self.wire(f'{self.tag(tile, bel)}_{what}')
        choice = lambda attribute: self.attribute(tile, bel, attribute)
        own = lambda item: self.internal(tile, bel, item)
        if what in ('f', 'g'):
            init = self.design.value(tile, self.db.classes[tile.kind].bels[bel][2][what.upper()][0])
            fixed, pins = {}, []
            for position in (3, 2, 1, 0):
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
            sides = []
            for other, item, up in WIDE[index]:
                source = self.other(tile, other, up)
                if source[0] is None:
                    raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} wide multiplexer reaches '
                                      'outside the fabric')
                sides.append(self.internal(*source, item))
            self.unverified.add('Six-input and wider multiplexers: wired as Project Combine documents them, not compared')
            self.lines.append(f"assign {name} = {self.pin(tile, bel, 'BY')} ? {sides[0]} : {sides[1]};")
        elif what == 'cin':
            if choice('CYINIT') == 'BX':
                value = self.pin(tile, bel, 'BX')
            else:
                source = self.other(tile, *CARRY_FROM[index])
                if source[0] is None:
                    raise Unsupported(f'Unresolved active resource: {self.where(tile)} carry enters from outside the fabric')
                value = self.internal(*source, 'cyg')
            self.lines.append(f'assign {name} = {value};')
        elif what in ('cyf', 'cyg'):
            half = what[-1].upper()
            self.cells['carry'] += what == 'cyf'
            before = own('cin') if half == 'F' else own('cyf')
            data = choice(f'CY0{half}')
            if data.startswith('CONST'):
                data = f"1'b{data[-1]}"
            elif data == 'PROD':
                data = f"({self.pin(tile, bel, half + '2')} & {self.pin(tile, bel, half + '3')})"
            else:
                data = self.pin(tile, bel, data)
            self.lines.append(f'assign {name} = {own(what[-1])} ? {before} : {data};')
        elif what in ('fxor', 'gxor'):
            self.lines.append(f"assign {name} = {own(what[0])} ^ {own('cin') if what == 'fxor' else own('cyf')};")
        elif what == 'xmux':
            self.lines.append(f"assign {name} = {own(choice('FXMUX').lower())};")
        elif what == 'ymux':
            self.lines.append(f"assign {name} = {own(choice('GYMUX').lower())};")
        else:
            raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel}.{what.upper()}')
        if what in ('cyf', 'cyg'):
            letter = 'X' if what == 'cyf' else 'Y'
            if self.has(tile, bel, f'{letter}BMUX') and choice(f'{letter}BMUX') != f'{what[-1].upper()}CY':
                raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} shift register output')
        return name

    def register(self, tile, bel, letter, out):
        choice = lambda attribute: self.attribute(tile, bel, attribute)
        self.registers.append(f"reg {out} = 1'b{choice(f'FF{letter}_INIT')};")
        self.cells['ff'] += 1
        selected = choice(f'D{letter}MUX')
        data = (self.pin(tile, bel, selected) if selected in ('BX', 'BY') else
                self.internal(tile, bel, {'X': 'f', 'Y': 'g', 'XB': 'cyf', 'YB': 'cyg'}.get(selected, selected.lower())))
        clock = self.wire(f'{out}_clk')
        self.lines.append(f"assign {clock} = {self.pin(tile, bel, 'CLK')};")
        enable = self.pin(tile, bel, 'CE')
        uses_reset = (not self.has(tile, bel, 'FF_SR_ENABLE') or choice('FF_SR_ENABLE')) and self.pin(tile, bel, 'SR') != LOW
        if choice('FF_LATCH'):
            if uses_reset or choice('FF_REV_ENABLE'):
                raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} latch with set or reset')
            self.lines.append(f'always @* if ({clock} && {enable}) {out} = {data};')
            return
        resets = []
        if uses_reset:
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

    # --- pads ------------------------------------------------------------------------
    def pad_clock(self, tile, bel, out, inverted_):
        clock = self.wire(f'{out}_clk')
        value = self.pin(tile, bel, 'CLK')
        self.lines.append(f'assign {clock} = {inverted(value) if inverted_ else value};')
        return clock

    def reset_of(self, tile, bel, out, sync, value, action, enabled=True):
        if enabled and self.pin(tile, bel, 'SR') != LOW:
            reset = self.wire(f'{out}_sr')
            self.lines.append(f"assign {reset} = {self.pin(tile, bel, 'SR')};")
            return ('' if sync else f', posedge {reset}'), f"if ({reset}) {out} <= 1'b{value}; else {action}"
        return '', action

    def input_register(self, tile, bel):
        choice = lambda attribute: self.attribute(tile, bel, attribute)
        x, y = tile.cells['CELL']
        if not choice('FFI_ENABLE') or choice('FFI_LATCH') or choice('DATA_RATE') != 'SDR' and self.connected_out(tile, bel, 'Q2'):
            raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} input latch or double data rate input')
        if self.pin(tile, bel, 'REV') != LOW:
            raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} input register with two resets')
        out = f'x{x}y{y}_i{bel[7]}_q1'
        self.registers.append(f"reg {out} = 1'b{choice('FFI1_INIT')};")
        self.cells['ff'] += 1
        self.unverified.add('Pad input registers: clock polarity and enable are read as documented, not compared')
        clock = self.pad_clock(tile, bel, out, choice('CLK_INV') & 1)
        action = f"if ({self.pin(tile, bel, 'CE1')}) {out} <= {self.expression(('bel', tile, bel, 'O'))};"
        edge, action = self.reset_of(tile, bel, out, choice('FFI_SR_SYNC'), choice('FFI1_SRVAL'), action)
        self.lines.append(f'always @(posedge {clock}{edge}) {action}')
        return out

    def connected_out(self, tile, bel, pin):
        return False                                           # nothing asks for the second register unless it is traced

    def pad_signal(self, tile, bel, which):
        """Data (O) or release (T) of a pad: straight from the fabric or through its register."""
        choice = lambda attribute: self.attribute(tile, bel, attribute)
        if choice('SERDES'):
            raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} as a serialiser')
        selected = choice(f'V4_MUX_{which}')
        pin = 'D1' if which == 'O' else 'T1'
        if selected == 'NONE':
            return None
        if selected == pin:
            return self.pin(tile, bel, pin)
        if selected.endswith('DDR') or choice(f'FF{which}_LATCH') or choice(f'FF{which}_REV_ENABLE') and self.pin(tile, bel, 'REV') != LOW:
            raise Unsupported(f'Unresolved active resource: {self.where(tile)} {bel} latch, double data rate or two resets')
        x, y = tile.cells['CELL']
        out = f'x{x}y{y}_o{bel[7]}_{which.lower()}q'
        self.registers.append(f"reg {out} = 1'b{choice(f'FF{which}_INIT')};")
        self.cells['ff'] += 1
        self.unverified.add('Pad output registers: reset value and clock polarity are read as documented, not compared')
        clock = self.pad_clock(tile, bel, out, choice('CLK1_INV'))
        action = f"if ({self.pin(tile, bel, 'OCE' if which == 'O' else 'TCE')}) {out} <= {self.pin(tile, bel, pin)};"
        edge, action = self.reset_of(tile, bel, out, choice(f'FF{which}_SR_SYNC'), choice(f'FF{which}_SRVAL') & 1, action,
                                     choice(f'FF{which}_SR_ENABLE'))
        self.lines.append(f'always @(posedge {clock}{edge}) {action}')
        return out

    def verilog(self, package, constraints):
        bond = next((line.split()[-1].rstrip(';') for line in self.design.device.lines if line.split()[:2] == ['bond', package]), None)
        if bond is None:
            raise ValueError(f'{self.design.part} has no package {package}')
        balls = dict(re.findall(r'pin (\w+) = (IOB_\d+_\d+)', '\n'.join(self.db.bonds[bond].lines)))
        ports, outputs = [], []
        for name, ball in constraints:
            if ball not in balls:
                raise ValueError(f'No pad {ball} in package {package}')
            x, y, index = self.pads[tuple(int(n) for n in PAD.fullmatch(balls[ball]).groups())]
            tile = self.tile_at((x, y), ('IO',))
            escaped = name if re.fullmatch(r'\w+', name) else f'\\{name} '
            if not self.attribute(tile, f'IOB[{index}]', 'OUTPUT_ENABLE'):
                self.lines.append(f'wire x{x}y{y}_pad{index} = {escaped};')
                self.memo[(id(tile), f'ILOGIC[{index}]', 'O')] = f'x{x}y{y}_pad{index}'
                ports.append(('input', escaped))
                continue
            bel = f'OLOGIC[{index}]'
            outputs.append((escaped, tile, bel))
            ports.append(('output', escaped))
            release = self.pad_signal(tile, bel, 'T')
            if release not in (None, LOW):
                enable = escaped.rstrip() + '__oe ' if escaped.startswith('\\') else escaped + '__oe'
                ports.append(('output', enable))
                self.lines.append(f'assign {enable} = {inverted(release)};')
        for port, tile, bel in outputs:
            self.lines.append(f"assign {port} = {self.pad_signal(tile, bel, 'O') or LOW};")
        return self.finish(ports)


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
                  flip_flops=netlist.cells['ff'], inputs_assumed_high=len(netlist.assumed_high))
    if netlist.unverified:
        report['unverified'] = sorted(netlist.unverified)
    return [source], [], report
