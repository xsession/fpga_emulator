"""Clock and timing checks on a decoded design.

A frontend hands over a `Graph`: wires, delay arcs between them and the cells that keep
state. `analyse` then answers what a board would be sensitive to and a zero-delay run is not:

  clocks      where every register clock comes from (a pad, a clock synthesiser or plain
              logic), whether it travels on the clock network, and how far apart in time
              the registers of one clock see its edge
  setup       the longest path between two registers of each clock against the period
  hold        the shortest such path against the spread of the clock edge
  crossings   registers that sample a signal from another clock, and whether a second
              register follows before the value is used
  phases      for clocks with a fixed phase relation (the outputs of one PLL and its input,
              or clocks a case names as related): which launch and capture edges are closest
              over the common period, so that setup and hold are checked against those edges
              and not against a whole period; registers on the falling edge count with it
  loops       combinational feedback, which has no defined value in a real device either

All delays are the slow figures of the device tables; a real device at room temperature is
faster, so a reported setup failure means "not guaranteed", not "will fail".
`scale` moves the figures towards a given device and `late_points` says which inputs would
then still hold old data, so that a frontend can act the failure out.
"""
from collections import defaultdict, namedtuple
from fractions import Fraction
from math import gcd

Register = namedtuple('Register', 'name clock inputs outputs kind falling', defaults=(False,))
# inputs: [(wire, setup_ns, hold_ns)], outputs: [(wire, clock_to_out_ns)]


class Graph:
    def __init__(self):
        self.arcs = defaultdict(list)      # wire -> [(source wire, delay ns, what)]
        self.registers = []
        self.pads = {}                     # wire -> port name, for inputs
        self.outputs = {}                  # wire -> port name
        self.sources = {}                  # wire -> description, for clock synthesiser outputs
        self.buffers = set()               # 'what' values a clock may pass through
        self.launched = {}                 # register output wire -> register name

    def arc(self, source, target, delay, what):
        self.arcs[target].append((source, delay, what))

    def register(self, name, clock, inputs, outputs, kind='register', falling=False):
        self.registers.append(Register(name, clock, inputs, outputs, kind, falling))
        for wire, _ in outputs:
            self.launched[wire] = name


def prune(graph):
    """Drop registers nothing depends on. A decoded image keeps the spare register of every
    slice it touches, fed by whatever its unused LUT happens to read."""
    if not graph.outputs:
        return 0
    by_output = {wire: index for index, register in enumerate(graph.registers) for wire, _ in register.outputs}
    live, seen, stack = set(), set(), list(graph.outputs)
    while stack:
        wire = stack.pop()
        if wire in seen:
            continue
        seen.add(wire)
        stack.extend(source for source, _, _ in graph.arcs.get(wire, ()))
        index = by_output.get(wire)
        if index is not None and index not in live:
            live.add(index)
            stack.extend(item[0] for item in graph.registers[index].inputs)
            stack.append(graph.registers[index].clock)
    dropped = len(graph.registers) - len(live)
    graph.registers = [register for index, register in enumerate(graph.registers) if index in live]
    graph.launched = {wire: register.name for register in graph.registers for wire, _ in register.outputs}
    return dropped


def scale(graph, factor):
    """Multiply every delay: 1.0 is the slow corner of the tables, less is a faster device."""
    for wire, arcs in graph.arcs.items():
        graph.arcs[wire] = [(source, delay * factor, what) for source, delay, what in arcs]
    graph.registers = [register._replace(inputs=[(wire, setup * factor, hold * factor) for wire, setup, hold in register.inputs],
                                         outputs=[(wire, delay * factor) for wire, delay in register.outputs])
                       for register in graph.registers]


