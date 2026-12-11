"""The clocks the emulator drives into a case's `fpga_top`: frequency, phase and duty cycle each.

A case lists them in `clocks`, in the order of the model's clock index:

    "clocks": [
      {"port": "clk_a", "hz": 27000000},
      {"port": "clk_b", "pll": "pll_clkout", "from": "clk_a"},
      {"port": "clk_c", "pll": "pll_clkoutp", "from": "clk_a"},
      {"port": "clk_d", "hz": 12000000, "phase_deg": 90, "duty": 0.25}
    ]

`hz`, `phase_deg` (0 to 360, default 0) and `duty` (default 0.5) state a clock directly. A `pll`
entry takes the frequency, phase and duty cycle the decoded image gives to that PLL output port,
from the clock in `from` (stated `hz` too, if any, must agree). Older cases give `clock_hz`
[a, b] instead: ports clk_a and clk_b, phase 0, 50 %.

The waveform convention is ABI 1's: with phase 0 a clock is low for its first half period and
rises at (n + 1/2)/hz seconds. A phase moves the whole waveform later by phase/360 periods, a duty
cycle d makes it rise at (n + 1 - d)/hz. A PLL output rises together with its input's rising
edges, then moves by its own phase.
"""
from fractions import Fraction
import re

TURN = 360000                     # millidegrees per period: what the runtime takes
MAX_HZ = 500000000


def _exact(value):
    return Fraction(value).limit_denominator(10**6) if isinstance(value, float) else Fraction(value)


def decoded_ports(imported):
    """{port: dict(multiply, divide, phase_deg, duty)} of the PLL outputs a frontend made into ports."""
    found = {}
    for made in (imported or {}).get('clock_synthesisers', []):
        if 'port' in made:                                   # Gowin: one entry per output
            found[made['port']] = dict(multiply=made['multiply'], divide=made['divide'],
                                       phase_deg=made.get('phase_degrees', 0), duty=made.get('duty', 0.5))
            continue
        for name, port in made.get('ports', {}).items():     # 7 series: outputs of one PLL
            out = made['outputs'][name]
            found[port] = dict(multiply=made['multiply'], divide=made['divide'] * out['divide'],
                               phase_deg=out.get('phase_degrees', 0), duty=out.get('duty', 0.5))
    return found


def plan(manifest, imported=None):
    """The clocks of a case as dicts: port, hz, shift and high (millidegrees), and how each was found."""
    if 'clocks' in manifest:
        entries = manifest['clocks']
    else:
        hz_a, hz_b = manifest['clock_hz']
        entries = [dict(port='clk_a', hz=hz_a), dict(port='clk_b', hz=hz_b)]
    if not entries:
        raise ValueError('A case needs at least one clock')
    ports = decoded_ports(imported)
    done = {}
    for entry in entries:
        port = entry.get('port', '')
        if not re.fullmatch(r'[A-Za-z_]\w*', port) or port in done:
            raise ValueError(f'Clock port names must be distinct identifiers: {port!r}')
        if 'pll' in entry:
            made = ports.get(entry['pll'])
            source = done.get(entry.get('from'))
            if made is None:
                raise ValueError(f"{port}: the image has no PLL output port {entry['pll']} (it has {sorted(ports) or 'none'})")
            if source is None:
                raise ValueError(f"{port}: 'from' must name an earlier clock of the list")
            exact_hz = source['exact_hz'] * made['multiply'] / made['divide']
            hz = round(exact_hz)
            if 'hz' in entry and entry['hz'] != hz:
                raise ValueError(f"{port}: the image makes {float(exact_hz):.6f} Hz from {entry['from']}, the case states {entry['hz']}")
            # rising edges of the input, then the output's own phase
            period_in, period_out = 1 / source['exact_hz'], 1 / exact_hz
            first_in = source['rise']
            rise = (first_in + _exact(made['phase_deg']) / 360 * period_out) % period_out
            duty = _exact(made['duty'])
            how = f"{entry['pll']} = {entry['from']} x {made['multiply']}/{made['divide']}"
        else:
            hz = entry.get('hz')
            if not isinstance(hz, int):
                raise ValueError(f'{port}: give hz as a whole number, or pll and from')
            exact_hz = Fraction(hz)
            duty = _exact(entry.get('duty', 0.5))
            phase = _exact(entry.get('phase_deg', 0)) % 360
            rise = ((1 - duty) + phase / 360) / exact_hz % (1 / exact_hz) if hz else Fraction(0)
            how = 'stated'
        if not 0 <= hz <= MAX_HZ or (not done and not hz):
            raise ValueError(f'{port}: frequency {hz} Hz is outside 1 to {MAX_HZ} (only later clocks may be 0, unused)')
        if not 0 < duty < 1:
            raise ValueError(f'{port}: duty cycle must be between 0 and 1')
        # the runtime's units: shift = rise - (1 - duty) periods, in millidegrees of this clock
        if hz:
            shift = ((rise * hz - (1 - duty)) % 1) * TURN
        else:
            shift = Fraction(0)
        done[port] = dict(port=port, hz=hz, exact_hz=exact_hz, rise=rise, duty=duty,
                          shift=int(round(shift)) % TURN, high=int(round(duty * TURN)), how=how,
                          phase_deg=float(shift / 1000), rounded=hz != exact_hz)
    return list(done.values())


def header(clocks):
    """fpga_clocks.h for runtime/model.cpp: the clock count and which port each index drives."""
    cases = ''.join(f'    case {index}: dut.{clock["port"]} = level; break;\n' for index, clock in enumerate(clocks))
    return ('#pragma once\n// Written by run.py from the case clocks.\n'
            f'#define FPGA_CLOCKS {len(clocks)}\n'
            'static inline void fpga_set_clock(Vfpga_top& dut, unsigned index, uint8_t level)\n{\n'
            f'    switch (index) {{\n{cases}    default: break;\n    }}\n}}\n')


def spec(clocks):
    """The clock argument of FpgaPins.LoadClocks."""
    return ','.join(f'{c["hz"]}@{c["shift"]}/{c["high"]}' for c in clocks)


def _first_edge(c):
    """Index of the first edge after time 0, as the runtime counts (even rising, odd falling)."""
    j = -2
    while _at(c, j) <= 0:
        j += 1
    return j


def _at(c, j):
    m = j // 2
    return c['shift'] + (m + 1) * TURN if j % 2 else c['shift'] + (TURN - c['high']) + m * TURN


def rising_edges(c, ns):
    """Rising edges of clock `c` in [0, ns], computed apart from the runtime from the same waveform."""
    if not c['hz']:
        return 0
    limit = Fraction(ns * TURN * c['hz'], 10**9)          # edge times at or below this, in runtime units
    low = TURN - c['high']
    first = _first_edge(c)
    m_first = -((-first) // 2)                             # first even index >= first, halved
    m_last = (limit - c['shift'] - low) // TURN
    return max(0, int(m_last) - m_first + 1)


def edge_times(c, until_ns, falling=False):
    """Times in ns of the rising (or falling) edges of `c` in (0, until_ns], exact fractions."""
    if not c['hz']:
        return []
    out, j = [], _first_edge(c)
    if (j % 2 == 1) != falling:
        j += 1
    while True:
        t = Fraction(_at(c, j) * 10**9, TURN * c['hz'])
        if t > until_ns:
            return out
        out.append(t)
        j += 2
