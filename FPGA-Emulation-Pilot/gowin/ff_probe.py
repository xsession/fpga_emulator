"""Recover a Tang Nano 20K flip-flop's control mode and its data-pad pull setting."""
from .frames import fuse_changed, identify, image_frames, package_pins, routed_circuit

FRONTEND = 'gw2a18c-ff-probe'
PINS = dict(clk=42, d=48, control=87, ce=88, q=15)


def controls(raw, mapping):
    if not mapping['controls_and_predicted_combinations_passed']:
        raise ValueError('Tang register map lacks the single-feature calibration')
    frames = image_frames(raw)
    flags = {}
    seen = set()
    for name in ('falling', 'asynchronous', 'set_high', 'pull_up', 'pull_down'):
        values = set()
        for fuse in mapping['basis'][name]:
            position = tuple(fuse['frame_bit'])
            if position in seen:
                raise ValueError(f'Overlapping Tang register or pad controls at {position}')
            seen.add(position)
            values.add(fuse_changed(frames, fuse))
        if len(values) != 1:
            raise ValueError(f'Unresolved fuse pattern for {name}')
        flags[name] = bool(values.pop())
    up, down = flags.pop('pull_up'), flags.pop('pull_down')
    if up and down:
        raise ValueError('Both Tang data-pad pulls are enabled')
    flags['pull'] = 'UP' if up else 'DOWN' if down else 'NONE'
    return flags


def validate_routes(mapping, route_map, constraints):
    if package_pins(constraints) != PINS or mapping['pins'] != PINS:
        raise ValueError('Unexpected Tang flip-flop package pins')
    circuit = routed_circuit(mapping, route_map)
    cells = circuit['cells']
    reg = cells['u_probe']
    if reg['type'] != 'DFFRE' or reg['attributes']['NEXTPNR_BEL'] != mapping['register_bel']:
        raise ValueError('Unexpected register in the baseline routing')
    pads = {}
    for name in ('clk', 'd', 'control', 'ce', 'q'):
        kind, port = ('OBUF', 'O') if name == 'q' else ('IBUF', 'I')
        matches = [c for c in cells.values() if c['type'] == kind and
                   c['connections'][port] == circuit['ports'][name]['bits']]
        if len(matches) != 1:
            raise ValueError(f'Expected one routed buffer for {name}')
        pads[name] = matches[0]
    for name, port in [('clk', 'CLK'), ('ce', 'CE'), ('control', 'RESET'), ('q', 'Q')]:
        if reg['connections'][port] != pads[name]['connections']['I' if name == 'q' else 'O']:
            raise ValueError(f'Unresolved Tang register connection on {name}')
    data_luts = [c for c in cells.values() if c['type'] == 'LUT4' and
                 c['connections'] == {'I3': pads['d']['connections']['O'], 'F': reg['connections']['D']}]
    if (len(data_luts) != 1 or int(data_luts[0]['parameters']['INIT'], 2) != 0xff00 or
            pads['d']['attributes']['NEXTPNR_BEL'] != mapping['pull_bel']):
        raise ValueError('Unresolved Tang data input pass-through LUT or pad')


def build(image, maps, constraints, output):
    raw, route_map, mapping, report = identify(image, maps)
    validate_routes(mapping, route_map, constraints)
    mode = controls(raw, mapping)
    edge = 'negedge' if mode['falling'] else 'posedge'
    sensitivity = f'{edge} clk' + (' or posedge control' if mode['asynchronous'] else '')
    q_control = int(mode['set_high'])
    pull_known = int(mode['pull'] != 'NONE')
    pull_level = int(mode['pull'] == 'UP')
    source = output / 'gw_ff.sv'
    source.write_text(f"""module gw_ff(input wire clk, data, drive_data, control, ce,
             output wire pad_value, pad_known, output logic q, q_known);
    assign pad_known = drive_data || 1'b{pull_known};
    assign pad_value = drive_data ? data : 1'b{pull_level};
    initial begin q = 0; q_known = 0; end
    always @({sensitivity}) begin
        if (control) begin
            q <= 1'b{q_control};
            q_known <= 1;
        end else if (ce) begin
            q <= pad_value;
            q_known <= pad_known;
        end
    end
endmodule
""")
    report.update(frontend=FRONTEND, bel=mapping['register_bel'], data_pad_bel=mapping['pull_bel'],
                  pins=PINS, controls=mode, startup='Q is unknown until a defined capture or control')
    return [source], [], report