def late_points(graph, clocks):
    """Register inputs that miss setup, each with the reason in terms a zero-delay run can act out.

    A path longer than the period means the input still shows what it showed one edge earlier,
    as far as it depends on the launch points of such paths. For every failing input this gives
    those launch points (`sources`) and the wires between them and the input (`wires`, sources
    first). Launch points with a path that fits are not listed: the input sees their new value."""
    prune(graph)
    roots = [trace_clock(graph, register.clock) for register in graph.registers]
    def name_of(root):
        return graph.pads.get(root) or graph.sources.get(root) or graph.launched.get(root) or root
    start = {}
    for index, register in enumerate(graph.registers):
        if roots[index][3] != 'undriven':
            for wire, clock_to_out in register.outputs:
                start[wire] = (roots[index][0], roots[index][1] + clock_to_out)
    points = []
    for index, register in enumerate(graph.registers):
        root, delay, _, reason = roots[index]
        hz = clocks.get(name_of(root))
        if reason == 'undriven' or not hz:
            continue
        for pin, setup, _ in register.inputs:
            # the fan-in of the pin, launch points first
            order, state, stack = [], {pin: 1}, [(pin, iter(() if pin in start else graph.arcs.get(pin, ())))]
            while stack:
                wire, rest = stack[-1]
                for source, _, _ in rest:
                    if source not in state:
                        state[source] = 1
                        stack.append((source, iter(() if source in start else graph.arcs.get(source, ()))))
                        break
                else:
                    order.append(wire)
                    stack.pop()
            need = {pin: 0.0}
            for wire in reversed(order):
                if wire in start or wire not in need:
                    continue
                for source, step, _ in graph.arcs.get(wire, ()):
                    if need.get(source, -1.0) < need[wire] + step:
                        need[source] = need[wire] + step
            limit = 1e9 / hz + delay - setup
            sources = {wire for wire in order if wire in start and start[wire][0] == root
                       and start[wire][1] + need.get(wire, 0.0) > limit}
            if not sources:
                continue
            touched = set(sources)
            for wire in order:
                if wire not in start and any(source in touched for source, _, _ in graph.arcs.get(wire, ())):
                    touched.add(wire)
            points.append(dict(register=register.name, kind=register.kind, pin=pin, clock=register.clock,
                               sources=sorted(sources), wires=[wire for wire in order if wire in touched and wire not in sources],
                               over_ns=round(max(start[wire][1] + need[wire] for wire in sources) - limit, 3)))
    return points


def exact(value):
    """A float from a case or a decoder as an exact fraction (six decimals are kept)."""
    return Fraction(value).limit_denominator(10**6) if isinstance(value, float) else Fraction(value)


class Wave:
    """A clock in time: period and the offset of its first rising edge, in ns, and the high time.

    Offsets are relative: what matters is how the edges of related clocks fall against each other."""
    def __init__(self, hz, phase_degrees=0, duty=0.5, offset_ns=0):
        self.hz = exact(hz)
        self.period = Fraction(10**9) / self.hz
        self.rise = (exact(offset_ns) + exact(phase_degrees) / 360 * self.period) % self.period
        self.high = exact(duty) * self.period

    def edge(self, falling):
        return (self.rise + (self.high if falling else 0)) % self.period

    def __repr__(self):
        return f'Wave({float(self.hz):g} Hz, rise {float(self.rise):.4g} ns, high {float(self.high):.4g} ns)'


