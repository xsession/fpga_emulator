"""Delay graph of a decoded 7-series image for clocking.analyse.

xilinx/xray.py records, while it lowers an image, which routed pins and which signals every
cell reads. Here each routed pin is followed back to its driver through the programmed
switches, adding the delay the Project X-Ray database gives for each switch and for the site
pin, and every cell gets its figures from the timing files of the database (`timings/*.sdf`):
the slowest figure of the slow corner for setup, the fastest of the fast corner for hold.

Wire resistance and capacitance are weighed in a simple way: a switch adds its own resistance
times the capacitance of the wires it drives. Fan-out is not weighed. Block RAM, DSP and LUT
memories are timed as one register each with the slowest figure of their table.
"""
import json
import re

import clocking

CELL = re.compile(r'\(CELL\s+\(CELLTYPE "([^"]+)"\)\s+\(INSTANCE ([^)]+)\)(.*?)\n    \)', re.S)
IOPATH = re.compile(r'\(IOPATH (\S+) (\S+) \(([-\d.]*):[-\d.]*:([-\d.]*)\)\(([-\d.]*):[-\d.]*:([-\d.]*)\)\)')
CHECK = re.compile(r'\((SETUP|HOLD|RECOVERY|REMOVAL) (\S+) \((?:posedge|negedge) (\S+)\) \(([-\d.]*):[-\d.]*:([-\d.]*)\)\)')
# Sites a signal passes on its way: output pin -> (input pin, timing file, cell type)
THROUGH = {('BUFGCTRL', 'O'): ('I0', 'CLK_BUFG_TOP_R', 'BUFGCTRL'), ('BUFHCE', 'O'): ('I', 'CLK_HROW_TOP_R', 'BUFHCE'),
           ('ILOGIC', 'O'): ('D', None, None), ('OLOGIC', 'OQ'): ('D1', None, None), ('OLOGIC', 'TQ'): ('T1', None, None)}
# Speed grade -1 limits of DS181 in MHz
LIMITS = {'PLLE2_ADV': dict(pfd_min=19, pfd_max=450, vco_min=800, vco_max=1600, clkout_min=6.25, clkout_max=800),
          'MMCME2_ADV': dict(pfd_min=10, pfd_max=450, vco_min=600, vco_max=1200, clkout_min=4.69, clkout_max=800)}
BLOCK_FILES = {'RAMB18E1': 'BRAM_L', 'DSP48E1': 'DSP_L'}


