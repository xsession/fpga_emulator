"""Read a 7-series configuration image with the Project X-Ray database.

Artix-7 and Spartan-7 share this code; the family only selects the database
directory. Three steps: split the image into configuration frames, turn the
frames of every tile into the named features of the database, then join
programmed interconnect points, fixed connections and site settings into a
netlist that is written out as Verilog.
"""
import gzip
import json
import os
from pathlib import Path
import re
import struct

SYNC = bytes.fromhex('aa995566')
WORDS = 101                       # words in one 7-series frame
FAR, FDRI, CMD, IDCODE = 1, 2, 4, 12
BUSES = ('CLB_IO_CLK', 'BLOCK_RAM', 'CFG_CLB')
FAMILIES = {0x362d093: ('artix7', 'xc7a50t'), 0x362c093: ('artix7', 'xc7a50t'),
            0x3631093: ('artix7', 'xc7a100t'), 0x3636093: ('artix7', 'xc7a200t'),
            0x362f093: ('spartan7', 'xc7s50')}


class Unsupported(ValueError):
    pass


def database(family):
    root = Path(os.environ.get('XRAY_DB', ''))
    if not (root / family).is_dir():
        raise ValueError(f'Set XRAY_DB to a Project X-Ray database holding {family}/')
    return root / family


def frame_order(part):
    """Frame addresses in configuration order, with None for the two pad frames after each row."""
    order = []
    for bus_index, bus in enumerate(BUSES):
        for half_index, half in enumerate(('top', 'bottom')):
            rows = part['global_clock_regions'].get(half, {}).get('rows', {})
            for row in sorted(rows, key=int):
                columns = rows[row]['configuration_buses'].get(bus, {}).get('configuration_columns', {})
                for column in sorted(columns, key=int):
                    for minor in range(columns[column]['frame_count']):
                        order.append(bus_index << 23 | half_index << 22 | int(row) << 17 | int(column) << 7 | minor)
                if columns:
                    order += [None, None]
    return order


