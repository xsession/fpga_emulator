"""Import a Gowin configuration image through Project Apicula.

`gowin_unpack` turns the `.fs` image into structural Verilog on tile wire
names: LUTs, carry cells as their two lookup tables, flip-flops, LUT RAM and
pad buffers. This module wraps that netlist so the pads carry the names of the
pin constraint file. Block RAM, DSP, PLL, oscillator and pad logic come out of
the unpacker without their settings, so an image that uses one is refused.
"""
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess

FRONTEND = 'gowin-apicula'
BLOCKS = Path(__file__).with_name('gowin_blocks.v')
MODULE = 'gowin_design'
# part number -> (Apicula family, device in the pin table, package)
PARTS = {'GW2AR-LV18QN88C8/I7': ('GW2A-18C', 'GW2AR-18C', 'QFN88'),
         'GW1NR-LV9QN88PC6/I5': ('GW1N-9C', 'GW1NR-9C', 'QFN88P')}
HARD_BLOCKS = re.compile(r'^(DSP\w*|MULT\w*|PADD\w*|ALU54D|PLLVR|OSC\w*|IDDR\w*|ODDR\w*|OSER\w*|IDES\w*|'
                         r'IOLOGIC\w*|IVIDEO|OVIDEO|DLL\w*|DHCEN|CLKDIV\w*) ', re.M)
