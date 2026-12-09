"""Read XC6SLX9 hard-block configuration and connect it to decoded routing."""

from collections import defaultdict
import re


# MSB-first fields from the two BRAM BELs in Project Combine's Spartan-6 database.
BRAM_FIELDS = (
    {"combine": (0, 23, (14,)), "ram_mode": (0, 23, (16, 15)),
     "width_a": (0, 24, (12, 10, 8)), "width_b": (0, 24, (11, 7, 9)),
     "output_register_a": (0, 24, (18,)), "clock_a_noninverted": (0, 23, (5,)),
     "enable_a_noninverted": (2, 24, (30,)), "reset_a_inverted": (0, 23, (4,)),
     "reset_a_async": (0, 24, (16,)), "array_reset_a_enabled": (0, 24, (25,)),
     "write_enable_a_noninverted": (0, 23, (3, 1))},
    {"combine": (3, 23, (49,)), "ram_mode": (3, 23, (47, 48)),
     "width_a": (3, 24, (51, 53, 55)), "width_b": (3, 24, (52, 56, 54)),
     "output_register_a": (3, 24, (45,)), "clock_a_noninverted": (3, 23, (58,)),
     "enable_a_noninverted": (2, 24, (32,)), "reset_a_inverted": (3, 23, (59,)),
     "reset_a_async": (3, 24, (47,)), "array_reset_a_enabled": (3, 24, (38,)),
     "write_enable_a_noninverted": (3, 23, (60, 62))},
)
INIT_A = ((1, 36), (0, 28), (1, 60), (1, 54), (1, 48), (1, 41),
          (1, 30), (1, 23), (1, 17), (1, 12), (0, 52), (0, 46),
          (0, 40), (0, 33), (0, 22), (0, 15), (0, 9), (0, 4))
SRVAL_A = ((1, 34), (0, 26), (1, 58), (1, 52), (1, 46), (1, 40),
           (1, 28), (1, 22), (1, 16), (1, 10), (0, 50), (0, 44),
           (0, 38), (0, 32), (0, 20), (0, 14), (0, 8), (0, 1))
ADDR_MUX = (
    (1, (58, 1, 27, 32, 9, 52, 39, 8, 31)),
    (0, (28, 29, 59, 52, 2, 14, 39, 37, 8)),
)
DSP_FIELDS = {
    "B_INPUT_CASCADE": (3, 22, 3), "CARRYINSEL_OPMODE5": (3, 22, 4),
    "A0REG": (3, 23, 4), "A1REG": (2, 23, 61),
    "B0REG": (3, 23, 5), "B1REG": (3, 23, 3),
    "CREG": (2, 22, 62), "DREG": (3, 22, 0), "MREG": (2, 23, 62), "PREG": (3, 22, 5),
    "OPMODEREG": (2, 22, 61), "CARRYINREG": (3, 22, 13),
    "CARRYOUTREG": (3, 22, 12), "RSTTYPE_ASYNC": (3, 23, 0),
    "CLK_INVERTED": (3, 23, 19),
}
DSP_OPMODE = ((1, 31), (1, 8), (2, 42), (2, 15), (1, 5), (2, 62), (1, 16), (2, 24))


def grid_y(row):
    """Translate a database row from the south into the fpgatools tile grid."""
    top = 63 - row
    return 2 + top + top // 16 + (top % 16 >= 8) + (top >= 32)


def gclk12_path(row, x, clock_y):
    hclk_y = (62, 45, 27, 10)[row]
    side = "R" if x > 24 else "L"
    branch = "HCLK_GCLK_UP12" if clock_y < hclk_y else "HCLK_GCLK12"
    return [
        (hclk_y, 24, "CLKV_GCLKH_MAIN12_FOLD", f"CLKV_GCLKH_{side}12"),
        (hclk_y, x, "HCLK_GCLK12_INT", branch),
        (clock_y, x, "GCLK12", "CLK0"),
    ]


