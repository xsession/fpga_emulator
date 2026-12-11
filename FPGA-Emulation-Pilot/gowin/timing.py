"""Delay graph of a decoded Gowin image for clocking.analyse.

The netlist that gowin/apicula.py writes keeps every routing switch as its own assign, so
each one gets the delay of the wire class it drives, and every cell gets the arcs of the
delay tables in the chip database: the slowest figure of each entry for setup, the fastest
for hold. Fan-out is not weighed, as in nextpnr."""
import json
from collections import defaultdict
import re

import clocking

CLOCK_CLASSES = ('CENT_SPINE_PCLK', 'SPINE_TAP_PCLK', 'TAP_BRANCH_PCLK', 'BRANCH_PCLK', 'GCLK_BRANCH')
INSTANCE = re.compile(r'^(\w+) (?:#\((.*?)\) )?(\w+) \(\n(.*?)\n\);', re.M | re.S)
PORT = re.compile(r'\.(\w+)\((.*?)\)(?:,|$)', re.M)


def graph(verilog, timing, corner='delays', derate=1.0):
    delays, classes = timing[corner], timing['wire_class']
    body = verilog[verilog.index('module top('):]
    body = body[:body.index('\nendmodule')]
    alias = dict(re.findall(r'^`define (\w+) (\w+)$', body, re.M))
    def wire(name):
        name = name.strip().lstrip('`')
        while name in alias:
            name = alias[name]
        return name
    def wires(text):
        return [wire(name) for name in text.strip('{} ').split(',')]
    net = clocking.Graph()
    # A clock may pass any routing switch on its way; only a cell ends the trace.
    net.buffers = {'pad', 'route'} | {f'clock {kind}' for kind in CLOCK_CLASSES} | {f'route {kind}' for kind in classes.values()}
    wire_delay = dict(delays.get('wire', {}), **delays.get('glbsrc', {}))
    for target, source in re.findall(r'^assign (`?\w+) = (`?\w+);', body, re.M):
        if source in ('VCC', 'VSS'):
            continue
        # The netlist names a wire that spans tiles once, without the digit that counts the tiles passed.
        local = target.lstrip('`').split('_', 1)[1]
        kind = classes.get(local) or classes.get(local + '0', '')
        what = f'clock {kind}' if kind in CLOCK_CLASSES else f'route {kind}' if kind else 'route'
        # The tables have no entry for the switches into cell pins, carry and long wires;
        # they are taken as the shortest fabric switch (X0). Wires that are one net cost nothing.
        net.arc(wire(source), wire(target), wire_delay.get(kind, wire_delay['X0'] if kind else 0.0), what)
    lut, alu = delays['lut'], delays['alu']
    tables = {name: int(value, 16) for name, value in re.findall(r"^defparam (\w+)\.INIT = \d+'h(\w+);", body, re.M)}
    cells = INSTANCE.findall(body)
    # A LUT whose table is all zeros or all ones is a constant. The first cell of a carry chain
    # is written that way, and the carry of the chain before it does not pass.
    fixed = {}
    for kind, parameters, name, text in cells:
        if re.fullmatch(r'LUT\d', kind) and name in tables:
            full = (1 << (1 << int(kind[3]))) - 1
            if tables[name] & full in (0, full):
                fixed[wire(dict(PORT.findall(text))['F'])] = bool(tables[name] & full)
    for target, test, on, off in re.findall(r'^assign (\w+) = (\w+) \? (\w+) : (\w+);', body, re.M):
        chosen = fixed.get(wire(test))
        if chosen is not False:
            net.arc(wire(on), wire(target), alu['fci_fco'], 'carry')
        if chosen is not True:
            net.arc(wire(off), wire(target), 0.0, 'carry')
        if chosen is None:
            net.arc(wire(test), wire(target), 0.0, 'carry')
    for target, a, b in re.findall(r'^assign (\w+) = (\w+) \^ (\w+);', body, re.M):
        net.arc(wire(a), wire(target), 0.0, 'carry')
        net.arc(wire(b), wire(target), alu['fci_f0'], 'carry')
    dff, sram, bram, mult = delays['dff'], delays['sram'], delays['bram'], delays['mult']
    for kind, parameters, name, text in cells:
        ports = dict(PORT.findall(text))
        if re.fullmatch(r'LUT\d', kind):
            # An input the truth table does not depend on carries no path. The carry cells
            # are written with such tables and would otherwise close false loops.
            table, size = tables.get(name), 1 << int(kind[3])
            for index, (pin, arc) in enumerate((('I0', 'a_f'), ('I1', 'b_f'), ('I2', 'c_f'), ('I3', 'd_f'))):
                used = table is None or any((table >> at & 1) != (table >> (at ^ 1 << index) & 1) for at in range(size))
                if pin in ports and used:
                    net.arc(wire(ports[pin]), wire(ports['F']), lut[arc], 'lut')
        elif kind == 'GW_CARRY':
            for pin, to_sum, to_carry in (('I0', 'a_f', 'a0_fco'), ('I1', 'b_f', 'b0_fco'), ('I3', 'd_f', 'd0_fco'),
                                          ('CIN', 'fci_f0', 'fci_fco')):
                net.arc(wire(ports[pin]), wire(ports['SUM']), alu[to_sum], 'carry')
                net.arc(wire(ports[pin]), wire(ports['COUT']), alu[to_carry], 'carry')
        elif kind.startswith('MUX2'):
            for pin, arc in (('I0', 'fx_ofx1'), ('I1', 'fx_ofx1'), ('S0', 'm0_ofx0')):
                net.arc(wire(ports[pin]), wire(ports['O']), lut[arc], 'mux')
        elif kind == 'IBUF':
            net.arc(wire(ports['I']), wire(ports['O']), 0.0, 'pad')
        elif kind in ('OBUF', 'TBUF', 'IOBUF'):
            net.outputs[wire(ports['O' if kind != 'IOBUF' else 'IO'])] = name
            net.arc(wire(ports['I']), wire(ports['O' if kind != 'IOBUF' else 'IO']), 0.0, 'pad')
        elif kind.startswith('DFF') or kind.startswith('DL'):
            pins = [(wire(ports[pin]), dff['di_clksetpos'], dff['di_clkholdpos'])
                    for pin in ('D', 'CE', 'SET', 'RESET', 'PRESET', 'CLEAR') if pin in ports]
            net.register(name, wire(ports['CLK']), pins, [(wire(ports['Q']), dff['clk_qpos'])])
        elif kind.startswith('RAM16'):
            pins = [(item, sram['clk_di_set'], sram['clk_di_hold'])
                    for pin in ('DI', 'WAD', 'WRE') for item in wires(ports[pin])]
            outs = wires(ports['DO'])
            for index, item in enumerate(reversed(wires(ports['RAD']))):
                for out in outs:
                    net.arc(item, out, sram[f'rad{index}_do'], 'lut memory')
            net.register(name, wire(ports['CLK']), pins, [(out, sram['clk_do']) for out in outs], 'lut memory')
        elif kind == 'gw_bsram':
            for side in 'AB':
                low = side.lower()
                registered = f'.REG_{side}(1)' in parameters
                pins = []
                for pin, key in (('AD', 'ad'), ('DI', 'di'), ('CE', 'ce'), ('OCE', 'oce'), ('WRE', 'wre'),
                                 ('RESET', 'reset'), ('BLKSEL', 'blksel')):
                    setup = bram.get(f'clk{low}_{key}{low}_set', bram.get(f'clk_{key}_set', 0.0))
                    hold = bram.get(f'clk{low}_{key}{low}_hold', bram.get(f'clk_{key}_hold', 0.0))
                    pins += [(item, setup, hold) for item in wires(ports[pin + side]) if item != "1'b0"]
                out = bram[f'clk{low}_do{low}' + ('' if registered else '_bypass')]
                net.register(f'{name} port {side}', wire(ports['CLK' + side]), pins,
                             [(item, out) for item in wires(ports['DO' + side])], 'block RAM')
        elif kind == 'gw_mult':
            for pin, arc in (('A', 'mdia_mout'), ('B', 'mdib_mout'), ('ASIGN', 'asign_mout'), ('BSIGN', 'bsign_mout')):
                for item in wires(ports[pin]):
                    for out in wires(ports['DOUT']):
                        net.arc(item, out, mult[arc], 'multiplier')
    made = {synth['port'] for synth in timing.get('synthesisers', ())}
    for port, name in timing['inputs'].items():
        if port not in made:
            net.pads[port] = name
    for port, name in timing['outputs'].items():
        net.outputs[port] = name
    for synth in timing.get('synthesisers', ()):
        net.sources[synth['port']] = synth['port']
    if derate != 1.0:
        clocking.scale(net, derate)
    return net


