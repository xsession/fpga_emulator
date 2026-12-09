"""Import the verified Papilio Duo image using its placement and routing map."""
import hashlib
import json
from pathlib import Path

from .decode_capture import configuration_frames, emit_frames


FRONTEND = 'xc6slx9-mandelbrot'
IMAGE_SHA256 = 'ff774939f0e6814e089e2634825924b5ca0661e10ab63a872f1cf5186248d8c4'
BLOCK_BYTES = 18 * 130
BLOCK_COUNT = 32


def bram_words(payload):
    """Unpack each group of four adjacent 18-bit data-plus-parity words."""
    if payload is None or len(payload) != BLOCK_COUNT * BLOCK_BYTES:
        raise ValueError('Expected 32 complete XC6SLX9 block RAMs')
    blocks = []
    for base in range(0, len(payload), BLOCK_BYTES):
        # A site has 18 pad bytes on either side of 1024 big-endian 18-bit words.
        data = payload[base + 18:base + BLOCK_BYTES - 18]
        words = []
        for offset in range(0, len(data), 9):
            packed = int.from_bytes(data[offset:offset + 9], 'big')
            words.extend((packed >> shift) & 0x3ffff for shift in (54, 36, 18, 0))
        blocks.append(words)
    return blocks


def build(image, route_map, output, modules):
    if (not isinstance(modules, list) or not modules or any(m not in ('capture', 'palettes') for m in modules)
            or len(set(modules)) != len(modules)):
        raise ValueError('The Mandelbrot importer supports the capture and palettes modules')
    raw = image.read_bytes()
    image_hash = hashlib.sha256(raw).hexdigest()
    if image_hash != IMAGE_SHA256:
        raise ValueError(f'Unsupported image {image_hash}. The {FRONTEND} routing map requires {IMAGE_SHA256}.')
    mapping = route_map.read_bytes()
    sidecar = json.loads(mapping)
    if sidecar['image_sha256'] != image_hash:
        raise ValueError('The routing map and input image describe different configurations')
    frames, payload = configuration_frames(raw)
    report = dict(frontend=FRONTEND, image_sha256=image_hash, map_sha256=hashlib.sha256(mapping).hexdigest())
    sources, assets = [], []
    if 'capture' in modules:
        source, capture = emit_frames(frames, sidecar)
        path = output / 's6_capture.sv'
        path.write_text(source)
        sources.append(path)
        report['capture'] = {k: capture[k] for k in ('reachable_states', 'state_condition_byte_combinations')}
    if 'palettes' in modules:
        blocks = bram_words(payload)
        layout = sidecar['palette_banks']
        if (len(layout) != 13 or len({tuple(bank[1:]) for bank in layout}) != 13 or
                any(not 0 <= row < 4 or not 0 <= site < 8 or base not in (0, 512)
                    for _, row, site, base in layout)):
            raise ValueError('Invalid palette bank layout')
        memory = output / 's6_palettes.hex'
        with memory.open('w', newline='\n') as stream:
            for _, row, site, base in layout:
                words = blocks[row*8 + site][base:base + 512]
                stream.writelines(f'{word:05x}\n' for word in words)
        assets.append(memory)
        sources.append(Path(__file__).with_name('palette_rom.sv'))
        report['palettes'] = dict(blocks_unpacked=len(blocks), words_per_block=1024, bits_per_word=18,
                                  banks=[entry[0] for entry in layout], words_per_bank=512,
                                  visible_entries_per_bank=256)
    return sources, assets, report
