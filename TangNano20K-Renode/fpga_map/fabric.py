"""Map decoded Gowin configuration frames onto the Apicula fabric database."""

from bisect import bisect_right
from collections import Counter
import gzip
from importlib.metadata import version
from importlib.resources import as_file, files
import json
from pathlib import Path
import tempfile

from .common import FAMILY, IDCODE, PART, digest, tool, run_logged, write_json


def apicula_version():
    try:
        return version("apycula")
    except ImportError as error:
        raise ValueError("Install the mapping toolchain with pip install -r mapping-requirements.txt.") from error


def database():
    apicula_version()
    from apycula.chipdb import load_chipdb

    with as_file(files("apycula").joinpath(f"{FAMILY}.msgpack.xz")) as path:
        return load_chipdb(path), digest(path)


def read_bitmap(path):
    apicula_version()
    import numpy as np
    from apycula.bslib import read_bitstream

    try:
        bitmap, header, footer, slots = read_bitstream(str(path))
        identified = [int.from_bytes(word, "big") & 0xFFFFFFFF
                      for word in header if len(word) == 8 and word[0] == 6]
        if identified != [IDCODE]:
            raise ValueError(f"{path.name} does not contain the expected GW2A-18 family header.")
        payload = np.asarray(bitmap, dtype=np.uint8)
        if payload.ndim != 2 or not payload.size:
            raise ValueError(f"{path.name} contains no valid frame matrix.")
    except (AssertionError, IndexError, UnboundLocalError, ValueError) as error:
        raise ValueError(f"Cannot decode {path}: {error}") from error
    return payload, header, footer, {slot: np.asarray(data, dtype=np.uint8) for slot, data in slots.items()}


def plain(value):
    """JSON representation for the selected Apicula tables, including tuple-keyed records."""
    if isinstance(value, dict):
        return {",".join(str(p) for p in key) if isinstance(key, tuple) else str(key): plain(item)
                for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (set, frozenset)):
        return [plain(item) for item in sorted(value, key=str)]
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    return value


def inventory(destination):
    device, hash_value = database()
    tiles = {
        index: {
            "width": tile.width, "height": tile.height,
            "bels": {name: vars(bel) for name, bel in tile.bels.items()},
            "pips": tile.pips, "clock_pips": tile.clock_pips,
            "unrouted_pip_defaults": tile.alonenode, "long_wire_defaults": tile.alonenode_6,
            "constant_fuses": device.const.get(index, []),
            "longfuses": device.longfuses.get(index, {}),
            "shortval": device.shortval.get(index, {}), "longval": device.longval.get(index, {}),
        }
        for index, tile in device.tiles.items()
    }
    out = {
        "schema": 1, "part": PART, "family": FAMILY,
        "provenance": {"dataset": "YosysHQ Project Apicula", "version": apicula_version(),
                       "database_sha256": hash_value, "classification": "imported database"},
        "coordinates": {"index_base": 0, "tile_pair_order": ["row", "column"],
                        "bit_pair_order": ["row", "column"]},
        "summary": {
            "grid_rows": device.rows, "grid_columns": device.cols, "bitmap_rows": device.height,
            "bitmap_columns": device.width, "tile_locations": sum(len(row) for row in device.grid),
            "tile_types": len(tiles), "always_connected_nodes": len(device.nodes),
            "package_variants": sorted(device.packages),
            "tile_type_occurrences": Counter(tile for row in device.grid for tile in row),
        },
        "tile_grid": device.grid, "tile_types": tiles, "tile_classes": device.tile_types,
        "nodes": device.nodes, "hclk_pips": device.hclk_pips, "site_extras": device.extra_func,
        "feature_codes": device.logicinfo, "package_pinout": device.pinout,
        "packages": device.packages, "package_internal_nets": device.sip_cst,
        "clock_segments": device.segments, "bank_tiles": device.bank_tiles,
        "pin_banks": device.pin_bank, "pad_pll": device.pad_pll, "device_flags": device.chip_flags,
    }
    write_catalog(destination, out)
    return out["summary"]