def synthesised(net, timing, clocks):
    """Frequency of every PLL output from its input clock, with the checks a PLL needs to lock."""
    clocks, found, issues = dict(clocks), [], []
    for synth in timing.get('synthesisers', ()):
        root, _, _, reason = clocking.trace_clock(net, synth['input'])
        source = net.pads.get(root, root)
        entry = dict(kind=synth['kind'], at=synth['at'], port=synth['port'], input=source,
                     multiply=synth['multiply'], divide=synth['divide'])
        found.append(entry)
        if reason != 'pad' or source not in clocks:
            issues.append(f"PLL at {synth['at']}: its input {source} has no frequency, so neither has {synth['port']}")
            continue
        mhz = clocks[source] / 1e6
        out = mhz * synth['multiply'] / synth['divide']
        entry.update(input_mhz=round(mhz, 6), output_mhz=round(out, 6), vco_mhz=round(out * synth['vco_multiply'], 3))
        stated = clocks.get(synth['port'])
        if stated and abs(stated / 1e6 - out) > 1e-6 * out:
            issues.append(f"PLL at {synth['at']} makes {out:.6g} MHz on {synth['port']} but the case states "
                          f"{stated / 1e6:.6g} MHz")
        clocks.setdefault(synth['port'], out * 1e6)
        limits = synth.get('limits', {})
        for what, value in (('pfd', mhz / synth['divide']), ('vco', out * synth['vco_multiply']), ('clkout', out)):
            low, high = limits.get(what + '_min'), limits.get(what + '_max')
            if low is not None and not low <= value <= high:
                issues.append(f"PLL at {synth['at']}: {what} at {value:.6g} MHz is outside {low} to {high} MHz; "
                              'it may not lock')
    return clocks, found, issues