PINS = '''import json, os, sys
from apycula import chipdb
db = chipdb.load_chipdb(os.path.join(os.path.dirname(chipdb.__file__), sys.argv[1] + '.msgpack.xz'))
from apycula import bslib
repairs, unread = [], []
bitmap = chipdb.tile_bitmap(db, bslib.read_bitstream(sys.argv[4])[0])
for (row, col), tile in bitmap.items():
    for dest, sources in db[row, col].pips.items():
        used = {bit for bit in set().union(*sources.values()) if tile[bit[0]][bit[1]]}
        if not used or any(bits == used for bits in sources.values()):
            continue
        inside = sorted(((len(bits), source) for source, bits in sources.items() if bits and bits <= used), reverse=True)
        if not inside or len(inside) > 1 and inside[0][0] == inside[1][0]:
            unread.append(f'R{row + 1}C{col + 1}_{dest}')
        else:
            repairs.append([chipdb.wire2global(row + 1, col + 1, db, dest),
                            chipdb.wire2global(row + 1, col + 1, db, inside[0][1])])
from apycula import attrids, gowin_unpack
gowin_unpack._device = sys.argv[1]
# pins of the hard blocks sit in the tiles beside the block; the database joins them as nodes
joined = {}
for kind, members in db.nodes.values():
    if kind.startswith(('BSRAM', 'DSP', 'TILE_CLK')):
        wires = sorted((len(wire), f'R{row + 1}C{col + 1}_{wire}') for row, col, wire in members)
        joined.update({wire: wires[0][1] for _, wire in wires[1:]})
names = {number: name for name, number in attrids.bsram_attrids.items()}
values = {number: name for name, number in attrids.bsram_attrvals.items()}
content = bslib.read_bitstream(sys.argv[4])[0][db.height:]
order = db.rev_logicinfo('BSRAM_INIT')
# The settings of a block RAM are spread over its three tiles and one fuse can belong to
# several of them, so they are not read fuse by fuse: every setting the packer can write for
# a block with two ports is tried and the one that gives exactly the fuses in the image wins.
# A block with one port has the same fuses as one whose two ports are set alike.
import itertools
def ram_fuses(pairs, tables):
    wanted = set()
    for name, value in pairs:
        chipdb.add_attr_val(db, 'BSRAM', wanted, attrids.bsram_attrids[name], attrids.bsram_attrvals[value])
    return [chipdb.get_table_fuses(wanted, table) for table in tables]
def ram_settings():
    widths = ['1', '2', '4', '9', '16']
    selects = [[(f'CS{side}_{bit}', 'SET') for side, mask in (('A', a), ('B', b)) for bit in range(3) if not mask >> bit & 1]
               for a, b in sorted(itertools.product(range(8), range(8)), key=sum)]
    for select, reset, wide_a, wide_b, reg_a, reg_b, mode_a, mode_b in itertools.product(
            selects, (True, False), widths, widths, (None, 'OUTREG'), (None, 'OUTREG'), (None, 'WT', 'RBW'), (None, 'WT', 'RBW')):
        for bytes_a, bytes_b in itertools.product(('DISABLE', 'ENABLE') if wide_a == '16' else ('DISABLE',),
                                                  ('DISABLE', 'ENABLE') if wide_b == '16' else ('DISABLE',)):
            pairs = [('MODE', 'ENABLE'), ('GSR', 'DISABLE'), ('DPA_DATA_WIDTH', wide_a), ('DPB_DATA_WIDTH', wide_b),
                     ('DPA_BEHB', bytes_a), ('DPA_BELB', bytes_a), ('DPB_BEHB', bytes_b), ('DPB_BELB', bytes_b)] + select
            pairs += [('OUTREG_ASYNC', 'RESET')] if reset else []
            pairs += [(name, value) for name, value in (('DPA_REGMODE', reg_a), ('DPB_REGMODE', reg_b),
                                                        ('DPA_MODE', mode_a), ('DPB_MODE', mode_b)) if value]
            yield pairs
rams, odd_rams = [], []
for (row, col), tile in sorted(bitmap.items()):
    bel = db[row, col].bels.get('BSRAM')
    if not bel or any((row, at) not in bitmap for at in range(col, col + 3)):
        continue
    kinds = [db.shortval.get(db[row, at].ttyp, {}) for at in range(col, col + 3)]
    seen = [{(y, x) for name, table in kind.items() if name.startswith('BSRAM_') for fuses in table.values()
             for y, x in fuses if bitmap[row, col + index][y][x]} for index, kind in enumerate(kinds)]
    if not any(seen):
        continue
    tables = [kind.get('BSRAM_DP', {}) for kind in kinds]
    settings = next((dict(pairs) for pairs in ram_settings() if ram_fuses(pairs, tables) == seen), None)
    if settings is None:
        odd_rams.append(f'R{row + 1}C{col + 1}')
        continue
    words = [0] * 1024
    if content:
        top = sorted(db.simplio_rows).index(row) * 256
        left = sum(db[0, at].width for at in range(col))
        for word in range(1024):
            for bit in range(18):
                address = 16 * word + (7 if bit == 8 else 15 if bit == 17 else bit - (bit > 8))
                line = 255 - ({0x30: 0xc0, 0x20: 0x40, 0x10: 0x80, 0x00: 0x00}[address & 0x30] + (address >> 6 & 0x3f))
                if top + line < len(content) and content[top + line][left + order[bit * 4 + (address >> 12)][0] - 1]:
                    words[word] |= 1 << bit
    pins = {}
    for port, wire in bel.portmap.items():
        wire = chipdb.wire2global(row + 1, col + 1, db, wire)
        pins[port] = joined.get(wire, wire)
    rams.append(dict(at=f'R{row + 1}C{col + 1}', settings=settings, pins=pins, words=words))
# A DSP macro is nine tiles wide and holds two halves, each with four 9 x 9 multiplier slots.
# The fuses only say which registers and shifts are bypassed, so the cells are found by
# writing down the fuses the packer sets for each plain multiplier and matching them.
import itertools, types
from apycula import gowin_pack
class Plain:
    get_dsp_ce_clk_reset = gowin_pack.Device.get_dsp_ce_clk_reset
plain = types.SimpleNamespace(cell=types.SimpleNamespace(parms={}, attrs={'NET_ASEL': 'GND', 'NET_BSEL': 'GND'}))
def slot(index):
    return {(attrids.dsp_attrids[item.attr], attrids.dsp_attrvals[item.val] if isinstance(item.val, str) else item.val)
            for item in gowin_pack.Device.set_mult9x9_attrvals(Plain(), plain, gowin_pack.DspIndices(0, index))}
shapes = [('MULT18X18', index, {2 * index, 2 * index + 1}, slot(2 * index) | slot(2 * index + 1)) for index in (0, 1)]
shapes += [('MULT9X9', index, {index}, slot(index) | {(attrids.dsp_attrids['M9MODE_EN'], attrids.dsp_attrvals['ENABLE'])})
           for index in range(4)]
multipliers, dsp = [], []
for (row, col), tile in sorted(bitmap.items()):
    if 'DSP' not in db[row, col].bels:
        continue
    for half in '01':
        found = set()
        for at in range(col, col + 9):
            fuses = db.shortval.get(db[row, at].ttyp, {}).get(f'DSP{half}')
            if fuses and (row, at) in bitmap:
                found |= {(attrids.dsp_attrids.get(key, key), value) for key, value in gowin_unpack.parse_attrvals(
                    bitmap[row, at], db.rev_logicinfo('DSP'), fuses, attrids.dsp_attrids, 'DSP').items()}
        if not found:
            continue
        fits = [group for size in (1, 2, 3, 4) for group in itertools.combinations(shapes, size)
                if set().union(*(shape[3] for shape in group)) == found
                and sum(len(shape[2]) for shape in group) == len(set().union(*(shape[2] for shape in group)))]
        if len(fits) != 1:
            dsp.append(f'R{row + 1}C{col + 1} half {half}')
            continue
        for kind, index, _, _ in fits[0]:
            pins = {}
            for port, wire in db[row, col].bels[f'{kind}{half}{index}'].portmap.items():
                wire = chipdb.wire2global(row + 1, col + 1, db, wire)
                pins[port] = joined.get(wire, wire)
            multipliers.append(dict(at=f'R{row + 1}C{col + 1}_{kind}{half}{index}', width=18 if kind == 'MULT18X18' else 9, pins=pins))
spines = {name: sorted(f'R{row + 1}C{col + 1}_{wire}' for row, col, wire in node[1])
          for name, node in db.nodes.items() if name.startswith('SPINE')}
segments = [[key[1], key[2], seg['min_x'], seg['max_x'], seg['min_y'], seg['max_y'], seg['top_row'],
             seg['top_wire'], seg['bottom_row'], seg['bottom_wire']] for key, seg in db.segments.items()]
# The unpacker writes a PLL of this family without pins or dividers. Its settings sit in the
# three tiles beside the block; its pins are nodes that end on ordinary wires there.
from apycula import gowin_pll
pll_names = {number: name for name, number in attrids.pll_attrids.items()}
pll_values = {number: name for name, number in attrids.pll_attrvals.items()}
pll_wires = {}
for kind, members in db.nodes.values():
    for member in members:
        if isinstance(member[2], str) and member[2].startswith('rPLL'):
            pll_wires[member] = [other for other in members if other != member and other[0] == member[0]
                                 and abs(other[1] - member[1]) <= 3]
pll_codes = {code: key for key, code in db.logicinfo['PLL'].items()}
def exact_pll_values(row, ats, names):
    # The unpacker takes the first value whose fuses are all set, which for PHASE, DUTY and SDIV
    # is often a wrong one (their fuse sets overlap). The value is the one whose own fuses are
    # exactly the fuses of that setting that are set; a setting with none set is 0.
    found = {}
    for name in names:
        per, observed = {}, set()
        for at in ats:
            fuses = db.shortval.get(db[row, at].ttyp, {}).get('PLL')
            if not fuses or (row, at) not in bitmap:
                continue
            tile = bitmap[row, at]
            for key, bits in fuses.items():
                codes = [k for k in key if k]
                if len(codes) != 1 or codes[0] < 0 or pll_codes.get(codes[0], (None,))[0] != attrids.pll_attrids[name]:
                    continue
                value = pll_codes[codes[0]][1]
                entry = per.setdefault(value, [set(), True])
                for r, c in bits:
                    entry[0].add((at, r, c))
                    entry[1] = entry[1] and tile[r][c] == 1
                    if tile[r][c] == 1:
                        observed.add((at, r, c))
        exact = [value for value, (bits, on) in per.items() if on and bits == observed]
        if not observed:
            found[name] = 0
        elif len(exact) == 1:
            found[name] = exact[0]
    return found
plls = []
for row in range(db.rows):
    for col in range(db.cols):
        bel = db[row, col].bels.get('RPLLA')
        if not bel:
            continue
        found = {}
        for at in (range(col + 1, col + 4) if col < db.cols // 2 else range(col - 3, col)):
            fuses = db.shortval.get(db[row, at].ttyp, {}).get('PLL')
            if fuses and (row, at) in bitmap:
                found.update(gowin_unpack.parse_attrvals(bitmap[row, at], db.rev_logicinfo('PLL'), fuses, attrids.pll_attrids, 'PLL'))
        if 'INSEL' not in found:
            continue
        settings = {pll_names.get(key, str(key)): value for key, value in found.items()}
        ats = list(range(col + 1, col + 4) if col < db.cols // 2 else range(col - 3, col))
        settings.update(exact_pll_values(row, ats, ('PHASE', 'DUTY', 'SDIV')))
        for key in ('INSEL', 'FBSEL', 'CLKOUTDIVSEL', 'CLKOUTDIV3SEL'):
            settings[key] = pll_values.get(settings.get(key), str(settings.get(key)))
        wires = {}
        for port, name in bel.portmap.items():
            ends = pll_wires.get((row, col, name), [])
            if ends:
                wires[port] = f'R{ends[0][0] + 1}C{ends[0][1] + 1}_{ends[0][2]}'
        limits = gowin_pll.DEVICE_LIMITS.get(sys.argv[2].replace('C', '') + ' ' + sys.argv[5].replace('_LV', ''), {})
        plls.append(dict(at=f'R{row + 1}C{col + 1}', settings=settings, wires=wires,
                         limits={key: value for key, value in limits.items() if key[-3:] in ('min', 'max')}))
# delay tables of the speed grade: the slowest of the four figures of each entry, in ns
grade = sys.argv[5] if sys.argv[5] in db.timing else sorted(db.timing)[0]
delays = {group: {name: max(value) for name, value in table.items() if isinstance(value, list)}
          for group, table in db.timing[grade].items()}
quick = {group: {name: min(value) for name, value in table.items() if isinstance(value, list)}
         for group, table in db.timing[grade].items()}
print(json.dumps(dict(grade=grade, delays=delays, quick=quick, plls=plls, wire_class=dict(db.wire_delay), rows=db.rows, cols=db.cols, spines=spines, segments=segments, repairs=repairs, unread=unread, dsp=dsp, rams=rams, odd_rams=odd_rams, multipliers=multipliers,
                      pins={pin: pad[0] for pin, pad in db.pinout[sys.argv[2]][sys.argv[3]].items()})))
'''
# A named carry mode holds while the third LUT input is high, which is how the packer ties it.
CARRY = '''module GW_CARRY (SUM, COUT, I0, I1, I2, I3, CIN);
parameter ALU_MODE = 0;
input I0, I1, I2, I3, CIN;
output SUM, COUT;
wire sum, carry;
ALU #(.ALU_MODE(ALU_MODE)) core (.SUM(sum), .COUT(carry), .I0(I0), .I1(I1), .I3(I3), .CIN(CIN));
assign SUM = I2 ? sum : 1'bx;
assign COUT = I2 ? carry : 1'bx;
endmodule
'''