def read_frames(raw, part):
    """Return (idcode, {frame address: tuple of 101 words})."""
    start = raw.find(SYNC)
    if start < 0:
        raise Unsupported('Unsupported image: no 7-series sync word')
    words = struct.unpack(f'>{(len(raw) - start) // 4}I', raw[start:start + (len(raw) - start) // 4 * 4])
    order = frame_order(part)
    position = {address: index for index, address in enumerate(order) if address is not None}
    frames, idcode, far, register, at = {}, None, 0, None, 1
    while at < len(words):
        header = words[at]
        at += 1
        kind = header >> 29
        if kind == 1:
            operation, register, count = header >> 27 & 3, header >> 13 & 0x3fff, header & 0x7ff
        elif kind == 2:
            operation, count = header >> 27 & 3, header & 0x7ffffff
        else:
            continue
        if operation != 2:
            continue
        payload = words[at:at + count]
        at += count
        if register == FAR and payload:
            far = payload[0]
        elif register == IDCODE and payload:
            idcode = payload[0]
        elif register == CMD and payload and payload[0] == 13:
            break                                         # DESYNC ends the configuration
        elif register == FDRI and count:
            if far not in position:
                raise Unsupported(f'Unsupported image: frame address 0x{far:08x} is not in this part')
            index = position[far]
            for offset in range(0, count - WORDS + 1, WORDS):
                if index >= len(order):
                    break                                 # trailing dummy frame
                if order[index] is not None:
                    frames[order[index]] = payload[offset:offset + WORDS]
                index += 1
    if not frames:
        raise Unsupported('Unsupported image: no configuration frames (compressed or encrypted images are not read)')
    return idcode, frames


class Database:
    def __init__(self, family, fabric):
        self.root = database(family)
        self.fabric = fabric
        self.grid = json.loads((self.root / fabric / 'tilegrid.json').read_text())
        self.segbits, self.types, self.ppips = {}, {}, {}

    def bits(self, tile_type):
        """Feature name -> list of (frame, bit, wanted value) for one tile type."""
        if tile_type not in self.segbits:
            table = {}
            path = self.root / f'segbits_{tile_type.lower()}.db'
            if path.is_file():
                for line in path.read_text().splitlines():
                    name, *bits = line.split()
                    if bits and bits[0] not in ('<const0>', '<const1>'):
                        table[name.split('.', 1)[1]] = [
                            (int(b.lstrip('!').split('_')[0]), int(b.split('_')[1]), not b.startswith('!')) for b in bits]
            self.segbits[tile_type] = table
        return self.segbits[tile_type]

    def tile_type(self, name):
        if name not in self.types:
            path = self.root / f'tile_type_{name}.json'
            self.types[name] = json.loads(path.read_text()) if path.is_file() else dict(pips={}, sites=[], wires={})
        return self.types[name]


def features(db, frames, named=None):
    """Tile name -> set of features that the frames switch on.

    When a set is passed as named, the set bits that the active features account for are
    added to it as (frame address, bit in frame).
    """
    found = {}
    for tile, entry in db.grid.items():
        block = entry.get('bits', {}).get('CLB_IO_CLK')
        if not block:
            continue
        # A single-pad tile at the end of an IO column borrows the table of the two-pad
        # tile type: its words are that tile's upper or lower half.
        alias = block.get('alias')
        table = db.bits(alias['type'] if alias else entry['type'])
        if not table:
            continue
        base, first_word = int(block['baseaddr'], 16), block['offset']
        shift = alias['start_offset'] * 32 if alias else 0
        limit = block['words'] * 32
        columns = [frames.get(base + minor) for minor in range(block['frames'])]
        if not any(data and any(data[first_word:first_word + block['words']]) for data in columns):
            continue                                      # nothing programmed in this tile

        def bit(frame, index):
            data = columns[frame] if frame < len(columns) else None
            return bool(data and data[first_word + index // 32] >> (index % 32) & 1)

        active = {name for name, bits in table.items()
                  if all(0 <= b - shift < limit for _, b, _ in bits)
                  and all(bit(f, b - shift) == wanted for f, b, wanted in bits)}
        if named is not None:
            for name in active:
                named.update((base + f, first_word * 32 + b - shift) for f, b, wanted in table[name] if wanted)
        if alias:
            half = '_Y0.' if alias['start_offset'] else '_Y1.'
            active = {name.replace(half, '_Y0.') for name in active if half in name or '_Y' not in name}
        if active:
            found[tile] = active
    return found


FRONTEND = '7series-xray'
MODULE = 'xc7_design'
SITE_NAME = re.compile(r'X(\d+)Y(\d+)$')
PACKAGE_PIN = re.compile(r'PACKAGE_PIN\s+(\w+)[^\[\n]*\[\s*get_ports\s+(?:\{\s*([^}\s]+)\s*\}|([^\s\]]+))', re.I)
LUTS = 'ABCD'


class Netlist:
    """Programmed connections and site settings of one image, lowered to Verilog on demand."""

    def __init__(self, db, active):
        self.db, self.active = db, active
        self.at = {(e['grid_x'], e['grid_y']): name for name, e in db.grid.items()}
        self.links = {}                      # (tile type, wire) -> [(dx, dy, other type, other wire)]
        for entry in json.loads((db.root / db.fabric / 'tileconn.json').read_text()):
            (first, second), (dx, dy) = entry['tile_types'], entry['grid_deltas']
            for a, b in entry['wire_pairs']:
                self.links.setdefault((first, a), []).append((dx, dy, second, b))
                self.links.setdefault((second, b), []).append((-dx, -dy, first, a))
        self.canonical, self.members, self.fixed, self.site_pins, self.pips = {}, {}, {}, {}, {}
        self.memo, self.lines, self.registers, self.pending = {}, [], [], []
        self.inputs, self.assumed_high, self.cells = {}, set(), dict(lut=0, carry=0, ff=0)
        self.names = {}

    # --- wires -----------------------------------------------------------------
    def node(self, tile, wire):
        key = (tile, wire)
        if key in self.canonical:
            return self.canonical[key]
        group, queue = {key}, [key]
        while queue:
            name, current = queue.pop()
            entry = self.db.grid[name]
            for dx, dy, other_type, other_wire in self.links.get((entry['type'], current), ()):
                other = self.at.get((entry['grid_x'] + dx, entry['grid_y'] + dy))
                if other and self.db.grid[other]['type'] == other_type and (other, other_wire) not in group:
                    group.add((other, other_wire))
                    queue.append((other, other_wire))
        head = min(group)
        self.members[head] = sorted(group)
        for item in group:
            self.canonical[item] = head
        return head

    def tile_pips(self, tile):
        """Destination wire -> source wire for the interconnect points programmed in one tile."""
        if tile not in self.pips:
            wires = self.db.tile_type(self.db.grid[tile]['type'])['wires']
            table = {}
            for feature in self.active.get(tile, ()):
                parts = feature.split('.')
                if len(parts) == 2 and parts[0] in wires and parts[1] in wires:
                    if table.setdefault(parts[0], parts[1]) != parts[1]:
                        raise Unsupported(f'Two programmed drivers for {parts[0]} in {tile}')
            self.pips[tile] = table
        return self.pips[tile]

    def fixed_pips(self, tile_type):
        if tile_type not in self.fixed:
            always, default = {}, {}
            path = self.db.root / f'ppips_{tile_type.lower()}.db'
            if path.is_file():
                for line in path.read_text().splitlines():
                    name, kind = line.split()
                    _, destination, source = name.split('.')
                    if kind == 'always':
                        # A fixed path from one pin of a site to another is the site's own
                        # pass-through. The site model decides whether it applies.
                        pins = self.pins_of(tile_type)
                        if destination in pins and source in pins and pins[destination][:3] == pins[source][:3]:
                            continue
                        always[destination] = source
                    elif kind == 'default':
                        default[destination] = source
            self.fixed[tile_type] = (always, default)
        return self.fixed[tile_type]

    def driver(self, node):
        group = self.members[node]
        for tile, wire in group:
            source = self.tile_pips(tile).get(wire)
            if source:
                return self.node(tile, source)
        for index in (0, 1):
            for tile, wire in group:
                source = self.fixed_pips(self.db.grid[tile]['type'])[index].get(wire)
                if source:
                    return self.node(tile, source)
        return None

    def source(self, node):
        seen = set()
        while node not in seen:
            seen.add(node)
            following = self.driver(node)
            if following is None:
                return node
            node = following
        raise Unsupported(f'Routing loop at {node[0]}/{node[1]}')

    # --- sites -----------------------------------------------------------------
    def pins_of(self, tile_type):
        """Wire -> (site prefix, x, y, site type, pin) for the site pins of a tile type."""
        if tile_type not in self.site_pins:
            table = {}
            for site in self.db.tile_type(tile_type)['sites']:
                x, y = map(int, SITE_NAME.search(site['name']).groups())
                for pin, entry in site['site_pins'].items():
                    if entry and entry.get('wire'):
                        table[entry['wire']] = (site['prefix'], x, y, site['type'], pin)
            self.site_pins[tile_type] = table
        return self.site_pins[tile_type]

    def pin_wire(self, tile, prefix, x, y, pin):
        for wire, entry in self.pins_of(self.db.grid[tile]['type']).items():
            if entry[0] == prefix and entry[1] == x and entry[2] == y and entry[4] == pin:
                return wire
        raise Unsupported(f'No pin {pin} on {prefix} X{x}Y{y} in {tile}')

    def pin(self, tile, prefix, x, y, pin):
        return self.expression(self.node(tile, self.pin_wire(tile, prefix, x, y, pin)))

    def site_index(self, tile, prefix, y):
        """Feature names count the pad sites of a tile from the top, site names from the bottom."""
        count = sum(1 for site in self.db.tile_type(self.db.grid[tile]['type'])['sites'] if site['prefix'] == prefix)
        return count - 1 - y

    def has(self, tile, feature):
        return feature in self.active.get(tile, ())

    def wire(self, name):
        self.lines.append(f'wire {name};')
        return name

    def expression(self, node):
        root = self.source(node)
        if root in self.memo:
            return self.memo[root]
        for tile, wire in self.members[root]:
            entry = self.pins_of(self.db.grid[tile]['type']).get(wire)
            if entry:
                value = self.site_output(root, tile, *entry)
                if value is not None:
                    self.memo[root] = value
                    return value
        # A wire nothing drives. Unconnected fabric inputs read high.
        self.assumed_high.add(root)
        self.memo[root] = "1'b1"
        return "1'b1"

    def site_output(self, root, tile, prefix, x, y, kind, pin):
        if prefix == 'TIEOFF':
            return "1'b1" if pin == 'HARD1' else "1'b0"
        if prefix == 'IOB' and pin == 'I':
            index = self.site_index(tile, 'IOB', y)
            return self.inputs.setdefault((tile, index), f'pad_{tile.lower()}_{index}')
        if prefix == 'ILOGIC' and pin == 'O':
            site = f"ILOGIC_Y{self.site_index(tile, 'ILOGIC', y)}"
            busy = [f for f in self.active.get(tile, ()) if f.startswith(site + '.') and f.endswith('IN_USE')]
            if busy:
                raise Unsupported(f'Unresolved active resource: {tile} {busy[0]}')
            value = self.pin(tile, 'ILOGIC', x, y, 'D')
            return value if self.has(tile, f'{site}.ZINV_D') else f'(~{value})'
        if prefix == 'OLOGIC' and pin == 'OQ':
            site = f"OLOGIC_Y{self.site_index(tile, 'OLOGIC', y)}"
            busy = [f for f in self.active.get(tile, ()) if f.startswith(site + '.') and f.endswith('IN_USE')]
            if busy or not self.has(tile, f'{site}.OMUX.D1'):
                raise Unsupported(f'Unresolved active resource: {tile} {busy[0] if busy else site}')
            value = self.pin(tile, 'OLOGIC', x, y, 'D1')
            return f'(~{value})' if self.has(tile, f'{site}.IS_D1_INVERTED') else value
        if prefix == 'BUFGCTRL' and pin == 'O':
            site = f'BUFGCTRL.BUFGCTRL_X{x}Y{y}'
            if not self.has(tile, f'{site}.IN_USE'):
                raise Unsupported(f'Unresolved active resource: {tile} {site} drives a net but is not in use')
            # A plain BUFG: input 0 selected and enabled. Other set-ups are not modelled.
            if not (self.has(tile, f'{site}.ZINV_CE0') and self.has(tile, f'{site}.ZINV_S0')):
                raise Unsupported(f'Unresolved active resource: {tile} {site} is not a plain BUFG')
            return self.pin(tile, 'BUFGCTRL', x, y, 'I0')
        if prefix == 'BUFHCE' and pin == 'O':
            return self.pin(tile, 'BUFHCE', x, y, 'I')
        if prefix == 'SLICE':
            return self.slice_output(root, tile, x, kind, pin)
        if pin in ('O', 'Q', 'DO', 'DOUT', 'OQ', 'TQ', 'Q1', 'CLKOUT0', 'LOCKED') or kind.startswith(('RAMB', 'DSP', 'PLL', 'MMCM')):
            raise Unsupported(f'Unresolved active resource: {kind} pin {pin} in {tile}')
        return None

    # --- slices ----------------------------------------------------------------
    def slice_prefix(self, tile, x, kind):
        return f'{kind}_X{x}'

    def slice_output(self, root, tile, x, kind, pin):
        tag = f'{tile.lower()}_s{x}'
        if pin in ('AQ', 'BQ', 'CQ', 'DQ'):
            reg = f'{tag}_{pin.lower()}'
            self.memo[root] = reg
            self.pending.append(('ff', tile, x, kind, pin[0], False, reg))
            return reg
        if pin in LUTS or pin in ('AMUX', 'BMUX', 'CMUX', 'DMUX', 'COUT'):
            out = self.wire(f'{tag}_{pin.lower()}')
            self.memo[root] = out
            self.pending.append(('comb', tile, x, kind, pin, None, out))
            return out
        return None

    def internal(self, tile, x, kind, what):
        """Name of a signal inside a slice, written once: o6/o5 of a LUT, carry, wide muxes, 5FF."""
        key = (tile, x, what)
        if key in self.names:
            return self.names[key]
        tag, prefix = f'{tile.lower()}_s{x}', self.slice_prefix(tile, x, kind)
        letter = what[0].upper()
        if what[1:] == '5q':
            reg = f'{tag}_{what}'
            self.names[key] = reg
            self.pending.append(('ff', tile, x, kind, letter, True, reg))
            return reg
        name = self.wire(f'{tag}_{what}')
        self.names[key] = name
        if what[1:] in ('o6', 'o5'):
            lut = f'{prefix}.{letter}LUT'
            for mode in ('RAM', 'SRL', 'SMALL'):
                if self.has(tile, f'{lut}.{mode}'):
                    raise Unsupported(f'Unresolved active resource: {tile} {lut} in {mode} mode')
            init = sum(1 << bit for bit in range(64) if self.has(tile, f'{lut}.INIT[{bit:02d}]'))
            # A6 first. A pin the output cannot depend on is written as a constant and never
            # traced: a two-output LUT may route its own O6 into a pin only O5 reads.
            fixed = {5: 0} if what[1:] == 'o5' else {}
            pins = []
            for position, number in zip((5, 4, 3, 2, 1, 0), (6, 5, 4, 3, 2, 1)):
                if position in fixed:
                    pins.append("1'b0")
                    continue
                if not any((init >> index & 1) != (init >> (index ^ 1 << position) & 1) for index in range(64)
                           if all((index >> p & 1) == v for p, v in fixed.items())):
                    fixed[position] = 0
                    pins.append("1'b0")
                    continue
                value = self.pin(tile, 'SLICE', x, 0, f'{letter}{number}')
                if value in ("1'b0", "1'b1"):
                    fixed[position] = int(value[-1])
                pins.append(value)
            self.lines.append(f"assign {name} = lut6(64'h{init:016x}, {{{', '.join(pins)}}});")
            if what[1:] == 'o6':
                self.cells['lut'] += 1
        elif what.startswith(('cy', 'xor')):
            index = int(what[-1])
            select = self.internal(tile, x, kind, f'{LUTS[index].lower()}o6')
            if index == 0:
                self.cells['carry'] += 1
                if self.has(tile, f'{prefix}.PRECYINIT.AX'):
                    carry = self.pin(tile, 'SLICE', x, 0, 'AX')
                elif self.has(tile, f'{prefix}.PRECYINIT.CIN'):
                    carry = self.pin(tile, 'SLICE', x, 0, 'CIN')
                else:
                    carry = "1'b1" if self.has(tile, f'{prefix}.PRECYINIT.C1') else "1'b0"
            else:
                carry = self.internal(tile, x, kind, f'cy{index - 1}')
            if what.startswith('xor'):
                self.lines.append(f'assign {name} = {select} ^ {carry};')
            else:
                if self.has(tile, f'{prefix}.CARRY4.{LUTS[index]}CY0'):
                    data = self.internal(tile, x, kind, f'{LUTS[index].lower()}o5')
                else:
                    data = self.pin(tile, 'SLICE', x, 0, f'{LUTS[index]}X')
                self.lines.append(f'assign {name} = {select} ? {carry} : {data};')
        elif what == 'f7a':
            self.lines.append(f"assign {name} = {self.pin(tile, 'SLICE', x, 0, 'AX')} ? "
                              f"{self.internal(tile, x, kind, 'ao6')} : {self.internal(tile, x, kind, 'bo6')};")
        elif what == 'f7b':
            self.lines.append(f"assign {name} = {self.pin(tile, 'SLICE', x, 0, 'CX')} ? "
                              f"{self.internal(tile, x, kind, 'co6')} : {self.internal(tile, x, kind, 'do6')};")
        elif what == 'f8':
            self.lines.append(f"assign {name} = {self.pin(tile, 'SLICE', x, 0, 'BX')} ? "
                              f"{self.internal(tile, x, kind, 'f7a')} : {self.internal(tile, x, kind, 'f7b')};")
        else:
            raise ValueError(what)
        return name

    def selected(self, tile, x, kind, letter, mux):
        """The signal a slice output or register multiplexer passes on, or None when it is unset."""
        prefix, index = self.slice_prefix(tile, x, kind), LUTS.index(letter)
        wide = {'A': 'f7a', 'B': 'f8', 'C': 'f7b'}
        options = {'O6': f'{letter.lower()}o6', 'O5': f'{letter.lower()}o5', 'XOR': f'xor{index}', 'CY': f'cy{index}',
                   'F7': wide.get(letter), 'F8': wide.get(letter), f'{letter}5Q': f'{letter.lower()}5q',
                   'B5Q': f'{letter.lower()}5q'}
        for option, what in options.items():
            if what and self.has(tile, f'{prefix}.{letter}{mux}.{option}'):
                return self.internal(tile, x, kind, what)
        if self.has(tile, f'{prefix}.{letter}{mux}.{letter}X'):
            return self.pin(tile, 'SLICE', x, 0, f'{letter}X')
        return None

    def emit(self, what, tile, x, kind, pin, fifth, out):
        prefix = self.slice_prefix(tile, x, kind)
        if what == 'comb':
            if pin in LUTS:
                value = self.internal(tile, x, kind, f'{pin.lower()}o6')
            elif pin == 'COUT':
                value = self.internal(tile, x, kind, 'cy3')
            else:
                value = self.selected(tile, x, kind, pin[0], 'OUTMUX')
                if value is None:
                    raise Unsupported(f'Unresolved active resource: {tile} {prefix}.{pin} is used but not set up')
            self.lines.append(f'assign {out} = {value};')
            return
        letter = pin
        name = f'{letter}5FF' if fifth else f'{letter}FF'
        if self.has(tile, f'{prefix}.LATCH'):
            raise Unsupported(f'Unresolved active resource: {tile} {prefix} latch')
        start = "1'b0" if self.has(tile, f'{prefix}.{name}.ZINI') else "1'b1"
        value = "1'b0" if self.has(tile, f'{prefix}.{name}.ZRST') else "1'b1"
        self.registers.append(f'reg {out} = {start};')
        self.cells['ff'] += 1
        if fifth:
            if self.has(tile, f'{prefix}.{letter}5FFMUX.IN_B'):
                data = self.pin(tile, 'SLICE', x, 0, f'{letter}X')
            elif self.has(tile, f'{prefix}.{letter}5FFMUX.IN_A'):
                data = self.internal(tile, x, kind, f'{letter.lower()}o5')
            else:
                return
        else:
            data = self.selected(tile, x, kind, letter, 'FFMUX')
            if data is None:
                return
        clock = self.pin(tile, 'SLICE', x, 0, 'CLK')
        if not self.has(tile, f'{prefix}.NOCLKINV'):
            clock = f'~{clock}'
        clock_name = self.wire(f'{out}_clk')
        self.lines.append(f'assign {clock_name} = {clock};')
        enable = self.pin(tile, 'SLICE', x, 0, 'CE') if self.has(tile, f'{prefix}.CEUSEDMUX') else "1'b1"
        if not self.has(tile, f'{prefix}.SRUSEDMUX'):
            self.lines.append(f'always @(posedge {clock_name}) if ({enable}) {out} <= {data};')
            return
        reset = self.wire(f'{out}_sr')
        self.lines.append(f"assign {reset} = {self.pin(tile, 'SLICE', x, 0, 'SR')};")
        edge = '' if self.has(tile, f'{prefix}.FFSYNC') else f', posedge {reset}'
        self.lines.append(f'always @(posedge {clock_name}{edge}) if ({reset}) {out} <= {value}; '
                          f'else if ({enable}) {out} <= {data};')

    # --- pads ------------------------------------------------------------------
    def verilog(self, package_pins, constraints):
        ports, outputs = [], []
        for ball, name in constraints:
            if ball not in package_pins:
                raise ValueError(f'No pad {ball} in this package')
            site, tile = package_pins[ball]
            sites = sorted(self.db.grid[tile]['sites'], key=lambda s: int(SITE_NAME.search(s)[2]))
            below = sites.index(site)                     # site y inside the tile, from the bottom
            y = len(sites) - 1 - below                    # index in feature names, from the top
            escaped = name if re.fullmatch(r'\w+', name) else f'\\{name} '
            mine = [f for f in self.active.get(tile, ()) if f.startswith(f'IOB_Y{y}.')]
            drives = any('.DRIVE.' in f for f in mine)
            receives = any(f.endswith(('.IN', '.IN_ONLY')) for f in mine)
            if drives and receives:
                raise Unsupported(f'Unresolved active resource: pad {ball} is bidirectional')
            if drives:
                outputs.append((escaped, self.node(tile, self.pin_wire(tile, 'IOB', 0, below, 'O'))))
                ports.append(('output', escaped))
            else:
                self.inputs[(tile, y)] = escaped
                ports.append(('input', escaped))
        for port, node in outputs:
            self.lines.append(f'assign {port} = {self.expression(node)};')
        while self.pending:
            self.emit(*self.pending.pop())
        unnamed = sorted(set(self.inputs.values()) - {name for _, name in ports})
        if unnamed:
            raise Unsupported(f'Outputs depend on pads without a name in the constraints: {", ".join(unnamed)}')
        header = f"module {MODULE} ({', '.join(name for _, name in ports)});\n"
        header += ''.join(f'{direction} {name};\n' for direction, name in ports)
        header += 'function lut6(input [63:0] init, input [5:0] pins); lut6 = init[pins]; endfunction\n'
        return header + '\n'.join(self.registers + self.lines) + '\nendmodule\n'


def read_constraints(path):
    found = [(ball, braced or plain) for ball, braced, plain in PACKAGE_PIN.findall(path.read_text())]
    if not found:
        raise ValueError(f'No PACKAGE_PIN lines in {path}')
    return found


def load(image, part_name):
    """Frames and features of an image for a named part such as xc7a35tcsg324-1."""
    raw = image.read_bytes()
    if raw[:2] == b'\x1f\x8b':
        raw = gzip.decompress(raw)                        # images are mostly zeros; cases keep them packed
    start = raw.find(SYNC)
    if start < 0:
        raise Unsupported(f'Unsupported image: {image.name} has no 7-series sync word')
    base = Path(os.environ.get('XRAY_DB', ''))
    family = next((f for f in ('artix7', 'spartan7') if (base / f / part_name / 'part.json').is_file()), None)
    if not os.environ.get('XRAY_DB') or family is None:
        raise ValueError(f'No part {part_name} under artix7/ or spartan7/ of the Project X-Ray database (XRAY_DB)')
    root = database(family)
    part = json.loads((root / part_name / 'part.json').read_text())
    idcode, frames = read_frames(raw, part)
    if idcode is not None and (idcode & 0x0fffffff) != (part['idcode'] & 0x0fffffff):
        raise ValueError(f'Image is for device 0x{idcode:08x}, the part {part_name} is 0x{part["idcode"]:08x}')
    fabric = FAMILIES.get(part['idcode'] & 0x0fffffff, (family, None))[1]
    if fabric is None or not (root / fabric / 'tilegrid.json').is_file():
        raise ValueError(f'No fabric description for {part_name} in the database')
    db = Database(family, fabric)
    pins = {}
    for line in (root / part_name / 'package_pins.csv').read_text().splitlines()[1:]:
        ball, _, site, tile, _ = line.split(',')
        pins[ball] = (site, tile)
    return db, frames, pins


def unnamed_bits(frames, named):
    """Set bits that no active feature of the database explains (frame check bits left out)."""
    count = 0
    for address, data in frames.items():
        for index, word in enumerate(data):
            if index == 50:
                word &= ~0x1fff                           # the frame's own error-check bits
            while word:
                low = word & -word
                if (address, index * 32 + low.bit_length() - 1) not in named:
                    count += 1
                word ^= low
    return count


def build(image, constraints, output, part):
    import hashlib
    db, frames, pins = load(image, part)
    named = set()
    netlist = Netlist(db, features(db, frames, named))
    source = output / f'{MODULE}.v'
    source.write_text(netlist.verilog(pins, read_constraints(constraints)))
    report = dict(frontend=FRONTEND, part=part, fabric=db.fabric, sha256=hashlib.sha256(image.read_bytes()).hexdigest(),
                  luts=netlist.cells['lut'], carry_chains=netlist.cells['carry'], flip_flops=netlist.cells['ff'],
                  frames=len(frames), programmed_tiles=len(netlist.active),
                  inputs_assumed_high=len(netlist.assumed_high), unnamed_bits=unnamed_bits(frames, named))
    return [source], [], report
