"""Import a Lattice ECP5 configuration image through the Project Trellis database.

`ecpunpack` turns the image into tile-level text: programmed routing arcs,
settings and LUT words. This module joins those arcs with the fixed
connections and default multiplexer settings of every tile, follows each
requested output pad back to its sources and writes the reached slices as
plain Verilog. Wires are named after their home tile, so `E1_H02W0501` in one
tile and `H02W0501` in its east neighbour are the same node.

Covered: logic and carry slices with their registers, the global clock
network and plain input and output pads. Distributed RAM, block RAM, DSP,
PLLs, tristate pads and IO registers stop the import with an explicit error
when an output depends on them.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

FRONTEND = 'ecp5-trellis'
MODULE = 'ecp5_design'
RELATIVE = re.compile(r'^(?:([NS])(\d+))?(?:([EW])(\d+))?_(.+)$')
TILE = re.compile(r'R(\d+)C(\d+)')
BRANCH = re.compile(r'^(?:G_HPBX|L_HPBX|R_HPBX|G_VPTX|G_HPRX)(\d\d)00$')
QUADRANT_CLOCK = re.compile(r'^G_(UL|UR|LL|LR)PCLK(\d+)$')
SLICE_OUTPUT = re.compile(r'^(?:(F|Q)([0-7])|F5([A-D])|FX([A-D])|FCO([A-C]?))_SLICE$')
PAD_INPUT = re.compile(r'^J?PADDI([A-D])_PIO$')
LOCATE = re.compile(r'LOCATE\s+COMP\s+"([^"]+)"\s+SITE\s+"([^"]+)"', re.I)


class Unsupported(ValueError):
    pass


def database():
    root = os.environ.get('TRELLIS_DB')
    if root:
        return Path(root)
    unpack = shutil.which('ecpunpack')
    if not unpack:
        raise ValueError('Could not locate ecpunpack from Project Trellis')
    root = Path(unpack).resolve().parent.parent / 'share/trellis/database'
    if not (root / 'devices.json').is_file():
        raise ValueError(f'No Project Trellis database at {root}. Set TRELLIS_DB.')
    return root


class TileType:
    """Routing and settings of one tile type, read from its bits.db."""
    cache = {}

    def __init__(self, path):
        self.fixed, self.default_arcs, self.enum_defaults, self.sinks = [], {}, {}, []
        if not path.is_file():
            return
        section = None
        for line in path.read_text().splitlines():
            words = line.split()
            if not words:
                section = None
            elif words[0] == '.mux':
                section = words[1]
                self.sinks.append(section)
            elif words[0] == '.fixed_conn':
                self.fixed.append((words[1], words[2]))
            elif words[0] == '.config_enum':
                self.enum_defaults[words[1]] = words[2] if len(words) > 2 else None
                section = None
            elif words[0].startswith('.'):
                section = None
            elif section and len(words) == 2 and words[1] == '-':
                self.default_arcs[section] = words[0]

    @classmethod
    def load(cls, root, family, name):
        key = (family, name)
        if key not in cls.cache:
            cls.cache[key] = cls(root / family / 'tiledata' / name / 'bits.db')
        return cls.cache[key]


def parse_config(text):
    device, tiles, current = None, {}, None
    for line in text.splitlines():
        words = line.split()
        if not words:
            continue
        if words[0] == '.device':
            device = words[1]
        elif words[0] == '.tile':
            current = tiles.setdefault(words[1], dict(arcs={}, enums={}, words={}, unknown=[]))
        elif words[0].startswith('.'):
            current = None
        elif current is None:
            continue
        elif words[0] == 'arc:':
            current['arcs'][words[1]] = words[2]
        elif words[0] == 'enum:':
            current['enums'][words[1]] = words[2]
        elif words[0] == 'word:':
            current['words'][words[1]] = words[2]
        elif words[0] == 'unknown:':
            current['unknown'].append(words[1])
    return device, tiles


class Design:
    def __init__(self, config_text, root=None):
        self.root = root or database()
        self.device, self.config = parse_config(config_text)
        devices = json.loads((self.root / 'devices.json').read_text())
        self.family = next((family for family, entry in devices['families'].items()
                            if self.device in entry['devices']), None)
        if self.family != 'ECP5':
            raise Unsupported(f'Unsupported image: device {self.device} is not an ECP5')
        base = self.root / self.family / self.device
        grid = json.loads((base / 'tilegrid.json').read_text())
        self.globals = json.loads((base / 'globals.json').read_text())
        self.pins = json.loads((base / 'iodb.json').read_text())['packages']
        self.size = devices['families'][self.family]['devices'][self.device]
        self.tiles = {}            # full tile name -> (row, col, type)
        self.types_at = {}         # (row, col) -> {type: full tile name}
        for name, entry in grid.items():
            row, col = map(int, TILE.search(name).groups())
            self.tiles[name] = (row, col, entry['type'])
            self.types_at.setdefault((row, col), {})[entry['type']] = name
        self.max_row = max(row for row, _, _ in self.tiles.values())
        self.max_col = max(col for _, col, _ in self.tiles.values())
        self.size_tag = re.search(r'-(\d+)F', self.device)[1] + 'K_'
        self.drivers, self.programmed, self.routable, self.roots = {}, {}, set(), {}
        self.connect()
        self.memo, self.lines, self.registers, self.pending = {}, [], [], []
        self.inputs, self.assumed_high, self.cells = {}, set(), dict(lut=0, carry=0, ff=0)

    # --- wires -----------------------------------------------------------------
    def quadrant(self, row, col):
        for name, box in self.globals['quadrants'].items():
            if box['x0'] <= col <= box['x1'] and box['y0'] <= row <= box['y1']:
                return name
        raise ValueError(f'No clock quadrant holds R{row}C{col}')

    def node(self, row, col, name):
        """The device-wide identity of a wire named inside the tile at (row, col)."""
        if re.match(r'^\d+K_', name):
            if not name.startswith(self.size_tag):
                return None
            name = name[len(self.size_tag):]
        branch = BRANCH.match(name)
        if branch:
            return ('clock', self.quadrant(row, col), int(branch[1]))
        if name.startswith('G_'):
            quadrant = QUADRANT_CLOCK.match(name)
            return ('clock', quadrant[1], int(quadrant[2])) if quadrant else ('global', name)
        relative = RELATIVE.match(name)
        if relative:
            ns, rows, ew, cols, name = relative.groups()
            row += (-1 if ns == 'N' else 1) * int(rows or 0)
            col += (-1 if ew == 'W' else 1) * int(cols or 0)
            if not (0 <= row <= self.max_row and 0 <= col <= self.max_col):
                return None
        return (row, col, name)

    def connect(self):
        for tile, (row, col, kind) in self.tiles.items():
            data = TileType.load(self.root, self.family, kind)
            programmed = self.config.get(tile, {}).get('arcs', {})
            for sink in data.sinks:
                self.routable.add(self.node(row, col, sink))
            for sink, source in programmed.items():
                a, b = self.node(row, col, sink), self.node(row, col, source)
                if a is not None and b is not None and a != b:
                    if self.programmed.setdefault(a, b) != b:
                        raise Unsupported(f'Two programmed drivers for {sink} in {tile}')
            defaults = [(k, v) for k, v in data.default_arcs.items() if k not in programmed]
            for sink, source in list(data.fixed) + defaults:
                a, b = self.node(row, col, sink), self.node(row, col, source)
                if a is None or b is None or a == b:
                    continue
                candidates = self.drivers.setdefault(a, [])
                if b not in candidates:
                    candidates.append(b)

    def known_source(self, root):
        """True for a wire that a modelled cell, a pad or the clock network drives."""
        if root[0] in ('global', 'clock'):
            return True
        row, col, name = root
        if PAD_INPUT.match(name):
            return True
        return bool(SLICE_OUTPUT.match(name)) and 'PLC2' in self.types_at.get((row, col), {})

    def step(self, node):
        """The wire that drives `node`, or None at a source."""
        if node in self.programmed:
            return self.programmed[node]
        candidates = self.drivers.get(node)
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        # Several tile types describe a fixed driver for the same shared wire. Only the
        # one that leads to something present in the design counts.
        live = [c for c in candidates if self.known_source(self.source(c)) or self.source(c) in self.programmed]
        live = live or [c for c in candidates if self.source(c) != c]
        if len({self.source(c) for c in live}) == 1:
            return live[0]
        if not live:
            return candidates[0]
        row, col, name = node
        raise Unsupported(f'Unresolved active resource: {name} at R{row}C{col} has {len(live)} possible drivers')

    def source(self, node):
        if node in self.roots:
            return self.roots[node]
        path, seen = [], set()
        current = node
        while current not in seen:
            if current in self.roots:
                current = self.roots[current]
                break
            seen.add(current)
            path.append(current)
            following = self.step(current)
            if following is None:
                break
            current = following
        for visited in path:
            self.roots[visited] = current
        return current

    # --- cells -----------------------------------------------------------------
    def setting(self, tile, key):
        value = self.config.get(tile, {}).get('enums', {}).get(key)
        if value is None:
            value = TileType.load(self.root, self.family, self.tiles[tile][2]).enum_defaults.get(key)
        return value

    def wire(self, name):
        self.lines.append(f'wire {name};')
        return name

    def expression(self, node):
        root = self.source(node)
        if root in self.memo:
            return self.memo[root]
        if root[0] == 'global':
            dcc = re.match(r'^G_CLKO_(\w*DCC\w*)$', root[1])
            if dcc:
                value = self.expression(('global', f'G_CLKI_{dcc[1]}'))
                self.memo[root] = value
                return value
            raise Unsupported(f'Unresolved active resource: global source {root[1]}')
        if root[0] == 'clock':
            raise Unsupported(f'Unresolved active resource: {root[1]} quadrant clock {root[2]} has no source')
        row, col, name = root
        pad = PAD_INPUT.match(name)
        if pad:
            port = self.inputs.setdefault((row, col, pad[1]), f'pad_r{row}c{col}{pad[1].lower()}')
            self.memo[root] = port
            return port
        tile = self.types_at.get((row, col), {}).get('PLC2')
        match = SLICE_OUTPUT.match(name)
        if tile and match:
            return self.slice_output(tile, row, col, name, match)
        kinds = '/'.join(sorted(self.types_at.get((row, col), {})))
        if self.step(root) is not None:
            raise Unsupported(f'Routing loop at R{row}C{col} {name}')
        # HFIE0000 is the carry input from the west. Nothing drives it at the start of a chain.
        if root not in self.routable and name != 'HFIE0000':
            # A wire no multiplexer drives is the output of a hard block.
            raise Unsupported(f'Unresolved active resource: {name} at R{row}C{col} ({kinds})')
        # An unprogrammed routing multiplexer reads high.
        self.assumed_high.add(root)
        self.memo[root] = "1'b1"
        return "1'b1"

    def slice_output(self, tile, row, col, name, match):
        kind, index, f5, fx, carry = match.groups()
        tag = f'r{row}c{col}'
        if kind == 'Q':
            reg = f'{tag}_q{index}'
            self.memo[(row, col, name)] = reg
            self.pending.append(('ff', tile, row, col, int(index), reg))
            return reg
        if kind == 'F':
            out = self.wire(f'{tag}_f{index}')
            self.memo[(row, col, name)] = out
            self.pending.append(('lut', tile, row, col, int(index), out))
            return out
        letter = f5 or fx or carry or 'D'
        out = self.wire(f'{tag}_{"f5" if f5 else "fx" if fx else "co"}{letter.lower()}')
        self.memo[(row, col, name)] = out
        self.pending.append(('f5' if f5 else 'fx' if fx else 'carry', tile, row, col, 'ABCD'.index(letter), out))
        return out

    def lut_inputs(self, tile, row, col, index):
        letter, half = 'ABCD'[index // 2], index % 2
        pins = []
        for pin in 'DCBA':
            if self.setting(tile, f'SLICE{letter}.{pin}{half}MUX') == '1':
                pins.append("1'b1")
            else:
                pins.append(self.expression((row, col, f'{pin}{index}_SLICE')))
        word = self.config.get(tile, {}).get('words', {}).get(f'SLICE{letter}.K{half}.INIT', '1' * 16)
        return int(word, 2), pins

    def mode(self, tile, index):
        mode = self.setting(tile, f'SLICE{"ABCD"[index // 2]}.MODE')
        if mode not in ('LOGIC', 'CCU2'):
            raise Unsupported(f'Unresolved active resource: {tile} slice {"ABCD"[index // 2]} in {mode} mode')
        return mode

    def lut_value(self, tile, row, col, index):
        init, pins = self.lut_inputs(tile, row, col, index)
        self.cells['lut'] += 1
        return f"lut4(16'h{init:04x}, {{{', '.join(pins)}}})"

    def carry_cell(self, tile, row, col, slice_index):
        """Names of (s0, s1, cout) for a slice in CCU2 mode, written once."""
        key = ('ccu2', row, col, slice_index)
        if key in self.memo:
            return self.memo[key]
        tag, letter = f'r{row}c{col}', 'ABCD'[slice_index]
        names = tuple(self.wire(f'{tag}_ccu{letter.lower()}_{part}') for part in ('s0', 's1', 'co'))
        self.memo[key] = names
        cin = self.expression((row, col, 'FCI_SLICE' if slice_index == 0 else f'FCI{letter}_SLICE'))
        carry = cin
        for half in (0, 1):
            init, pins = self.lut_inputs(tile, row, col, 2 * slice_index + half)
            inject = self.setting(tile, f'SLICE{letter}.CCU2.INJECT1_{half}') == 'YES'
            lut4 = self.wire(f'{tag}_ccu{letter.lower()}_l{half}')
            self.lines.append(f"assign {lut4} = lut4(16'h{init:04x}, {{{', '.join(pins)}}});")
            lut2 = f"lut2(4'h{init & 15:x}, {{{pins[2]}, {pins[3]}}})"
            self.lines.append(f"assign {names[half]} = {lut4} ^ {'1\'b0' if inject else carry};")
            out = names[2] if half else self.wire(f'{tag}_ccu{letter.lower()}_c0')
            generate = "1'b0" if inject else lut2
            self.lines.append(f'assign {out} = (~{lut4} & {generate}) | ({lut4} & {carry});')
            carry = out
        self.cells['carry'] += 1
        return names

    def emit(self, kind, tile, row, col, index, out):
        if kind == 'lut':
            if self.mode(tile, index) == 'CCU2':
                raise Unsupported(f'Unresolved active resource: direct LUT output of a carry slice in {tile}')
            self.lines.append(f'assign {out} = {self.lut_value(tile, row, col, index)};')
        elif kind == 'carry':
            if self.mode(tile, 2 * index) != 'CCU2':
                # A chain that starts mid-tile takes its carry input from a logic slice.
                # That slice drives no carry, so the level is taken as high like other open inputs.
                self.assumed_high.add((row, col, f'FCO{"ABCD"[index]}_SLICE'))
                self.lines.append(f"assign {out} = 1'b1;")
            else:
                self.lines.append(f'assign {out} = {self.carry_cell(tile, row, col, index)[2]};')
        elif kind in ('f5', 'fx') and self.mode(tile, 2 * index) == 'CCU2':
            # In carry mode the two sums leave the slice on the wide-multiplexer outputs.
            self.lines.append(f"assign {out} = {self.carry_cell(tile, row, col, index)[kind == 'fx']};")
        elif kind in ('f5', 'fx'):
            letter = 'ABCD'[index]
            half = 0 if kind == 'f5' else 1
            if self.setting(tile, f'SLICE{letter}.M{half}MUX') == '1':
                select = "1'b1"
            else:
                select = self.expression((row, col, f'M{2 * index + half}_SLICE'))
            if kind == 'f5':
                low = self.expression((row, col, f'F{2 * index}_SLICE'))
                high = self.expression((row, col, f'F{2 * index + 1}_SLICE'))
            else:
                low = self.expression((row, col, f'FXA{letter}_SLICE'))
                high = self.expression((row, col, f'FXB{letter}_SLICE'))
            self.lines.append(f'assign {out} = {select} ? {high} : {low};')
        else:
            self.flip_flop(tile, row, col, index, out)

    def control(self, tile, row, col, slice_index, kind):
        """Routed clock or set/reset of a slice with the settings of the tile wire it uses."""
        arcs = self.config.get(tile, {}).get('arcs', {})
        chosen = arcs.get(f'MUX{kind}{slice_index}')
        if chosen is None:
            return None, None
        return self.expression((row, col, chosen)), chosen

    def flip_flop(self, tile, row, col, index, reg):
        slice_index, half = index // 2, index % 2
        letter = 'ABCD'[slice_index]
        clock, clock_wire = self.control(tile, row, col, slice_index, 'CLK')
        reset, reset_wire = self.control(tile, row, col, slice_index, 'LSR')
        regset = self.setting(tile, f'SLICE{letter}.REG{half}.REGSET')
        if self.setting(tile, f'SLICE{letter}.REG{half}.LSRMODE') == 'PRLD':
            raise Unsupported(f'Unresolved active resource: preload register in {tile}')
        value = "1'b1" if regset == 'SET' else "1'b0"
        self.registers.append(f'reg {reg} = {value};')
        self.cells['ff'] += 1
        if clock is None:
            return
        if self.setting(tile, f'{clock_wire}.CLKMUX') == 'INV':
            clock = f'~{clock}'
        elif self.setting(tile, f'{clock_wire}.CLKMUX') in ('0', '1'):
            return
        ce_mode = self.setting(tile, f'SLICE{letter}.CEMUX')
        if ce_mode in ('0', '1'):
            enable = f"1'b{ce_mode}"
        else:
            enable = self.expression((row, col, f'CE{slice_index}_SLICE'))
            if ce_mode == 'INV':
                enable = f'~{enable}'
        if self.setting(tile, f'SLICE{letter}.REG{half}.SD') == '0':
            data = self.expression((row, col, f'M{index}_SLICE'))
        else:
            data = self.expression((row, col, f'DI{index}_SLICE'))
        clock_name = self.wire(f'{reg}_clk')
        self.lines.append(f'assign {clock_name} = {clock};')
        if reset is None:
            self.lines.append(f'always @(posedge {clock_name}) if ({enable}) {reg} <= {data};')
            return
        if self.setting(tile, f'{reset_wire}.LSRMUX') == 'INV':
            reset = f'~{reset}'
        reset_name = self.wire(f'{reg}_lsr')
        self.lines.append(f'assign {reset_name} = {reset};')
        edge = f', posedge {reset_name}' if self.setting(tile, f'{reset_wire}.SRMODE') == 'ASYNC' else ''
        self.lines.append(f'always @(posedge {clock_name}{edge}) if ({reset_name}) {reg} <= {value}; '
                          f'else if ({enable}) {reg} <= {data};')

    # --- pads ------------------------------------------------------------------
    def verilog(self, package, constraints):
        if package not in self.pins:
            raise ValueError(f'No package {package} for {self.device}')
        outputs, ports = [], []
        for name, ball in constraints:
            site = self.pins[package].get(ball)
            if site is None:
                raise ValueError(f'No pad {ball} in package {package}')
            row, col, letter = site['row'], site['col'], site['pio']
            escaped = name if re.fullmatch(r'\w+', name) else f'\\{name} '
            drive = (row, col, f'PADDO{letter}_PIO')
            enable = self.source((row, col, f'PADDT{letter}_PIO'))
            if self.known_source(self.source(drive)) or self.step(self.source(drive)) is not None \
                    or self.source(drive) not in self.routable:
                if self.known_source(enable):
                    raise Unsupported(f'Unresolved active resource: tristate control of pad {ball}')
                outputs.append((escaped, drive))
                ports.append(('output', escaped))
            else:
                self.inputs[(row, col, letter)] = escaped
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
        header += ('function lut4(input [15:0] init, input [3:0] pins); lut4 = init[pins]; endfunction\n'
                   'function lut2(input [3:0] init, input [1:0] pins); lut2 = init[pins]; endfunction\n')
        return header + '\n'.join(self.registers + self.lines) + '\nendmodule\n'


def read_constraints(path):
    found = LOCATE.findall(path.read_text())
    if not found:
        raise ValueError(f'No LOCATE COMP lines in {path}')
    return found


def build(image, constraints, output, package, device=None):
    unpack = shutil.which('ecpunpack')
    if not unpack:
        raise ValueError('Could not locate ecpunpack from Project Trellis')
    text_config = output / 'ecp5.config'
    result = subprocess.run([unpack, str(image), str(text_config)], capture_output=True, text=True, timeout=300)
    if result.returncode or not text_config.is_file():
        raise ValueError(f'Unsupported image: ecpunpack rejected {image.name}: {result.stderr.strip()[-200:]}')
    design = Design(text_config.read_text())
    if device and design.device != device:
        raise ValueError(f'Image is for an {design.device}, the case expects {device}')
    source = output / 'ecp5_design.v'
    source.write_text(design.verilog(package, read_constraints(constraints)))
    # Set bits the database does not name, by tile type. In the probe they sit in pad tiles
    # and one clock spine tile; the report carries them so a reader can judge.
    unknown = {}
    for name, tile in design.config.items():
        if tile['unknown']:
            kind = name.split(':')[1]
            unknown[kind] = unknown.get(kind, 0) + len(tile['unknown'])
    report = dict(frontend=FRONTEND, device=design.device, package=package,
                  sha256=hashlib.sha256(image.read_bytes()).hexdigest(),
                  luts=design.cells['lut'], carry_slices=design.cells['carry'], flip_flops=design.cells['ff'],
                  programmed_tiles=len(design.config), inputs_assumed_high=len(design.assumed_high),
                  unknown_bits=unknown)
    return [source], [], report
