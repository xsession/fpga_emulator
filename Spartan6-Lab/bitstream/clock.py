"""Verify the supported XC6SLX9-TQG144 clock path before generating HDL."""


def decode_clock(pad, pad_site, pad_net, fields, anchors, switches):
    if pad != "P94" or pad_site != (32, 44, "IOB", 1):
        raise ValueError(f"Unsupported clock pad {pad} at {pad_site}.")
    right_word = fields["right_iob_word"]
    expected = {
        "bufgmux1_i0": 0b0100,
        "bufgmux1_i1": 0,
        "select_routing_bits": 0,
        "select_invert": 1,
        "async_select": 0,
        "init_out": 0,
    }
    if right_word & 0x28 != 0x20:
        raise ValueError(f"Unsupported P94 regional clock mux word 0x{right_word:04x}.")
    for field, value in expected.items():
        if fields[field] != value:
            raise ValueError(f"Unsupported BUFGMUX1 {field} value {fields[field]}.")

    input_path = [
        (32, 43, "RTERM_IOB_IBUF1"),
        (32, 43, "IOI_RTERM_CLKPIN1"),
        (36, 43, "REGH_RTERM_CLKPIN1"),
        (36, 43, "REGH_RTERM_CKPIN1"),
        (36, 35, "REGH_DSP_IN_CKPIN1"),
        (36, 35, "REGH_DSP_OUT_CKPIN1"),
        (36, 24, "CLKC_CKLR1"),
        (36, 24, "CLKC_GCLK1"),
        (36, 24, "I0_GCLK_SITE1"),
    ]
    output_path = [
        (36, 24, "O_GCLK_SITE1"),
        (36, 24, "CLKC_GCLK_MAIN1"),
        (19, 24, "CLKV_GCLK_MAIN1_BUF"),
    ]
    output_net = anchors[output_path[0]]
    select_net = anchors[36, 24, "S_GCLK_SITE1"]
    unused_input_net = anchors[36, 24, "I1_GCLK_SITE1"]
    if len({pad_net, output_net, select_net, unused_input_net}) != 4:
        raise ValueError("Unexpected shared component on BUFGMUX1 terminals.")
    select_path = [
        (35, 21, "LOGICIN_B15"),
        (36, 24, "CLKC_SEL1_PLL"),
        (36, 24, "S_GCLK_SITE1"),
    ]
    for path, net in ((input_path, pad_net), (output_path, output_net), (select_path, select_net)):
        for endpoint in path:
            if anchors.get(endpoint) != net:
                raise ValueError(f"Clock route is disconnected at {endpoint}.")

    required = {
        (36, 43, "REGH_RTERM_CLKPIN1", "REGH_RTERM_CKPIN1"),
        (36, 24, "CLKC_CKLR1", "CLKC_GCLK1"),
    }
    programmed = {(p["y"], p["x"], p["from"], p["to"]) for p in switches}
    if not required <= programmed:
        raise ValueError("Missing programmed clock input switches.")
    folds = [
        p for p in switches
        if p["from"] == "CLKV_GCLKH_MAIN1_FOLD" and p["to"] == "CLKV_GCLKH_R1"
        and all(anchors.get((p["y"], p["x"], wire)) == output_net
                for wire in (p["from"], p["to"], "CLKV_BUFH_RIGHT_R1"))
    ]
    hclks = sorted(
        (y, x) for (y, x, name), net in anchors.items()
        if name == "HCLK_GCLK1" and net == output_net
    )
    if not hclks or not {y for y, _ in hclks} <= {p["y"] for p in folds}:
        raise ValueError("BUFGMUX1 output has no supported HCLK branch.")

    return output_net, {
        "package_pad": pad,
        "pad_function": "IO_L40N_GCLK10_1",
        "regional_source": "CLK_E.CELL[5].OUT_CLKPAD_I[0]",
        "regional_io_word_index": 760,
        "configuration_fields": fields,
        "buffer": "BUFGMUX1",
        "selected_input": "I0",
        "select_source": "inverted IMUX_LOGICIN[15] pull-up",
        "global_clock": "GCLK1",
        "components": {"input": pad_net, "output": output_net, "select": select_net, "i1": unused_input_net},
        "input_path_y_x_wire": input_path,
        "select_path_y_x_wire": select_path,
        "spine_path_y_x_wire": output_path,
        "active_hclk_y_x": hclks,
        "programmed_switches": [
            p for p in switches
            if (p["y"], p["x"], p["from"], p["to"]) in required or p in folds
            or (p["from"] == "GCLK1" and p["to"] in ("CLK0", "CLK1"))
        ],
    }
