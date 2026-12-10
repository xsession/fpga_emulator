"""Import a Lattice iCE40 configuration image through Project IceStorm.

`iceunpack` turns the binary image into the ASCII tile configuration and
`icebox_vlog` lowers that into structural Verilog: one assign per LUT, one
always block per flip-flop, carry cells and the programmed routes. The pin
constraint file only gives the recovered pads their board names.
"""
import hashlib
from pathlib import Path
import re
import shutil
import subprocess

FRONTEND = 'ice40-icestorm'
MODULE = 'ice40_design'
# Hard blocks icebox_vlog emits as instances. Block RAM runs on the Yosys
# simulation library. The others need a model before a design using them can run.
HARD_BLOCKS = re.compile(r'\b(SB_PLL40\w*|SB_MAC16|SB_WARMBOOT|SB_SPRAM256KA|SB_HFOSC|SB_LFOSC|'
                         r'SB_I2C|SB_SPI|SB_RGBA_DRV|SB_LEDDA_IP)\b')
PREAMBLES = (bytes.fromhex('ff00'), bytes.fromhex('7eaa997e'))


def tool(name):
    path = shutil.which(name)
    if not path:
        raise ValueError(f'Could not locate {name} from Project IceStorm')
    return path


def run(command, **kwargs):
    result = subprocess.run(command, capture_output=True, text=True, timeout=120, **kwargs)
    if result.returncode:
        raise ValueError(f'{Path(command[0]).name} failed: {result.stderr.strip()[:300]}')
    return result.stdout


def classic_ports(verilog):
    """icebox_vlog declares each port in the header and again as a wire.
    Verilator rejects that, so move the directions into the module body."""
    header = re.search(r'^module (\S+) \((.*?)\);$', verilog, re.M)
    if not header:
        raise ValueError('icebox_vlog produced no module header')
    ports = re.findall(r'(input|output|inout) (\\\S+ |\w+)', header[2])
    names = ', '.join(name for _, name in ports)
    body = ''.join(f'{direction} {name};\n' for direction, name in ports)
    return verilog[:header.start()] + f'module {header[1]} ({names});\n{body}' + verilog[header.end():]


def build(image, constraints, output, device=None):
    raw = image.read_bytes()
    if not any(preamble in raw[:256] for preamble in PREAMBLES):
        raise ValueError(f'Unsupported image: {image.name} has no iCE40 preamble')
    ascii_config = output / 'ice40.asc'
    run([tool('iceunpack'), str(image), str(ascii_config)])
    text = ascii_config.read_text()
    found = re.search(r'^\.device (\S+)', text, re.M)
    if not found:
        raise ValueError(f'Unsupported image: {image.name} names no iCE40 device')
    if device and found[1] != device:
        raise ValueError(f'Image is for an iCE40 {found[1]}, the case expects {device}')
    verilog = run([tool('icebox_vlog'), '-s', '-n', MODULE, '-p', str(constraints), str(ascii_config)])
    blocks = sorted(set(HARD_BLOCKS.findall(verilog)))
    if blocks:
        raise ValueError(f'Unresolved active resources in {image.name}: {", ".join(blocks)}')
    source = output / 'ice40_design.v'
    source.write_text(classic_ports(verilog))
    sources = [source]
    rams = len(re.findall(r'^SB_RAM40_4K\w* ', verilog, re.M))
    if rams:
        library = Path(run([tool('yosys-config'), '--datdir']).strip()) / 'ice40/cells_sim.v'
        if not library.is_file():
            raise ValueError(f'Block RAM needs the Yosys iCE40 simulation library, missing at {library}')
        # Without its `timescale the library can share a build with modules that have none.
        cells = output / 'ice40_cells_sim.v'
        cells.write_text(re.sub(r'^`timescale.*$', '', library.read_text(), flags=re.M))
        sources.append(cells)
    report = dict(frontend=FRONTEND, device=found[1], sha256=hashlib.sha256(raw).hexdigest(),
                  luts=len(re.findall(r'^assign \S+\s*= /\* LUT', verilog, re.M)),
                  flip_flops=len(re.findall(r'\balways @', verilog)),
                  block_rams=rams, carry_cells=len(re.findall(r'/\* CARRY', verilog)),
                  logic_tiles=len(re.findall(r'^\.logic_tile', text, re.M)),
                  io_tiles=len(re.findall(r'^\.io_tile', text, re.M)))
    return sources, [], report