def common_period(a, b):
    """Least common multiple of two periods given as fractions."""
    den = a.denominator * b.denominator // gcd(a.denominator, b.denominator)
    x, y = int(a * den), int(b * den)
    return Fraction(x * y // gcd(x, y), den)


def edge_relation(launch, capture, launch_falling=False, capture_falling=False, limit=100000):
    """Setup and hold relationships, in ns, between the active edges of two clocks of fixed phase.

    setup: over the common period, the shortest time from a launch edge to the first capture edge
    after it (the same edge does not count). hold: the largest of (the capture edge before that
    one - launch) and (that capture edge - the next launch edge); a path must be longer than it.
    For one clock and one edge these are the period and 0. Returns None when the common period
    holds more than `limit` launch edges: then the two clocks drift, as unrelated clocks do."""
    span = common_period(launch.period, capture.period)
    count = span / launch.period
    if count > limit or span / capture.period > limit:
        return None
    first, start = capture.edge(capture_falling), launch.edge(launch_falling)
    setup, hold = None, None
    for k in range(int(count)):
        at = start + k * launch.period
        steps = (at - first) // capture.period + 1          # first capture edge strictly after `at`
        after = first + steps * capture.period
        gap = after - at
        if setup is None or gap < setup:
            setup = gap
        before = max(after - capture.period - at, after - (at + launch.period))
        if hold is None or before > hold:
            hold = before
    return dict(setup_ns=setup, hold_ns=hold, common_period_ns=span, launch_edges=int(count))


def phase_plan(synthesisers, stated=None):
    """Waves of the clocks a frontend found and the groups with a fixed phase relation.

    `stated` maps a clock name to {'phase_deg': ..., 'duty': ...} from the case (pads default to
    phase 0 and 50 %). A PLL output starts its phase from its input's first rising edge, so it
    is related to the other outputs of the same PLL (see below for its input)."""
    stated = stated or {}
    waves, groups, by_input = {}, [], defaultdict(list)
    for synth in synthesisers:
        if synth.get('output_mhz') is None:
            continue
        given = stated.get(synth['input'], {})
        by_input[synth['input']].append(synth)
        if synth['input'] not in waves and 'input_mhz' in synth:
            waves[synth['input']] = Wave(exact(synth['input_mhz']) * 10**6, given.get('phase_deg', 0), given.get('duty', 0.5))
    for source, made in by_input.items():
        start = waves[source].rise
        for synth in made:
            own = stated.get(synth['port'], {})
            waves[synth['port']] = Wave(exact(synth['output_mhz']) * 10**6, synth.get('phase_degrees', 0),
                                        synth.get('duty', own.get('duty', 0.5)), offset_ns=start)
        # The outputs of one PLL share its compensation, so their edges line up at the registers as
        # the settings say. Against the input that holds only as far as the feedback path matches
        # the clock tree, which the graph does not model: a crossing to or from the input stays a
        # crossing unless the case names the two as related.
        if len(made) > 1:
            groups.append(tuple(synth['port'] for synth in made))
    return waves, groups


def trace_clock(graph, wire):
    """Walk a clock pin back to its root. Returns (root, delay, kinds of arc passed, reason)."""
    delay, passed, seen = 0.0, [], set()
    while True:
        if wire in graph.pads or wire in graph.sources:
            return wire, delay, passed, 'pad' if wire in graph.pads else 'synthesiser'
        arcs = graph.arcs.get(wire, [])
        if not arcs:
            return wire, delay, passed, 'logic' if wire in graph.launched else 'undriven'
        if len(arcs) > 1 or arcs[0][2] not in graph.buffers or wire in seen:
            return wire, delay, passed, 'logic'
        seen.add(wire)
        source, step, what = arcs[0]
        delay += step
        passed.append(what)
        wire = source


def synthesised(net, timing, clocks):
    """Frequency of every PLL output from its input clock, with the checks a PLL needs to lock."""
    clocks, found, issues = dict(clocks), [], []
    for synth in timing.get('synthesisers', ()):
        root, _, _, reason = trace_clock(net, synth['input'])
        source = net.pads.get(root, root)
        entry = dict(kind=synth['kind'], at=synth['at'], port=synth['port'], input=source,
                     multiply=synth['multiply'], divide=synth['divide'],
                     phase_degrees=synth.get('phase_degrees', 0), duty=synth.get('duty', 0.5))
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
        checks = [('pfd', mhz / synth.get('input_divide', synth['divide'])), ('vco', out * synth['vco_multiply'])]
        checks += [('clkout', out)] if synth.get('check_clkout', True) else []
        for what, value in checks:
            low, high = limits.get(what + '_min'), limits.get(what + '_max')
            if low is not None and not low <= value <= high:
                issues.append(f"PLL at {synth['at']}: {what} at {value:.6g} MHz is outside {low} to {high} MHz; "
                              'it may not lock')
    return clocks, found, issues


def arrivals(graph, launches, longest=True):
    """Arrival time at every wire reachable from the launch points, per launch clock.

    `launches` maps a wire to {clock: time}. Returns (times, previous, loops) where
    times[wire][clock] is the latest (or earliest) arrival."""
    pick = max if longest else min
    fanout = defaultdict(list)
    for target, arcs in graph.arcs.items():
        for source, delay, what in arcs:
            fanout[source].append((target, delay))
    # Order the wires that the launch points reach, sources first.
    order, state, loops = [], {}, []
    for start in launches:
        if start in state:
            continue
        stack = [(start, iter(fanout.get(start, ())))]
        state[start] = 1
        while stack:
            wire, rest = stack[-1]
            for target, _ in rest:
                if state.get(target) == 1:
                    loops.append(target)
                elif target not in state:
                    state[target] = 1
                    stack.append((target, iter(fanout.get(target, ()))))
                    break
            else:
                state[wire] = 2
                order.append(wire)
                stack.pop()
    times, previous = defaultdict(dict), {}
    for wire, start in launches.items():
        times[wire].update(start)
    for wire in reversed(order):
        here = times.get(wire)
        if not here:
            continue
        for target, delay in fanout.get(wire, ()):
            there = times[target]
            for clock, time in here.items():
                value = time + delay
                if clock not in there or pick(there[clock], value) != there[clock]:
                    there[clock] = value
                    previous[target, clock] = wire
    return times, previous, sorted(set(loops))


def path(previous, wire, clock, limit=400):
    steps = [wire]
    while (steps[-1], clock) in previous and len(steps) < limit:
        steps.append(previous[steps[-1], clock])
    return steps[::-1]


def analyse(graph, clocks, related=(), quick=None, worst=5, waves=None):
    """`clocks` maps a root (port name or synthesiser output) to its frequency in Hz.

    `related` lists groups of clock names with a fixed phase relation; a crossing inside a
    group is timed, any other crossing is reported for its synchroniser. `quick` is the same
    design with the fastest delays; hold is checked on it. `waves` maps clock names to their
    `Wave` (phase and duty cycle); a clock without one starts at phase 0 with 50 %."""
    waves = dict(waves or {})
    prune(graph)
    if quick is not None:
        prune(quick)
    issues, roots = [], {}
    for index, register in enumerate(graph.registers):
        root, delay, passed, reason = trace_clock(graph, register.clock)
        roots[index] = (root, delay, passed, reason)
    def name_of(root):
        return graph.pads.get(root) or graph.sources.get(root) or graph.launched.get(root) or root
    domains = defaultdict(list)
    for index, (root, delay, passed, reason) in roots.items():
        if reason != 'undriven':
            domains[root].append(index)
    report = dict(clocks=[], setup=[], hold=[], crossings=[], loops=[], phases=[], issues=issues)
    period = {}
    for root, members in sorted(domains.items(), key=lambda item: -len(item[1])):
        reason = roots[members[0]][3]
        delays = [roots[index][1] for index in members]
        local = sum(1 for index in members if not any(what.startswith('clock') for what in roots[index][2]))
        name = name_of(root)
        hz = clocks.get(name)
        entry = dict(name=name, source=reason, registers=len(members), hz=hz,
                     insertion_ns=[round(min(delays), 3), round(max(delays), 3)],
                     skew_ns=round(max(delays) - min(delays), 3), off_clock_network=local)
        report['clocks'].append(entry)
        if hz:
            period[root] = 1e9 / hz
        else:
            issues.append(f'clock {name} ({len(members)} registers) has no frequency: its paths are not checked')
        if reason == 'logic':
            issues.append(f'clock {name} is made by logic ({len(members)} registers): its edge is late by the logic '
                          'delay and may glitch')
        if local and reason != 'logic':
            issues.append(f'clock {name} reaches {local} of {len(members)} registers over general routing')
    group_of = {}
    for number, group in enumerate(related):
        for name in group:
            group_of[name] = number
    def timed(a, b):
        return a == b or (name_of(a) in group_of and group_of.get(name_of(a)) == group_of.get(name_of(b)))

    def wave(root):
        name = name_of(root)
        if name not in waves and clocks.get(name):
            waves[name] = Wave(clocks[name])
        return waves.get(name)

    relations = {}
    def relation(launch, capture):
        """(setup, hold) relationship in ns of a launch (root, falling) and a capture (root, falling)."""
        key = (launch, capture)
        if key not in relations:
            a, b = wave(launch[0]), wave(capture[0])
            found = edge_relation(a, b, launch[1], capture[1]) if a and b else None
            relations[key] = found
            if found is not None and (launch[0] != capture[0] or launch[1] != capture[1]):
                report['phases'].append(dict(launch=label(launch), capture=label(capture),
                                             setup_relation_ns=round(float(found['setup_ns']), 4),
                                             hold_relation_ns=round(float(found['hold_ns']), 4),
                                             common_period_ns=round(float(found['common_period_ns']), 4),
                                             launch_edges=found['launch_edges']))
            elif found is None and a and b:
                issues.append(f'clocks {label(launch)} and {label(capture)} are related but do not repeat their phase '
                              'within 100000 edges: their paths are not timed')
        return relations[key]

    def label(key):
        return name_of(key[0]) + (' (falling)' if key[1] else '')

    launches, owner = {}, {}
    for index, register in enumerate(graph.registers):
        root, delay, _, reason = roots[index]
        if reason == 'undriven':
            continue
        for wire, clock_to_out in register.outputs:
            launches.setdefault(wire, {})[root, register.falling] = delay + clock_to_out
            owner[wire] = index
    late, late_from, loops = arrivals(graph, launches, True)
    quick = quick or graph
    quick_delay = [trace_clock(quick, register.clock)[1] for register in quick.registers]
    starts = {}
    for index, register in enumerate(quick.registers):
        if roots[index][3] != 'undriven':
            for wire, clock_to_out in register.outputs:
                starts.setdefault(wire, {})[roots[index][0], register.falling] = quick_delay[index] + clock_to_out
    early, early_from, _ = arrivals(quick, starts, False)
    report['loops'] = loops[:20]
    if loops:
        issues.append(f'{len(loops)} wires sit on combinational feedback, for example {loops[0]}')
    setups, holds, crossed = defaultdict(list), defaultdict(list), defaultdict(dict)
    for index, register in enumerate(graph.registers):
        root, delay, _, reason = roots[index]
        if reason == 'undriven':
            continue
        capture = (root, register.falling)
        for wire, setup, hold in register.inputs:
            for launch, time in late.get(wire, {}).items():
                if timed(launch[0], root):
                    setups[launch, capture].append((time + setup - delay, index, wire))
                else:
                    crossed[launch[0], root].setdefault(index, wire)
        for wire, setup, hold in quick.registers[index].inputs:
            for launch, time in early.get(wire, {}).items():
                if timed(launch[0], root):
                    holds[launch, capture].append((time - hold - quick_delay[index], index, wire))
    for (launch, capture), found in sorted(setups.items(), key=lambda item: (label(item[0][0]), label(item[0][1]))):
        found.sort(reverse=True)
        need, index, wire = found[0]
        edges = relation(launch, capture)
        limit = float(edges['setup_ns']) if edges else None
        steps = path(late_from, wire, launch)
        entry = dict(launch=label(launch), capture=label(capture), endpoints=len(found), longest_ns=round(need, 3),
                     fmax_mhz=round(1000 / need, 2) if need > 0 else None, to=graph.registers[index].name,
                     start=graph.registers[owner[steps[0]]].name if steps[0] in owner else steps[0], wires=len(steps))
        if limit:
            failing = [item for item in found if item[0] > limit]
            entry.update(period_ns=round(limit, 3), slack_ns=round(limit - need, 3), failing_endpoints=len(failing),
                         failing=sorted({graph.registers[item[1]].name for item in failing})[:worst])
            if failing:
                between = ('the period is' if launch == capture else
                           'the closest launch and capture edges are')
                issues.append(f'setup: {len(failing)} endpoints of {entry["launch"]} -> {entry["capture"]} need up to '
                              f'{need:.2f} ns but {between} {limit:.2f} ns')
        report['setup'].append(entry)
    for (launch, capture), found in sorted(holds.items(), key=lambda item: (label(item[0][0]), label(item[0][1]))):
        edges = relation(launch, capture)
        if edges is None and launch != capture:
            continue
        shift = float(edges['hold_ns']) if edges else 0.0
        found = sorted((margin - shift, index, wire) for margin, index, wire in found)
        margin, index, wire = found[0]
        failing = [item for item in found if item[0] < 0]
        report['hold'].append(dict(launch=label(launch), capture=label(capture), shortest_margin_ns=round(margin, 3),
                                   failing_endpoints=len(failing), to=graph.registers[index].name))
        if failing:
            issues.append(f'hold: {len(failing)} endpoints of {label(launch)} -> {label(capture)} can be overtaken '
                          f'by the clock edge (worst margin {margin:.2f} ns)')
    # A crossing is taken as synchronised when the first register feeds exactly one more
    # register of the same clock and nothing else.
    readers = defaultdict(set)
    for index, register in enumerate(graph.registers):
        for wire, _, _ in register.inputs:
            readers[wire].add(index)
    fanout = defaultdict(set)
    for target, arcs in graph.arcs.items():
        for source, _, _ in arcs:
            fanout[source].add(target)
    # Wires that lead nowhere (spare muxes of a slice, say) do not make a crossing unsafe.
    live, stack = set(), [wire for register in graph.registers for wire, _, _ in register.inputs] + list(graph.outputs)
    while stack:
        here = stack.pop()
        if here not in live:
            live.add(here)
            stack.extend(source for source, _, _ in graph.arcs.get(here, ()))
    def loads(wire):
        seen, stack, cells, combinational = {wire}, [wire], set(), False
        while stack:
            here = stack.pop()
            cells |= readers.get(here, set())
            for target in fanout.get(here, ()):
                # a wire with one source is a buffer or a LUT used as a wire; more sources mean logic
                if target not in live:
                    continue
                combinational = combinational or len({source for source, _, _ in graph.arcs[target]}) > 1
                if target not in seen:
                    seen.add(target)
                    stack.append(target)
        return cells, combinational
    for (launch, capture), found in sorted(crossed.items(), key=lambda item: name_of(item[0][0])):
        bare = []
        for index in found:
            register = graph.registers[index]
            cells, combinational = set(), False
            for wire, _ in register.outputs:
                more, logic = loads(wire)
                cells |= more
                combinational = combinational or logic
            if combinational or len(cells) != 1 or roots[next(iter(cells))][0] != capture:
                bare.append(register.name)
        report['crossings'].append(dict(launch=name_of(launch), capture=name_of(capture), registers=len(found),
                                        without_second_register=len(bare), examples=sorted(bare)[:worst]))
        if bare:
            issues.append(f'crossing {name_of(launch)} -> {name_of(capture)}: {len(bare)} of {len(found)} first registers '
                          'are read before a second register')
    return report
