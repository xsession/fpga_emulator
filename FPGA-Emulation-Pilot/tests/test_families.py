import csv
import gzip
import os
import re
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import netlist_entry
from lattice import icestorm, trellis
from tools import family_probe, xc7_block_cases, xc7_patch
from xilinx import spartan6 as combine, xray

FIXTURES = ROOT / 'tests/fixtures'
TRELLIS = shutil.which('ecpunpack')
ICESTORM = shutil.which('iceunpack') and shutil.which('icebox_vlog')
YOSYS = shutil.which('yosys-config')
XRAY = (Path(os.environ.get('XRAY_DB', '')) / 'artix7/xc7a50t/tilegrid.json').is_file() and \
    (Path(os.environ['XRAY_DB']) / 'spartan7/xc7s50/tilegrid.json').is_file()
COMBINE = (Path(os.environ.get('PRJCOMBINE_SPARTAN6', '')) / 'spartan6.txt').is_file() or \
    Path(os.environ.get('PRJCOMBINE_SPARTAN6', '')).is_file()
LAB = ROOT.parent / 'Spartan6-Lab/bitstream/example'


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
            memory.write_text(text.replace('endmodule', '  twentynm_ram_block ram (.clk0(clk));\nendmodule', 1))
            with self.assertRaisesRegex(ValueError, 'no simulation model for twentynm_ram_block'):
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
            sources, _, report = xray.build(next(case.glob('*.bit.gz')), case / 'pins.xdc', Path(work), self.PART,
                                            timed=timed)
            return sources[0].read_text(), report, sources

    def test_every_block_case_is_read_without_unexplained_bits(self):
        counts = {'artix7-bram': ('block_rams', 1), 'artix7-bram-shapes': ('block_rams', 7),
                  'artix7-lutram': ('lut_memories', 21), 'artix7-ddr': ('pad_ddr_registers', 4),
                  'artix7-dsp': ('dsp_slices', 2), 'artix7-tristate': ('flip_flops', 2), 'artix7-pll': ('flip_flops', 12)}
        for name in xc7_block_cases.CASES:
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

    def test_multiplied_and_shifted_clocks_need_time(self):
        images = ROOT / 'tests/images'
        wanted = {'pll': ('PLLE2_ADV', 8, {'CLKFBOUT': (8, 0.0), 'CLKOUT0': (8, 0.0), 'CLKOUT1': (16, 0.0),
                                           'CLKOUT2': (4, 90.0)}),
                  'mmcm': ('MMCME2_ADV', 10, {'CLKFBOUT': (10, 0.0), 'CLKOUT0': (10, 0.0), 'CLKOUT1': (40, 0.0),
                                              'CLKOUT2': (5, 180.0)})}
        for name, (kind, multiply, outputs) in wanted.items():
            with tempfile.TemporaryDirectory() as work:
                arguments = (images / f'xc7-{name}.bit.gz', images / f'xc7-{name}.xdc', Path(work), self.PART)
                with self.assertRaisesRegex(xray.Unsupported, 'needs a simulator that keeps time'):
                    xray.build(*arguments)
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
