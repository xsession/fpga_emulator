import csv
import gzip
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import clocking
import clockplan
import netlist_entry
from gowin import apicula, timing as gowin_timing
from lattice import icestorm, trellis
from tools import family_probe, public_images, xc7_block_cases, xc7_patch
from xilinx import spartan6 as combine, virtex2, virtex4, xray

FIXTURES = ROOT / 'tests/fixtures'
TRELLIS = shutil.which('ecpunpack')
ICESTORM = shutil.which('iceunpack') and shutil.which('icebox_vlog')
YOSYS = shutil.which('yosys-config')
APICULA = shutil.which('gowin_unpack') and shutil.which('tabbypy3') and YOSYS
XRAY = bool(xray.has_family('artix7') and (xray.database('artix7') / 'xc7a50t/tilegrid.json').is_file()
            and xray.has_family('spartan7') and (xray.database('spartan7') / 'xc7s50/tilegrid.json').is_file())
ZYNQ = bool(xray.has_family('zynq7') and (xray.database('zynq7') / 'xc7z010/tilegrid.json').is_file())
COMBINE = (Path(os.environ.get('PRJCOMBINE_SPARTAN6', '')) / 'spartan6.txt').is_file() or \
    Path(os.environ.get('PRJCOMBINE_SPARTAN6', '')).is_file()
LAB = ROOT.parent / 'Spartan6-Lab/bitstream/example'
VIRTEX2 = (Path(os.environ.get('PRJCOMBINE', '')) / 'virtex2.txt').is_file()
PUBLIC = Path(os.environ.get('FPGA_PUBLIC_IMAGES', ''))


class ReferenceModelTests(unittest.TestCase):
    def test_vectors_are_ordered_and_match_the_packaged_files(self):
        for names, generator in ((family_probe.CASES, family_probe.vectors),
                                 (family_probe.RAM_CASES, family_probe.ram_vectors)):
            for name in names:
                case = ROOT / 'cases' / name
                if not case.is_dir():
                    continue
                hz = family_probe.json.loads((case / 'case.json').read_text())['clock_hz'][0]
                rows = list(generator(hz))
                self.assertEqual(sorted(r[1] for r in rows), [r[1] for r in rows], name)
                with (case / 'vectors.csv').open(newline='') as stream:
                    packaged = list(csv.DictReader(stream))
                self.assertEqual([r['label'] for r in packaged], [r[0] for r in rows], name)
                self.assertEqual([int(r['time_ns']) for r in packaged], [r[1] for r in rows], name)

    def test_probe_model_counts_rotates_and_resets(self):
        probe = family_probe.Probe()
        for _ in range(4):
            probe.edge()
        self.assertEqual((probe.count, probe.chase), (4, 2))
        probe.sel = 1
        self.assertEqual(probe.pins(), 4)  # one bit set plus sel[0] gives even parity
        probe.sel = 0
        self.assertEqual(probe.pins(), 2 | 1 << 5)
        probe.rst_n = 0
        probe.edge()
        self.assertEqual((probe.count, probe.chase), (0, 1))


@unittest.skipUnless(TRELLIS, 'Project Trellis is not on PATH')
class Ecp5Tests(unittest.TestCase):
    case = ROOT / 'cases/ecp5-probe'

    def test_probe_image_decodes_to_the_expected_cells(self):
        with tempfile.TemporaryDirectory() as work:
            sources, memories, report = trellis.build(self.case / 'probe.bit', self.case / 'pins.lpf',
                                                      Path(work), 'CABGA381', 'LFE5U-25F')
            text = sources[0].read_text()
        self.assertEqual(memories, [])
        self.assertEqual((report['device'], report['flip_flops'], report['carry_slices']), ('LFE5U-25F', 13, 5))
        self.assertEqual(report['unknown_bits'], {'DSP_SPINE_UL1': 5, 'PICL1': 3, 'PICL1_DQS0': 3})
        self.assertEqual(text.count('always @'), 13)
        self.assertEqual(text.count("= 1'b1;\n"), 1)  # only chase[0] starts high

    def test_wire_names_resolve_to_their_home_tile(self):
        design = trellis.Design((FIXTURES / 'ecp5_ram.config').read_text())
        self.assertEqual(design.node(10, 10, 'E1_H02W0501'), (10, 11, 'H02W0501'))
        self.assertEqual(design.node(10, 10, 'N1W2_JQ7'), (9, 8, 'JQ7'))
        self.assertIsNone(design.node(0, 0, 'N1_V02S0501'))
        self.assertEqual(design.node(16, 3, 'G_HPBX0800'), design.node(13, 3, 'G_VPTX0800'))
        self.assertEqual(design.node(16, 3, 'G_HPBX0800'), design.node(0, 0, 'G_ULPCLK8'))
        self.assertNotEqual(design.node(16, 3, 'G_HPBX0800'), design.node(40, 3, 'G_HPBX0800'))

    def test_block_ram_stops_the_import_by_name(self):
        design = trellis.Design((FIXTURES / 'ecp5_ram.config').read_text())
        with self.assertRaisesRegex(trellis.Unsupported, 'Unresolved active resource'):
            design.verilog('CABGA381', trellis.read_constraints(FIXTURES / 'ecp5_ram.lpf'))

    def test_wrong_package_device_and_image(self):
        with tempfile.TemporaryDirectory() as work:
            with self.assertRaisesRegex(ValueError, 'No package'):
                trellis.build(self.case / 'probe.bit', self.case / 'pins.lpf', Path(work), 'DIP40')
            with self.assertRaisesRegex(ValueError, 'the case expects'):
                trellis.build(self.case / 'probe.bit', self.case / 'pins.lpf', Path(work), 'CABGA381', 'LFE5U-85F')
            with self.assertRaisesRegex(ValueError, 'Unsupported image'):
                trellis.build(ROOT / 'cases/ice40-probe/probe.bin', self.case / 'pins.lpf', Path(work), 'CABGA381')


@unittest.skipUnless(ICESTORM, 'Project IceStorm is not on PATH')
class Ice40Tests(unittest.TestCase):
    def test_probe_image_decodes_to_the_expected_cells(self):
        case = ROOT / 'cases/ice40-probe'
        with tempfile.TemporaryDirectory() as work:
            sources, _, report = icestorm.build(case / 'probe.bin', case / 'pins.pcf', Path(work), '1k')
            text = sources[0].read_text()
        self.assertEqual((report['device'], report['flip_flops'], report['block_rams']), ('1k', 13, 0))
        self.assertIn('input clk;', text)
        self.assertNotIn('(input', text)

    @unittest.skipUnless(YOSYS, 'Yosys is not on PATH')
    def test_block_ram_brings_its_library(self):
        case = ROOT / 'cases/ice40-ram'
        with tempfile.TemporaryDirectory() as work:
            sources, _, report = icestorm.build(case / 'ram.bin', case / 'pins.pcf', Path(work), '1k')
            self.assertEqual(report['block_rams'], 1)
            self.assertEqual(len(sources), 2)
            self.assertNotIn('`timescale', sources[1].read_text())

    def test_wrong_device_and_image(self):
        case = ROOT / 'cases/ice40-probe'
        with tempfile.TemporaryDirectory() as work:
            with self.assertRaisesRegex(ValueError, 'the case expects'):
                icestorm.build(case / 'probe.bin', case / 'pins.pcf', Path(work), '8k')
            with self.assertRaisesRegex(ValueError, 'Unsupported image'):
                icestorm.build(case / 'pins.pcf', case / 'pins.pcf', Path(work))