def write_catalog(destination, data):
    destination.parent.mkdir(parents=True, exist_ok=True)
    data = plain(data)
    if destination.suffix != ".gz":
        write_json(destination, data)
        return
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as pending:
        temporary = Path(pending.name)
        try:
            with gzip.GzipFile(filename="", mode="wb", fileobj=pending, mtime=0) as compressed:
                compressed.write(json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8"))
        except Exception:
            pending.close()
            temporary.unlink()
            raise
    try:
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def offsets(lengths):
    position = 0
    values = []
    for length in lengths:
        values.append(position)
        position += length
    return values, position


class FrameGeometry:
    def __init__(self, device):
        self.device = device
        self.row_offsets, self.height = offsets(device[row, 0].height for row in range(device.rows))
        self.column_offsets = [
            offsets(device[row, col].width for col in range(device.cols))
            for row in range(device.rows)
        ]

    def locate(self, row, column):
        if row >= self.height:
            return {"region": "trailing_frames"}
        tile_row = bisect_right(self.row_offsets, row) - 1
        starts, width = self.column_offsets[tile_row]
        if column >= width:
            return {"region": "outside_tile_columns"}
        tile_col = bisect_right(starts, column) - 1
        return {"region": "tile", "tile": [tile_row, tile_col],
                "tile_type": self.device[tile_row, tile_col].ttyp,
                "tile_bit": [row - self.row_offsets[tile_row], column - starts[tile_col]]}


def lut_catalog(destination):
    import re

    device, hash_value = database()
    geometry = FrameGeometry(device)
    sites = {}
    incomplete = []
    for row in range(device.rows):
        for column in range(device.cols):
            tile = device[row, column]
            x = geometry.column_offsets[row][0][column]
            y = geometry.row_offsets[row]
            for name, bel in tile.bels.items():
                if re.fullmatch(r"LUT[0-7]", name) is None:
                    continue
                site = f"X{column}Y{row}/{name}"
                table = [[(y + bit_y, x + bit_x) for bit_y, bit_x in sorted(bel.flags.get(bit, []))]
                         for bit in range(16)]
                if any(not entry for entry in table):
                    incomplete.append(site)
                sites[site] = table
    write_catalog(destination, {"schema": 1, "part": PART, "apycula": apicula_version(),
                                "database_sha256": hash_value, "classification": "imported database",
                                "coordinates": "zero-based Apicula decoded bitmap row,column",
                                "entries": "array index is LUT INIT bit; each entry lists its fuse coordinates",
                                "polarity": "Apicula GW2A-18C LUT packer asserts the listed fuse for INIT bit zero",
                                "site_count": len(sites), "incomplete_sites": incomplete, "sites": sites})
    return len(sites), len(incomplete)


def compare(left, right, geometry, limit):
    import numpy as np

    a, a_header, a_footer, a_slots = left
    b, b_header, b_footer, b_slots = right
    if a.shape != b.shape:
        raise ValueError(f"Frame dimensions differ ({a.shape} and {b.shape}). Compare matching layouts.")
    change_rows, change_columns = np.nonzero(a != b)
    result = {
        "bitmap_shape": list(a.shape),
        "header_changed": a_header != b_header,
        "footer_changed": a_footer != b_footer,
        "changed_slots": [slot for slot in sorted(set(a_slots) | set(b_slots))
                          if slot not in a_slots or slot not in b_slots
                          or not np.array_equal(a_slots[slot], b_slots[slot])],
        "changed_bits": len(change_rows), "bits": [],
    }
    tile_counts = Counter()
    for index, (row, column) in enumerate(zip(change_rows, change_columns)):
        row, column = int(row), int(column)
        at = geometry.locate(row, column)
        tile_counts[tuple(at.get("tile", (at["region"],)))] += 1
        if index < limit:
            result["bits"].append({"frame_bit": [row, column], "from": int(a[row, column]),
                                   "to": int(b[row, column]), **at})
    result["tiles"] = [{"site": list(tile), "count": count} for tile, count in tile_counts.items()]
    result["coordinates_truncated"] = len(change_rows) > limit
    return result


def compare_files(left, right, limit):
    device, hash_value = database()
    return {"schema": 1, "family": FAMILY, "database_sha256": hash_value, "apycula": apicula_version(),
            "a": {"name": left.name, "sha256": digest(left)}, "b": {"name": right.name, "sha256": digest(right)},
            **compare(read_bitmap(left), read_bitmap(right), FrameGeometry(device), limit)}


def unpack(bitstream, destination, executable, timeout):
    read_bitmap(bitstream)
    destination.parent.mkdir(parents=True, exist_ok=True)
    # A failed decode cannot replace a known-good HDL file.
    with tempfile.TemporaryDirectory(prefix="gowin-unpack-", dir=destination.parent) as scratch:
        temporary = Path(scratch) / "decoded.v"
        run_logged([tool(executable), "-d", FAMILY, "-o", str(temporary), str(bitstream.resolve())],
                   destination.with_suffix(".unpack.log"), timeout)
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise ValueError("gowin_unpack did not generate Verilog.")
        temporary.replace(destination)
    return destination