class Tables:
    """Switch, pin and cell delays of one fabric, read when first asked for."""

    def __init__(self, db):
        self.db, self.files, self.types = db, {}, {}

    def sdf(self, name):
        if name not in self.files:
            cells = {}
            path = self.db.root / 'timings' / f'{name}.sdf'
            for kind, instance, body in CELL.findall(path.read_text() if path.is_file() else ''):
                entry = cells.setdefault((kind, instance.strip()), dict(paths={}, checks={}))
                for a, b, fast, _, _, slow in IOPATH.findall(body):
                    entry['paths'][(a, b)] = (float(fast or 0), float(slow or 0))
                for what, pin, _, low, high in CHECK.findall(body):
                    # one pair per check: the least and the most of the slow corner
                    entry['checks'][(what, pin)] = (float(low or 0), float(high or 0))
            self.files[name] = cells
        return self.files[name]

    def cell(self, lookup, missing):
        """(fast, slow) of one path through a slice cell."""
        kind, bel, a, b, site = lookup
        # The table of the slice with LUT memories lists plain logic only where it differs.
        found = [entry for file in (('slicem', 'slicel') if site == 'SLICEM' else ('slicel',))
                 for (name, instance), entry in self.sdf(file).items()
                 if name == kind and (bel is None or instance.endswith('/' + bel))]
        for entry in found:
            if (a, b) in entry['paths']:
                return entry['paths'][(a, b)]
        # A path the table does not list (some carry inputs with some outputs): the slowest it has.
        missing.add(f'{kind} {a}->{b}')
        figures = [value for entry in found for value in entry['paths'].values()]
        return (min(f for f, _ in figures), max(s for _, s in figures)) if figures else (0.0, 0.0)

    def register(self, site, cell):
        """(setup by pin, hold by pin, (fast, slow) clock to output) of a slice register."""
        cells = self.sdf('slicem' if site == 'SLICEM' else 'slicel')
        setup, hold, out = {}, {}, (0.0, 0.0)
        for (name, _), entry in cells.items():
            if name == cell or name.startswith(cell + '_Q'):
                for (what, pin), (low, high) in entry['checks'].items():
                    if what in ('SETUP', 'RECOVERY'):
                        setup[pin] = max(low, high, setup.get(pin, high))
                    else:
                        hold[pin] = max(low, high, hold.get(pin, high))
                out = entry['paths'].get(('CLK', 'Q'), out)
        return setup, self.quick(hold, out), out

    @staticmethod
    def quick(hold, out):
        """The files give checks for the slow corner only. Hold is tested on the fast figures, so it is
        scaled like the cell's own clock-to-output delay between the two corners."""
        ratio = out[0] / out[1] if out[1] else 1.0
        return {pin: value * ratio for pin, value in hold.items()}

    def memory(self, cell):
        """(setup by pin, hold by pin, (fast, slow) clock to output) of a LUT used as RAM or shift register."""
        setup, hold, out = {}, {}, (0.0, 0.0)
        for (name, _), entry in self.sdf('slicem').items():
            if name in (cell, cell.replace('6', '5')):
                for (what, pin), pair in entry['checks'].items():
                    table, value = (setup, max(pair)) if what == 'SETUP' else (hold, max(pair))
                    table[pin] = max(value, table.get(pin, value))
                for (a, b), (fast, slow) in entry['paths'].items():
                    if a == 'CLK' and b.startswith('O'):
                        out = (min(fast, out[0] or fast), max(slow, out[1]))
        return setup, self.quick(hold, out), out

    def block(self, cell):
        """Slowest setup, slowest hold and slowest path of a block's whole table."""
        cells = self.sdf(BLOCK_FILES.get(cell, 'slicem'))
        if cell not in BLOCK_FILES:
            cells = {key: entry for key, entry in cells.items() if key[0].startswith('LUT_OR_MEM')}
        setup = max((v[1] for e in cells.values() for (what, _), v in e['checks'].items() if what == 'SETUP'), default=0.0)
        hold = max((v[0] for e in cells.values() for (what, _), v in e['checks'].items() if what == 'HOLD'), default=0.0)
        clocked = [v for e in cells.values() for (a, _), v in e['paths'].items() if 'CLK' in a]
        through = [v for e in cells.values() for (a, _), v in e['paths'].items() if 'CLK' not in a]
        def span(values):
            return (min((f for f, _ in values), default=0.0), max((s for _, s in values), default=0.0))
        return setup, hold, span(clocked), span(through)

    def tile(self, kind):
        if kind not in self.types:
            described = self.db.tile_type(kind)
            switches = {}
            for pip in described['pips'].values():
                figures = pip.get('src_to_dst') or {}
                delay = figures.get('delay') or ['0', '0', '0', '0']
                switches[(pip['src_wire'], pip['dst_wire'])] = (float(delay[0]), float(delay[3]), float(figures.get('res') or 0))
            pins = {}
            for site in described['sites']:
                for entry in site['site_pins'].values():
                    if entry and entry.get('wire') and entry.get('delay'):
                        pins[entry['wire']] = (float(entry['delay'][0]), float(entry['delay'][3]))
            wires = described['wires']
            capacitance = {name: float(value['cap']) for name, value in wires.items() if value} if isinstance(wires, dict) else {}
            self.types[kind] = (switches, pins, capacitance)
        return self.types[kind]


def clean(value):
    """The signal a pin expression names, or None for a constant or a mix of several."""
    if value is None:
        return None
    value = value.strip()
    while value.startswith(('(~', '~', '(')) and not re.search(r'[?&|^]', value):
        value = value[2:-1] if value.startswith('(~') else value[1:-1] if value.startswith('(') else value[1:]
        value = value.strip()
    value = value.lstrip('\\').strip()
    return value if re.fullmatch(r"[\w$]+(\[\d+\])?", value) and not value[0].isdigit() else None