def tool(name):
    path = shutil.which(name)
    if not path:
        raise ValueError(f'Could not locate {name} from Project Apicula (OSS CAD Suite)')
    return path


def run(command, **kwargs):
    result = subprocess.run(command, capture_output=True, text=True, timeout=600, **kwargs)
    if result.returncode:
        raise ValueError(f'{Path(command[0]).name} failed: {result.stderr.strip()[-300:]}')
    return result.stdout


def read_constraints(path):
    """Port name -> package pin from the IO_LOC lines of a Gowin .cst file."""
    return {name: pin for name, pin in re.findall(r'^\s*IO_LOC\s+"([^"]+)"\s+(\w+)\s*;', Path(path).read_text(), re.M)}


def pad_wire(pad, rows, cols):
    """IOL7A -> R7C1 and its A or B half."""
    side, index, half = re.fullmatch(r'IO([LRTB])(\d+)([A-J])', pad).groups()
    index = int(index)
    row, col = dict(L=(index, 1), R=(index, cols), T=(1, index), B=(rows, index))[side]
    return f'R{row}C{col}', half


def clock_taps(verilog, spines):
    """Name the spine a clock tap really reads.

    The four spines a tap can take share one fuse pattern, so the unpacker names
    the last of them. Only one of the four passes a given column: the one the
    chip database lists there. The tap is then joined to whatever drives that spine."""
    alias = dict(re.findall(r'^`define (\w+) (\w+)$', verilog, re.M))
    resolve = lambda name: alias.get(name[1:], name[1:]) if name[0] == '`' else name
    driven = {resolve(name) for name in re.findall(r'^assign (`?\w+) =', verilog, re.M)}
    here = {}
    for members in spines.values():
        for wire in members:
            here[wire] = members

    def fix(match):
        tile, branch, source = match[2], int(match[3]), match[4]
        options = [f'{tile}_SPINE{index}' for index in range(32) if index % 8 // 4 == branch
                   and f'{tile}_SPINE{index}' in here]
        if len(options) != 1:
            raise ValueError(f'Clock tap {tile}_GT{branch}0 reads {source}: {len(options)} spines pass this tile')
        roots = [wire for wire in here[options[0]] if wire in driven]
        if len(roots) > 1:
            raise ValueError(f'Clock spine at {tile} has several drivers')
        root = roots[0] if roots else "1'b0"
        return f'assign {match[1]} = {root};'

    return re.sub(r'^assign (`?(R\d+C\d+)_GT([01])0) = `?(\w+);', fix, verilog, flags=re.M)


