"""Read a Tang Nano 20K LUT4 at either placement in the fixed-routing experiments."""
from .frames import ROWS, COLUMNS, fuse_changed, identify, image_frames, package_pins, routed_circuit

FRONTEND = 'gw2a18c-lut-probe'
PINS = [42, 48, 87, 88]


def decode_init(raw, mapping):
    baseline = mapping['baseline_init']
    frames = image_frames(raw)
    basis = {entry['xor']: entry for entry in mapping['variants'] if entry['name'].startswith('init-bit-')}
    seen = set()
    value = 0
    for bit in range(16):
        entry = basis[1 << bit]
        if (entry['changed_bits'] != 1 or len(entry['bits']) != 1 or entry['changed_slots']
                or entry['bitmap_shape'] != [ROWS, COLUMNS]):
            raise ValueError(f'No isolated physical fuse for LUT bit {bit}')
        fuse = entry['bits'][0]
        position = tuple(fuse['frame_bit'])
        if fuse['tile'] != mapping['tile'] or position in seen:
            raise ValueError(f'Invalid physical fuse for LUT bit {bit}')
        seen.add(position)
        value |= (fuse_changed(frames, fuse) ^ ((baseline >> bit) & 1)) << bit
    return value


def validate_routes(mapping, route_map, constraints):
    circuit = routed_circuit(mapping, route_map)
    lut = circuit['cells'][mapping['cell']]
    inputs = circuit['ports']['a']['bits']
    output = circuit['ports']['led']['bits']
    if lut['type'] != 'LUT4' or lut['attributes']['NEXTPNR_BEL'] != mapping['bel'] or len(inputs) != 4:
        raise ValueError('Unexpected Tang LUT or connector')
    pads = package_pins(constraints)
    if [pads[f'a[{i}]'] for i in range(4)] != PINS or pads['led'] != 15:
        raise ValueError('Unexpected Tang QN88 pin assignment')
    connections = [(c['type'], c['connections']) for c in circuit['cells'].values()]
    for bit, pad in enumerate(inputs):
        if ('IBUF', {'I': [pad], 'O': lut['connections'][f'I{bit}']}) not in connections:
            raise ValueError(f'Unresolved LUT input from QN88 pin {PINS[bit]}')
    if ('OBUF', {'I': lut['connections']['F'], 'O': output}) not in connections:
        raise ValueError('Unresolved Tang pin 15 output')


def build(image, maps, constraints, output):
    raw, route_map, mapping, report = identify(image, maps)
    if not mapping['unique_fuses_and_holdout_passed'] or not mapping['unchanged_baseline_passed']:
        raise ValueError('Tang LUT map lacks the fixed-routing calibration')
    validate_routes(mapping, route_map, constraints)
    init = decode_init(raw, mapping)
    source = output / 'gw_lut4.sv'
    source.write_text("module gw_lut4(input wire [3:0] pads, output wire led_n);\n"
                      f"    localparam logic [15:0] INIT = 16'h{init:04x};\n"
                      "    assign led_n = INIT[pads];\nendmodule\n")
    report.update(frontend=FRONTEND, bel=mapping['bel'], lut_init_hex=f'{init:04x}', input_pins=PINS, output_pin=15)
    return [source], [], report