class GowinNetlistRepairTests(unittest.TestCase):
    def test_pad_names_follow_the_edges(self):
        self.assertEqual(apicula.pad_wire('IOL7A', 55, 56), ('R7C1', 'A'))
        self.assertEqual(apicula.pad_wire('IOR25B', 55, 56), ('R25C56', 'B'))
        self.assertEqual(apicula.pad_wire('IOT44B', 55, 56), ('R1C44', 'B'))
        self.assertEqual(apicula.pad_wire('IOB12A', 55, 56), ('R55C12', 'A'))

    def test_constraints_give_port_and_pin(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'pins.cst'
            path.write_text('IO_LOC "clk" 4;\nIO_PORT "clk" IO_TYPE=LVCMOS33;\n  IO_LOC "led[0]" 15;\n')
            self.assertEqual(apicula.read_constraints(path), {'clk': '4', 'led[0]': '15'})

    def test_clock_tap_takes_the_spine_that_passes_its_column(self):
        spines = {'SPINE9': ['R11C11_SPINE9', 'R28C27_SPINE9'], 'SPINE11': ['R11C13_SPINE11', 'R28C27_SPINE11']}
        text = ('`define R28C27_SPINE9 R11C11_SPINE9\nassign `R28C27_SPINE9 = R28C1_CLK0;\n'
                'assign R11C11_GT00 = R11C11_SPINE11;\nassign R11C13_GT00 = R11C13_SPINE11;\n')
        fixed = apicula.clock_taps(text, spines)
        self.assertIn('assign R11C11_GT00 = R11C11_SPINE9;', fixed)
        self.assertIn("assign R11C13_GT00 = 1'b0;", fixed)   # nothing drives that spine

    @unittest.skipUnless(os.environ.get('XRAY_DB'), 'needs the Project X-Ray database')
    def test_basys3_clock_image_gets_a_clock_port_a_delay_graph_and_late_data(self):
        from xilinx import timing as delays
        with tempfile.TemporaryDirectory() as temp:
            case = ROOT / 'cases' / 'artix7-basys3-clocks-late'
            _, _, report = xray.build(case / 'basys3late.bit.gz', case / 'basys3.xdc', Path(temp), 'xc7a35tcpg236-1')
            self.assertEqual(report['clock_synthesisers'][0]['ports'], {'CLKOUT0': 'pll_clkout'})
            slow = delays.analyse(Path(temp), {'clk': 100e6})
            self.assertEqual(slow['synthesisers'][0]['output_mhz'], 240.0)
            self.assertEqual([clock['off_clock_network'] for clock in slow['clocks'] if clock['source'] != 'logic'], [0, 0])
            self.assertFalse([issue for issue in slow['issues'] if issue.startswith(('PLL', 'hold'))])
            # on the slow figures every data input of y is late; at the board's 0.53 one is, beside the enables
            acted = delays.act_out(Path(temp), {'clk': 100e6}, 0.53)
            self.assertEqual((acted['registers'], acted['not_acted_out']), (17, []))
            self.assertIn('__before <=', (Path(temp) / 'xc7_design.v').read_text())

    @unittest.skipUnless(ZYNQ, 'XRAY_DB holds no zynq7 directory')
    def test_zynq_7010_image_decodes_with_its_blocks_and_meets_its_clock(self):
        from xilinx import timing as delays
        with tempfile.TemporaryDirectory() as temp:
            case = ROOT / 'cases' / 'zynq7-selftest'
            _, _, report = xray.build(case / 'zynq.bit.gz', case / 'zynq.xdc', Path(temp), 'xc7z010clg400-1')
            self.assertEqual((report['fabric'], report['unnamed_bits'], report['block_rams'], report['dsp_slices']),
                             ('xc7z010', 0, 1, 1))
            self.assertEqual(delays.analyse(Path(temp), {'clk': 125e6})['issues'], [])

    def test_removing_the_pll_keeps_the_instance_after_it(self):
        text = ('module top();\nrPLL PLL_1 (\n);\ndefparam PLL_1.ODIV_SEL = 4;\n'
                'OBUF R47C1_OBUF_A (\n.I(R47C1_A0),\n.O(R47C1_OA)\n);\nendmodule\n')
        fixed, found = apicula.clock_synthesisers(text, [])
        self.assertNotIn('PLL_1', fixed)
        self.assertIn('OBUF R47C1_OBUF_A (\n.I(R47C1_A0),\n.O(R47C1_OA)\n);', fixed)

    def test_clock_tap_without_one_spine_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'R5C5_GT00.*0 spines'):
            apicula.clock_taps('assign R5C5_GT00 = R5C5_SPINE11;\n', {'SPINE9': ['R11C11_SPINE9']})

    def test_long_wire_joins_entry_tap_and_branch(self):
        # column 8 (index 7), wire 4: entered at the bottom, tapped in row 6, read two columns away
        segment = [7, 4, 6, 9, 0, 18, 0, 'LT13', 18, 'LT30']
        text = ('module top();\nassign R19C8_LT30 = R19C8_B7;\nassign R6C8_LBO1 = R6C8_LT04;\n'
                'assign R6C10_X05 = R6C10_LB41;\nendmodule\n')
        joined = apicula.long_wires(text, [segment])
        self.assertIn('assign R6C8_LT04 = R19C8_LT30;', joined)
        self.assertIn('assign R6C10_LB41 = R6C8_LBO1;', joined)
        self.assertNotIn('R7C8_LT04', joined)                 # rows without a tap get nothing

    def test_long_wire_entered_at_both_ends_is_refused(self):
        segment = [7, 4, 6, 9, 0, 18, 0, 'LT13', 18, 'LT30']
        text = 'module top();\nassign R19C8_LT30 = R19C8_B7;\nassign R1C8_LT13 = R1C8_A7;\nendmodule\n'
        with self.assertRaisesRegex(ValueError, 'both ends'):
            apicula.long_wires(text, [segment])


@unittest.skipUnless(APICULA, 'Project Apicula and Yosys are not on PATH')
class GowinImageTests(unittest.TestCase):
    CASE = ROOT / 'cases/tang-selftest-fabric'

    def test_selftest_image_decodes_with_its_pads_clock_and_repairs(self):
        with tempfile.TemporaryDirectory() as temp:
            sources, _, report = apicula.build(self.CASE / 'tangfab.fs.gz', self.CASE / 'tang.cst', Path(temp),
                                               'GW2AR-LV18QN88C8/I7')
            text = sources[0].read_text()
        self.assertEqual((report['pads_named'], report['lut_memories'], report['routing_repairs']), (7, 18, 6))
        self.assertGreater(report['carry_cells'], 100)
        self.assertIn('.R7C1_IA(clk)', text)
        self.assertIn('.R1C50_OA(tx)', text)
        self.assertNotRegex(text, r'GT[01]0 = R\d+C\d+_SPINE(3|11|19|27);')
        self.assertNotIn('_F4, ', text)

    def test_block_rams_and_multipliers_are_rebuilt_from_the_fuses(self):
        case = ROOT / 'cases/tang-blocks'
        with tempfile.TemporaryDirectory() as temp:
            sources, _, report = apicula.build(case / 'tangblk.fs.gz', case / 'tang.cst', Path(temp), 'GW2AR-LV18QN88C8/I7')
            text = sources[0].read_text()
        self.assertEqual(sources[-1], apicula.BLOCKS)
        self.assertEqual((report['block_rams'], report['multipliers'], report['block_pins_left_open']), (7, 3, 0))
        shapes = sorted(re.findall(r"gw_bsram #\(\.WIDTH_A\((\d+)\), \.REG_A\(0\), \.MODE_A\((\d)\), "
                                   r"\.BYTES_A\(2'b00\), \.CS_A\(3'b000\), \.WIDTH_B\((\d+)\), \.REG_B\(0\), "
                                   r"\.MODE_B\((\d)\), \.BYTES_B\(2'b(\d\d)\)", text))
        self.assertEqual(shapes, sorted([('1', '1', '1', '1', '00'), ('4', '1', '4', '1', '00'), ('9', '1', '9', '1', '00'),
                                         ('18', '2', '18', '0', '00'), ('18', '1', '18', '1', '00'),
                                         ('18', '1', '18', '1', '11'), ('18', '1', '18', '1', '11')]))
        self.assertEqual(sorted(re.findall(r'gw_mult #\(\.WIDTH\((\d+)\)\)', text)), ['18', '18', '9'])
        self.assertNotRegex(text, r'^BSRAM ')

    def test_block_ram_content_is_read_from_the_image(self):
        case = ROOT / 'cases/tang-selftest'
        with tempfile.TemporaryDirectory() as temp:
            sources, _, report = apicula.build(case / 'tang.fs.gz', case / 'tang.cst', Path(temp), 'GW2AR-LV18QN88C8/I7')
            content = int(re.search(r"\.INIT\(20480'h(\w+)\)", sources[0].read_text())[1], 16)
        self.assertEqual((report['block_rams'], report['multipliers']), (1, 1))
        # hdl/uart_selftest.v fills word i with (i * 16'h9E37) ^ 16'h5A5A
        for word in (0, 1, 2, 511, 1023):
            self.assertEqual(content >> 20 * word & 0xffff, (word * 0x9E37 ^ 0x5A5A) & 0xffff, word)

    def test_unknown_part_and_pin_are_named(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, 'No Gowin pin table entry for GW9'):
                apicula.build(self.CASE / 'tangfab.fs.gz', self.CASE / 'tang.cst', Path(temp), 'GW9')
            pins = Path(temp) / 'bad.cst'
            pins.write_text('IO_LOC "clk" 999;\n')
            with self.assertRaisesRegex(ValueError, 'no pin 999'):
                apicula.build(self.CASE / 'tangfab.fs.gz', pins, Path(temp), 'GW2AR-LV18QN88C8/I7')