def long_wires(verilog, segments):
    """Join the long wires, which the unpacker leaves in pieces.

    A segment is a vertical wire in one column, entered at its top or bottom row.
    Every row can tap it onto a horizontal branch that serves a few columns
    around it. The unpacker writes the entry and the tap, but not the wire between
    them nor the branch, so both are added here from the segment table."""
    driven = set(re.findall(r'^assign (\w+) =', verilog, re.M))
    named = set(re.findall(r'\bR\d+C\d+_LB\d1\b', verilog))
    extra = []
    for column, index, min_x, max_x, min_y, max_y, top_row, top_wire, bottom_row, bottom_wire in segments:
        entries = [wire for wire in (f'R{top_row + 1}C{column + 1}_{top_wire}',
                                     f'R{bottom_row + 1}C{column + 1}_{bottom_wire}') if wire in driven]
        if len(entries) > 1:
            raise ValueError(f'Long wire {index} in column {column + 1} is entered at both ends')
        half = index // 4
        for row in range(min_y, max_y + 1):
            tap, branch = f'R{row + 1}C{column + 1}_LT0{(1, 4)[half]}', f'R{row + 1}C{column + 1}_LBO{half}'
            if branch not in driven:
                continue
            source = entries[0] if entries else "1'b0"
            extra.append(f'assign {tap} = {source};')
            extra += [f'assign R{row + 1}C{at + 1}_LB{index}1 = {branch};' for at in range(min_x, max_x + 1)
                      if f'R{row + 1}C{at + 1}_LB{index}1' in named]
    end = verilog.rindex('endmodule')
    return verilog[:end] + '\n'.join(extra) + '\n' + verilog[end:]


