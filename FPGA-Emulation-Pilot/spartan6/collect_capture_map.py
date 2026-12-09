#!/usr/bin/env python3
"""Collect the single-image routing and configuration-coordinate sidecar for the SRAM receiver."""
import argparse
import hashlib
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
CASE = HERE.parent / 'cases' / 'mandelbrot-video'
DB_HASH = '013c6f0d3a3b7c1be6a345e522f8e0ad1f23ae1d5627b40c89dfb066358e46d9'
INT_HASH = '2922b7ceadd55d725064cb5ad86845e31898e5d537bbf4ce9c0b84e255783bb3'
STATE = [(50,20,'BQ'), (50,20,'CQ'), (51,20,'CQ'), (51,20,'DQ')]
CONDITIONS = [(55,26,'CQ'), (50,26,'A'), (51,26,'C')]
# Physical sites found by following the eight BRAM address drivers and the
# shared CE backwards. x is the fpgatools site column; major is the FAR column.
SITES = {'capture': (37,6,2,'CLEXM','ABCD'), 'enable': (48,15,6,'CLEXL','A'),
         'next0': (50,20,8,'CLEXM','ABC'), 'next1': (51,20,8,'CLEXM','D')}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def grid_y(row):
    top = 63-row
    return 2+top+top//16+int(top%16 >= 8)+int(top >= 32)


def coordinates(db, tile, bel, attr):
    part = db.split('tile_class '+tile+' {',1)[1].split('bel '+bel+' {',1)[1].split('\n\t\t\t}',1)[0]
    line = re.search(r'(?:attribute '+attr+r'|input '+attr+r' = [^ ]+) (@[^;{\n]+)', part)
    if not line:
        raise ValueError(f'Missing {tile} {bel} {attr}')
    return [[int(frame),int(bit),int(bool(inv))] for inv,frame,bit in
            re.findall(r'(!?)MAIN\[(\d+)\]\[(\d+)\]', line[1])]