def resolve(netlist, tables, key, cache):
    """(signal name, fast ns, slow ns, through a clock buffer) from the driver of a routed pin to the pin."""
    if key in cache:
        return cache[key]
    _, tile, wire = key
    kind_of = lambda name: netlist.db.grid[name]['type']
    fast, slow = tables.tile(kind_of(tile))[1].get(wire, (0.0, 0.0))
    node = netlist.node(tile, wire)
    first, passed, buffered = None, set(), False
    while True:
        while node not in passed:
            passed.add(node)
            found = netlist.step(node)
            if found is None:
                break
            following, at, target, source = found
            switches, _, capacitance = tables.tile(kind_of(at))
            low, high, resistance = switches.get((source, target), (0.0, 0.0, 0.0))
            load = sum(tables.tile(kind_of(t))[2].get(w, 0.0) for t, w in netlist.members[node])
            rc = resistance * load * 1e-6                 # ohm times femtofarad, in ns
            fast, slow, node = fast + low + rc, slow + high + rc, following
        first = first or node
        onward = None
        for at, name in netlist.members[node]:
            entry = netlist.pins_of(kind_of(at)).get(name)
            if entry and (entry[0], entry[4]) in THROUGH:
                pin, file, cell = THROUGH[(entry[0], entry[4])]
                if file:
                    buffered = True
                    figures = [e['paths'] for (c, _), e in tables.sdf(file).items() if c == cell]
                    low, high = next((p[k] for p in figures for k in p if k[1] == 'O' and k[0].startswith('I')), (0.0, 0.0))
                    fast, slow = fast + low, slow + high
                wire = netlist.pin_wire(at, entry[0], entry[1], entry[2], pin)
                low, high = tables.tile(kind_of(at))[1].get(wire, (0.0, 0.0))
                fast, slow, onward = fast + low, slow + high, netlist.node(at, wire)
                break
        if onward is None or onward in passed:
            break
        node = onward
    value = netlist.memo.get(first)
    if value is None:
        value = netlist.expression(first)
    cache[key] = (clean(value), fast, slow, buffered)
    return cache[key]


def data(netlist):
    """Everything `graph` needs, as plain lists: written beside the decoded design."""
    tables, cache, missing = Tables(netlist.db), {}, set()
    arcs, registers, pads, outputs, synthesisers, untimed = [], [], {}, {}, [], []

    def routed(source, target, low=0.0, high=0.0, what='route'):
        if isinstance(source, tuple):
            name, fast, slow, buffered = resolve(netlist, tables, source, cache)
            if name is None:
                return False
            arcs.append([name, target, round(fast + low, 4), round(slow + high, 4),
                         'clock route' if buffered and what == 'route' else what])
        elif clean(source):
            arcs.append([clean(source), target, round(low, 4), round(high, 4), what])
        else:
            return False
        return True

    for source, target, lookup, what in netlist.arcs:
        low, high = (0.0, 0.0)
        if lookup:
            low, high = tables.cell(lookup, missing)
        routed(source, target, low, high, what)
    for store in netlist.stores:
        name = store['name']
        clock = f'{name}.CLK'
        if not routed(store['clock'], clock):
            continue
        through = None
        if store['kind'] == 'register':
            setup, hold, out = tables.register(store['site'], store['cell'])
        elif store['kind'] == 'lut memory':
            by_pin, held, out = tables.memory(store['cell'])
            # write enable, the address on the D pins (with CX and BX above them), then data
            names = dict({'WE': 'WE', 'CE': 'WE', 'CX': 'WA7', 'BX': 'WA8'}, **{f'D{n}': f'WA{n}' for n in range(1, 7)})
            pins = {pin for pin, _ in store['inputs']}
            setup = {pin: by_pin.get(names.get(pin, 'DI1'), 0.0) for pin in pins}
            hold = {pin: held.get(names.get(pin, 'DI1'), 0.0) for pin in pins}
        else:
            worst_setup, worst_hold, out, through = tables.block(store['cell'])
            setup = hold = None
        inputs = []
        for index, (pin, source) in enumerate(store['inputs']):
            wire = f'{name}.{pin}' if isinstance(source, tuple) else clean(source)
            if wire is None or (isinstance(source, tuple) and not routed(source, wire)):
                continue
            if setup is None:
                inputs.append([wire, worst_setup, worst_hold])
            else:
                inputs.append([wire, setup.get(pin, 0.0), hold.get(pin, 0.0)])
        if store['kind'] == 'DSP without output register':
            # No register at the output: every input reaches every output through the block.
            for wire, _, _ in inputs:
                for target in store['outputs']:
                    arcs.append([wire, target, through[0], through[1], 'DSP'])
            untimed.append(f'{name}: timed as one path with the slowest figure of the DSP table')
            continue
        registers.append(dict(name=name, clock=clock, inputs=inputs, kind=store['kind'],
                              outputs=[[wire, out[0], out[1]] for wire in store['outputs']]))
    for port in set(netlist.inputs.values()):
        if clean(port):
            pads[clean(port)] = clean(port)
    for port, source in netlist.driven:
        if routed(source, port, what='pad'):
            outputs[port] = port
    for made in netlist.synthesisers:
        entry_wire = f"{made['tag']}_in"
        routed(made['input'], entry_wire)
        used = {arc[0] for arc in arcs}
        for wire, divide in made['outputs'].items():
            if wire not in used:
                continue
            port = made.get('ports', {}).get(wire, wire)
            pads.pop(port, None)
            phase, duty = made.get('phases', {}).get(wire, (0, 0.5))
            synthesisers.append(dict(kind=made['kind'].split('_')[0], at=made['at'], wire=wire, port=port, input=entry_wire,
                                     multiply=made['multiply'], divide=made['divide'] * divide, input_divide=made['divide'],
                                     vco_multiply=divide, phase_degrees=phase, duty=duty,
                                     limits=LIMITS.get(made['kind'], {})))
    return dict(arcs=arcs, registers=registers, pads=pads, outputs=outputs, synthesisers=synthesisers,
                grade='-1 (the timing files of the database)', untimed=untimed,
                figures_not_in_the_tables=sorted(missing))


