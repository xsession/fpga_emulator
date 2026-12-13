#!/usr/bin/env python3
"""A microcontroller inside the FPGA: compile C for hdl/riscv_soc.v and, on request, build the bitstream that runs it.

    python3 tools/soft_mcu.py firmware/monitor.c -o out                          the program as out/riscv_memory.v
    python3 tools/soft_mcu.py firmware/monitor.c -o out --part xc7a100tfgg484-2 --div 868 --xdc pins.xdc

The compiler is the one in RISCV_GCC or the first of riscv-none-elf-gcc, riscv64-unknown-elf-gcc and riscv32-unknown-elf-gcc
on the path. The second form needs the tools of tools/xc7_flow.py; DIV is the clock divided by 115200.
"""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = [ROOT / 'hdl' / name for name in ('riscv_soc.v', 'picorv32.v')]
WORDS = 2048


def compiler():
    for name in [os.environ.get('RISCV_GCC'), 'riscv-none-elf-gcc', 'riscv64-unknown-elf-gcc', 'riscv32-unknown-elf-gcc']:
        found = name and shutil.which(name)
        if found:
            return found
    raise RuntimeError('No RISC-V compiler: set RISCV_GCC to the path of riscv-none-elf-gcc')


def compile_c(sources, out):
    """Compile a program; returns the path of the ELF file."""
    gcc, elf = compiler(), Path(out) / 'firmware.elf'
    folder = ROOT / 'firmware'
    done = subprocess.run([gcc, '-march=rv32im', '-mabi=ilp32', '-Os', '-g', '-Wall', '-Wextra', '-ffreestanding', '-nostartfiles',
                           '-nostdlib', f'-I{folder}', f'-T{folder / "riscv_soc.ld"}', '-Wl,--no-warn-rwx-segments', '-o', str(elf),
                           str(folder / 'start.S'), *map(str, sources), '-lgcc'], stderr=subprocess.STDOUT, stdout=subprocess.PIPE, text=True)
    if done.returncode:
        raise RuntimeError(done.stdout[-3000:])
    binary = elf.with_suffix('.bin')
    subprocess.run([gcc[:-3] + 'objcopy', '-O', 'binary', str(elf), str(binary)], check=True)
    return elf


def memory(binary, about):
    """Verilog of the memory with a program in it."""
    data = Path(binary).read_bytes()
    if len(data) > 4 * WORDS - 256:
        raise RuntimeError(f'The program has {len(data)} bytes; {4 * WORDS - 256} fit beside a small stack')
    data += bytes(-len(data) % 4)
    words = [int.from_bytes(data[i:i + 4], 'little') for i in range(0, len(data), 4)]
    return '\n'.join([
        f'// The 8 KB of memory of hdl/riscv_soc.v, written by tools/soft_mcu.py with the program {about}.',
        'module riscv_memory(input clk, input enable, input [3:0] write, input [10:0] address, input [31:0] data,',
        '                    output reg [31:0] q);',
        f'    reg [31:0] words [0:{WORDS - 1}];', '    integer i;', '    initial begin',
        f"        for (i = {len(words)}; i < {WORDS}; i = i + 1) words[i] = 32'h0;",
        *(f"        words[{i}] = 32'h{word:08x};" for i, word in enumerate(words)),
        '        q = 0;', '    end', '    always @(posedge clk) if (enable) begin',
        *(f'        if (write[{i}]) words[address][{8 * i + 7}:{8 * i}] <= data[{8 * i + 7}:{8 * i}];' for i in range(4)),
        '        q <= words[address];', '    end', 'endmodule', ''])


def program(sources, out):
    """Compile and write OUT/riscv_memory.v; returns its path."""
    Path(out).mkdir(parents=True, exist_ok=True)
    elf = compile_c(sources, out)
    target = Path(out) / 'riscv_memory.v'
    target.write_text(memory(elf.with_suffix('.bin'), ', '.join(Path(s).name for s in sources)))
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('sources', nargs='+', help='C or assembler files; #include "riscv_soc.h" has the registers')
    parser.add_argument('-o', '--out', default='build')
    parser.add_argument('--part', help='also build the bitstream for this part, e.g. xc7a100tfgg484-2')
    parser.add_argument('--xdc', help='pin constraints; without it the ports get pads in order')
    parser.add_argument('--div', type=int, default=868, help='clock divided by the baud rate (868: 100 MHz, 115200 baud)')
    args = parser.parse_args()
    made = program(args.sources, args.out)
    print(made)
    if args.part:
        sys.path.insert(0, str(ROOT / 'tools'))
        import xc7_flow
        print(xc7_flow.build([*SOURCES, made], 'riscv_soc', args.part, args.out, args.xdc, parameters={'DIV': args.div}))


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, ValueError) as error:
        sys.exit(f'error: {error}')
