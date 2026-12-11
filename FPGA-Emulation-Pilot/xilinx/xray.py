"""Read a 7-series configuration image with the Project X-Ray database.

Artix-7, Spartan-7 and the logic of Zynq-7000 share this code; the family only selects the database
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
            0x362f093: ('spartan7', 'xc7s50'),
            # Zynq-7000: the programmable logic only. The 7007S is the 7010 die, the 7035 the 7045 die.
            0x3722093: ('zynq7', 'xc7z010'), 0x3723093: ('zynq7', 'xc7z010'), 0x373b093: ('zynq7', 'xc7z015'),
            0x3727093: ('zynq7', 'xc7z020'), 0x372c093: ('zynq7', 'xc7z030'), 0x3731093: ('zynq7', 'xc7z045'),
            0x3732093: ('zynq7', 'xc7z045'),
            0x3736093: ('zynq7', 'xc7z100')}
DIRECTORIES = ('artix7', 'spartan7', 'zynq7')


class Unsupported(ValueError):
    pass


def database(family):
    """Directory of one family. XRAY_DB may list several database roots, separated like PATH."""
    for root in os.environ.get('XRAY_DB', '').split(os.pathsep):
        if root and (Path(root) / family).is_dir():
            return Path(root) / family
    raise ValueError(f'Set XRAY_DB to a Project X-Ray database holding {family}/')


def has_family(family):
    try:
        return database(family)
    except ValueError:
        return None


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

    def bits(self, tile_type, kind=''):
        """Feature name -> list of (frame, bit, wanted value) for one tile type.

        kind '.block_ram' selects the table of memory content bits.
        """
        key = tile_type + kind
        if key not in self.segbits:
            table = {}
            path = self.root / f'segbits_{tile_type.lower()}{kind}.db'
            if path.is_file():
                for line in path.read_text().splitlines():
                    name, *bits = line.split()
                    if bits and bits[0] not in ('<const0>', '<const1>'):
                        table[name.split('.', 1)[1]] = [
                            (int(b.lstrip('!').split('_')[0]), int(b.split('_')[1]), not b.startswith('!')) for b in bits]
            self.segbits[key] = table
        return self.segbits[key]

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
        content = entry['bits'].get('BLOCK_RAM')
        if content:
            table = db.bits(entry['type'], '.block_ram')
            base, first_word = int(content['baseaddr'], 16), content['offset']
            columns = [frames.get(base + minor) for minor in range(content['frames'])]
            if any(data and any(data[first_word:first_word + content['words']]) for data in columns):
                for name, ((f, b, _),) in table.items():
                    if columns[f] and columns[f][first_word + b // 32] >> (b % 32) & 1:
                        found.setdefault(tile, set()).add(name)
                        if named is not None:
                            named.add((base + f, first_word * 32 + b))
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
            found.setdefault(tile, set()).update(active)
    return found


BRAM_OUTPUT = re.compile(r'BRAM_(FIFO18|RAMB18)_(DOADO|DOBDO|DOPADOP|DOPBDOP)(\d+)$')
BLOCKS = Path(__file__).with_name('xc7_blocks.v')
FRONTEND = '7series-xray'
MODULE = 'xc7_design'
SITE_NAME = re.compile(r'X(\d+)Y(\d+)$')
PACKAGE_PIN = re.compile(r'PACKAGE_PIN\s+(\w+)[^\[\n]*\[\s*get_ports\s+(?:\{\s*([^}\s]+)\s*\}|([^\s\]]+))', re.I)
LUTS = 'ABCD'


def inverted(value):
    return {"1'b0": "1'b1", "1'b1": "1'b0"}.get(value, f'(~{value})')


def suffixed(name, suffix):
    """Append to a Verilog name that may be escaped."""
    return f'{name.rstrip()}{suffix} ' if name.startswith('\\') else name + suffix


class Netlist:
    """Programmed connections and site settings of one image, lowered to Verilog on demand."""

    def __init__(self, db, active, timed=False):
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
        self.clocks, self.timed = [], timed
        self.inputs, self.assumed_high, self.cells = {}, set(), dict(lut=0, carry=0, ff=0)
        self.names = {}
        # What a delay graph needs (xilinx/timing.py): arcs between named signals, registers, clock
        # synthesisers and output pads. A source is a name or ('node', tile, wire) for a routed pin.
        self.arcs, self.stores, self.synthesisers, self.driven, self.clock_ports = [], [], [], [], []
        self.capture, self.depth, self.chosen_pin = None, 0, None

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
                        # Block RAM outputs are listed once per view of the tile; keep the
                        # 18 Kbit half, which is what the model describes.
                        if destination in always and 'FIFO36' in source:
                            continue
                        always[destination] = source
                    elif kind == 'default':
                        default[destination] = source
            if tile_type.startswith('DSP_'):
                # A DSP pin that can be tied off has two programmed choices, ground and supply.
                # With neither chosen the pin takes its routed signal, a path the database
                # lists without bits.
                known = set(self.db.bits(tile_type))
                for pip in self.db.tile_type(tile_type)['pips'].values():
                    destination, source = pip['dst_wire'], pip['src_wire']
                    if destination not in always and f'{destination}.{source}' not in known \
                            and any(name.startswith(destination + '.') for name in known):
                        default[destination] = source
            self.fixed[tile_type] = (always, default)
        return self.fixed[tile_type]

    def step(self, node):
        """The node that drives this one and the switch between them: (node, tile, wire, source wire)."""
        group = self.members[node]
        for tile, wire in group:
            source = self.tile_pips(tile).get(wire)
            if source:
                return self.node(tile, source), tile, wire, source
        for index in (0, 1):
            for tile, wire in group:
                source = self.fixed_pips(self.db.grid[tile]['type'])[index].get(wire)
                if source:
                    return self.node(tile, source), tile, wire, source
        return None

    def driver(self, node):
        found = self.step(node)
        return found and found[0]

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

    def key(self, tile, prefix, x, y, pin):
        return ('node', tile, self.pin_wire(tile, prefix, x, y, pin))

    def pin(self, tile, prefix, x, y, pin):
        wire = self.pin_wire(tile, prefix, x, y, pin)
        if self.capture is not None and self.depth == 0:
            self.capture.append((pin, ('node', tile, wire)))
        self.depth += 1
        try:
            return self.expression(self.node(tile, wire))
        finally:
            self.depth -= 1

    def note(self, source, target, lookup=None, what='cell'):
        if isinstance(source, tuple) or not source.startswith(("1'b", '(')):
            self.arcs.append((source, target, lookup, what))

    def capturing(self):
        """Start collecting the pins a block reads; returns what to hand to `captured`."""
        saved = (self.capture, self.depth)
        self.capture, self.depth = [], 0
        return saved

    def captured(self, saved):
        pins, (self.capture, self.depth) = self.capture, saved
        return pins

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
            match = BRAM_OUTPUT.match(wire)
            if match and self.db.grid[tile]['type'].startswith('BRAM_'):
                port = self.block_ram(tile, int(match[1] == 'RAMB18'))[match[2]]
                self.memo[root] = f'{port}[{match[3]}]'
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
        if prefix == 'ILOGIC' and pin in ('Q1', 'Q2'):
            return self.input_ddr(tile, x, y)[pin]
        if prefix == 'ILOGIC' and pin == 'O':
            site = f"ILOGIC_Y{self.site_index(tile, 'ILOGIC', y)}"
            busy = [f for f in self.active.get(tile, ()) if f.startswith(site + '.') and f.endswith('IN_USE')
                    and 'IDDR' not in f]
            if busy:
                raise Unsupported(f'Unresolved active resource: {tile} {busy[0]}')
            value = self.pin(tile, 'ILOGIC', x, y, 'D')
            return value if self.has(tile, f'{site}.ZINV_D') else f'(~{value})'
        if prefix == 'OLOGIC' and pin == 'OQ':
            site = f"OLOGIC_Y{self.site_index(tile, 'OLOGIC', y)}"
            if self.has(tile, f'{site}.ODDR_TDDR.IN_USE') and self.has(tile, f'{site}.OSERDES.DATA_RATE_OQ.DDR'):
                return self.output_ddr(tile, x, y)
            busy = [f for f in self.active.get(tile, ()) if f.startswith(site + '.') and f.endswith('IN_USE')]
            if busy or not self.has(tile, f'{site}.OMUX.D1'):
                raise Unsupported(f'Unresolved active resource: {tile} {busy[0] if busy else site}')
            value = self.pin(tile, 'OLOGIC', x, y, 'D1')
            return f'(~{value})' if self.has(tile, f'{site}.IS_D1_INVERTED') else value
        if prefix == 'OLOGIC' and pin == 'TQ':
            site = f"OLOGIC_Y{self.site_index(tile, 'OLOGIC', y)}"
            busy = [f for f in self.active.get(tile, ()) if f.startswith(site + '.') and f.endswith('IN_USE')
                    and not (f.endswith('ODDR_TDDR.IN_USE') and self.has(tile, f'{site}.OSERDES.DATA_RATE_TQ.BUF'))]
            if busy:
                raise Unsupported(f'Unresolved active resource: {tile} {busy[0]}')
            value = self.pin(tile, 'OLOGIC', x, y, 'T1')
            return value if self.has(tile, f'{site}.ZINV_T1') else inverted(value)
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
        if kind == 'PS7':
            # the processor system of a Zynq is configured by its own software, not by this image
            raise Unsupported(f'Unresolved active resource: {kind} pin {pin} in {tile} drives the logic; '
                              'the processor system is not emulated')
        if prefix in ('PLLE2_ADV', 'MMCME2_ADV'):
            match = re.match(r'(CLKOUT\d|CLKFBOUT|LOCKED)(B?)$', pin)
            if match:
                value = self.clock_synth(tile, prefix, x, y)[match[1]]
                return inverted(value) if match[2] else value
            if pin in ('DRDY', 'PSDONE', 'CLKINSTOPPED', 'CLKFBSTOPPED') or pin.startswith(('DO', 'TMUXOUT')):
                raise Unsupported(f'Unresolved active resource: {kind} pin {pin} in {tile}')
            return None
        if prefix == 'DSP48':
            match = re.match(r'(P|PCOUT)(\d+)$', pin)
            if match:
                return f'{self.dsp(tile, x, y)}[{match[2]}]'
            if pin.startswith(('ACOUT', 'BCOUT', 'CARRY', 'MULTSIGNOUT', 'OVERFLOW', 'UNDERFLOW', 'PATTERN')) \
                    and not pin.startswith(('CARRYIN', 'CARRYCASCIN')):
                raise Unsupported(f'Unresolved active resource: {kind} pin {pin} in {tile}')
            return None
        if pin in ('O', 'Q', 'DO', 'DOUT', 'OQ', 'TQ', 'Q1', 'CLKOUT0', 'LOCKED') or kind.startswith(('RAMB', 'DSP', 'PLL', 'MMCM')):
            raise Unsupported(f'Unresolved active resource: {kind} pin {pin} in {tile}')
        return None

    # --- pad registers ---------------------------------------------------------
    def edge_registers(self, tile, tag, clock, enable, reset, synchronous, stages):
        """Registers on either edge of a pad clock. Each stage is (name, edge, data, start, cleared)."""
        name = self.wire(f'{tag}_clk')
        self.lines.append(f'assign {name} = {clock};')
        self.lines.append(f'wire {tag}_sr = {reset};')
        for out, edge, data, start, cleared in stages:
            self.registers.append(f"reg {out} = 1'b{start};")
            event = f'{edge} {name}' if synchronous or reset == "1'b0" else f'{edge} {name} or posedge {tag}_sr'
            self.lines.append(f"always @({event}) if ({tag}_sr) {out} <= 1'b{cleared}; "
                              f'else if ({enable}) {out} <= {data};')
        return name

    def output_ddr(self, tile, x, y):
        """ODDR in an OLOGIC site: one register per clock edge, the clock level picks the output."""
        key = (tile, 'oddr', y)
        if key in self.names:
            return self.names[key]
        index = self.site_index(tile, 'OLOGIC', y)
        site, tag = f'OLOGIC_Y{index}', f'{tile.lower()}_oddr{index}'
        for other in ('OSERDES.IN_USE', 'OSERDES.DATA_RATE_TQ.DDR', 'OSERDES.DATA_RATE_TQ.SDR'):
            if self.has(tile, f'{site}.{other}'):
                raise Unsupported(f'Unresolved active resource: {tile} {site}.{other}')
        self.names[key] = f'{tag}_q'
        data = []
        for number in (1, 2):
            value = self.pin(tile, 'OLOGIC', x, y, f'D{number}')
            data.append(inverted(value) if self.has(tile, f'{site}.IS_D{number}_INVERTED') else value)
        clock = self.pin(tile, 'OLOGIC', x, y, 'CLK')
        if not self.has(tile, f'{site}.ZINV_CLK'):
            clock = inverted(clock)
        reset = self.pin(tile, 'OLOGIC', x, y, 'SR') if self.has(tile, f'{site}.ODDR.SRUSED') else "1'b0"
        start, cleared = (int(not self.has(tile, f'{site}.{name}')) for name in ('ZINIT_OQ', 'ZSRVAL_OQ'))
        synchronous = self.has(tile, f'{site}.OSERDES.SRTYPE.SYNC')
        if self.has(tile, f'{site}.ODDR.DDR_CLK_EDGE.SAME_EDGE'):
            stages = [(f'{tag}_r', 'posedge', data[0], start, cleared),
                      (f'{tag}_h', 'posedge', data[1], start, cleared),
                      (f'{tag}_f', 'negedge', f'{tag}_h', start, cleared)]
        else:
            stages = [(f'{tag}_r', 'posedge', data[0], start, cleared),
                      (f'{tag}_f', 'negedge', data[1], start, cleared)]
        name = self.edge_registers(tile, tag, clock, self.pin(tile, 'OLOGIC', x, y, 'OCE'), reset, synchronous, stages)
        self.lines.append(f'wire {tag}_q = {name} ? {tag}_r : {tag}_f;')
        self.cells['pad_ddr'] = self.cells.get('pad_ddr', 0) + 1
        return f'{tag}_q'

    def input_ddr(self, tile, x, y):
        """IDDR in an ILOGIC site; returns the names of its two outputs."""
        key = (tile, 'iddr', y)
        if key in self.names:
            return self.names[key]
        index = self.site_index(tile, 'ILOGIC', y)
        site, tag = f'ILOGIC_Y{index}', f'{tile.lower()}_iddr{index}'
        if not self.has(tile, f'{site}.IDDR.IN_USE') or self.has(tile, f'{site}.ISERDES.IN_USE'):
            raise Unsupported(f'Unresolved active resource: {tile} {site} register outputs without an IDDR')
        self.names[key] = {'Q1': f'{tag}_q1', 'Q2': f'{tag}_q2'}
        data = self.pin(tile, 'ILOGIC', x, y, 'D')
        if not self.has(tile, f'{site}.ZINV_D'):
            data = inverted(data)
        clock = self.pin(tile, 'ILOGIC', x, y, 'CLK')
        if not self.has(tile, f'{site}.IFF.ZINV_C'):
            clock = inverted(clock)
        start = {n: int(not self.has(tile, f'{site}.IFF.ZINIT_Q{n}')) for n in (1, 2, 3, 4)}
        cleared = {n: int(not self.has(tile, f'{site}.IFF.ZSRVAL_Q{n}')) for n in (1, 2, 3, 4)}
        synchronous = self.has(tile, f'{site}.IFF.SRTYPE.SYNC')
        if self.has(tile, f'{site}.IFF.DDR_CLK_EDGE.OPPOSITE_EDGE'):
            stages = [(f'{tag}_q1', 'posedge', data, start[1], cleared[1]),
                      (f'{tag}_q2', 'negedge', data, start[2], cleared[2])]
        elif self.has(tile, f'{site}.IFF.DDR_CLK_EDGE.SAME_EDGE'):
            stages = [(f'{tag}_q1', 'posedge', data, start[1], cleared[1]),
                      (f'{tag}_n', 'negedge', data, start[2], cleared[2]),
                      (f'{tag}_q2', 'posedge', f'{tag}_n', start[2], cleared[2])]
        else:
            stages = [(f'{tag}_p', 'posedge', data, start[1], cleared[1]),
                      (f'{tag}_n', 'negedge', data, start[2], cleared[2]),
                      (f'{tag}_q1', 'posedge', f'{tag}_p', start[3], cleared[3]),
                      (f'{tag}_q2', 'posedge', f'{tag}_n', start[4], cleared[4])]
        self.edge_registers(tile, tag, clock, self.pin(tile, 'ILOGIC', x, y, 'CE1'),
                            self.pin(tile, 'ILOGIC', x, y, 'SR'), synchronous, stages)
        self.cells['pad_ddr'] = self.cells.get('pad_ddr', 0) + 1
        return self.names[key]

    # --- clock synthesis ---------------------------------------------------------
    def clock_synth(self, tile, site, x, y):
        """PLL or MMCM of a clock management tile; returns the names of its outputs."""
        key = (tile, site)
        if key in self.names:
            return self.names[key]
        tag = f'{tile.lower()}_{"pll" if site.startswith("PLL") else "mmcm"}'
        outputs = ['CLKOUT0', 'CLKOUT1', 'CLKOUT2', 'CLKOUT3', 'CLKOUT4', 'CLKOUT5', 'CLKFBOUT']
        if site.startswith('MMCM'):
            outputs.insert(6, 'CLKOUT6')
        names = {name: f'{tag}_{name.lower()}' for name in outputs}
        names['LOCKED'] = f'{tag}_locked'
        self.names[key] = names
        active = {f[len(site) + 1:] for f in self.active.get(tile, ()) if f.startswith(site + '.')}
        if 'IN_USE' not in active:
            raise Unsupported(f'Unresolved active resource: {tile} {site} drives a net but is not in use')
        blocked = sorted(f for f in active if 'FRAC_EN' in f or f.startswith('SS_EN'))
        if blocked:
            raise Unsupported(f'Unresolved active resource: {tile} {site}.{blocked[0]}')

        def value(name, bits):
            return sum((f'{name}[{bit}]' in active) << bit for bit in range(bits))

        def counter(name, first='CLKOUT1', second='CLKOUT2'):
            """Divide ratio, high time in half periods and start delay in eighths of a period."""
            high, low = (value(f'{name}_{first}_{part}_TIME', 6) or 64 for part in ('HIGH', 'LOW'))
            if f'{name}_{second}_NO_COUNT[0]' in active:
                return 1, 1, 0
            delay = 0 if name == 'DIVCLK' else 8 * value(f'{name}_CLKOUT2_DELAY_TIME', 6) + value(f'{name}_CLKOUT1_PHASE_MUX', 3)
            return high + low, 2 * high + int(f'{name}_{second}_EDGE[0]' in active), delay

        divide_in = counter('DIVCLK', 'DIVCLK', 'DIVCLK')[0]
        multiply = counter('CLKFBOUT')[0]
        settings = {}
        for name in outputs:
            if f'{name}_CLKOUT1_OUTPUT_ENABLE[0]' in active:
                settings[name] = counter(name)
        select = self.pin(tile, site, x, y, 'CLKINSEL')
        if 'INV_CLKINSEL' in active:
            select = inverted(select)
        first, second = (self.pin(tile, site, x, y, name) for name in ('CLKIN1', 'CLKIN2'))
        clock = {"1'b1": first, "1'b0": second}.get(select, f'({select} ? {first} : {second})')
        reset = self.pin(tile, site, x, y, 'RST')
        # Despite its name this bit turns the reset pin over when set: nextpnr ties an unused
        # reset to the supply and sets it, and writes it for IS_RST_INVERTED. Images from
        # that flow run on boards, so the reading here follows them.
        if 'ZINV_RST' in active:
            reset = inverted(reset)
        self.lines.append(f'wire {tag}_in = {clock};')
        self.lines.append(f'wire {tag}_rst = {reset};')
        # The PLL lines its feedback output up with the input, so an output's start delay counts
        # from the feedback's: phase in degrees of the output, duty cycle from the high time.
        feedback = settings.get('CLKFBOUT', (1, 1, 0))[2]
        entry = {'tile': tile, 'kind': site, 'multiply': multiply, 'divide': divide_in,
                 'outputs': {name: {'divide': d, 'phase_degrees': round((45.0 * (phase - feedback) / d) % 360, 3),
                                    'duty': round(high / (2 * d), 6)}
                             for name, (d, high, phase) in sorted(settings.items())}}
        self.clocks.append(entry)
        made = dict(kind=site, at=tile, tag=tag, input=self.key(tile, site, x, y, 'CLKIN1' if select != "1'b0" else 'CLKIN2'),
                    multiply=multiply, divide=divide_in, outputs={})
        self.synthesisers.append(made)
        self.cells['clock_synth'] = self.cells.get('clock_synth', 0) + 1
        if self.timed:
            def packed(index, width):
                slots = outputs[:6] + ['CLKFBOUT']
                total = sum(settings.get(name, (0, 0, 0))[index] << width * k for k, name in enumerate(slots))
                return f"{7 * width}'h{total:x}"

            if 'CLKOUT6' in settings:
                raise Unsupported(f'Unresolved active resource: {tile} {site}.CLKOUT6')
            self.lines.append(f'wire [6:0] {tag}_out;')
            self.lines.append(f'wire {tag}_locked;')
            for index, name in enumerate(outputs[:6] + ['CLKFBOUT']):
                self.lines.append(f'wire {names[name]} = {tag}_out[{index}];')
            self.lines.append(
                f'xc7_clock_synth #(.MULT({multiply}), .DIVCLK({divide_in}), .DIVIDE({packed(0, 8)}), '
                f'.HIGH2({packed(1, 8)}), .PHASE8({packed(2, 10)})) {tag} '
                f'(.clkin({tag}_in), .rst({tag}_rst), .clkout({tag}_out), .locked({tag}_locked));')
            self.blocks = True
            made['outputs'] = {names[name]: settings[name][0] for name in settings}
            return names
        # Without time only clocks made from the input's own edges can be written: the
        # input itself, or the input divided by an even number. Any other output becomes an
        # input port of the design, for the emulator to clock at the frequency the dividers give.
        wanted = [name for name in settings if name != 'CLKFBOUT' and (
            (settings[name][0] * divide_in) % multiply or (settings[name][0] * divide_in // multiply != 1
                                                             and settings[name][0] * divide_in // multiply % 2)
            or settings[name][2] != feedback or settings[name][1] != settings[name][0])]
        self.registers.append(f"reg {tag}_locked = 1'b0;")
        self.registers.append(f"reg [3:0] {tag}_seen = 4'd0;")
        steps = []
        for name in outputs:
            if name not in settings:
                self.lines.append(f"wire {names[name]} = 1'b0;")
                continue
            divide, high, phase = settings[name]
            ratio, remainder = divmod(divide * divide_in, multiply)
            made['outputs'][names[name]] = divide
            if name in wanted:
                # an emulator clock of its own, with the frequency, phase and duty cycle the
                # dividers give (run.py derives them from the case's input clock)
                port = 'pll_clkout' if len(wanted) == 1 and not self.clock_ports else f'pll_clkout{len(self.clock_ports)}'
                self.clock_ports.append(port)
                self.lines.append(f'wire {names[name]} = {port};')
                made.setdefault('ports', {})[names[name]] = port
                made.setdefault('phases', {})[names[name]] = (entry['outputs'][name]['phase_degrees'], entry['outputs'][name]['duty'])
                entry.setdefault('ports', {})[name] = port
                continue
            if remainder or phase != feedback or high != divide or (ratio != 1 and ratio % 2):
                raise Unsupported(
                    f'Unresolved active resource: {tile} {site}.{name} runs at {multiply}/{divide_in * divide} of its '
                    f'input with a start delay of {phase}/8 oscillator periods; that needs a simulator that keeps time')
            if ratio == 1:
                self.lines.append(f'wire {names[name]} = {tag}_locked & {tag}_in;')
                continue
            self.registers.append(f"reg {names[name]} = 1'b0;")
            self.registers.append(f"reg [15:0] {names[name]}_count = 16'd0;")
            steps.append((names[name], ratio // 2))
        body = ' '.join(f"if (!{tag}_locked) begin if ({tag}_seen == 4'd7) begin {out} <= 1'b1; {out}_count <= 16'd0; end end "
                        f"else if ({out}_count == 16'd{half - 1}) begin {out} <= ~{out}; {out}_count <= 16'd0; end "
                        f"else {out}_count <= {out}_count + 16'd1;" for out, half in steps)
        clear = ' '.join(f"{out} <= 1'b0;" for out, _ in steps)
        self.lines.append(
            f"always @(posedge {tag}_in or posedge {tag}_rst) if ({tag}_rst) begin {tag}_locked <= 1'b0; "
            f"{tag}_seen <= 4'd0; {clear} end else begin if (!{tag}_locked) begin {tag}_seen <= {tag}_seen + 4'd1; "
            f"if ({tag}_seen == 4'd7) {tag}_locked <= 1'b1; end {body} end")
        return names

    # --- DSP ---------------------------------------------------------------------
    def dsp(self, tile, x, y):
        """Instantiate one DSP48E1 of a DSP tile; returns the name of its P bus."""
        key = (tile, 'dsp', y)
        if key in self.names:
            return self.names[key]
        site = f'DSP48.DSP_{y}'
        tag = f'{tile.lower()}_dsp{y}'
        self.names[key] = f'{tag}_p'
        active = {f[len(site) + 1:] for f in self.active.get(tile, ()) if f.startswith(site + '.')}
        blocked = sorted(f for f in active if f.startswith(('A_INPUT', 'B_INPUT', 'USE_SIMD', 'AUTORESET', 'SEL_MASK')))
        if blocked or not active:
            raise Unsupported(f'Unresolved active resource: {tile} {site}.{blocked[0] if blocked else "is not set up"}')

        def stages(name):
            return 0 if f'{name}REG_0' in active else 2 if f'{name}REG_2' in active else 1

        def pin(name, inverting=None):
            signal = self.pin(tile, 'DSP48', x, y, name)
            return signal if inverting is None or inverting in active else inverted(signal)

        def bus(name, count, inverting=None):
            return '{' + ', '.join(pin(f'{name}{index}', inverting and f'{inverting}[{index}]')
                                   for index in reversed(range(count))) + '}'

        def cascade(name, count):
            """A cascade input: the slice below drives it, or nothing does."""
            bits = []
            for index in reversed(range(count)):
                root = self.source(self.node(tile, self.pin_wire(tile, 'DSP48', x, y, f'{name}{index}')))
                driven = any(self.pins_of(self.db.grid[t]['type']).get(w, ('',))[0] == 'DSP48'
                             and (t, w) != (tile, self.pin_wire(tile, 'DSP48', x, y, f'{name}{index}'))
                             and self.has(t, f"DSP48.DSP_{self.pins_of(self.db.grid[t]['type'])[w][2]}.ZIS_CLK_INVERTED")
                             for t, w in self.members[root])
                bits.append(pin(f'{name}{index}') if driven else "1'b0")
            return '{' + ', '.join(bits) + '}'

        saved = self.capturing()
        parameters = [f'.AREG({stages("A")})', f'.BREG({stages("B")})'] + [
            f'.{name}({int(f"Z{name}[0]" not in active)})'
            for name in ('CREG', 'DREG', 'ADREG', 'MREG', 'PREG', 'INMODEREG', 'OPMODEREG', 'ALUMODEREG',
                         'CARRYINREG', 'CARRYINSELREG')] + [f'.USE_DPORT({int("USE_DPORT[0]" in active)})']
        ports = [('clk', pin('CLK', 'ZIS_CLK_INVERTED')), ('a', bus('A', 30)), ('b', bus('B', 18)),
                 ('c', bus('C', 48)), ('d', bus('D', 25)), ('pcin', cascade('PCIN', 48)),
                 ('opmode', bus('OPMODE', 7, 'ZIS_OPMODE_INVERTED')),
                 ('alumode', bus('ALUMODE', 4, 'ZIS_ALUMODE_INVERTED')),
                 ('inmode', bus('INMODE', 5, 'ZIS_INMODE_INVERTED')),
                 ('carryinsel', bus('CARRYINSEL', 3)), ('carryin', pin('CARRYIN', 'ZIS_CARRYIN_INVERTED'))]
        ports += [(name.lower(), pin(name)) for name in (
            'CEA1', 'CEA2', 'CEB1', 'CEB2', 'CEC', 'CED', 'CEAD', 'CEM', 'CEP', 'CECTRL', 'CEALUMODE', 'CEINMODE',
            'CECARRYIN', 'RSTA', 'RSTB', 'RSTC', 'RSTD', 'RSTM', 'RSTP', 'RSTCTRL', 'RSTALUMODE', 'RSTINMODE',
            'RSTALLCARRYIN')]
        ports.append(('p', f'{tag}_p'))
        self.lines.append(f'wire [47:0] {tag}_p;')
        self.lines.append(f"xc7_dsp48e1 #({', '.join(parameters)}) {tag} ("
                          + ', '.join(f'.{name}({signal})' for name, signal in ports) + ');')
        pins = self.captured(saved)
        self.stores.append(dict(name=tag, clock=self.key(tile, 'DSP48', x, y, 'CLK'), cell='DSP48E1', site='DSP48E1',
                                inputs=[item for item in pins if item[0] != 'CLK'],
                                outputs=[f'{tag}_p[{bit}]' for bit in range(48)],
                                kind='DSP' if 'ZPREG[0]' not in active else 'DSP without output register'))
        self.cells['dsp'] = self.cells.get('dsp', 0) + 1
        self.blocks = True
        return f'{tag}_p'

    # --- block RAM -------------------------------------------------------------
    def block_ram(self, tile, half):
        """Instantiate one 18 Kbit half of a block RAM tile; returns its output bus names."""
        key = (tile, 'ramb18', half)
        if key in self.names:
            return self.names[key]
        site, wires = f'RAMB18_Y{half}', 'BRAM_RAMB18_' if half else 'BRAM_FIFO18_'
        tag = f'{tile.lower()}_ram{half}'
        outputs = {'DOADO': f'{tag}_doa', 'DOBDO': f'{tag}_dob', 'DOPADOP': f'{tag}_dopa', 'DOPBDOP': f'{tag}_dopb'}
        self.names[key] = outputs
        active = self.active.get(tile, set())
        blocked = [f for f in active if f in ('EN_SYN', 'FIRST_WORD_FALL_THROUGH', f'{site}.FIFO_MODE',
                                               'RAMB36.EN_ECC_READ', 'RAMB36.EN_ECC_WRITE',
                                               'RAMB36.RAM_EXTENSION_A_LOWER', 'RAMB36.RAM_EXTENSION_B_LOWER')
                   or f.startswith('RAMB36.BRAM36_')]
        if blocked or f'{site}.IN_USE' not in active:
            raise Unsupported(f'Unresolved active resource: {tile} {blocked[0] if blocked else site + " is not in use"}')

        def flag(name):
            return int(f'{site}.{name}' in active)

        def width(name):
            return next((w for w in (1, 2, 4, 9, 18) if flag(f'{name}_{w}')), 0)

        def value(name, bits, inverted=False):
            number = sum((flag(f'{name}[{bit}]') | flag(f'{name}[{bit:02d}]') | flag(f'{name}[{bit:03d}]')) << bit
                         for bit in range(bits))
            return number ^ ((1 << bits) - 1) if inverted else number

        reads = []

        def pin(name, inverting=None):
            reads.append((name, ('node', tile, wires + name)))
            signal = self.expression(self.node(tile, wires + name))
            return signal if inverting is None or flag(inverting) else f'~{signal}'

        def bus(name, count):
            return '{' + ', '.join(pin(f'{name}{index}') for index in reversed(range(count))) + '}'

        def latch(name):
            # The database numbers these 18 bits from the top: index 0 is the upper parity bit.
            # Its bit positions show the pair apart from four groups of four, and nextpnr
            # writes the value in that order.
            return int(f'{value(name, 18, True):018b}'[::-1], 2)

        content = sum(value(f'INIT_{row:02X}', 256) << 256 * row for row in range(64))
        parity = sum(value(f'INITP_{row:02X}', 256) << 256 * row for row in range(8))
        modes = {port: 1 if flag(f'WRITE_MODE_{port}_READ_FIRST') else 2 if flag(f'WRITE_MODE_{port}_NO_CHANGE') else 0
                 for port in 'AB'}
        parameters = [f'.READ_WIDTH_A({width("READ_WIDTH_A")})', f'.WRITE_WIDTH_A({width("WRITE_WIDTH_A")})',
                      f'.READ_WIDTH_B({width("READ_WIDTH_B")})', f'.WRITE_WIDTH_B({width("WRITE_WIDTH_B")})',
                      f'.SDP_READ({flag("SDP_READ_WIDTH_36")})', f'.SDP_WRITE({flag("SDP_WRITE_WIDTH_36")})',
                      f'.WRITE_MODE_A({modes["A"]})', f'.WRITE_MODE_B({modes["B"]})',
                      f'.DOA_REG({flag("DOA_REG")})', f'.DOB_REG({flag("DOB_REG")})',
                      f".INIT_A(18'h{latch('ZINIT_A'):x})", f".INIT_B(18'h{latch('ZINIT_B'):x})",
                      f".SRVAL_A(18'h{latch('ZSRVAL_A'):x})", f".SRVAL_B(18'h{latch('ZSRVAL_B'):x})",
                      f".INIT(16384'h{content:x})", f".INITP(2048'h{parity:x})"]
        ports = [('clka', pin('CLKARDCLK', 'ZINV_CLKARDCLK')), ('clkb', pin('CLKBWRCLK', 'ZINV_CLKBWRCLK')),
                 ('ena', pin('ENARDEN', 'ZINV_ENARDEN')), ('enb', pin('ENBWREN', 'ZINV_ENBWREN')),
                 ('regcea', pin('REGCEAREGCE')), ('regceb', pin('REGCEB')),
                 ('rstrama', pin('RSTRAMARSTRAM', 'ZINV_RSTRAMARSTRAM')), ('rstramb', pin('RSTRAMB', 'ZINV_RSTRAMB')),
                 ('rstrega', pin('RSTREGARSTREG', 'ZINV_RSTREGARSTREG')), ('rstregb', pin('RSTREGB', 'ZINV_RSTREGB')),
                 ('addra', bus('ADDRARDADDR', 14)), ('addrb', bus('ADDRBWRADDR', 14)),
                 ('dia', bus('DIADI', 16)), ('dib', bus('DIBDI', 16)),
                 ('dipa', bus('DIPADIP', 2)), ('dipb', bus('DIPBDIP', 2)),
                 # Each write-enable bit of the primitive drives two site pins; the even one is read.
                 ('wea', f"{{{pin('WEA2')}, {pin('WEA0')}}}"),
                 ('webwe', f"{{{pin('WEBWE6')}, {pin('WEBWE4')}, {pin('WEBWE2')}, {pin('WEBWE0')}}}"),
                 ('doa', outputs['DOADO']), ('dob', outputs['DOBDO']),
                 ('dopa', outputs['DOPADOP']), ('dopb', outputs['DOPBDOP'])]
        self.lines.append(f"wire [15:0] {outputs['DOADO']}, {outputs['DOBDO']};")
        self.lines.append(f"wire [1:0] {outputs['DOPADOP']}, {outputs['DOPBDOP']};")
        self.lines.append(f"xc7_ramb18 #({', '.join(parameters)}) {tag} ("
                          + ', '.join(f'.{name}({signal})' for name, signal in ports) + ');')
        for side, clock, data, parity in (('A', 'CLKARDCLK', 'DOADO', 'DOPADOP'), ('B', 'CLKBWRCLK', 'DOBDO', 'DOPBDOP')):
            self.stores.append(dict(
                name=f'{tag} port {side}', clock=('node', tile, wires + clock), cell='RAMB18E1', site='RAMB18E1',
                inputs=[item for item in reads if 'CLK' not in item[0]],
                outputs=[f'{outputs[data]}[{bit}]' for bit in range(16)] + [f'{outputs[parity]}[{bit}]' for bit in range(2)],
                kind='block RAM'))
        self.cells['block_ram'] = self.cells.get('block_ram', 0) + 1
        self.blocks = True
        return outputs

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
            init = sum(1 << bit for bit in range(64) if self.has(tile, f'{lut}.INIT[{bit:02d}]'))
            memory = self.lut_memory(tile, x, kind, letter, init)
            # A6 first. A pin the output cannot depend on is written as a constant and never
            # traced: a two-output LUT may route its own O6 into a pin only O5 reads.
            fixed = {5: 0} if what[1:] == 'o5' else {}
            pins = []
            for position, number in zip((5, 4, 3, 2, 1, 0), (6, 5, 4, 3, 2, 1)):
                if position in fixed:
                    pins.append("1'b0")
                    continue
                if memory is None and not any(
                        (init >> index & 1) != (init >> (index ^ 1 << position) & 1) for index in range(64)
                        if all((index >> p & 1) == v for p, v in fixed.items())):
                    fixed[position] = 0
                    pins.append("1'b0")
                    continue
                value = self.pin(tile, 'SLICE', x, 0, f'{letter}{number}')
                if value in ("1'b0", "1'b1"):
                    fixed[position] = int(value[-1])
                else:
                    size = what[2]
                    self.arcs.append((self.key(tile, 'SLICE', x, 0, f'{letter}{number}'), name,
                                      (f'LUT{size}', f'{letter}{size}LUT', f'A{number}', f'O{size}', kind), 'lut'))
                pins.append(value)
            if memory:
                self.note(memory, name, None, 'lut memory')
            table = memory or f"64'h{init:016x}"
            self.lines.append(f"assign {name} = lut6({table}, {{{', '.join(pins)}}});")
            if what[1:] == 'o6':
                self.cells['lut'] += 1
        elif what[1:] == 'mc31':
            lut = f'{prefix}.{letter}LUT'
            init = sum(1 << bit for bit in range(64) if self.has(tile, f'{lut}.INIT[{bit:02d}]'))
            memory = self.lut_memory(tile, x, kind, letter, init)
            if memory is None or not self.has(tile, f'{lut}.SRL'):
                raise Unsupported(f'Unresolved active resource: {tile} {lut} shift output without a shift register')
            self.lines.append(f'assign {name} = {memory}[63];')
            self.note(memory, name, None, 'lut memory')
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
            self.carry_arcs(tile, x, kind, what, name)
        elif what == 'f7a':
            self.lines.append(f"assign {name} = {self.pin(tile, 'SLICE', x, 0, 'AX')} ? "
                              f"{self.internal(tile, x, kind, 'ao6')} : {self.internal(tile, x, kind, 'bo6')};")
            self.note(self.key(tile, 'SLICE', x, 0, 'AX'), name, ('SELMUX2_1', 'F7AMUX', 'S0', 'OUT', kind), 'mux')
            self.note(self.internal(tile, x, kind, 'ao6'), name, ('SELMUX2_1', 'F7AMUX', '1', 'OUT', kind), 'mux')
            self.note(self.internal(tile, x, kind, 'bo6'), name, ('SELMUX2_1', 'F7AMUX', '0', 'OUT', kind), 'mux')
        elif what == 'f7b':
            self.lines.append(f"assign {name} = {self.pin(tile, 'SLICE', x, 0, 'CX')} ? "
                              f"{self.internal(tile, x, kind, 'co6')} : {self.internal(tile, x, kind, 'do6')};")
            self.note(self.key(tile, 'SLICE', x, 0, 'CX'), name, ('SELMUX2_1', 'F7BMUX', 'S0', 'OUT', kind), 'mux')
            self.note(self.internal(tile, x, kind, 'co6'), name, ('SELMUX2_1', 'F7BMUX', '1', 'OUT', kind), 'mux')
            self.note(self.internal(tile, x, kind, 'do6'), name, ('SELMUX2_1', 'F7BMUX', '0', 'OUT', kind), 'mux')
        elif what == 'f8':
            self.lines.append(f"assign {name} = {self.pin(tile, 'SLICE', x, 0, 'BX')} ? "
                              f"{self.internal(tile, x, kind, 'f7a')} : {self.internal(tile, x, kind, 'f7b')};")
            self.note(self.key(tile, 'SLICE', x, 0, 'BX'), name, ('SELMUX2_1', 'F8MUX', 'S0', 'OUT', kind), 'mux')
            self.note(self.internal(tile, x, kind, 'f7a'), name, ('SELMUX2_1', 'F8MUX', '1', 'OUT', kind), 'mux')
            self.note(self.internal(tile, x, kind, 'f7b'), name, ('SELMUX2_1', 'F8MUX', '0', 'OUT', kind), 'mux')
        else:
            raise ValueError(what)
        return name

    def carry_arcs(self, tile, x, kind, what, name):
        """The carry cell is timed from each of its inputs to each output, not stage by stage."""
        prefix, top = self.slice_prefix(tile, x, kind), int(what[-1])
        out = ('CO' if what.startswith('cy') else 'O') + str(top)
        if self.has(tile, f'{prefix}.PRECYINIT.AX'):
            self.note(self.key(tile, 'SLICE', x, 0, 'AX'), name, ('CARRY4', None, 'CYINIT', out, kind), 'carry')
        elif self.has(tile, f'{prefix}.PRECYINIT.CIN'):
            self.note(self.key(tile, 'SLICE', x, 0, 'CIN'), name, ('CARRY4', None, 'CIN', out, kind), 'carry')
        for index in range(top + 1):
            letter = LUTS[index]
            self.note(self.internal(tile, x, kind, f'{letter.lower()}o6'), name, ('CARRY4', None, f'S{index}', out, kind), 'carry')
            if out[0] == 'O' and index == top:
                continue
            if self.has(tile, f'{prefix}.CARRY4.{letter}CY0'):
                self.note(self.internal(tile, x, kind, f'{letter.lower()}o5'), name,
                          ('CARRY4_O5', None, f'DI{index}', out, kind), 'carry')
            else:
                self.note(self.key(tile, 'SLICE', x, 0, f'{letter}X'), name,
                          (f'CARRY4_{letter}X', None, f'DI{index}', out, kind), 'carry')

    def lut_memory(self, tile, x, kind, letter, init):
        """Register that holds a LUT used as RAM or shift register, or None for plain logic."""
        prefix = self.slice_prefix(tile, x, kind)
        lut = f'{prefix}.{letter}LUT'
        ram, shift, small = (self.has(tile, f'{lut}.{mode}') for mode in ('RAM', 'SRL', 'SMALL'))
        if not (ram or shift):
            return None
        key = (tile, x, f'{letter}mem')
        if key in self.names:
            return self.names[key]
        tag = f'{tile.lower()}_s{x}'
        name = f'{tag}_{letter.lower()}mem'
        self.names[key] = name
        self.registers.append(f"reg [63:0] {name} = 64'h{init:016x};")
        self.cells['lut_memory'] = self.cells.get('lut_memory', 0) + 1

        def data(of):
            """First data input of a LUT: its own pin, or the chain from the LUT below."""
            index = LUTS.index(of)
            own = f'{of}I' if of != 'D' else 'DI'
            chained = {'A': 'BDI1_BMC31', 'B': 'DI_CMC31', 'C': 'DI_DMC31'}.get(of)
            if chained and self.has(tile, f'{prefix}.{of}LUT.DI1MUX.{chained}'):
                if self.has(tile, f'{prefix}.{LUTS[index + 1]}LUT.SRL'):
                    return self.internal(tile, x, kind, f'{LUTS[index + 1].lower()}mc31')
                return data('B') if of == 'A' else self.pin(tile, 'SLICE', x, 0, 'DI')
            return self.pin(tile, 'SLICE', x, 0, own)

        saved = self.capturing()
        clock = self.pin(tile, 'SLICE', x, 0, 'CLK')
        if not self.has(tile, f'{prefix}.NOCLKINV'):
            clock = f'~{clock}'
        clock_name = self.wire(f'{name}_clk')
        self.lines.append(f'assign {clock_name} = {clock};')
        enable = self.pin(tile, 'SLICE', x, 0, 'CE' if self.has(tile, f'{prefix}.WEMUX.CE') else 'WE')
        first = data(letter)
        second = self.pin(tile, 'SLICE', x, 0, f'{letter}X') if small else None
        if shift:
            # Every stage of the shift register takes two table bits, so the address pins
            # A6 to A2 select the stage whatever A1 reads.
            if small:
                # Two 16-stage registers: the one O6 reads takes the bypass pin, as in RAM mode.
                step = f'{name} <= {{{name}[61:32], {{2{{{second}}}}}, {name}[29:0], {{2{{{first}}}}}}};'
            else:
                step = f'{name} <= {{{name}[61:0], {{2{{{first}}}}}}};'
            self.lines.append(f'always @(posedge {clock_name}) if ({enable}) {step}')
            self.memory_store(tile, x, name, saved, 'LUT_OR_MEM6SHFREG')
            return name
        # RAM: every LUT of the slice is written at the address on the D pins. Two more
        # address bits, on CX and BX, pick the LUT when the wide multiplexers join them.
        address = [self.pin(tile, 'SLICE', x, 0, f'D{n}') for n in (6, 5, 4, 3, 2, 1)]
        chosen = [enable]
        if self.has(tile, f'{prefix}.WA7USED'):
            chosen.append(f"({self.pin(tile, 'SLICE', x, 0, 'CX')} == 1'b{int(letter in 'AC')})")
        if self.has(tile, f'{prefix}.WA8USED'):
            chosen.append(f"({self.pin(tile, 'SLICE', x, 0, 'BX')} == 1'b{int(letter in 'AB')})")
        if small:
            low = ', '.join(address[1:])
            # The data pin feeds the half that O5 reads, the bypass pin the half that O6 reads.
            step = f"begin {name}[{{1'b0, {low}}}] <= {first}; {name}[{{1'b1, {low}}}] <= {second}; end"
        else:
            step = f"{name}[{{{', '.join(address)}}}] <= {first};"
        self.lines.append(f"always @(posedge {clock_name}) if ({' && '.join(chosen)}) {step}")
        self.memory_store(tile, x, name, saved, 'LUT_OR_MEM6LRAM')
        return name

    def memory_store(self, tile, x, name, saved, cell):
        pins = self.captured(saved)
        self.stores.append(dict(name=name, clock=self.key(tile, 'SLICE', x, 0, 'CLK'), cell=cell, site='SLICEM',
                                inputs=[item for item in pins if item[0] != 'CLK'], outputs=[name], kind='lut memory'))

    def selected(self, tile, x, kind, letter, mux):
        """The signal a slice output or register multiplexer passes on, or None when it is unset."""
        prefix, index = self.slice_prefix(tile, x, kind), LUTS.index(letter)
        wide = {'A': 'f7a', 'B': 'f8', 'C': 'f7b'}
        options = {'O6': f'{letter.lower()}o6', 'O5': f'{letter.lower()}o5', 'XOR': f'xor{index}', 'CY': f'cy{index}',
                   'F7': wide.get(letter), 'F8': wide.get(letter), f'{letter}5Q': f'{letter.lower()}5q',
                   'B5Q': f'{letter.lower()}5q', 'MC31': 'amc31'}
        self.chosen_pin = None
        for option, what in options.items():
            if what and self.has(tile, f'{prefix}.{letter}{mux}.{option}'):
                return self.internal(tile, x, kind, what)
        if self.has(tile, f'{prefix}.{letter}{mux}.{letter}X'):
            value = self.pin(tile, 'SLICE', x, 0, f'{letter}X')
            self.chosen_pin = self.key(tile, 'SLICE', x, 0, f'{letter}X')
            return value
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
                if self.chosen_pin:
                    self.arcs.append((self.chosen_pin, out, None, 'slice'))
                    self.lines.append(f'assign {out} = {value};')
                    return
            self.lines.append(f'assign {out} = {value};')
            self.note(value, out, None, 'slice')
            return
        letter = pin
        name = f'{letter}5FF' if fifth else f'{letter}FF'
        if self.has(tile, f'{prefix}.LATCH'):
            raise Unsupported(f'Unresolved active resource: {tile} {prefix} latch')
        start = "1'b0" if self.has(tile, f'{prefix}.{name}.ZINI') else "1'b1"
        value = "1'b0" if self.has(tile, f'{prefix}.{name}.ZRST') else "1'b1"
        self.registers.append(f'reg {out} = {start};')
        self.cells['ff'] += 1
        source = None
        if fifth:
            if self.has(tile, f'{prefix}.{letter}5FFMUX.IN_B'):
                data, source = self.pin(tile, 'SLICE', x, 0, f'{letter}X'), self.key(tile, 'SLICE', x, 0, f'{letter}X')
            elif self.has(tile, f'{prefix}.{letter}5FFMUX.IN_A'):
                data = self.internal(tile, x, kind, f'{letter.lower()}o5')
            else:
                return
        else:
            data = self.selected(tile, x, kind, letter, 'FFMUX')
            if data is None:
                return
            source = self.chosen_pin
        clock = self.pin(tile, 'SLICE', x, 0, 'CLK')
        if not self.has(tile, f'{prefix}.NOCLKINV'):
            clock = f'~{clock}'
        clock_name = self.wire(f'{out}_clk')
        self.lines.append(f'assign {clock_name} = {clock};')
        store = dict(name=out, clock=self.key(tile, 'SLICE', x, 0, 'CLK'), cell='FF_INIT' if fifth else 'REG_INIT_FF',
                     site=kind, inputs=[('DIN', source or data)], outputs=[out], kind='register')
        self.stores.append(store)
        enable = "1'b1"
        if self.has(tile, f'{prefix}.CEUSEDMUX'):
            enable = self.pin(tile, 'SLICE', x, 0, 'CE')
            store['inputs'].append(('CE', self.key(tile, 'SLICE', x, 0, 'CE')))
        if not self.has(tile, f'{prefix}.SRUSEDMUX'):
            self.lines.append(f'always @(posedge {clock_name}) if ({enable}) {out} <= {data};')
            return
        reset = self.wire(f'{out}_sr')
        self.lines.append(f"assign {reset} = {self.pin(tile, 'SLICE', x, 0, 'SR')};")
        store['inputs'].append(('SR', self.key(tile, 'SLICE', x, 0, 'SR')))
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
            if receives or not drives:
                self.inputs[(tile, y)] = escaped
                ports.append(('input', escaped))
            if drives:
                # A pad that can be released gets an enable port beside its data port;
                # a pad that is also read keeps its own name for the level on the pin.
                release = self.expression(self.node(tile, self.pin_wire(tile, 'IOB', 0, below, 'T')))
                data = suffixed(escaped, '__out') if receives else escaped
                outputs.append((data, self.node(tile, self.pin_wire(tile, 'IOB', 0, below, 'O'))))
                ports.append(('output', data))
                if receives or release != "1'b0":
                    enable = suffixed(escaped, '__oe')
                    ports.append(('output', enable))
                    self.lines.append(f'assign {enable} = {inverted(release)};')
        for port, node in outputs:
            self.lines.append(f'assign {port} = {self.expression(node)};')
            self.driven.append((port.lstrip('\\').strip(), ('node',) + tuple(node)))
        while self.pending:
            self.emit(*self.pending.pop())
        unnamed = sorted(set(self.inputs.values()) - {name for _, name in ports})
        if unnamed:
            raise Unsupported(f'Outputs depend on pads without a name in the constraints: {", ".join(unnamed)}')
        ports += [('input', name) for name in self.clock_ports]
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
    family = next((f for f in DIRECTORIES if has_family(f) and (database(f) / part_name / 'part.json').is_file()), None)
    if family is None:
        raise ValueError(f'No part {part_name} under {", ".join(name + "/" for name in DIRECTORIES)} of the '
                         'Project X-Ray database (XRAY_DB)')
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


def build(image, constraints, output, part, timed=False):
    import hashlib
    db, frames, pins = load(image, part)
    named = set()
    netlist = Netlist(db, features(db, frames, named), timed)
    source = output / f'{MODULE}.v'
    source.write_text(netlist.verilog(pins, read_constraints(constraints)))
    from xilinx import timing as delays
    (output / 'xc7_timing.json').write_text(json.dumps(delays.data(netlist)))
    report = dict(frontend=FRONTEND, part=part, fabric=db.fabric, sha256=hashlib.sha256(image.read_bytes()).hexdigest(),
                  luts=netlist.cells['lut'], carry_chains=netlist.cells['carry'], flip_flops=netlist.cells['ff'],
                  frames=len(frames), programmed_tiles=len(netlist.active),
                  inputs_assumed_high=len(netlist.assumed_high), unnamed_bits=unnamed_bits(frames, named))
    report.update(block_rams=netlist.cells.get('block_ram', 0), lut_memories=netlist.cells.get('lut_memory', 0),
                  dsp_slices=netlist.cells.get('dsp', 0), pad_ddr_registers=netlist.cells.get('pad_ddr', 0),
                  clock_synthesisers=netlist.clocks)
    return [source] + ([BLOCKS] if getattr(netlist, 'blocks', False) else []), [], report