RAM_WIDTHS = {None: 18, '16': 18, '9': 9, '4': 4, '2': 2, '1': 1}
RAM_SETTINGS = re.compile(r'CS[AB]_[012]|GSR|MODE|OUTREG_ASYNC|DP[AB]_(DATA_WIDTH|BEHB|BELB|MODE|REGMODE)')


def block_rams(verilog, rams):
    """Replace the unpacker's block RAM, which has no settings, no content and loose pins.

    Settings and content come from the image; the pins that sit in the two tiles beside
    the block are taken from the database. The block is the physical one with two ports."""
    verilog = re.sub(r'^BSRAM \w+ \(\n.*?\n\);\n', '', verilog, flags=re.M | re.S)
    made, open_pins = [], 0
    for ram in rams:
        settings, pins = ram['settings'], ram['pins']
        odd = sorted(key for key in settings if not RAM_SETTINGS.fullmatch(key))
        if odd or any(settings.get(f'DP{port}_DATA_WIDTH') not in RAM_WIDTHS for port in 'AB'):
            raise ValueError(f"Unsupported block RAM setting at {ram['at']}: {', '.join(odd) or 'data width'}")
        ports = [(f'{name}{side}', count, name == 'DO') for side in 'AB' for name, count in (
            ('CLK', 0), ('CE', 0), ('OCE', 0), ('RESET', 0), ('WRE', 0), ('BLKSEL', 3), ('AD', 14), ('DI', 18), ('DO', 18))]
        lines, count = connections(verilog, pins, ports)
        open_pins += count
        content = ''.join(f'{word:05x}' for word in reversed(ram['words']))
        flags = {f'{name}_{side}': value for side in 'AB' for name, value in (
            ('WIDTH', RAM_WIDTHS[settings.get(f'DP{side}_DATA_WIDTH')]),
            ('REG', int(settings.get(f'DP{side}_REGMODE') == 'OUTREG')),
            ('MODE', {'WT': 1, 'RBW': 2}.get(settings.get(f'DP{side}_MODE'), 0)),
            ('BYTES', "2'b{}{}".format(*(int(settings.get(f'DP{side}_BE{half}B') == 'ENABLE') for half in 'HL'))),
            ('CS', "3'b" + ''.join(str(int(settings.get(f'CS{side}_{bit}') != 'SET')) for bit in (2, 1, 0))))}
        flags.update(ASYNC_RESET=int(settings.get('OUTREG_ASYNC') == 'RESET'), INIT=f"20480'h{content}")
        made.append('gw_bsram #({}) {}_BSRAM (\n{}\n);\n'.format(
            ', '.join(f'.{name}({value})' for name, value in flags.items()), ram['at'], ',\n'.join(lines)))
    end = verilog.rindex('endmodule')
    return verilog[:end] + ''.join(made) + verilog[end:], open_pins


