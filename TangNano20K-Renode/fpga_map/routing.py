"""Audit nextpnr programmed routes against a GW2A-18C frame bitmap."""

import json
import re
from collections import Counter

from .common import FAMILY, PART, digest, write_json
from .experiment import top_module
from .fabric import FrameGeometry, apicula_version, database, read_bitmap

PIP = re.compile(r"X(\d+)Y(\d+)/(\w+)/(\w+)")
ISOLATION = re.compile(r"X(\d+)Y(\d+)/(\w+)")


def tile_at(device, row, column):
    if not (0 <= row < device.rows and 0 <= column < device.cols):
        raise ValueError(f"Route tile X{column}Y{row} is outside the {FAMILY} fabric.")
    return device[row, column]


def pip_fuses(tile, sink, source):
    if sink.startswith("XD"):
        return "dff_local_or_passthrough", ()
    if sink in tile.clock_pips:
        clock = tile.clock_pips[sink].get(source)
        return ("clock_mux", clock) if clock is not None else ("unresolved_clock_mux", ())
    if sink in {"FCLKA", "FCLKB"}:
        return "dedicated_fast_clock", ()
    data = tile.pips.get(sink, {}).get(source)
    if data is None:
        return "unresolved_mux", ()
    bits = set(data)
    for connected_sources, defaults in tile.alonenode.get(sink, []):
        if source not in connected_sources:
            bits.update(defaults)
    return "data_mux", bits


def device_bits(geometry, bitmap, row, column, coords):
    origin_row = geometry.row_offsets[row]
    origin_column = geometry.column_offsets[row][0][column]
    results = []
    for local_row, local_column in sorted(coords):
        frame_row, frame_column = origin_row + local_row, origin_column + local_column
        results.append({"tile_bit": [local_row, local_column], "frame_bit": [frame_row, frame_column],
                        "expected": 1, "observed": int(bitmap[frame_row, frame_column])})
    return results


def route_entries(module, device, geometry, bitmap, net_filter):
    for name, net in module["netnames"].items():
        if net_filter and name != net_filter:
            continue
        attributes = net.get("attributes", {})
        fields = attributes.get("ROUTING", "").strip()
        if fields:
            triplets = fields.split(";")
            if len(triplets) % 3:
                raise ValueError(f"Malformed nextpnr ROUTING field for net {name}.")
            for wire, pip, strength in zip(triplets[::3], triplets[1::3], triplets[2::3]):
                if not pip:
                    continue
                match = PIP.fullmatch(pip)
                if not match:
                    kind = "router_alias" if "DUMMY" in pip else "unresolved_pip_syntax"
                    yield {"net": name, "pip": pip, "wire": wire, "strength": strength,
                           "kind": kind, "bits": []}
                    continue
                column, row = int(match[1]), int(match[2])
                sink, source = match[3], match[4]
                tile = tile_at(device, row, column)
                kind, coords = pip_fuses(tile, sink, source)
                yield {"net": name, "pip": pip, "wire": wire, "strength": strength,
                       "kind": kind, "tile": [row, column], "source": source, "destination": sink,
                       "bits": device_bits(geometry, bitmap, row, column, coords)}
        for part in attributes.get("SEG_WIRES_TO_ISOLATE", "").split(";"):
            if not part:
                continue
            match = ISOLATION.fullmatch(part)
            if not match:
                raise ValueError(f"Malformed isolation entry for {name}: {part}")
            column, row = int(match[1]), int(match[2])
            tile = tile_at(device, row, column)
            locations = tile.alonenode_6.get(match[3], [])
            kind = "segment_isolation" if len(locations) == 1 else "unresolved_segment_isolation"
            coords = locations[0][1] if len(locations) == 1 else ()
            yield {"net": name, "wire": part, "kind": kind, "tile": [row, column],
                   "bits": device_bits(geometry, bitmap, row, column, coords)}


def audit(routed, image, destination, net_filter=None, strict=False):
    data = top_module(json.loads(routed.read_text(encoding="utf-8")))
    if net_filter and net_filter not in data["netnames"]:
        raise ValueError(f"The routed design has no net named {net_filter}.")
    device, database_hash = database()
    bitmap = read_bitmap(image)[0]
    if bitmap.shape[0] < device.height or bitmap.shape[1] != device.width:
        raise ValueError("The .fs bitmap is incompatible with the GW2A-18C fabric geometry.")
    rows = list(route_entries(data, device, FrameGeometry(device), bitmap, net_filter))
    bits = {tuple(bit["frame_bit"]): bit["observed"] for entry in rows for bit in entry["bits"]}
    mismatches = [point for point, observed in sorted(bits.items()) if observed != 1]
    unresolved = sum(entry["kind"].startswith("unresolved_") for entry in rows)
    stats = {"records": len(rows), "records_with_required_bits": sum(bool(entry["bits"]) for entry in rows),
             "records_by_kind": dict(sorted(Counter(entry["kind"] for entry in rows).items())),
             "unresolved_records": unresolved, "distinct_required_bits": len(bits),
             "distinct_missing_bits": len(mismatches)}
    passed = bool(bits) and not mismatches and (not strict or not unresolved)
    write_json(destination, {"schema": 1, "part": PART, "family": FAMILY,
                             "database_sha256": database_hash, "apycula": apicula_version(),
                             "routed_sha256": digest(routed), "bitstream_sha256": digest(image),
                             "net": net_filter, "strict": strict, "passed": passed, "counts": stats,
                             "missing_frame_bits": mismatches, "routes": rows})
    if not passed:
        raise ValueError(f"Route audit failed. {len(mismatches)} missing bits, {unresolved} unresolved records. "
                         f"See {destination}.")
    return stats