def analyse(folder, clocks, related=(), derate=1.0):
    """Clock and timing report for the image that apicula.build wrote into `folder`.

    `derate` multiplies the table delays: 1.0 is the slow corner, about 0.97 was one board on a desk."""
    timing = json.loads((folder / 'gowin_timing.json').read_text())
    verilog = (folder / 'gowin_design.v').read_text()
    net = graph(verilog, timing, derate=derate)
    clocks, synthesisers, issues = synthesised(net, timing, clocks)
    report = clocking.analyse(net, clocks, related, graph(verilog, timing, 'quick', derate))
    report['derate'] = derate
    report['issues'] = issues + report['issues']
    report['synthesisers'] = synthesisers
    report['speed_grade'] = timing['grade']
    return report


COPIED = re.compile(r'LUT\d|MUX2\w*|GW_CARRY')
OUTPUTS = ('F', 'O', 'SUM', 'COUT')


def act_out(folder, clocks, derate=1.0):
    """Rewrite the decoded design so that inputs which miss setup hold old data.

    For every failing register input the logic between its late launch points and the input
    is written a second time, fed by what those launch points showed one clock edge earlier,
    and the register reads the copy. A launch point with a path that fits keeps its new value,
    so the failure shows only when the long path matters for the result, as on a device.
    Returns a summary; the file is changed in place."""
    timing = json.loads((folder / 'gowin_timing.json').read_text())
    file = folder / 'gowin_design.v'
    verilog = file.read_text()
    net = graph(verilog, timing, derate=derate)
    clocks, _, _ = synthesised(net, timing, clocks)
    points = clocking.late_points(net, clocks)
    head = verilog.index('module top(')
    end = verilog.index('\nendmodule', head)
    body = verilog[head:end]
    alias = dict(re.findall(r'^`define (\w+) (\w+)$', body, re.M))
    def wire(name):
        name = name.strip().lstrip('`')
        while name in alias:
            name = alias[name]
        return name
    drivers, cells, initial = {}, {}, {}
    for match in re.finditer(r'^assign (`?\w+) = [^;]+;', body, re.M):
        drivers[wire(match.group(1))] = ('assign', None, match.group(0))
    tables = defaultdict(list)
    for match in re.finditer(r'^defparam (\w+)\.[^;]+;', body, re.M):
        tables[match.group(1)].append(match.group(0))
    for match in INSTANCE.finditer(body):
        kind, _, name, text = match.groups()
        ports = dict(PORT.findall(text))
        cells[name] = (kind, match)
        if COPIED.fullmatch(kind):
            for pin in OUTPUTS:
                if pin in ports:
                    drivers[wire(ports[pin])] = ('cell', name, match.group(0))
        elif kind.startswith('DFF') and 'Q' in ports:
            initial[wire(ports['Q'])] = int(kind[3:4] in ('S', 'P') or kind[3:5] in ('NS', 'NP'))
    added, declared, shadows, edits, skipped = [], [], {}, [], []
    variants, written = {}, set()
    for number, point in enumerate(points):
        kind, match = cells[point['register']]
        if not kind.startswith('DFF'):
            skipped.append(f"{point['register']}: only flip-flop inputs are acted out")
            continue
        edge = 'negedge' if kind.startswith('DFFN') else 'posedge'
        ports = dict(PORT.findall(match.group(4)))
        rename = {}
        for source in point['sources']:
            if source not in shadows:
                shadows[source] = f'{source}__before'
                declared.append(f"reg {source}__before = 1'b{initial.get(source, 0)};")
                added.append(f"always @({edge} {ports['CLK']}) {source}__before <= {source};")
            rename[source] = shadows[source]
        # A copy is the same for every input that sees the same late launch points behind the wire,
        # so it is written once and shared.
        behind = {source: frozenset([source]) for source in point['sources']}
        for item in point['wires']:
            behind[item] = frozenset().union(*(behind.get(source, ()) for source, _, _ in net.arcs.get(item, ())))
        tags = {item: f'__late{variants.setdefault(behind[item], len(variants))}' for item in point['wires']}
        chosen = [item for item in point['wires'] if item in drivers]
        left = [item for item in point['wires'] if item not in drivers]
        if left:
            skipped.append(f"{point['register']}: {len(left)} wires on the late path are driven by cells that are not copied, "
                           f'for example {left[0]}')
        rename.update((item, item + tags[item]) for item in chosen)
        def renamed(text):
            return re.sub(r'(?<![.\w`])`?(\w+)', lambda found: rename.get(wire(found.group(1)), found.group(0)), text)
        for item in chosen:
            what, name, text = drivers[item]
            tag = tags[item]
            if (name or item, tag) in written:
                continue
            written.add((name or item, tag))
            if what == 'assign':
                declared.append(f'wire {item}{tag};')
                added.append(renamed(text))
            else:
                outputs = [wire(value) for pin, value in PORT.findall(cells[name][1].group(4)) if pin in OUTPUTS]
                for output in outputs:
                    if rename.setdefault(output, output + tag) != output + tag:
                        raise ValueError(f'{name}: outputs with different late launch points')
                first, rest = text.split('\n', 1)
                declared.extend(f'wire {output}{tag};' for output in outputs)
                added.append(first.replace(f' {name} (', f' {name}{tag} (') + '\n' + renamed(rest)
                             + ''.join('\n' + line.replace(f'defparam {name}.', f'defparam {name}{tag}.') for line in tables[name]))
        pins = [pin for pin, value in ports.items() if pin not in ('CLK', 'Q') and wire(value) == point['pin']]
        edits.append((point['register'], pins, rename[point['pin']]))
    for name, pins, target in edits:
        text = cells[name][1].group(0)
        fresh = text
        for pin in pins:
            fresh = re.sub(rf'\.{pin}\([^)]*\)', f'.{pin}({target})', fresh)
        body = body.replace(text, fresh, 1)
        cells[name] = (cells[name][0], re.match(INSTANCE, fresh))
    if points:
        first = min(body.index('\nassign '), next(INSTANCE.finditer(body)).start() - 1)
        file.write_text(verilog[:head] + body[:first] + '\n// copies for inputs that miss setup\n' + '\n'.join(declared) + body[first:]
                        + '\n// inputs that miss setup read these copies, which lag one edge\n' + '\n'.join(added) + verilog[end:])
    return dict(derate=derate, inputs=len(edits), registers=len({name for name, _, _ in edits}),
                launch_points=len(shadows), copied=len(added) - len(shadows),
                worst_over_ns=max((point['over_ns'] for point in points), default=0.0), not_acted_out=skipped)