class TileWords:
    def __init__(self, path):
        self.words = {}
        for line in path.read_text().splitlines():
            kind, row, minor, *words = line.split()
            key = (kind, int(row), int(minor))
            if key in self.words or len(words) != 4:
                raise ValueError(f"Malformed hard-block configuration words at {key}.")
            self.words[key] = tuple(int(word, 16) for word in words)

    def field(self, kind, base, positions):
        result = 0
        for row, minor, bit in positions:
            word = self.words[kind, base + row, minor][bit // 16]
            result = (result << 1) | ((word >> (bit % 16)) & 1)
        return result


def decode_blocks(raw, wire_file, palettes, switches):
    tiles = TileWords(raw)
    wires, ties, outputs = {}, defaultdict(set), defaultdict(list)
    for line in wire_file.read_text().splitlines():
        if line.startswith("hardwire "):
            _, y, x, name, net = line.split()
            wires[int(y), int(x), name] = int(net)
        elif line.startswith("tie "):
            _, net, value = line.split()
            ties[int(net)].add(int(value))
        elif line.startswith("pin "):
            _, y, x, device, site, name, net = line.split()
            if device == "LOGIC" and re.fullmatch(r"[ABCD](?:Q|MUX)?", name):
                outputs[int(net)].append([int(y), int(x), int(site), name])

    ports = []
    for palette, row, block, offset in palettes:
        column, tile = divmod(block, 4)
        x = (9, 33)[column]
        base = 16 * row + 4 * tile
        half = offset // 512
        kind = f"bram{column}"
        fields = {
            field: tiles.field(kind, base, [(cell, minor, bit) for bit in bits])
            for field, (cell, minor, bits) in BRAM_FIELDS[half].items()
        }
        expected = {
            "combine": 0, "ram_mode": 1, "width_a": 4, "width_b": 7,
            "output_register_a": 0, "clock_a_noninverted": 1, "enable_a_noninverted": 1,
            "reset_a_inverted": 0, "reset_a_async": 0, "array_reset_a_enabled": 1,
            "write_enable_a_noninverted": 3,
        }
        for name, value in expected.items():
            if fields[name] != value:
                raise ValueError(f"Unsupported {palette} BRAM field {name}: {fields[name]}.")

        address_cell, address_pins = ADDR_MUX[half]
        address = [
            wires[grid_y(base + address_cell), x, f"LOGICIN_B{pin}"] for pin in address_pins
        ]
        enable = wires[grid_y(base + 1), x, f"LOGICIN_B{(48, 25)[half]}"]
        reset = wires[grid_y(base + 1 + half), x, "SR0"]
        write = [
            wires[grid_y(base + 3), x, f"LOGICIN_B{pin}"]
            for pin in ((10, 30), (58, 44))[half]
        ]
        controls = {"address_bit_8": address[-1], "enable_a": enable, "reset_a": reset,
                    "write_enable_a0": write[0], "write_enable_a1": write[1]}
        for name, net in controls.items():
            level = int(name == "enable_a")
            if ties[net] != {level}:
                raise ValueError(f"{palette} {name} has no verified tie to {level}.")
        if len(set(address[:-1])) != 8 or any(ties[net] for net in address[:-1]):
            raise ValueError(f"{palette} does not expose eight distinct address nets.")
        if ports and address[:-1] != ports[0]["address_nets_lsb_first"]:
            raise ValueError(f"{palette} does not share the verified palette address bus.")
        ports.append({
            "palette": palette, "tile_row_from_south": base, "half": half,
            "read_width": 18, "ram_mode": "TDP", "port_b_width": 0,
            "port_a_clock_edge": "rising", "port_a_output_register": False,
            "init_a": tiles.field(kind, base, [(cell + 2 * half, 22, bit) for cell, bit in INIT_A]),
            "srval_a": tiles.field(kind, base, [(cell + 2 * half, 22, bit) for cell, bit in SRVAL_A]),
            "address_nets_lsb_first": address[:-1], "control_nets": controls,
            "control_levels": {name: next(iter(ties[net])) for name, net in controls.items()},
            "configuration_fields": fields,
        })

    dsp = []
    pips = {(sw["y"], sw["x"], sw["from"], sw["to"]) for sw in switches}
    for base in range(0, 64, 4):
        config = {name: tiles.field("dsp", base, [pos]) for name, pos in DSP_FIELDS.items()}
        opmode = []
        for cell, pin in DSP_OPMODE:
            net = wires[grid_y(base + cell), 16, f"LOGICIN_B{pin}"]
            levels = ties[net]
            opmode.append({"net": net, "constant": next(iter(levels)) if len(levels) == 1 else None})
        path = gclk12_path(base // 16, 16, grid_y(base + 2))
        if config["MREG"] and any(switch not in pips for switch in path):
            raise ValueError(f"DSP48A1 at row {base} is missing a programmed GCLK12 switch.")
        constant_bits = [item["constant"] for item in opmode]
        opmode_value = (sum(bit << i for i, bit in enumerate(constant_bits))
                        if all(bit is not None for bit in constant_bits) else None)
        dsp.append({"tile_row_from_south": base, "register_fields": config, "opmode_lsb_first": opmode,
                    "constant_opmode": opmode_value,
                    "clock_switches_y_x_from_to": path if config["MREG"] else []})
    return {"palette_ports": ports, "dsp48a1_sites": dsp,
            "palette_address_output_endpoints_y_x_slice_pin": [
                outputs[net] for net in ports[0]["address_nets_lsb_first"]
            ],
            "dsp_sites_with_mreg": sum(site["register_fields"]["MREG"] for site in dsp),
            "dsp_sites_with_cascaded_b": sum(site["register_fields"]["B_INPUT_CASCADE"] for site in dsp)}