def collect(folder, project):
    db_path = project/'databases/spartan6.txt'
    int_path = project/'re/xilinx/rd2db/spartan6/src/int.rs'
    if (digest(db_path),digest(int_path)) != (DB_HASH,INT_HASH):
        raise ValueError('Expected the documented Project Combine database and wire naming revision.')
    db = db_path.read_text()
    wire_path = folder/'routing-pins.txt'
    report = json.loads((folder/'stress-report.json').read_bytes())
    plan_path = folder/'routing-floorplan.json'
    if digest(plan_path) != report['routing_export']['floorplan_sha256']:
        raise ValueError('Floorplan differs from the decoder report.')
    floorplan = json.loads(plan_path.read_bytes())
    pips = {(p['y'],p['x'],p['from'],p['to']) for net in floorplan['nets'] for p in net}
    pins, ties = {}, {}
    for line in wire_path.read_text().splitlines():
        t = line.split()
        if t[0]=='pin':
            pins[int(t[1]),int(t[2]),t[3],int(t[4]),t[5]] = int(t[6])
        elif t[0]=='tie':
            val = int(t[2])
            if ties.setdefault(int(t[1]),val)!=val:
                raise ValueError(f'Contradictory tie {line}')
    def logic(y,x,p):
        return pins[y,x,'LOGIC',1,p]

    # BOND4 uses logical IOB IDs. The naming extractor independently maps
    # OUT_CLKPAD_I[i] to LIOB_IBUF[1-i]. The raw fpgatools I pin uses the
    # numeric suffix of LIOB_IBUF, which differs from its package label here.
    names = int_path.read_text()
    if 'format!("LIOB_IBUF{ii}", ii = 1 - i)' not in names:
        raise ValueError('West input buffer naming changed')
    bond = db.split('bond BOND4 {',1)[1].split('\n}',1)[0]
    pkg = dict(re.findall(r'pin (P\d+) = IOB_W(\d+_[01]);', bond))
    ucf = (CASE/'upstream/constraints.ucf').read_text()
    pads = []
    for lane,p in sorted(re.findall(r'(?im)^NET\s+DIO\((\d+)\)\s+LOC="(P\d+)"',ucf)):
        row,i = map(int,pkg[p].split('_'))
        raw = 1-i
        pads.append(dict(lane=int(lane),package=p,west_row=row,logical_iob=i,raw_ibuf=raw,
                         net=pins[grid_y(row),0,'IOB',raw,'I']))
    if [p['lane'] for p in pads]!=list(range(8)) or len({p['net'] for p in pads})!=8:
        raise ValueError('Expected eight distinct SRAM pins')

    sites, fields = {}, {}
    for label,(y,x,major,tile,letters) in SITES.items():
        row = next(r for r in range(64) if grid_y(r)==y)
        if label!='enable' and (y,x-1,'GCLK12','CLK0') not in pips:
            raise ValueError(f'Missing programmed site clock on {label}')
        attrs = ['CLK','FF_CE_ENABLE','FF_LATCH','FF_SR_ENABLE']
        for let in letters:
            attrs += [let+'6LUT','MUX_'+let+'OUT','MUX_FF'+let, 'FF'+let+'_SRINIT']
            if label=='capture': attrs += ['FF'+let+'5_SRINIT']
        # The C state bit at next1 takes the external CX input of its own FF.
        if label=='next1': attrs += ['MUX_FFC','FFC_SRINIT']
        for attr in attrs:
            fields.setdefault(tile,{})[attr] = coordinates(db,tile,'SLICE[1]',attr)
        sites[label] = dict(row=row,major=major,tile=tile,y=y,x=x,letters=letters,
            pins={pname:net for (yy,xx,dev,idx,pname),net in pins.items()
                  if (yy,xx,dev,idx)==(y,x,'LOGIC',1)})
    ports=report['hard_blocks']['palette_ports']
    addr=ports[0]['address_nets_lsb_first']
    if len(ports)!=13 or any(p['address_nets_lsb_first']!=addr for p in ports):
        raise ValueError('The BRAM ports disagree on their shared address')
    palette_banks = []
    for location, port in zip(report['palettes'], ports, strict=True):
        controls = {'address_bit_8': 0, 'enable_a': 1, 'reset_a': 0,
                    'write_enable_a0': 0, 'write_enable_a1': 0}
        if (location['palette'] != port['palette'] or port['control_levels'] != controls or
                port['port_a_clock_edge'] != 'rising' or port['port_a_output_register'] or
                port['read_width'] != 18 or port['port_b_width'] != 0 or port['init_a'] != 0):
            raise ValueError(f"Unsupported palette port configuration at {port['palette']}")
        palette_banks.append([port['palette'], location['configuration_row'],
                              location['bram_block'], location['base_word']])
    for i in [0,1]:
        fields[f'ILOGIC{i}']={'I_DELAY_ENABLE':coordinates(db,'IOI_WE',f'ILOGIC[{i}]','I_DELAY_ENABLE')}
    fields['ILOGIC0']['MUX_D']=coordinates(db,'IOI_WE','ILOGIC[0]','MUX_D')
    needed={n for s in sites.values() for n in s['pins'].values()}
    return dict(image_sha256=report['image_sha256'],project_combine_commit='234343d23e737e57f2727630e19008b509d7d522',
        database_sha256=DB_HASH,naming_sha256=INT_HASH,wires_sha256=digest(wire_path),floorplan_sha256=digest(plan_path),
        source_commit=report['source_commit'],pads=pads,fields=fields,sites=sites,
        state_nets=[logic(*s) for s in STATE],condition_nets=[logic(*s) for s in CONDITIONS],
        bram_address_nets=addr,palette_banks=palette_banks,ties={n:v for n,v in ties.items() if n in needed})


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--decoder-output',type=Path,required=True)
    parser.add_argument('--prjcombine',type=Path,required=True)
    parser.add_argument('--out',type=Path,default=HERE/'capture-map.json')
    a=parser.parse_args()
    a.out.write_text(json.dumps(collect(a.decoder_output,a.prjcombine),separators=(',',':'),sort_keys=True)+'\n')
