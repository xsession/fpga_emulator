#!/usr/bin/env python3
"""Synthesize the source-backed parts of VgaSram around its recovered state and data paths."""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile

CASE = Path(__file__).resolve().parents[1] / 'cases' / 'mandelbrot-video'
SOURCE_HASH = '6a63a169728b66082cdb17963aa78ed1e684a533bfc32db7e8eed78a2bd8db3a'
sys.path.insert(0, str(CASE.parents[1]))
from spartan6.decode_capture import STATES


def decode_state(port, signal):
    choices = [f'       {name} when "{encoding:04b}"' for encoding, name in sorted(STATES.items())]
    return f'with {port} select {signal} <=\n' + ',\n'.join(choices + ['       id0 when others;'])


def adapt(source):
    if hashlib.sha256(source).hexdigest() != SOURCE_HASH:
        raise ValueError('The controller differs from the pinned VgaSram.vhd.')
    code = source.decode()
    code = re.sub(r'dio : inout  STD_LOGIC_VECTOR \(7 downto 0\);', """
           dio_out : out STD_LOGIC_VECTOR (7 downto 0);
           dio_drive : out STD_LOGIC;
           physical_state, physical_next : in STD_LOGIC_VECTOR (3 downto 0);
           write_pending, h_visible, v_visible : out STD_LOGIC;
           palette_rgb : in STD_LOGIC_VECTOR (11 downto 0);""", code)
    first, palettes = code.split('-- Color Maps')
    _, last = palettes.split('-- To FIFO')
    cursor_line = next(line for line in palettes.splitlines() if 'rgb <= (others' in line)
    # Keep the FIFO, raster counters, address arithmetic and pad strobes.
    # The routed LUTs/FFs now own both phases of the FSM and the SRAM input register.
    first = re.sub(r'(signal state_(?:reg|next): state_type) := rd0;', r'\1;', first)
    first = first.replace('state_reg,dio,data_f2s_reg,data_s2f_reg,', 'state_reg,data_f2s_reg,')
    first = re.sub(r'^\s*signal data_s2f_reg, data_s2f_next[^;]+;|'
                   r'^[ \t]*(?:state_reg|state_next|data_s2f_reg|data_s2f_next) <=.*?;[^\n]*',
                   '', first, flags=re.MULTILINE)
    recovered_inputs = '\n'.join((decode_state('physical_state', 'state_reg'),
                                  decode_state('physical_next', 'state_next'),
                                  "write_pending <= '1' when rw_state_reg = writing else '0';",
                                  "h_visible <= '1' when h_count_reg < HD else '0';",
                                  "v_visible <= '1' when v_count_reg < VD else '0';"))
    return (first + recovered_inputs + '\n' + cursor_line +
            '\n       else palette_rgb;\n\n   -- To FIFO' + last).replace(
                "dio <= data_f2s_reg when tri_reg = '0' else (others=>'Z');",
                "dio_out <= data_f2s_reg;\n   dio_drive <= not tri_reg;")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ghdl', default='ghdl')
    parser.add_argument('--out', type=Path, default=CASE / 'controller.v')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / 'vgasram.vhd'
        source.write_text(adapt((CASE / 'upstream' / 'VgaSram.vhd').read_bytes()))
        subprocess.run([args.ghdl, '-a', '--std=08', source.name], cwd=work, check=True)
        result = subprocess.run([args.ghdl, 'synth', '--std=08', '--out=verilog', 'VgaSram'],
                                cwd=work, check=True, stdout=subprocess.PIPE)
    args.out.write_bytes(result.stdout)


if __name__ == '__main__':
    main()
