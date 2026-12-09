"""Verify the Mandelbrot XC6SLX9 clock route against the raw frame fields."""

from fractions import Fraction
import re


def decode_clock(words, constraints):
    tiles, east = {}, {}
    for line in words.read_text().splitlines():
        kind, *items = line.split()
        if kind == "east":
            word, raw = items
            east[int(word)] = int(raw, 16)
        else:
            row, minor, *raw = items
            tiles[kind, int(row), int(minor)] = [int(value, 16) for value in raw]

    def field(*positions):
        result = 0
        for kind, row, minor, bit in positions:
            word = east[bit // 16] if kind == "east" else tiles[kind, row, minor][bit // 16]
            result = (result << 1) | ((word >> (bit % 16)) & 1)
        return result

    def regional(*bits):
        return field(*(('east', 0, 0, b) for b in bits))

    def main(row, minor, *bits):
        return field(*(('main', row, minor, b) for b in bits))

    def spine(row, *bits):
        return field(*(('spine', row, 3, b) for b in bits))

    def bufg_input(index):
        return main(32, 25, index + 32, index + 48, index, index + 16)

    # Project Combine's coordinate layout places the upper PLL at row 56.
    # Its MAIN and CLK rectangles start at row 48, and the intervening DCM
    # rectangles start at row 32. The raw mux encodings below are MSB first.
    fields = {
        "bufio2_1_pad_input": regional(338, 337, 336),
        "bufio2_1_enabled": regional(355),
        "bufio2_1_cmt_enabled": regional(374),
        "bufio2_1_divide_bypass_n": regional(369),
        "bufio2fb_1_input": regional(344, 343, 342),
        "bufio2fb_1_enabled": regional(367),
        "bufio2fb_1_divide_bypass_n": regional(370, 365, 364, 363),
        "pll_enabled": main(56, 22, 17),
        "pll_clkin_pair": main(54, 30, 55, 48, 36, 51),
        "pll_clkin_static": main(54, 30, 52),
        "pll_clkin_dynamic": main(54, 30, 53),
        "pll_feedback_input": main(54, 30, 26, 28, 30, 31, 29),
        "pll_feedback_enabled": main(59, 30, 35),
        "pll_divclk_enabled": main(61, 30, 0),
        "pll_clkout0_enabled": main(57, 30, 31),
        "pll_cmt_out2": spine(54, 46, 44, 47, 41, 43, 40),
        "pll_cmt_out11": spine(57, 1, 3, 0, 6, 4, 7),
        "pll_forward_2": spine(54, 42),
        "pll_forward_11": spine(57, 5),
        "dcm_forward_2": spine(37, 10),
        "dcm_forward_11": spine(40, 43),
        "bufg2_i0_mux": bufg_input(2),
        "bufg12_i0_mux": bufg_input(11),
        "bufg2_select_pullup_mux": main(32, 18, 0, 1, 2, 3, 4, 5, 6) | main(32, 19, 0),
        "bufg12_select_pullup_mux": main(32, 12, 17, 18, 19, 20, 21, 22, 23) | main(32, 13, 23),
        "bufg2_select_invert_n": main(32, 28, 2),
        "bufg12_select_invert_n": main(32, 28, 12),
    }
    expected = {
        "bufio2_1_pad_input": 2, "bufio2_1_enabled": 1, "bufio2_1_cmt_enabled": 1,
        "bufio2_1_divide_bypass_n": 0, "bufio2fb_1_input": 2, "bufio2fb_1_enabled": 1,
        "bufio2fb_1_divide_bypass_n": 0, "pll_enabled": 1, "pll_clkin_pair": 10,
        "pll_clkin_static": 0, "pll_clkin_dynamic": 0, "pll_feedback_input": 10,
        "pll_feedback_enabled": 1, "pll_divclk_enabled": 1, "pll_clkout0_enabled": 1,
        "pll_cmt_out2": 10, "pll_cmt_out11": 18, "pll_forward_2": 1, "pll_forward_11": 1,
        "dcm_forward_2": 0, "dcm_forward_11": 0, "bufg2_i0_mux": 2, "bufg12_i0_mux": 2,
        "bufg2_select_pullup_mux": 0, "bufg12_select_pullup_mux": 0,
        "bufg2_select_invert_n": 0, "bufg12_select_invert_n": 0,
    }
    for name, value in expected.items():
        if fields[name] != value:
            raise ValueError(f"Unexpected Mandelbrot clock field {name}: {fields[name]} (expected {value}).")

    counters = {
        "feedback": (main(59, 30, 42, 43, 41, 40, 39, 38),
                     main(59, 30, 30, 31, 29, 26, 27, 25), main(59, 30, 28)),
        "input": (field(('main', 60, 30, 31), ('main', 60, 30, 29), ('main', 61, 30, 8),
                        ('main', 60, 30, 26), ('main', 60, 30, 27), ('main', 61, 30, 5)),
                  field(('main', 60, 30, 23), ('main', 61, 30, 1), ('main', 61, 30, 3),
                        ('main', 60, 30, 22), ('main', 61, 30, 7), ('main', 60, 30, 25)),
                  main(60, 30, 62)),
        "output0": (main(59, 30, 45, 44, 46, 49, 48, 51),
                    field(('main', 58, 30, 31), ('main', 58, 30, 25), ('main', 58, 30, 54),
                          ('main', 58, 30, 52), ('main', 59, 30, 18), ('main', 58, 30, 53)),
                    main(59, 30, 19)),
    }
    ratios = {name: 1 if bypass else high + low for name, (high, low, bypass) in counters.items()}
    if not all(ratios.values()):
        raise ValueError("An enabled PLL divider has a zero count.")
    oscillator = re.search(r'(?im)^NET\s+CLK\s+LOC="P94"[^;]*\bPERIOD\s*=\s*(\d+(?:\.\d+)?)ns', constraints)
    if not oscillator:
        raise ValueError("Missing oscillator period on P94 in the source UCF.")
    input_hz = Fraction(1_000_000_000, 1) / Fraction(oscillator[1])
    output_hz = input_hz * ratios["feedback"] / ratios["input"] / ratios["output0"]
    if input_hz.denominator != 1 or output_hz.denominator != 1:
        raise ValueError("Nonintegral Mandelbrot clock frequency.")
    return {
        "board_clock_pad": "P94",
        "board_clock_hz": int(input_hz),
        "input": "East ILOGIC DFB → BUFIO2[1] bypass → north PLL CLKIN1",
        "feedback": "PLL CLKFBOUT → CMT channel 2 → BUFGMUX2 I0 → east BUFIO2FB[1] → CLKFBIN",
        "output": "PLL CLKOUT0 → CMT channel 11 → BUFGMUX12 I0 → GCLK12",
        "fields": fields,
        "counter_high_low_bypass": counters,
        "multiply": ratios["feedback"],
        "input_divide": ratios["input"],
        "output0_divide": ratios["output0"],
        "output0_hz": int(output_hz),
    }