def connections(verilog, pins, ports):
    """Port lines for a hard block. An input that nothing drives reads low and is counted."""
    driven = set(re.findall(r'^assign (\w+) =', verilog, re.M))
    macros = set(re.findall(r'^`define (\w+) ', verilog, re.M))
    lines, left_open = [], 0
    for port, count, output in ports:
        wires = []
        for index in range(count) if count else [None]:
            wire = pins[port if index is None else f'{port}{index}']
            if output or wire in driven or wire in macros:
                wires.append(('`' if wire in macros else '') + wire)
            else:
                wires.append("1'b0")
                left_open += 1
        lines.append(f'.{port}({wires[0]})' if not count else f'.{port}({{{", ".join(reversed(wires))}}})')
    return lines, left_open


def multipliers(verilog, cells):
    """Add the plain multipliers found in the DSP fuses."""
    made, left_open = [], 0
    for cell in cells:
        width = cell['width']
        lines, count = connections(verilog, cell['pins'], [('A', width, False), ('B', width, False), ('ASIGN', 0, False),
                                                           ('BSIGN', 0, False), ('DOUT', 2 * width, True)])
        left_open += count
        made.append('gw_mult #(.WIDTH({})) {} (\n{}\n);\n'.format(width, cell['at'], ',\n'.join(lines)))
    end = verilog.rindex('endmodule')
    return verilog[:end] + ''.join(made) + verilog[end:], left_open


PLL_SETTINGS = {'IDIVSEL': 'input divider set by pins', 'FDIVSEL': 'feedback divider set by pins',
                'ODIVSEL': 'output divider set by pins', 'DPSEL': 'phase and duty set by pins',
                'BYPCK': 'CLKOUT bypass', 'BYPCKPS': 'CLKOUTP bypass', 'BYPCKDIV': 'CLKOUTD bypass'}


def clock_synthesisers(verilog, plls):
    """Give every PLL output its own clock port and a lock that follows the input clock.

    The emulator steps the design on the edges of the clocks it is given, so the PLL output
    becomes an input of the design and the case states its frequency; the report carries the
    ratio so that the two can be compared. Fixed dividers only. CLKOUT keeps the input's phase;
    CLKOUTP is CLKOUT moved by PHASE sixteenths of a period with the high time the DUTY fuses give
    (the packer stores PHASE + DUTYDA_SEL there, modulo 16); CLKOUTD divides CLKOUT or CLKOUTP by
    SDIV and CLKOUTD3 by 3, each with a 50 % duty cycle. Every output in use is a port of its own."""
    verilog = re.sub(r'^rPLL \w+ \(\n(?:[^;]*?\n)?\);\n(?:defparam \w+\.\w+ = [^;]*;\n)*', '', verilog, flags=re.M)
    found, ports, body = [], [], []
    alias = dict(re.findall(r'^`define (\w+) (\w+)$', verilog, re.M))
    # An output counts as used when the clock network takes it. The tile's own switches name
    # every output whether or not anything listens, so they say nothing.
    read = {alias[name] for name in re.findall(r'= `(\w+PLL\dCLK\d);', verilog) if name in alias}
    for number, pll in enumerate(plls):
        settings, wires = pll['settings'], pll['wires']
        odd = [text for key, text in PLL_SETTINGS.items() if key in settings]
        odd += [f'feedback {settings["FBSEL"]}'] if settings.get('FBSEL') != 'CLKFB3' else []
        if odd:
            raise ValueError(f"Unresolved active resources: PLL at {pll['at']} with {', '.join(odd)}")
        port = 'pll_clkout' if len(plls) == 1 else f'pll{number}_clkout'
        lines, _ = connections(verilog, wires, [('CLKIN', 0, False), ('RESET', 0, False), ('RESET_P', 0, False),
                                                ('LOCK', 0, True)])
        fdiv, idiv, odiv = settings.get('FDIV', 1), settings.get('IDIV', 1), settings.get('ODIV', 8)
        shift = int(settings.get('PHASE', 0)) % 16
        high = (int(settings.get('DUTY', shift + 8)) - shift) % 16 or 8
        sdiv = int(settings.get('SDIV', 2)) or 2
        from_p = {key: settings.get(key) == 'CLKOUTPS' for key in ('CLKOUTDIVSEL', 'CLKOUTDIV3SEL')}
        # output: (port suffix, divider after CLKOUT, phase in degrees of CLKOUT, duty)
        outputs = {'CLKOUT': ('', 1, 0.0, 0.5), 'CLKOUTP': ('p', 1, 22.5 * shift, high / 16)}
        outputs['CLKOUTD'] = ('d', sdiv, 22.5 * shift if from_p['CLKOUTDIVSEL'] else 0.0, 0.5)
        outputs['CLKOUTD3'] = ('d3', 3, 22.5 * shift if from_p['CLKOUTDIV3SEL'] else 0.0, 0.5)
        used = ['CLKOUT'] + [name for name in ('CLKOUTP', 'CLKOUTD', 'CLKOUTD3') if wires.get(name) in read]
        body.append(f"gw_pll_lock {pll['at']}_PLL_LOCK (\n" + ',\n'.join(lines) + '\n);\n')
        for name in used:
            suffix, divider, degrees, duty = outputs[name]
            out = port + suffix
            body.append(f"assign {wires[name]} = {out};\n")
            ports.append(out)
            found.append(dict(kind='rPLL', at=pll['at'], port=out, output_of=name, multiply=fdiv, divide=idiv * divider,
                              input_divide=idiv, vco_multiply=odiv * divider, input=wires['CLKIN'], output=wires[name],
                              phase_degrees=round(degrees / divider, 6), duty=duty, check_clkout=divider == 1,
                              limits=pll['limits']))
    if ports:
        verilog = verilog.replace('module top(', 'module top(' + ', '.join(ports) + ', ', 1)
        start = verilog.index('\n', verilog.index('module top(')) + 1
        verilog = verilog[:start] + ''.join(f'input {port};\n' for port in ports) + verilog[start:]
        end = verilog.rindex('endmodule')
        verilog = verilog[:end] + ''.join(body) + verilog[end:]
    return verilog, found


