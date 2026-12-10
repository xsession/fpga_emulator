"""Run a vendor implementation netlist: structural Verilog written after place and route.

Every cell in the netlist needs a simulation model. Each frontend names the
open models it can supply; anything beyond them has to come from the vendor
installation through --library. A cell without a model stops the run by name.

  quartus-netlist  Arria 10 atoms from a Quartus .vo file. Intel publishes no
                   description of the Arria 10 programming file, so the
                   netlist is the only entry for this family.
  vivado-netlist   7-series primitives, as in `write_verilog -mode funcsim`.
                   The models are the Yosys Xilinx simulation library.
  ise-netlist      Spartan-6 library primitives (LUT6, CARRY4, FDRE, pad buffers,
                   BUFG), as in a `netgen` netlist written with the UNISIM
                   library. Same open models. A post-route `netgen -sim`
                   netlist uses SIMPRIM X_ cells instead; those need the ISE
                   simulation sources through --library.
"""
import hashlib
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent
KEYWORDS = set('''module endmodule input output inout wire reg assign always initial begin end if else case endcase
    parameter localparam defparam function endfunction generate endgenerate genvar for specify endspecify tri tri0 tri1
    supply0 supply1 integer real time task endtask casez casex default posedge negedge or and not buf signed'''.split())
INSTANCE = re.compile(r'^\s*(\\\S+|[A-Za-z_]\w*)\s*(?:#\s*\(|(?:\\\S+\s|\w+)\s*\()', re.M)
MODULE = re.compile(r'^\s*module\s+(\\\S+|\w+)', re.M)
UNMODELLED_ALM = re.compile(r'\.(shared_arith|extended_lut)\s*\(\s*"on"\s*\)')


def yosys_xilinx(output):
    tool = shutil.which('yosys-config')
    if not tool:
        raise ValueError('The open 7-series models come with Yosys. Could not locate yosys-config.')
    data = subprocess.run([tool, '--datdir'], capture_output=True, text=True, timeout=60).stdout.strip()
    library = Path(data) / 'xilinx/cells_sim.v'
    if not library.is_file():
        raise ValueError(f'Yosys Xilinx simulation library missing at {library}')
    local = output / 'xilinx_cells_sim.v'
    local.write_text(re.sub(r'^`timescale.*$', '', library.read_text(), flags=re.M))
    return local


FRONTENDS = {
    'quartus-netlist': dict(models=lambda output: ROOT / 'intel/twentynm_cells.v', family='Arria 10'),
    'vivado-netlist': dict(models=yosys_xilinx, family='7-series'),
    'ise-netlist': dict(models=yosys_xilinx, family='Spartan-6'),
}


def modules(text):
    return set(MODULE.findall(text))


def functional(text):
    """Modules with behaviour. A library may declare a cell with ports only; that is no model."""
    found = set()
    for body in re.finditer(r'^\s*module\s+(\\\S+|\w+)(.*?)^\s*endmodule', text, re.M | re.S):
        logic = re.sub(r'\bspecify\b.*?\bendspecify\b|\(\*.*?\*\)|//[^\n]*', '', body[2], flags=re.S)
        ports = logic.find(');') + 2
        if re.search(r'\b(assign|always|initial)\b', logic) or INSTANCE.search(
                re.sub(r'\b(input|output|inout|wire|reg|parameter|localparam)\b[^;]*;', '', logic[ports:])):
            found.add(body[1])
    return found


def build(frontend, netlist, libraries, top, output):
    if frontend not in FRONTENDS:
        raise ValueError(f'Unknown netlist frontend: {frontend}')
    text = netlist.read_text(errors='replace')
    defined = modules(text)
    if top not in defined:
        raise ValueError(f'Unsupported netlist: {netlist.name} has no module {top}')
    used = {name for name in INSTANCE.findall(text) if name not in KEYWORDS} - defined
    if not used:
        raise ValueError(f'Unsupported netlist: {netlist.name} instantiates no {FRONTENDS[frontend]["family"]} cells')
    sources = []
    for library in libraries:
        if not library.is_file():
            raise ValueError(f'Simulation library not found: {library}')
        defined |= modules(library.read_text(errors='replace'))
        sources.append(library)
    open_models = set()
    if used - defined:
        packaged = FRONTENDS[frontend]['models'](output)
        open_models = (functional(packaged.read_text()) - defined) & used
        if open_models:
            sources.append(packaged)
            defined |= functional(packaged.read_text())
    missing = sorted(used - defined)
    if missing:
        raise ValueError(f'Unresolved active resources in {netlist.name}: no simulation model for {", ".join(missing)}')
    mode = UNMODELLED_ALM.search(text)
    if mode and 'twentynm_lcell_comb' in open_models:
        raise ValueError(f'Unresolved active resources in {netlist.name}: twentynm_lcell_comb with {mode[1]} on. '
                         'Supply the Quartus simulation library with --library.')
    report = dict(frontend=frontend, filename=netlist.name, sha256=hashlib.sha256(netlist.read_bytes()).hexdigest(),
                  cells={name: len(re.findall(rf'^\s*{re.escape(name)}\s', text, re.M)) for name in sorted(used)},
                  open_models=sorted(open_models), libraries=[p.name for p in libraries])
    return [netlist, *sources], report
