import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gowin import ff_probe, lut_probe
from spartan6 import mandelbrot_image
from spartan6.decode_capture import configuration_frames
from tools.reference_capture import vhdl_palettes


class SpartanImageTests(unittest.TestCase):
    source = ROOT / 'cases/mandelbrot-video/upstream'
    image = source / 'mandlebrottop.bit'
    mapping = ROOT / 'spartan6/capture-map.json'

    def test_all_physical_blocks_against_native_decoder(self):
        baseline = json.loads((ROOT / 'evidence/bram-reference.json').read_bytes())
        raw = self.image.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), baseline['image_sha256'])
        blocks = mandelbrot_image.bram_words(configuration_frames(raw)[1])
        hashes = {}
        for i, block in enumerate(blocks):
            self.assertEqual(len(block), 1024)
            encoded = b''.join(word.to_bytes(3, 'big') for word in block)
            hashes[f'{i//8},{i%8}'] = hashlib.sha256(encoded).hexdigest()
        self.assertEqual(hashes, baseline['sha256_by_row_site'])

    def test_all_emitted_rgb_values_against_vhdl(self):
        with tempfile.TemporaryDirectory() as work:
            _, assets, _ = mandelbrot_image.build(self.image, self.mapping, Path(work), ['palettes'])
            words = [int(line, 16) for line in assets[0].read_text().splitlines()]
        self.assertEqual(len(words), 13*512)
        for i, expected in enumerate(vhdl_palettes(self.source)):
            self.assertEqual([word & 0xfff for word in words[512*i:512*i+256]], expected)

    def test_data_and_parity_order(self):
        payload = bytearray(mandelbrot_image.BLOCK_BYTES * mandelbrot_image.BLOCK_COUNT)
        # Assemble an entire group MSB-first with distinct 2-bit parity values.
        original = [0x01234, 0x15678, 0x29abc, 0x3def0]
        payload[18:27] = int(''.join(f'{word:018b}' for word in original), 2).to_bytes(9, 'big')
        self.assertEqual(mandelbrot_image.bram_words(payload)[0][:4], original)

    def test_unsupported_image_and_truncated_frames(self):
        chaser = ROOT / 'cases/spartan-chaser/knightrider.bit'
        with tempfile.TemporaryDirectory() as work, self.assertRaisesRegex(ValueError, 'Unsupported image'):
            mandelbrot_image.build(chaser, self.mapping, Path(work), ['capture'])
        with self.assertRaisesRegex(ValueError, 'Truncated'):
            configuration_frames(self.image.read_bytes()[:5000])
        with self.assertRaisesRegex(ValueError, '32 complete'):
            mandelbrot_image.bram_words(bytes(2304))


class TangImageTests(unittest.TestCase):
    def test_ff_and_pad_bits_for_all_variants(self):
        directory = ROOT.parent / 'TangNano20K-Renode/mapping-evidence/feature-sweep'
        mapping = json.loads((directory / 'feature-fuse-map.json').read_bytes())
        self.assertEqual(len(mapping['variants']), 12)
        for entry in mapping['variants']:
            with self.subTest(image=entry['name']):
                raw = (directory / (entry['name'] + '.fs')).read_bytes()
                decoded = ff_probe.controls(raw, mapping)
                self.assertEqual(decoded, {k: entry[k] for k in ('falling', 'asynchronous', 'set_high', 'pull')})

    def test_all_files_at_both_placements(self):
        root = ROOT.parent / 'TangNano20K-Renode'
        for campaign in ('lut-sweep', 'lut-sweep-fixed'):
            directory = root / 'mapping-evidence' / campaign
            mapping_file = directory / 'lut-fuse-map.json'
            mapping = json.loads(mapping_file.read_bytes())
            lut_probe.validate_routes(mapping, mapping_file, root/'mapping-fixtures/lut_probe.cst')
            self.assertEqual(len(mapping['variants']), 19)
            for entry in mapping['variants']:
                with self.subTest(campaign=campaign, image=entry['name']):
                    raw = (directory / (entry['name'] + '.fs')).read_bytes()
                    self.assertEqual(hashlib.sha256(raw).hexdigest(), entry['bitstream_sha256'])
                    observed = lut_probe.decode_init(raw, mapping)
                    self.assertEqual(observed, 0x6996 ^ entry['xor'])


if __name__ == '__main__':
    unittest.main()