def escaped(name):
    return name if re.fullmatch(r'[A-Za-z_]\w*', name) else f'\\{name} '


def build(image, constraints, output, part):
    if part not in PARTS:
        raise ValueError(f'No Gowin pin table entry for {part}')
    family, device, package = PARTS[part]
    raw = image.read_bytes()
    if image.suffix == '.gz':
        raw = gzip.decompress(raw)
        image = output / image.stem
        image.write_bytes(raw)
    netlist = output / 'gowin_unpacked.v'
    run([tool('gowin_unpack'), '-d', family, '-o', str(netlist), str(image)])
    verilog = netlist.read_text()
    grade = re.search(r'(C\d/I\d|A\d|ES)$', part)
    grade = (grade[1] if grade else '') + ('_LV' if 'LV' in part.split('-')[1] else '')
    table = json.loads(run([tool('tabbypy3'), '-c', PINS, family, device, package, str(image), grade]).strip().splitlines()[-1])
    blocks = sorted(set(HARD_BLOCKS.findall(verilog)))
    # The unpacker writes nothing for a DSP block. Plain multipliers are rebuilt from the fuses below;
    # any other use (registers, adders, accumulators, cascades) is named here.
    blocks += [f'DSP at {where}' for where in table['dsp']]
    # Block RAM with 36-bit words, one write and one read port of unlike kinds, or a ROM.
    blocks += [f'block RAM at {where} in a mode not handled' for where in table['odd_rams']]
    if blocks:
        raise ValueError(f'Unresolved active resources in {image.name}: {", ".join(blocks)}')
    verilog, synthesisers = clock_synthesisers(verilog, table['plls'])
    header = re.search(r'^module top\((.*?)\);$', verilog, re.M)
    if not header:
        raise ValueError('gowin_unpack produced no module header')
    ports = [name.strip() for name in header[1].split(',')]
    inputs = set(re.findall(r'^input (\w+);', verilog, re.M))
    links, names, body = {}, [], []
    for name, pin in read_constraints(constraints).items():
        if pin not in table['pins']:
            raise ValueError(f'{part} has no pin {pin} for {name}')
        tile, half = pad_wire(table['pins'][pin], table['rows'], table['cols'])
        reads, drives = f'{tile}_I{half}', f'{tile}_O{half}'
        if drives in ports:
            links[drives] = name
            body.append(f'output {escaped(name)};')
        elif reads in ports:
            links[reads] = name
            body.append(f'input {escaped(name)};')
        else:
            raise ValueError(f'The image has no pad buffer at pin {pin} for {name}')
        names.append(name)
    # Pads without a name are unconfigured inputs; they read low here.
    for synth in synthesisers:
        links[synth['port']] = synth['port']
        inputs.add(synth['port'])
        body.append(f"input {synth['port']};")
        names.append(synth['port'])
    wiring = ',\n'.join(f'  .{port}({escaped(links[port]) if port in links else "1\'b0" if port in inputs else ""})'
                        for port in ports)
    wrapper = (f'module {MODULE} ({", ".join(escaped(name) for name in names)});\n' + '\n'.join(body) +
               f'\ntop image (\n{wiring}\n);\nendmodule\n')
    source = output / f'{MODULE}.v'
    # The LUT RAM has four data outputs; the unpacker lists a fifth wire in front of them.
    verilog = re.sub(r'^\.DO\(\{\w+_F4, (\w+_F3, \w+_F2, \w+_F1, \w+_F0)\}\)', r'.DO({\1})', verilog, flags=re.M)
    # The unpacker's carry cell names the third LUT input, which the library cell does not have.
    verilog = re.sub(r'^ALU (\w+) \(', r'GW_CARRY \1 (', verilog, flags=re.M)
    if table['unread']:
        raise ValueError(f'Unsupported image: no routing source fits the fuses of {", ".join(table["unread"][:5])}')
    # A routing mux whose fuses fit no source exactly is left out by the unpacker. Where one
    # source's fuses are all set and no other fits as well, that source is taken.
    alias = dict(re.findall(r'^`define (\w+) (\w+)$', verilog, re.M))
    mends = ''.join(f'assign {dest} = {alias.get(source, source)};\n' for dest, source in table['repairs'])
    end = verilog.rindex('endmodule')
    verilog = verilog[:end] + mends + verilog[end:]
    verilog = clock_taps(verilog, table['spines'])
    verilog = long_wires(verilog, table['segments'])
    verilog, open_pins = block_rams(verilog, table['rams'])
    verilog, more = multipliers(verilog, table['multipliers'])
    open_pins += more
    # Some wires are declared after their first use; simulators in SystemVerilog mode want them first.
    wires = re.findall(r'^wire [^;=]+;\n', verilog, re.M)
    verilog = re.sub(r'^wire [^;=]+;\n', '', verilog, flags=re.M)
    alias = dict(re.findall(r'^`define (\w+) (\w+)$', verilog, re.M))
    known = set(re.findall(r'^(?:wire|input|output|inout) (\w+);', verilog + ''.join(wires), re.M))
    # So is every wire that is only an alias target, only read, or a block output nobody reads.
    module = verilog[header.start():verilog.index('\nendmodule', header.start())]
    targets = set(re.findall(r'(?<![`.\w])R\d+C\d+_\w+(?![\w.])', re.sub(r'^\w+ (?:#\(.*?\) )?\w+ \($', '', module, flags=re.M)))
    targets -= set(alias)
    wires += [f'wire {name};\n' for name in sorted(targets - known)]
    start = verilog.index('\n', header.start()) + 1
    verilog = verilog[:start] + ''.join(wires) + verilog[start:]
    source.write_text(verilog + '\n' + CARRY + wrapper)
    library = Path(run([tool('yosys-config'), '--datdir']).strip()) / 'gowin/cells_sim.v'
    if not library.is_file():
        raise ValueError(f'The Gowin cells need the Yosys simulation library, missing at {library}')
    cells = output / 'gowin_cells_sim.v'
    cells.write_text(re.sub(r'^`timescale.*$', '', library.read_text(), flags=re.M))
    count = lambda kind: len(re.findall(rf'^{kind} ', verilog, re.M))
    # Every slice the image touches comes out with all its registers; the unused ones have a tied clock.
    idle = set(re.findall(r'^assign (\w+) = VCC;', verilog, re.M))
    clocked = [clock for clock in re.findall(r'^DFF\w* \w+ \(\n\.CLK\((\w+)\)', verilog, re.M) if clock not in idle]
    report = dict(frontend=FRONTEND, part=part, family=family, sha256=hashlib.sha256(raw).hexdigest(),
                  luts=count(r'LUT\d'), carry_cells=len(re.findall(r'^(?:LUT2 \w+_ALU_\d_G|GW_CARRY) ', verilog, re.M)),
                  flip_flops=len(clocked), lut_memories=count(r'RAM16\w*'), muxes=count(r'MUX2\w*'),
                  block_rams=len(table['rams']), multipliers=len(table['multipliers']), block_pins_left_open=open_pins,
                  routing_repairs=len(table['repairs']), pads_named=len(names) - len(synthesisers),
                  clock_synthesisers=synthesisers)
    # What the clock and timing checks need beside the netlist (see gowin/timing.py).
    (output / 'gowin_timing.json').write_text(json.dumps(dict(
        grade=table['grade'], delays=table['delays'], quick=table['quick'], wire_class=table['wire_class'],
        inputs={port: name for port, name in links.items() if port in inputs}, synthesisers=synthesisers,
        outputs={port: name for port, name in links.items() if port not in inputs})))
    sources = [source, cells] + ([BLOCKS] if table['rams'] or table['multipliers'] or synthesisers else [])
    return sources, [], report
