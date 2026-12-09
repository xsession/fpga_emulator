"""Uncompressed GW2A-18C frame and routing access for the calibrated probes."""
import hashlib
import json
import re

ROWS, COLUMNS = 1342, 3376


def image_frames(raw):
    frames = [line for line in raw.splitlines() if len(line) == COLUMNS + 64]
    if len(frames) != ROWS:
        raise ValueError('Expected the uncompressed 1342-frame GW2A-18C image')
    return frames


def fuse_changed(frames, fuse):
    row, column = fuse['frame_bit']
    if not (0 <= row < ROWS and 0 <= column < COLUMNS and {fuse['from'], fuse['to']} == {0, 1}):
        raise ValueError(f'Invalid Tang fuse at ({row}, {column})')
    # Apicula numbers bitmap columns in the reverse direction to the FS
    # data string. Each frame has 64 transport bits after its payload.
    raw_bit = frames[row][COLUMNS - 1 - column] - ord('0')
    if raw_bit not in (0, 1):
        raise ValueError('Non-binary Tang fuse')
    return raw_bit ^ fuse['from']


def identify(image, maps):
    raw = image.read_bytes()
    image_hash = hashlib.sha256(raw).hexdigest()
    for path in maps:
        data = path.read_bytes()
        mapping = json.loads(data)
        if mapping['family'] != 'GW2A-18C':
            raise ValueError('Expected a GW2A-18C probe map')
        if any(entry['bitstream_sha256'] == image_hash for entry in mapping['variants']):
            report = dict(image_sha256=image_hash, map_sha256=hashlib.sha256(data).hexdigest(),
                          routed_sha256=mapping['routed_sha256'], part=mapping['part'])
            return raw, path, mapping, report
    raise ValueError(f'Unsupported image {image_hash}. Supply a calibrated Tang probe image.')


def routed_circuit(mapping, route_map):
    routed = route_map.with_name('routed.json').read_bytes()
    if hashlib.sha256(routed).hexdigest() != mapping['routed_sha256']:
        raise ValueError('Tang placement differs from the calibrated routing')
    circuit, = json.loads(routed)['modules'].values()
    return circuit


def package_pins(constraints):
    entries = re.findall(r'IO_LOC\s+"([^"]+)"\s+(\d+);', constraints.read_text())
    return {name: int(pin) for name, pin in entries}
