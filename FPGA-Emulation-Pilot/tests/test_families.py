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
from tools import family_probe, xc7_patch
from xilinx import xray

FIXTURES = ROOT / 'tests/fixtures'
TRELLIS = shutil.which('ecpunpack')
ICESTORM = shutil.which('iceunpack') and shutil.which('icebox_vlog')
YOSYS = shutil.which('yosys-config')
XRAY = (Path(os.environ.get('XRAY_DB', '')) / 'artix7/xc7a50t/tilegrid.json').is_file() and \
    (Path(os.environ['XRAY_DB']) / 'spartan7/xc7s50/tilegrid.json').is_file()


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