class ClockPlanTests(unittest.TestCase):
    """The clocks the runtime drives, computed apart from it."""

    def test_two_clock_cases_keep_their_edges(self):
        a, b = clockplan.plan({'clock_hz': [27000000, 15000000]})
        for ns in (0, 18, 19, 1000, 123457):
            self.assertEqual(clockplan.rising_edges(a, ns), (ns * 27000000 + 500000000) // 10**9)
            self.assertEqual(clockplan.rising_edges(b, ns), (ns * 15000000 + 500000000) // 10**9)

    def test_pll_outputs_rise_with_their_input_then_move_by_their_phase(self):
        made = {'clock_synthesisers': [dict(port='p0', multiply=2, divide=1), dict(port='p90', multiply=2, divide=1, phase_degrees=90),
                                       dict(port='slow', multiply=2, divide=8, duty=0.25)]}
        board, p0, p90, slow = clockplan.plan({'clocks': [dict(port='clk_a', hz=27000000)] + [
            dict(port=f'clk_{n}', pll=name, **{'from': 'clk_a'}) for n, name in zip('bcd', ('p0', 'p90', 'slow'))]}, made)
        rises = set(clockplan.edge_times(board, 2000))
        self.assertTrue(rises <= set(clockplan.edge_times(p0, 2000)))
        self.assertTrue(set(clockplan.edge_times(slow, 2000)) <= rises)
        quarter = Fraction(10**9, 54000000) / 4
        self.assertEqual((clockplan.edge_times(p90, 100)[0] - clockplan.edge_times(p0, 100)[0]) % (4 * quarter), quarter)
        high = [f - r for r, f in zip(clockplan.edge_times(slow, 3000), clockplan.edge_times(slow, 3000, falling=True)) if f > r]
        self.assertEqual(high[0], Fraction(10**9, 6750000) / 4)
        self.assertEqual(clockplan.spec([board]), '27000000@0/180000')
        self.assertIn('case 3: dut.clk_d = level;', clockplan.header([board, p0, p90, slow]))

    def test_a_stated_frequency_must_match_the_image(self):
        made = {'clock_synthesisers': [dict(port='p0', multiply=2, divide=1)]}
        with self.assertRaisesRegex(ValueError, 'the image makes 54000000.000000 Hz'):
            clockplan.plan({'clocks': [dict(port='clk_a', hz=27000000), dict(port='clk_b', pll='p0', hz=50000000, **{'from': 'clk_a'})]}, made)


class ClockingTests(unittest.TestCase):
    """Two registers on one clock and a path between them, then the variations."""

    def chain(self, logic=5.0, skew=0.0):
        net = clocking.Graph()
        net.buffers = {'clock tree', 'route'}
        net.pads['pad'] = 'clk'
        net.outputs['out'] = 'out'
        net.arc('pad', 'c1', 1.0, 'clock tree')
        net.arc('pad', 'c2', 1.0 + skew, 'clock tree')
        net.arc('q1', 'd2', logic, 'lut')
        net.arc('q2', 'out', 0.0, 'pad')
        net.register('first', 'c1', [('d1', 0.1, 0.05)], [('q1', 0.3)])
        net.register('second', 'c2', [('d2', 0.1, 0.05)], [('q2', 0.3)])
        net.arc('in', 'd1', 0.0, 'lut')
        return net

    def test_longest_path_against_the_period(self):
        report = clocking.analyse(self.chain(), {'clk': 100e6})
        path, = report['setup']
        self.assertEqual((path['longest_ns'], path['slack_ns'], path['failing_endpoints']), (5.4, 4.6, 0))
        self.assertEqual(report['issues'], [])
        report = clocking.analyse(self.chain(), {'clk': 250e6})
        self.assertEqual(report['setup'][0]['failing'], ['second'])
        self.assertRegex(report['issues'][0], r'setup: 1 endpoints of clk -> clk need up to 5.40 ns but the period is 4.00')

    def test_late_capture_clock_helps_setup_and_hurts_hold(self):
        report = clocking.analyse(self.chain(logic=0.2, skew=0.6), {'clk': 100e6})
        self.assertEqual(report['clocks'][0]['skew_ns'], 0.6)
        self.assertEqual(report['hold'][0]['shortest_margin_ns'], -0.15)       # 0.3 + 0.2 - 0.05 - 0.6
        self.assertRegex(report['issues'][0], 'hold: 1 endpoints')

    def test_clock_without_frequency_and_clock_made_by_logic(self):
        net = self.chain()
        net.arcs['c2'] = [('q1', 0.5, 'route')]
        report = clocking.analyse(net, {})
        self.assertEqual([(clock['name'], clock['source']) for clock in report['clocks']],
                         [('clk', 'pad'), ('first', 'logic')])
        self.assertTrue(any('first is made by logic' in issue for issue in report['issues']))
        self.assertTrue(any(issue.startswith('clock clk (1 registers) has no frequency') for issue in report['issues']))

    def test_clock_on_general_routing_is_named(self):
        net = self.chain()
        net.arcs['c2'] = [('pad', 1.4, 'route')]
        report = clocking.analyse(net, {'clk': 1e6})
        self.assertEqual(report['clocks'][0]['off_clock_network'], 1)
        self.assertIn('clock clk reaches 1 of 2 registers over general routing', report['issues'])

    def crossing(self, stages):
        net = clocking.Graph()
        net.buffers = {'buffer'}
        net.pads.update(pad_a='a', pad_b='b')
        net.outputs['out'] = 'out'
        net.register('source', 'pad_a', [], [('qa', 0.3)])
        wire = 'qa'
        for stage in range(stages):
            net.register(f'stage{stage}', 'pad_b', [(wire, 0.1, 0.05)], [(f'q{stage}', 0.3)])
            wire = f'q{stage}'
        net.arc(wire, 'mix', 0.4, 'lut')
        net.arc('other', 'mix', 0.4, 'lut')
        net.arc('mix', 'out', 0.0, 'pad')
        return net

    def test_crossing_needs_a_second_register_before_logic(self):
        bare, = clocking.analyse(self.crossing(1), {'a': 1e6, 'b': 1e6})['crossings']
        self.assertEqual((bare['registers'], bare['without_second_register'], bare['examples']), (1, 1, ['stage0']))
        safe, = clocking.analyse(self.crossing(2), {'a': 1e6, 'b': 1e6})['crossings']
        self.assertEqual((safe['registers'], safe['without_second_register']), (1, 0))

    def test_related_clocks_are_timed_instead(self):
        report = clocking.analyse(self.crossing(1), {'a': 1e6, 'b': 1e6}, related=[('a', 'b')])
        self.assertEqual(report['crossings'], [])
        self.assertEqual([(path['launch'], path['capture']) for path in report['setup']], [('a', 'b')])

    def test_edge_relations_of_related_clocks(self):
        same = clocking.edge_relation(clocking.Wave(100e6), clocking.Wave(100e6))
        self.assertEqual((same['setup_ns'], same['hold_ns']), (10, 0))
        shifted = clocking.edge_relation(clocking.Wave(100e6), clocking.Wave(100e6, 90))
        self.assertEqual((shifted['setup_ns'], shifted['hold_ns']), (Fraction(5, 2), Fraction(-15, 2)))
        back = clocking.edge_relation(clocking.Wave(100e6, 90), clocking.Wave(100e6))
        self.assertEqual((back['setup_ns'], back['hold_ns']), (Fraction(15, 2), Fraction(-5, 2)))
        double = clocking.edge_relation(clocking.Wave(100e6), clocking.Wave(200e6))
        self.assertEqual((double['setup_ns'], double['launch_edges']), (5, 1))
        half_cycle = clocking.edge_relation(clocking.Wave(100e6), clocking.Wave(100e6), capture_falling=True)
        self.assertEqual(half_cycle['setup_ns'], 5)
        narrow = clocking.edge_relation(clocking.Wave(100e6), clocking.Wave(100e6, duty=0.25), capture_falling=True)
        self.assertEqual(narrow['setup_ns'], Fraction(5, 2))
        self.assertIsNone(clocking.edge_relation(clocking.Wave(100e6), clocking.Wave(100000007), limit=1000))

    def test_a_crossing_between_shifted_clocks_is_timed_against_the_edge_gap(self):
        net = self.crossing(1)
        waves = {'a': clocking.Wave(100e6), 'b': clocking.Wave(100e6, 90)}
        report = clocking.analyse(net, {'a': 100e6, 'b': 100e6}, related=[('a', 'b')], waves=waves)
        path, = report['setup']
        self.assertEqual((path['period_ns'], path['slack_ns']), (2.5, 2.1))      # 0.3 + 0.1 against 2.5 ns
        self.assertEqual(report['phases'][0]['setup_relation_ns'], 2.5)
        waves['b'] = clocking.Wave(100e6, 2)                                       # 2 degrees: 55.6 ps
        report = clocking.analyse(self.crossing(1), {'a': 100e6, 'b': 100e6}, related=[('a', 'b')], waves=waves)
        self.assertIn('setup: 1 endpoints of a -> b need up to 0.40 ns but the closest launch and capture edges are 0.06 ns',
                      report['issues'])

    def test_pll_outputs_are_related_to_their_input_with_their_phase(self):
        found = [dict(input='clk', port='p0', input_mhz=27, output_mhz=54, phase_degrees=0, duty=0.5),
                 dict(input='clk', port='p90', input_mhz=27, output_mhz=54, phase_degrees=90, duty=0.5)]
        waves, groups = clocking.phase_plan(found)
        self.assertEqual(groups, [('p0', 'p90')])
        self.assertEqual(waves['p90'].rise - waves['p0'].rise, waves['p0'].period / 4)

    def test_registers_nothing_depends_on_are_left_out(self):
        net = self.chain()
        net.register('spare', 'c1', [('q2', 0.1, 0.05)], [('nowhere', 0.3)])
        self.assertEqual(clocking.analyse(net, {'clk': 1e6})['clocks'][0]['registers'], 2)

    def test_combinational_feedback_is_reported(self):
        net = self.chain()
        net.arc('d2', 'back', 0.1, 'lut')
        net.arc('back', 'd2', 0.1, 'lut')
        self.assertTrue(clocking.analyse(net, {'clk': 1e6})['loops'])


@unittest.skipUnless(shutil.which('gowin_unpack') and shutil.which('tabbypy3') and shutil.which('yosys-config'),
                     'Project Apicula or Yosys is not on PATH')
class GowinClockTests(unittest.TestCase):
    CASE = ROOT / 'cases/tang-clocks'

    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory()
        cls.folder = Path(cls.work.name)
        _, _, cls.report = apicula.build(cls.CASE / 'tangclk.fs.gz', cls.CASE / 'tang.cst', cls.folder, 'GW2AR-LV18QN88C8/I7')

    @classmethod
    def tearDownClass(cls):
        cls.work.cleanup()

    def test_pll_is_read_and_becomes_a_clock_port(self):
        synth, = self.report['clock_synthesisers']
        self.assertEqual((synth['kind'], synth['port'], synth['multiply'], synth['divide'], synth['vco_multiply']),
                         ('rPLL', 'pll_clkout', 2, 1, 16))
        text = (self.folder / 'gowin_design.v').read_text()
        self.assertIn('module gowin_design (clk, rx, tx, \\led[0] , \\led[1] , \\led[2] , \\led[3] , pll_clkout);', text)
        self.assertRegex(text, r'assign R\d+C\d+_F4 = pll_clkout;')
        self.assertNotRegex(text, r'^rPLL ')

    def test_clocks_paths_and_crossings_of_the_design(self):
        report = gowin_timing.analyse(self.folder, {'clk': 27e6})
        clocks = {clock['name']: clock for clock in report['clocks']}
        self.assertEqual((clocks['pll_clkout']['hz'], clocks['pll_clkout']['source']), (54e6, 'synthesiser'))
        made, = [clock for clock in report['clocks'] if clock['source'] == 'logic']
        self.assertEqual((made['registers'], made['off_clock_network']), (3, 3))
        self.assertEqual(report['synthesisers'][0]['vco_mhz'], 864.0)
        crossings = {(item['launch'], item['capture']): (item['registers'], item['without_second_register'])
                     for item in report['crossings']}
        self.assertEqual(crossings[('clk', 'pll_clkout')], (1, 0))          # the request, through two registers
        self.assertEqual(crossings[('pll_clkout', 'clk')], (8, 8))          # the snapshot byte, read directly
        fast, = [path for path in report['setup'] if path['launch'] == path['capture'] == 'pll_clkout']
        self.assertEqual(fast['failing_endpoints'], 0)
        self.assertTrue(8.0 < fast['longest_ns'] < 11.0)
        self.assertFalse([issue for issue in report['issues'] if issue.startswith(('setup', 'hold', 'PLL'))])

    def test_faster_clock_than_the_path_allows_is_an_issue(self):
        import json as _json
        timing = _json.loads((self.folder / 'gowin_timing.json').read_text())
        with tempfile.TemporaryDirectory() as temp:
            for name in ('gowin_design.v', 'gowin_timing.json'):
                shutil.copyfile(self.folder / name, Path(temp) / name)
            timing['synthesisers'][0].update(multiply=5, vco_multiply=2)       # 135 MHz from a VCO at 270 MHz
            (Path(temp) / 'gowin_timing.json').write_text(_json.dumps(timing))
            issues = gowin_timing.analyse(Path(temp), {'clk': 27e6, 'pll_clkout': 108e6})['issues']
        self.assertTrue(any(issue.startswith('PLL at R46C1 makes 135 MHz on pll_clkout but the case states 108 MHz')
                            for issue in issues))
        self.assertTrue(any('vco at 270 MHz is outside 500 to 1250 MHz' in issue for issue in issues))
        self.assertTrue(any(issue.startswith('setup: ') and 'pll_clkout -> pll_clkout' in issue for issue in issues))


class NetlistTests(unittest.TestCase):
    def test_arria10_netlist_runs_on_the_open_atoms(self):
        with tempfile.TemporaryDirectory() as work:
            sources, report = netlist_entry.build('quartus-netlist', ROOT / 'cases/arria10-probe/probe.vo', [],
                                                  'family_probe', Path(work))
        self.assertEqual(report['cells']['dffeas'], 13)
        self.assertEqual(sources[-1].name, 'twentynm_cells.v')

    def test_unmodelled_alm_mode_and_missing_cells_are_named(self):
        text = (ROOT / 'cases/arria10-probe/probe.vo').read_text()
        with tempfile.TemporaryDirectory() as work:
            shared = Path(work) / 'shared.vo'
            shared.write_text(text.replace('.shared_arith("off")', '.shared_arith("on")', 1))
            with self.assertRaisesRegex(ValueError, 'shared_arith on'):
                netlist_entry.build('quartus-netlist', shared, [], 'family_probe', Path(work))
            memory = Path(work) / 'memory.vo'
            memory.write_text(text.replace('endmodule', '  twentynm_hssi_pma_tx ram (.clk0(clk));\nendmodule', 1))
            with self.assertRaisesRegex(ValueError, 'no simulation model for twentynm_hssi_pma_tx'):
                netlist_entry.build('quartus-netlist', memory, [], 'family_probe', Path(work))
            with self.assertRaisesRegex(ValueError, 'has no module'):
                netlist_entry.build('quartus-netlist', memory, [], 'other_top', Path(work))

    def test_user_library_takes_precedence(self):
        with tempfile.TemporaryDirectory() as work:
            library = Path(work) / 'vendor.v'
            library.write_text((ROOT / 'intel/twentynm_cells.v').read_text())
            sources, report = netlist_entry.build('quartus-netlist', ROOT / 'cases/arria10-probe/probe.vo',
                                                  [library], 'family_probe', Path(work))
        self.assertEqual(report['open_models'], [])
        self.assertEqual(sources[-1], library)

    @unittest.skipUnless(YOSYS, 'Yosys is not on PATH')
    def test_seven_series_block_ram_has_no_open_model(self):
        with tempfile.TemporaryDirectory() as work:
            with self.assertRaisesRegex(ValueError, 'no simulation model for RAMB18E1'):
                netlist_entry.build('vivado-netlist', FIXTURES / 'xc7_ram.v', [], 'family_ram', Path(work))
            _, report = netlist_entry.build('vivado-netlist', ROOT / 'cases/artix7-probe/probe.v', [],
                                            'family_probe', Path(work))
        self.assertIn('CARRY4', report['open_models'])

    @unittest.skipUnless(YOSYS, 'Yosys is not on PATH')
    def test_spartan6_netlist_uses_the_same_open_models(self):
        with tempfile.TemporaryDirectory() as work:
            _, report = netlist_entry.build('ise-netlist', ROOT / 'cases/spartan6-probe/probe.v', [],
                                            'family_probe', Path(work))
        self.assertIn('FDRE', report['open_models'])


@unittest.skipUnless(XRAY, 'XRAY_DB does not point at a Project X-Ray database')
class SevenSeriesImageTests(unittest.TestCase):
    def build(self, image, constraints, part):
        with tempfile.TemporaryDirectory() as work:
            sources, _, report = xray.build(image, constraints, Path(work), part)
            return sources[0].read_text(), report

    def test_vendor_made_harness_is_read_without_unexplained_bits(self):
        case = ROOT / 'cases/artix7-harness'
        text, report = self.build(case / 'swbut.bit.gz', case / 'pins.xdc', 'xc7a35tcsg324-1')
        self.assertEqual((report['frames'], report['luts'], report['unnamed_bits']), (5408, 8, 0))
        self.assertEqual(report['inputs_assumed_high'], 0)
        self.assertEqual(text.count("lut6(64'h0000000000000001, {1'b0, 1'b0, 1'b0, 1'b0, 1'b0, 1'b0})"), 8)

    def test_harness_register_is_clocked_from_the_clock_pad_through_both_buffers(self):
        case = ROOT / 'cases/artix7-harness'
        db, frames, pins = xray.load(case / 'swbut.bit.gz', 'xc7a35tcsg324-1')
        netlist = xray.Netlist(db, xray.features(db, frames))
        clock = netlist.pin('CLBLL_L_X2Y100', 'SLICE', 0, 0, 'CLK')
        self.assertEqual(netlist.inputs, {(pins['E3'][1], 0): clock})

    def test_placed_and_routed_images_are_read_without_unexplained_bits(self):
        for name, image, part, cells in (('artix7-routed', 'probe.bit.gz', 'xc7a35tcsg324-1', (13, 13)),
                                         ('spartan7-routed', 'probe.bit.gz', 'xc7s50csga324-1', (16, 13)),
                                         ('artix7-regfile', 'regfile.bit.gz', 'xc7a35tcsg324-1', (653, 1028))):
            case = ROOT / 'cases' / name
            text, report = self.build(case / image, case / 'pins.xdc', part)
            self.assertEqual((report['luts'], report['flip_flops']), cells, name)
            self.assertEqual((report['unnamed_bits'], report['inputs_assumed_high']), (0, 0), name)

    def test_second_register_takes_the_bypass_pin_on_input_b(self):
        case = ROOT / 'cases/artix7-regfile'
        text, _ = self.build(case / 'regfile.bit.gz', case / 'pins.xdc', 'xc7a35tcsg324-1')
        self.assertRegex(text, r'\w+_[a-d]5q <= \\din\[\d\] ;')

    def test_lut_pin_an_output_cannot_depend_on_is_not_traced(self):
        # nextpnr routes a LUT's own O6 into a pin that only its O5 reads.
        case = ROOT / 'cases/artix7-regfile'
        text, _ = self.build(case / 'regfile.bit.gz', case / 'pins.xdc', 'xc7a35tcsg324-1')
        for name, pins in re.findall(r'assign (\w+)o6 = lut6\(64.h\w+, \{(.*)\}\);', text):
            self.assertNotIn(name + ',', pins + ',')
            self.assertNotIn(name[:-1] + name[-1] + ',', pins + ',')

    def test_patched_images_read_back_on_both_families(self):
        for part in ('xc7a35tcsg324-1', 'xc7s50csga324-1'):
            with tempfile.TemporaryDirectory() as work:
                image, constraints, _ = xc7_patch.make(part)
                (Path(work) / 'p.bit').write_bytes(image)
                (Path(work) / 'p.xdc').write_text(constraints)
                text, report = self.build(Path(work) / 'p.bit', Path(work) / 'p.xdc', part)
            self.assertEqual((report['luts'], report['flip_flops'], report['unnamed_bits']), (2, 1, 0), part)
            self.assertIn("{1'b0, 1'b0, 1'b0, 1'b0, b, a}", text)
            self.assertRegex(text, r'if \(\w+_sr\) \w+_bq <= 1.b0; else if \(1.b1\) \w+_bq <= \w+_bo6;')

    def test_packaged_spartan7_image_and_vectors_come_from_the_patch_tool(self):
        case = ROOT / 'cases/spartan7-toggle'
        image, constraints, _ = xc7_patch.make('xc7s50csga324-1')
        self.assertEqual(gzip.decompress((case / 'toggle.bit.gz').read_bytes()), image)
        self.assertEqual((case / 'pins.xdc').read_text(), constraints)
        with (case / 'vectors.csv').open(newline='') as stream:
            packaged = [(r['label'], int(r['time_ns']), int(r['outputs'], 16)) for r in csv.DictReader(stream)]
        self.assertEqual(packaged, [(label, ns, out) for label, ns, _, out in xc7_patch.vectors()])

    def test_image_for_another_device_is_rejected(self):
        case = ROOT / 'cases/spartan7-toggle'
        with self.assertRaisesRegex(ValueError, 'Image is for device'):
            self.build(case / 'toggle.bit.gz', case / 'pins.xdc', 'xc7a35tcsg324-1')

    def test_unmodelled_site_stops_the_import_by_name(self):
        case = ROOT / 'cases/artix7-harness'
        db, frames, pins = xray.load(case / 'swbut.bit.gz', 'xc7a35tcsg324-1')
        active = xray.features(db, frames)
        tile = pins['H5'][1].replace('IOB33', 'IOI3')
        active[tile] = active[tile] | {'OLOGIC_Y0.OSERDES.IN_USE', 'OLOGIC_Y1.OSERDES.IN_USE'}
        with self.assertRaisesRegex(xray.Unsupported, 'Unresolved active resource: RIOI3'):
            xray.Netlist(db, active).verilog(pins, xray.read_constraints(case / 'pins.xdc'))


@unittest.skipUnless(XRAY, 'XRAY_DB does not point at a Project X-Ray database')
class SevenSeriesBlockTests(unittest.TestCase):
    PART = 'xc7a35tcsg324-1'

    def build(self, name, timed=False):
        case = ROOT / 'cases' / name
        with tempfile.TemporaryDirectory() as work:
            sources, _, report = xray.build(next(case.glob('*.bit.gz')), case / 'pins.xdc', Path(work),
                                            xc7_block_cases.part_of(name), timed=timed)
            return sources[0].read_text(), report, sources

    def test_every_block_case_is_read_without_unexplained_bits(self):
        counts = {'artix7-bram': ('block_rams', 1), 'artix7-bram-shapes': ('block_rams', 7),
                  'artix7-lutram': ('lut_memories', 21), 'artix7-ddr': ('pad_ddr_registers', 4),
                  'artix7-dsp': ('dsp_slices', 2), 'artix7-tristate': ('flip_flops', 2), 'artix7-pll': ('flip_flops', 12),
                  'artix7-latches': ('latches', 4), 'spartan7-falling-edge': ('flip_flops', 4),
                  'artix7-clock-gates': ('clock_switches', 3), 'artix7-clock-divider': ('clock_switches', 1),
                  'artix7-bram-thin': ('block_rams', 18), 'artix7-dsp-lanes': ('dsp_slices', 2),
                  'artix7-serdes': ('serdes', 4), 'spartan7-differential': ('flip_flops', 2)}
        for name in xc7_block_cases.CASES:
            family, device = name.split('-')[0], xc7_block_cases.part_of(name)
            if not (xray.database(family) / re.match(r'xc7[as]\d+t?', device)[0] / 'tilegrid.json').is_file():
                continue
            _, report, _ = self.build(name)
            self.assertEqual((report['unnamed_bits'], report['inputs_assumed_high']), (0, 0), name)
            key, wanted = counts[name]
            self.assertEqual(report[key], wanted, name)

    def test_block_ram_settings_and_pins(self):
        text, _, sources = self.build('artix7-bram')
        self.assertEqual(sources[1], xray.BLOCKS)
        for wanted in ('.READ_WIDTH_A(18)', '.WRITE_WIDTH_B(9)', '.WRITE_MODE_A(0)', '.WRITE_MODE_B(2)', '.DOA_REG(1)',
                       '.DOB_REG(0)', ".INIT_A(18'h12345)", ".SRVAL_A(18'h2abcd)", ".INIT_B(18'h10055)",
                       ".SRVAL_B(18'haa)", r'.wea({\wea[1] , \wea[0] })', ".webwe({1'b0, 1'b0, web, web})",
                       '.regcea(regce)', '.rstrega(rstreg)'):
            self.assertIn(wanted, text)
        content = int(re.search(r"\.INIT\(16384'h(\w+)\)", text)[1], 16)
        self.assertEqual(content & (1 << 256) - 1,
                         0x0123456789abcdef_fedcba9876543210_0f1e2d3c4b5a6978_8796a5b4c3d2e1f0)
        self.assertEqual(content >> 7 * 256, 0xdeadbeefcafef00d_0123456789abcdef_5555aaaa3333cccc_0ff0f00f12345678)

    def test_full_block_ram_is_two_halves_and_wide_port_is_marked(self):
        text, _, _ = self.build('artix7-bram-shapes')
        self.assertEqual(text.count('xc7_ramb18 #('), 7)
        self.assertEqual(text.count('.SDP_READ(1)'), 1)
        self.assertEqual(text.count('.SDP_WRITE(1)'), 1)

    def test_lut_memory_kinds(self):
        text, _, _ = self.build('artix7-lutram')
        self.assertEqual(len(re.findall(r'reg \[63:0\] \w+mem = ', text)), 21)
        self.assertEqual(len(re.findall(r'mem <= \{\w+mem\[61:0\], ', text)), 3)       # 32-stage shift registers
        self.assertEqual(len(re.findall(r'mem <= \{\w+mem\[61:32\], ', text)), 2)      # paired 16-stage ones
        self.assertRegex(text, r"== 1'b[01]\)\) \w+mem\[")                              # write address bit 7

    def test_shift_registers_chain_through_the_slice(self):
        images = ROOT / 'tests/images'
        with tempfile.TemporaryDirectory() as work:
            sources, _, report = xray.build(images / 'xc7-chain.bit.gz', images / 'xc7-chain.xdc', Path(work), self.PART)
            text = sources[0].read_text()
        self.assertEqual((report['lut_memories'], report['unnamed_bits']), (3, 0))
        self.assertRegex(text, r'assign (\w+)_dmc31 = \1_dmem\[63\];')
        self.assertRegex(text, r'(\w+)_cmem <= \{\1_cmem\[61:0\], \{2\{\1_dmc31\}\}\};')
        self.assertRegex(text, r'(\w+)_bmem <= \{\1_bmem\[61:0\], \{2\{\1_cmc31\}\}\};')

    def test_pads_that_are_released_get_enable_ports(self):
        text, _, _ = self.build('artix7-tristate')
        header = text.split(';', 1)[0]
        for wanted in (r'\io[0] ', r'\io[0]__out ', r'\io[0]__oe ', 't_only, t_only__oe'):
            self.assertIn(wanted, header)
        self.assertNotIn(r'\back[0]__oe', header)
        self.assertIn(r'assign t_only__oe = (~\oe[1] );', text)

    def test_ddr_registers_use_both_clock_edges(self):
        text, _, _ = self.build('artix7-ddr')
        self.assertEqual(len(re.findall(r'wire \w+_oddr\d_q = \w+ \? \w+_r : \w+_f;', text)), 2)
        self.assertEqual(len(re.findall(r'always @\(negedge \w+_iddr\d_clk\)', text)), 2)
        self.assertEqual(len(re.findall(r"reg \w+_iddr\d_\w+ = 1'b1;", text)), 3)     # INIT_Q of 1, pipelined copy included

    def test_dsp_settings_and_cascade(self):
        text, _, sources = self.build('artix7-dsp')
        self.assertEqual(sources[1], xray.BLOCKS)
        first = '.AREG(2), .BREG(2), .CREG(1), .DREG(1), .ADREG(1), .MREG(1), .PREG(1), .INMODEREG(1), .OPMODEREG(1), ' \
                '.ALUMODEREG(1), .CARRYINREG(1), .CARRYINSELREG(0), .USE_DPORT(1)'
        second = '.AREG(1), .BREG(0), .CREG(0), .DREG(0), .ADREG(0), .MREG(0), .PREG(1), .INMODEREG(0), .OPMODEREG(0), ' \
                 '.ALUMODEREG(0), .CARRYINREG(0), .CARRYINSELREG(0), .USE_DPORT(0)'
        self.assertIn(first, text)
        self.assertIn(second, text)
        self.assertRegex(text, r'\.pcin\(\{(\w+)_dsp0_p\[47\], \1_dsp0_p\[46\], ')
        self.assertRegex(text, r"\.pcin\(\{1'b0, 1'b0, ")

    def test_pll_dividers_without_time(self):
        text, report, _ = self.build('artix7-pll')
        synth, = report['clock_synthesisers']
        self.assertEqual((synth['kind'], synth['multiply'], synth['divide']), ('PLLE2_ADV', 8, 1))
        self.assertEqual({k: v['divide'] for k, v in synth['outputs'].items()},
                         {'CLKFBOUT': 8, 'CLKOUT0': 8, 'CLKOUT1': 16, 'CLKOUT2': 32})
        self.assertRegex(text, r'wire \w+_pll_clkout0 = \w+_pll_locked & \w+_pll_in;')
        self.assertRegex(text, r"\w+_pll_clkout1_count == 16'd0\)")
        self.assertRegex(text, r"\w+_pll_clkout2_count == 16'd1\)")
        self.assertNotIn('xc7_clock_synth', text)

    def test_multiplied_and_shifted_clocks_become_ports_or_need_time(self):
        images = ROOT / 'tests/images'
        wanted = {'pll': ('PLLE2_ADV', 8, {'CLKFBOUT': (8, 0.0), 'CLKOUT0': (8, 0.0), 'CLKOUT1': (16, 0.0),
                                           'CLKOUT2': (4, 90.0)}),
                  'mmcm': ('MMCME2_ADV', 10, {'CLKFBOUT': (10, 0.0), 'CLKOUT0': (10, 0.0), 'CLKOUT1': (40, 0.0),
                                              'CLKOUT2': (5, 180.0)})}
        for name, (kind, multiply, outputs) in wanted.items():
            with tempfile.TemporaryDirectory() as work:
                arguments = (images / f'xc7-{name}.bit.gz', images / f'xc7-{name}.xdc', Path(work), self.PART)
                # without time the shifted output is an emulator clock of its own, with its phase
                _, _, untimed = xray.build(*arguments)
                shifted, = [k for k, v in outputs.items() if v[1]]
                made, = untimed['clock_synthesisers']
                self.assertEqual(list(made['ports']), [shifted], name)
                self.assertEqual(made['outputs'][shifted]['phase_degrees'], outputs[shifted][1], name)
                sources, _, report = xray.build(*arguments, timed=True)
                text = sources[0].read_text()
            synth, = report['clock_synthesisers']
            self.assertEqual((synth['kind'], synth['multiply']), (kind, multiply), name)
            self.assertEqual({k: (v['divide'], v['phase_degrees']) for k, v in synth['outputs'].items()}, outputs, name)
            self.assertIn(f'xc7_clock_synth #(.MULT({multiply}), .DIVCLK(1)', text)

    def test_packaged_wrappers_come_from_the_case_tool(self):
        for name, spec in xc7_block_cases.CASES.items():
            lanes = xc7_block_cases.Lanes(spec)
            self.assertEqual((ROOT / 'cases' / name / 'top.sv').read_text(),
                             lanes.comment() + lanes.wrapper('fpga_top', 'xc7_design', True), name)

    @unittest.skipUnless(shutil.which('iverilog') and shutil.which('yosys-config'), 'Icarus Verilog or Yosys is missing')
    def test_decoded_images_match_their_references_and_packaged_vectors(self):
        for name in xc7_block_cases.CASES:
            self.assertEqual((ROOT / 'cases' / name / 'vectors.csv').read_text(),
                             xc7_block_cases.run_reference(name, 300, False), name)
            self.assertEqual(xc7_block_cases.run_reference(name, 1500, True).strip().splitlines()[-1],
                             'mismatches 0', name)


class SevenSeriesFormatTests(unittest.TestCase):
    def test_constraint_lines_with_and_without_braces(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'p.xdc'
            path.write_text('set_property PACKAGE_PIN E3 [get_ports clk]\n'
                            'set_property -dict { PACKAGE_PIN H5 IOSTANDARD LVCMOS33 } [get_ports { led[0] }]\n')
            self.assertEqual(xray.read_constraints(path), [('E3', 'clk'), ('H5', 'led[0]')])

    def test_image_without_sync_word_is_rejected(self):
        with self.assertRaisesRegex(xray.Unsupported, 'no 7-series sync word'):
            xray.read_frames(bytes(64), {'global_clock_regions': {}})



class Virtex4StreamTests(unittest.TestCase):
    def test_frame_writes_are_split_from_the_stream(self):
        word = lambda *values: b''.join(value.to_bytes(4, 'big') for value in values)
        write = lambda register, count: 1 << 29 | 2 << 27 | register << 13 | count
        stream = b'\xff' * 8 + virtex2.SYNC + word(write(12, 1), 0x0167c093, write(1, 1), 0x00400000, write(2, 0),
                                                   2 << 29 | 2 << 27 | 3, 7, 8, 9, write(4, 1), 13, 0xffffffff)
        self.assertEqual(virtex4.configuration(stream), (0x0167c093, [(0x00400000, (7, 8, 9))]))
        with self.assertRaisesRegex(virtex4.Unsupported, 'synchronisation'):
            virtex4.configuration(bytes(64))
        with self.assertRaisesRegex(virtex4.Unsupported, 'compressed'):
            virtex4.configuration(virtex2.SYNC + word(write(12, 1), 1, write(10, 1), 0))


@unittest.skipUnless(VIRTEX2 and public_images.present(PUBLIC, 'virtex4-ml401/'),
                     'PRJCOMBINE or the public images (tools/public_images.py, FPGA_PUBLIC_IMAGES) are missing')
class Virtex4ImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = PUBLIC / 'virtex4-ml401'
        cls.db = virtex4.Database()
        cls.design = virtex4.Design(cls.db, (cls.folder / 'system.bit').read_bytes())

    def pins(self, temp, *names):
        wanted = [line for line in (self.folder / 'pins.ucf').read_text().splitlines()
                  if line.startswith('NET') and 'LOC' in line and line.split('"')[1] in names]
        self.assertEqual(len(wanted), len(names))
        path = Path(temp) / 'pins.ucf'
        path.write_text('\n'.join(wanted) + '\n')
        return path

    def test_every_frame_and_every_routing_setting_of_the_vendor_image_is_placed(self):
        design = self.design
        self.assertEqual((design.part, design.width, design.height, len(design.frame), design.written), ('xc4vlx25', 35, 96, 5892, 5892))
        unknown = [tile.kind for tile in design.tiles for bits, sources in self.db.classes[tile.kind].muxes.values()
                   if design.value(tile, bits) not in sources]
        self.assertEqual(unknown, [])
        self.assertFalse(any(len(drivers) > 1 for drivers in design.long.values()))
        netlist = virtex4.Netlist(design)
        self.assertEqual(len(netlist.pads), 448)
        self.assertEqual(netlist.pads[(4, 7)], (17, 27, 1))            # AE14, the board's 100 MHz clock, on a global clock pad

    def test_constant_and_clock_outputs_agree_with_the_source(self):
        with tempfile.TemporaryDirectory() as temp:
            names = ('clkin', 'sram_clk', 'phy_mii_clk', 'flash_adr(0)', 'flash_adr(22)', 'flash_adr(23)', 'flash_adr(24)')
            (source,), _, report = virtex4.build(self.folder / 'system.bit', self.pins(temp, *names), Path(temp), 'xc4vlx25-ff668')
            text = source.read_text()
            self.assertEqual((report['luts'], report['flip_flops']), (0, 0))
            self.assertRegex(text, r"assign sram_clk = x17y27_pad1;")
            for name in names[2:]:
                self.assertIn(f"assign {name if '(' not in name else chr(92) + name + ' '} = 1'b0;", text)

    @unittest.skipUnless(shutil.which('iverilog'), 'Icarus Verilog is missing')
    def test_activity_counter_matches_its_source_through_carry_and_pad_register(self):
        with tempfile.TemporaryDirectory() as temp:
            pins = self.pins(temp, 'clkin', 'uart_rxd', 'led(1)')
            (source,), _, report = virtex4.build(self.folder / 'system.bit', pins, Path(temp), 'xc4vlx25-ff668')
            self.assertEqual((report['luts'], report['carry_chains'], report['flip_flops']), (25, 9, 20))
            bench = Path(temp) / 'bench.v'
            bench.write_text("""`timescale 1ns/1ps
module bench;                                  // the reference is the receive indicator of the design's system.v
reg clk = 0, rxd = 0; wire led; integer i, bad = 0, lit = 0, seed = 7, pulse = 40;
v4_design dut(.clkin(clk), .uart_rxd(rxd), .\\led(1) (led));
reg [18:0] rxcounter; reg rxled;
always @(posedge clk) begin
  if (~rxd) rxcounter <= {19{1'b1}}; else if (rxcounter != 19'd0) rxcounter <= rxcounter - 19'd1;
  rxled <= rxcounter != 19'd0;
end
initial begin
  for (i = 0; i < 1500000; i = i + 1) begin
    #5 clk = 1; #5 clk = 0;
    if (i == 8) rxd = 1;
    if (i == pulse) rxd = 0;
    if (i == pulse + 3) begin rxd = 1; pulse = i + 200000 + ($random(seed) & 32'h000fffff); end
    if (i > 12) begin lit = lit + led; if (led !== rxled) bad = bad + 1; end
  end
  $display("bad=%0d lit=%0d", bad, lit); $finish;
end
endmodule
""")
            binary = Path(temp) / 'bench.vvp'
            subprocess.run(['iverilog', '-g2005', '-o', str(binary), str(bench), str(source)], check=True)
            out = subprocess.run(['vvp', str(binary)], check=True, capture_output=True, text=True).stdout
        match = re.search(r'bad=(\d+) lit=(\d+)', out)
        self.assertEqual(match[1], '0', out)
        self.assertTrue(500000 < int(match[2]) < 1400000, out)

    def test_unmodelled_blocks_and_a_wrong_device_are_refused_by_name(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, 'the case names xc4vlx60'):
                virtex4.build(self.folder / 'system.bit', self.pins(temp, 'clkin'), Path(temp), 'xc4vlx60-ff668')
            with self.assertRaisesRegex(virtex4.Unsupported, 'Unresolved active resource'):
                virtex4.build(self.folder / 'system.bit', self.pins(temp, 'clkin', 'uart_rxd', 'uart_txd'), Path(temp), 'xc4vlx25-ff668')
            with self.assertRaisesRegex(virtex4.Unsupported, 'pads without a name'):
                virtex4.build(self.folder / 'system.bit', self.pins(temp, 'clkin', 'led(1)'), Path(temp), 'xc4vlx25-ff668')
        with self.assertRaisesRegex(virtex4.Unsupported, 'No Virtex-4 device'):
            self.db.device(0x0127e093)


if __name__ == '__main__':
    unittest.main()


class Spartan6TextTests(unittest.TestCase):
    def test_blocks_statements_and_second_bodies_are_read(self):
        root = combine.parse_text("""
            intdb {  // comment
                wire A: mux;
                tile_slot INT {
                    tile_class T {
                        cell CELL;
                        bitrect MAIN: Vertical (22, rev 64);
                        switchbox S {
                            mux A @[MAIN[1][2], !MAIN[3][4]] {
                                B = 0b10,
                                off = 0b00,
                            }
                            permabuf C = D;
                        }
                        test_mux M @[MAIN[0][0]] {
                            primary = 0b0,
                        } {
                            OUT[0] = OUT_BEL[0] || [OUT_TEST[0]];
                        }
                    }
                }
            }""")
        tile = combine.TileClass('INT', root.one('intdb').one('tile_slot INT').one('tile_class T'))
        self.assertEqual(tile.rects['MAIN'], ('Vertical', 22, False, 64, True))
        self.assertEqual(tile.muxes['A'], ([('MAIN', 1, 2, False), ('MAIN', 3, 4, True)], {2: 'B', 0: 'off'}))
        self.assertEqual(tile.fixed, {'C': 'D', 'OUT[0]': 'OUT_BEL[0]'})

    def test_indexed_rectangles_and_constraints(self):
        self.assertEqual(combine.bit_list('@[MAIN[2][3][4], !CLK[0][5][6]]'),
                         [('MAIN[2]', 3, 4, False), ('CLK[0]', 5, 6, True)])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'pins.ucf'
            path.write_text('NET CLK LOC="P94" | IOSTANDARD=LVTTL;\nNET "LED<0>" LOC = P123;\n# NET X LOC="P1";\n')
            self.assertEqual(combine.read_constraints(path), [('CLK', 'P94'), ('LED<0>', 'P123')])

    def test_an_image_without_a_synchronisation_word_is_refused(self):
        with self.assertRaisesRegex(combine.Unsupported, 'synchronisation'):
            combine.configuration(bytes(64))


@unittest.skipUnless(COMBINE, 'PRJCOMBINE_SPARTAN6 does not point at the Project Combine Spartan-6 database')
class Spartan6ImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = combine.Database()

    def build(self, image, constraints, temp):
        return combine.build(image, constraints, Path(temp), 'xc6slx9-tqg144')

    def test_database_is_the_pinned_one_and_names_the_device(self):
        self.assertEqual(self.db.sha256, combine.DATABASE_SHA256)
        self.assertEqual(self.db.device(0x24001093)[0], 'xc6slx9')
        self.assertEqual(self.db.classes['INT'].rects['MAIN'][1], 22)
        with self.assertRaisesRegex(combine.Unsupported, 'identification code'):
            self.db.device(0x12345678)

    def test_pad_section_and_clock_path_of_the_chaser(self):
        design = combine.Design(self.db, (ROOT / 'cases/spartan-chaser/knightrider.bit').read_bytes())
        self.assertEqual((design.width, design.height, design.pad_section), (17, 64, 14336))
        source = design.source('IMUX_CLK[1]', 10, 57)
        self.assertEqual((source[0], source[1].kind, source[2:]), ('bel', 'CLKC', ('BUFGMUX[1]', 'O')))
        netlist = combine.Netlist(design)
        self.assertEqual(netlist.pad_cell('IOB_E35_0'), (16, 35, 0))
        self.assertEqual(netlist.pad_cell('IOB_N15_2'), (15, 63, 0))
        self.assertEqual(netlist.pad_cell('IOB_S14_1'), (14, 1, 1))
        pad = netlist.tile_at((16, 35), ('IOB',))
        self.assertNotEqual(netlist.attribute(pad, 'IOB[0]', 'IBUF_MODE'), 'NONE')
        self.assertEqual(netlist.attribute(netlist.tile_at((9, 62), ('IOB',)), 'IOB[0]', 'OUTPUT_ENABLE'), 1)

    def test_chaser_netlist(self):
        case = ROOT / 'cases/spartan6-chaser-image'
        with tempfile.TemporaryDirectory() as temp:
            (source,), _, report = self.build(ROOT / 'cases/spartan-chaser/knightrider.bit', case / 'pins.ucf', temp)
            text = source.read_text()
        self.assertEqual((report['luts'], report['carry_chains'], report['flip_flops'], report['inputs_assumed_high']),
                         (45, 11, 30, 0))
        self.assertIn('input CLK;', text)
        self.assertRegex(text, r"reg x9y55_s0_aq = 1'b1;")              # LED 7 starts lit
        self.assertRegex(text, r'posedge x\d+y\d+_s\d_\wq_clk, posedge')   # asynchronous reset
        self.assertIn('wire x15y63_pad0 = RESET_;', text)

    @unittest.skipUnless(shutil.which('iverilog') and LAB.is_dir(), 'Icarus Verilog or the lab images are missing')
    def test_breathing_led_matches_its_source(self):
        with tempfile.TemporaryDirectory() as temp:
            (source,), _, report = self.build(LAB / 'breathingled.bit', LAB / 'papilio-pro.ucf', temp)
            bench = Path(temp) / 'bench.v'
            leds = ', '.join(f'.\\LED<{i}> (b[{i}])' for i in range(8))
            bench.write_text(f"""`timescale 1ns/1ps
module bench;
reg clk = 0, rst = 1; wire [7:0] a, b; integer i, bad = 0, changes = 0; reg [7:0] last = 0;
breathingled gold(.clk(clk), .reset_(rst), .led(a));
s6_design dut(.CLK(clk), .RESET_(rst), {leds});
initial begin
  #3 rst = 0; #20 rst = 1;
  for (i = 0; i < 300000; i = i + 1) begin
    #5 clk = 1; #1 if (a !== b) bad = bad + 1;
    if (b !== last) changes = changes + 1; last = b; #4 clk = 0;
  end
  $display("bad=%0d changes=%0d", bad, changes); $finish;
end
endmodule
""")
            binary = Path(temp) / 'bench.vvp'
            xc7_block_cases.subprocess.run(['iverilog', '-g2012', '-o', str(binary), str(bench), str(source),
                                            str(LAB / 'breathing-led.v')], check=True)
            out = xc7_block_cases.subprocess.run(['vvp', str(binary)], check=True, capture_output=True, text=True).stdout
        match = re.search(r'bad=(\d+) changes=(\d+)', out)
        self.assertEqual(match[1], '0', out)
        self.assertGreater(int(match[2]), 1000)

    def test_hard_blocks_are_named_not_guessed(self):
        upstream = ROOT / 'cases/mandelbrot-video/upstream'
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(combine.Unsupported, r'Unresolved active resource: DSP X\d+Y\d+'):
                self.build(upstream / 'mandlebrottop.bit', upstream / 'constraints.ucf', temp)

    def test_wrong_device_and_missing_pad_names(self):
        case = ROOT / 'cases/spartan6-chaser-image'
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, 'the case names xc6slx16'):
                combine.build(ROOT / 'cases/spartan-chaser/knightrider.bit', case / 'pins.ucf', Path(temp), 'xc6slx16-csg324')
            short = Path(temp) / 'short.ucf'
            short.write_text('NET CLK LOC="P94";\nNET "LED<0>" LOC="P123";\n')
            with self.assertRaisesRegex(combine.Unsupported, 'pads without a name'):
                self.build(ROOT / 'cases/spartan-chaser/knightrider.bit', short, temp)


class Virtex2StreamTests(unittest.TestCase):
    def test_frame_writes_and_repeats_are_split_from_the_stream(self):
        word = lambda *values: b''.join(value.to_bytes(4, 'big') for value in values)
        write = lambda register, count: 1 << 29 | 2 << 27 | register << 13 | count
        stream = b'\xff' * 8 + virtex2.SYNC + word(write(14, 1), 0x0127e093, write(1, 1), 0x02000000, write(2, 0), 2 << 29 | 2 << 27 | 4,
                                                   1, 2, 3, 4, 0xdefc, write(1, 1), 0x02000200, write(10, 2), 0, 0, write(4, 1), 13, 0xffffffff)
        self.assertEqual(virtex2.configuration(stream), (0x0127e093, [(0x02000000, (1, 2, 3, 4)), (0x02000200, None)]))
        with self.assertRaisesRegex(virtex2.Unsupported, 'synchronisation'):
            virtex2.configuration(bytes(64))
        with self.assertRaisesRegex(virtex2.Unsupported, 'encrypted'):
            virtex2.configuration(virtex2.SYNC + word(write(14, 1), 1, write(12, 1), 0))


@unittest.skipUnless(VIRTEX2, 'PRJCOMBINE does not point at the Project Combine databases')
class Virtex2ImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = virtex2.Database()

    def test_database_names_the_devices_and_their_packages(self):
        name, chip, device = self.db.device(0x0127e093)
        self.assertEqual(name, 'xc2vp30')
        self.assertIn('bond ff896 = BOND47', device.lines)
        self.assertEqual(self.db.device(0x01008093)[0], 'xc2v40')
        self.assertEqual(self.db.classes['INT_CLB'].inverters['IMUX_CLK_OPTINV[0]'][0], 'IMUX_CLK[0]')
        self.assertEqual(self.db.connectors['TERM_W']['DBL_E1[0]'], ('reflect', 'DBL_W0[5]'))

    def simulate(self, temp, bench, sources):
        binary = Path(temp) / 'bench.vvp'
        (Path(temp) / 'bench.v').write_text(bench)
        subprocess.run(['iverilog', '-g2005', '-o', str(binary), str(Path(temp) / 'bench.v'), *map(str, sources)], check=True)
        return subprocess.run(['vvp', str(binary)], check=True, capture_output=True, text=True, cwd=temp).stdout

    @unittest.skipUnless(shutil.which('iverilog') and public_images.present(PUBLIC, 'virtex2p-keyb/'),
                         'Icarus Verilog or the public images (tools/public_images.py, FPGA_PUBLIC_IMAGES) are missing')
    def test_vendor_made_keyboard_image_matches_its_source(self):
        folder = PUBLIC / 'virtex2p-keyb'
        with tempfile.TemporaryDirectory() as temp:
            (source,), _, report = virtex2.build(folder / 'keyb.bit', folder / 'pins.ucf', Path(temp), 'xc2vp30-ff896')
            self.assertEqual((report['luts'], report['flip_flops'], report['block_rams'], report['inputs_assumed_high']),
                             (35, 25, 0, 0))
            leds = ', '.join(f'.\\led[{i}] (b[{i}])' for i in range(4))
            out = self.simulate(temp, f"""`timescale 1ns/1ps
module bench;
reg kb_clock = 1, data = 1; wire [3:0] a, b; integer i, k, bad = 0, lit = 0; reg [7:0] code; reg [10:0] frame;
keyb gold(.kb_clock(kb_clock), .data(data), .led(a));
v2_design dut(.kb_clock(kb_clock), .data(data), {leds});
initial begin
  for (k = 0; k < 400; k = k + 1) begin
    code = ($random & 3) == 0 ? $random : (($random & 1) ? 8'hF0 : (8'h16 + 8 * ($random & 7)));
    frame = {{1'b1, ^code ^ 1'b1, code, 1'b0}};
    for (i = 0; i < 11; i = i + 1) begin
      data = frame[i]; #20 kb_clock = 0; #5 if (a !== b) bad = bad + 1;
      #20 kb_clock = 1; #5 if (a !== b) bad = bad + 1;
    end
    if (a != 0) lit = lit + 1;
  end
  $display("bad=%0d lit=%0d", bad, lit); $finish;
end
endmodule
""", [source, folder / 'keyb.v'])
        match = re.search(r'bad=(\d+) lit=(\d+)', out)
        self.assertEqual(match[1], '0', out)
        self.assertGreater(int(match[2]), 20)

    @unittest.skipUnless(shutil.which('iverilog') and public_images.present(PUBLIC, 'virtex2p-text/'),
                         'Icarus Verilog or the public images (tools/public_images.py, FPGA_PUBLIC_IMAGES) are missing')
    def test_vendor_made_text_display_matches_its_source_through_block_ram_and_carry(self):
        folder = PUBLIC / 'virtex2p-text'
        with tempfile.TemporaryDirectory() as temp:
            (source,), _, report = virtex2.build(folder / 'mylab4.bit', folder / 'pins.ucf', Path(temp), 'xc2vp30-ff896')
            self.assertEqual((report['luts'], report['carry_chains'], report['flip_flops'], report['block_rams']), (83, 9, 50, 1))
            self.assertNotIn('unverified', report)
            shutil.copy(folder / 'font_rom.mif', temp)
            rom = Path(temp) / 'font_rom.v'               # stands in for the vendor core the source instantiates
            rom.write_text("""module font_rom(input clka, input [6:0] addra, output reg [7:0] douta);
reg [7:0] rom [0:127]; integer i;
initial begin douta = 0; for (i = 0; i < 128; i = i + 1) rom[i] = 0; $readmemb("font_rom.mif", rom, 0, 87); end
always @(posedge clka) douta <= rom[addra];
endmodule
""")
            colours = ', '.join(f'.\\{name}[{i}] (b[{base + i}])' for name, base in (('rd', 16), ('gr', 8), ('bl', 0))
                                for i in range(8))
            out = self.simulate(temp, f"""`timescale 1ns/1ps
module bench;
reg clk = 0, kb_clock = 1, data = 1; integer i, k, bad = 0, red = 0; reg [7:0] code; reg [10:0] frame;
wire vs, hs, pclk, cs, blnk; wire [7:0] rd, gr, bl; wire [28:0] a, b;
assign a = {{vs, hs, pclk, cs, blnk, rd, gr, bl}};
mylab4 gold(.kb_clock(kb_clock), .data(data), .clk(clk), .vs(vs), .hs(hs), .pclk(pclk), .cs(cs), .blnk(blnk), .rd(rd), .gr(gr), .bl(bl));
v2_design dut(.kb_clock(kb_clock), .data(data), .clk(clk), .vs(b[28]), .hs(b[27]), .pclk(b[26]), .cs(b[25]), .blnk(b[24]), {colours});
initial begin                                // the source has no reset: start its registers where the device does
  gold.vga_unit.pcount = 0; gold.vga_unit.pixel_clock = 0; gold.vga_unit.hsync_count = 0; gold.vga_unit.vsync_count = 0;
  gold.vga_unit.red = 0; gold.vga_unit.green = 0; gold.vga_unit.blue = 0; gold.vga_unit.hsync = 0; gold.vga_unit.vsync = 0;
end
always #5 clk = ~clk;
always @(negedge clk) begin if (a !== b) bad = bad + 1; if (gr == 0 && rd == 8'hff) red = red + 1; end
initial begin
  #1000000 code = 8'h1E; for (k = 0; k < 2; k = k + 1) begin
    frame = {{1'b1, ^code ^ 1'b1, code, 1'b0}};
    for (i = 0; i < 11; i = i + 1) begin data = frame[i]; #2003 kb_clock = 0; #2003 kb_clock = 1; end
    code = 8'hF0;
  end
end
initial begin #20000000; $display("bad=%0d red=%0d", bad, red); $finish; end
endmodule
""", [source, rom, folder / 'mylab4.v', folder / 'vga.v', folder / 'keyb.v'])
        match = re.search(r'bad=(\d+) red=(\d+)', out)
        self.assertEqual(match[1], '0', out)
        self.assertGreater(int(match[2]), 50)

    @unittest.skipUnless(public_images.present(PUBLIC, 'virtex2p-keyb/'), 'the public images are missing')
    def test_wrong_device_and_unnamed_pads_are_refused(self):
        folder = PUBLIC / 'virtex2p-keyb'
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, 'the case names xc2v1000'):
                virtex2.build(folder / 'keyb.bit', folder / 'pins.ucf', Path(temp), 'xc2v1000-fg456')
            short = Path(temp) / 'short.ucf'
            short.write_text('NET "led[0]" LOC = "AC4";\n')
            with self.assertRaisesRegex(virtex2.Unsupported, 'pads without a name'):
                virtex2.build(folder / 'keyb.bit', short, Path(temp), 'xc2vp30-ff896')