def graph(timing, corner='delays', derate=1.0):
    slow = corner == 'delays'
    net = clocking.Graph()
    net.buffers = {'route', 'clock route', 'pad', 'slice'}
    for source, target, fast, high, what in timing['arcs']:
        net.arc(source, target, high if slow else fast, what)
    for register in timing['registers']:
        net.register(register['name'], register['clock'], [tuple(item) for item in register['inputs']],
                     [(wire, high if slow else fast) for wire, fast, high in register['outputs']], register['kind'])
    net.pads = dict(timing['pads'])
    net.outputs = dict(timing['outputs'])
    for synth in timing['synthesisers']:
        net.sources[synth['wire']] = synth['port']
    if derate != 1.0:
        clocking.scale(net, derate)
    return net


def analyse(folder, clocks, related=(), derate=1.0, phases=None):
    """Clock and timing report for the image that xray.build wrote into `folder`.

    `phases` maps clock names to {'phase_deg', 'duty'} as the case states them; PLL outputs take
    theirs from the image and are related to their input."""
    timing = json.loads((folder / 'xc7_timing.json').read_text())
    net = graph(timing, derate=derate)
    clocks, synthesisers, issues = clocking.synthesised(net, timing, clocks)
    waves, groups = clocking.phase_plan(synthesisers, phases)
    report = clocking.analyse(net, clocks, list(related) + groups, graph(timing, 'quick', derate), waves=waves)
    report['derate'] = derate
    report['issues'] = issues + report['issues']
    report['synthesisers'] = synthesisers
    report['speed_grade'] = timing['grade']
    report['untimed'] = timing['untimed']
    return report


WORD = re.compile(r"(?<![\w'.])[A-Za-z_]\w*")
DEFINED = re.compile(r'^(assign|wire) (\w+) = (.+);$', re.M)
STORED = re.compile(r"^reg (\[\d+:0\] )?(\w+) = ([^;]+);$", re.M)


def act_out(folder, clocks, derate=1.0):
    """Rewrite the decoded design so that register inputs which miss setup hold old data.

    For every late data or enable input of a flip-flop, the logic between its late launch
    registers and the input is written a second time, fed by what those registers held one
    clock edge earlier, and the flip-flop reads the copy. Launch registers with a path that
    fits keep their new value. Copies that see the same late registers are shared.
    Returns a summary; the file is changed in place."""
    timing = json.loads((folder / 'xc7_timing.json').read_text())
    file = folder / 'xc7_design.v'
    verilog = file.read_text()
    net = graph(timing, derate=derate)
    clocks, _, _ = clocking.synthesised(net, timing, clocks)
    points = clocking.late_points(net, clocks)
    defined = {name: (form, text) for form, name, text in DEFINED.findall(verilog)}
    stored = {name: (width, start) for width, name, start in STORED.findall(verilog)}
    reads = {name: [word for word in WORD.findall(text) if word != 'lut6'] for name, (_, text) in defined.items()}
    declared, added, shadows, variants, written, skipped, edits = [], [], {}, {}, set(), [], {}
    for point in points:
        name = point['register']
        which = point['pin'].rsplit('.', 1)[1] if point['pin'].startswith(name + '.') else 'DIN'
        line = re.search(rf'^always @\(posedge (\w+)(?:, posedge \w+)?\) ((?:if \(\w+\) {name} <= [^;]+; else )?)'
                         rf'if \((.+?)\) {name} <= (.+);$', verilog, re.M)
        if point['kind'] != 'register' or which not in ('DIN', 'CE') or not line:
            skipped.append(f"{name} {which}: only data and enable inputs of flip-flops are acted out")
            continue
        late = [source for source in point['sources'] if source in stored and f'{source}_clk' in defined]
        if len(late) != len(point['sources']):
            skipped.append(f"{name} {which}: launched by a block whose output is not a register here")
            continue
        for source in late:
            if source not in shadows:
                shadows[source] = f'{source}__before'
                width, start = stored[source]
                declared.append(f'reg {width}{source}__before = {start};')
                added.append(f'always @(posedge {source}_clk) {source}__before <= {source};')
        # the logic the input reads, as far as a late register is behind it
        text = line.group(4) if which == 'DIN' else line.group(3)
        behind, order, stack = {source: frozenset([source]) for source in late}, [], [(word, False) for word in WORD.findall(text)]
        while stack:
            word, done = stack.pop()
            if done:
                behind[word] = frozenset().union(*(behind.get(item, ()) for item in reads[word]))
                order.append(word)
            elif word not in behind and word in defined:
                behind[word] = frozenset()
                stack.append((word, True))
                stack.extend((item, False) for item in reads[word])
        rename = {source: shadows[source] for source in late}
        for word in order:
            if behind[word]:
                rename[word] = f'{word}__late{variants.setdefault(behind[word], len(variants))}'
        def renamed(text):
            return WORD.sub(lambda found: rename.get(found.group(0), found.group(0)), text)
        for word in order:
            if behind[word] and rename[word] not in written:
                written.add(rename[word])
                declared.append(f'wire {rename[word]};')
                added.append(f'assign {rename[word]} = {renamed(defined[word][1])};')
        edits.setdefault(name, {})[which] = renamed(text)
    for name, parts in edits.items():
        def fresh(line):
            enable = parts.get('CE', line.group(3))
            data = parts.get('DIN', line.group(4))
            return f'{line.group(0)[:line.start(2) - line.start(0)]}{line.group(2)}if ({enable}) {name} <= {data};'
        verilog = re.sub(rf'^always @\(posedge (\w+)(?:, posedge \w+)?\) ((?:if \(\w+\) {name} <= [^;]+; else )?)'
                         rf'if \((.+?)\) {name} <= (.+);$', fresh, verilog, count=1, flags=re.M)
    if edits:
        head = verilog.index('endfunction\n') + len('endfunction\n')
        end = verilog.rindex('\nendmodule')
        file.write_text(verilog[:head] + '// copies for inputs that miss setup\n' + '\n'.join(declared) + '\n' + verilog[head:end]
                        + '\n// inputs that miss setup read these copies, which lag one edge\n' + '\n'.join(added) + verilog[end:])
    return dict(derate=derate, inputs=sum(len(parts) for parts in edits.values()), registers=len(edits),
                launch_points=len(shadows), copied=len(written),
                worst_over_ns=max((point['over_ns'] for point in points), default=0.0), not_acted_out=skipped)
