#!/usr/bin/env python3
"""Emit the routed SRAM read-capture cone from the pinned Papilio Duo image."""
import argparse
import hashlib
import itertools
import json
from pathlib import Path
import struct

HERE = Path(__file__).resolve().parent
CASES = HERE.parent/'cases'
MAJOR_LENGTHS = (4,30,31,30,25,31,30,24,31,31,31,30,31,30,25,31,30,30)
FF_SITES = [('next0','B'),('next0','C'),('next1','C'),('next1','D')]
STATES = {3:'rd0',8:'rd1',10:'rd2',9:'wr0',11:'wr1',4:'wr2',
          0:'id0',2:'id1',1:'id2',6:'vga1',5:'vga2'}


def configuration_frames(data):
    sync = data.find(bytes.fromhex('aa995566'))
    if sync < 0:
        raise ValueError('Missing Spartan-6 configuration sync word')
    pos = sync + 4
    frames = None
    bram = None
    address = None
    while pos < len(data):
        if pos + 2 > len(data):
            raise ValueError('Truncated packet header')
        header, = struct.unpack_from('>H', data, pos)
        pos += 2
        kind, count = header>>13, header & 31
        if kind==1:
            if pos+2*count>len(data): raise ValueError('Truncated type-1 record')
            if header==0x3022:
                high,minor=struct.unpack_from('>HH',data,pos)
                address = high>>12, (high>>8)&15, high&255, minor
            if header==0x30a1 and data[pos:pos+2]==b'\x00\x02':
                raise ValueError('Multi-frame writes require a different importer')
            pos+=2*count
        elif header==0x5060 and address is not None:
            if pos + 4 > len(data): raise ValueError('Truncated FDRI length')
            words, = struct.unpack_from('>I',data,pos)
            pos+=4
            end=pos+2*words
            if end+4>len(data): raise ValueError('Truncated FDRI record')
            block,row,major,minor=address
            if frames is None:
                if address!=(0,0,0,0) or words*2<4*507*130:
                    raise ValueError('Expected an initial complete main frame write')
                frames=bytearray()
                for r in range(4):
                    start=pos+507*r*130
                    frames.extend(data[start:start+505*130])
                    if data[start+505*130:start+507*130]!=bytes([255])*260:
                        raise ValueError('Unexpected row padding')
                start = pos + 4*507*130
                limit = start + 32*18*130
                if limit <= end:
                    bram = memoryview(data)[start:limit]
            elif block==0:
                if words!=130 or data[end-130:end]!=bytes([255])*130:
                    raise ValueError('Unsupported frame rewrite')
                if row>=4 or major>=len(MAJOR_LENGTHS) or minor>=MAJOR_LENGTHS[major]:
                    raise ValueError('Invalid frame address')
                offset=(row*505+sum(MAJOR_LENGTHS[:major])+minor)*130
                frames[offset:offset+130]=data[pos:pos+130]
            else:
                raise ValueError('Unsupported non-main frame rewrite')
            pos=end+4  # auto-CRC
        else:
            raise ValueError(f'Unsupported packet 0x{header:04x}')
    if frames is None: raise ValueError('Missing main configuration')
    return frames, bram


def main_frames(data):
    return configuration_frames(data)[0]


def read_field(frames, row, major, positions):
    number = row//16*505+sum(MAJOR_LENGTHS[:major])
    slot = (row%16)*4 + int(row%16>=8)
    value = 0
    for minor,bit,invert in positions:
        offset = (number+minor)*130 + 128-2*(slot+bit//16)
        word, = struct.unpack_from('>H',frames,offset)
        value = (value<<1)|(((word>>(bit%16))&1)^invert)
    return value


def emit(image, sidecar):
    data = image.read_bytes()
    if hashlib.sha256(data).hexdigest()!=sidecar['image_sha256']:
        raise ValueError('Image differs from the configuration used to generate the routing sidecar')
    return emit_frames(main_frames(data), sidecar)


def emit_frames(frames, sidecar):
    sites = sidecar['sites']
    def attr(site,name):
        s=sites[site]
        return read_field(frames,s['row'],s['major'],sidecar['fields'][s['tile']][name])
    def pin(site,name):
        return sites[site]['pins'][name]
    for pad in sidecar['pads']:
        i=pad['logical_iob']
        ios=sidecar['fields'][f'ILOGIC{i}']
        if any(read_field(frames,pad['west_row'],1,coords) for coords in ios.values()):
            raise ValueError(f"Unsupported D mux or enabled input delay on {pad['package']}")
    for site in ('capture','next0','next1'):
        for name,expected in [('CLK',0),('FF_CE_ENABLE',int(site=='capture')),('FF_SR_ENABLE',0),('FF_LATCH',0)]:
            if attr(site,name)!=expected: raise ValueError(f'Unsupported clock or register mode {site} {name}')

    nets = {int(n):f"1'b{v}" for n,v in sidecar['ties'].items()}
    def bind(n, expr):
        if n in nets and nets[n]!=expr: raise ValueError(f'Duplicate driver for net {n}')
        nets[n]=expr
    for pad in sidecar['pads']: bind(pad['net'],f"dio[{pad['lane']}]")
    for i,net in enumerate(sidecar['state_nets']): bind(net,f'state_bits[{i}]')
    for net,name in zip(sidecar['condition_nets'],('write_mode','compare0','compare1')): bind(net,name)
    luts = {}
    for site,s in sites.items():
        for letter in s['letters']:
            name=f'{site}_{letter.lower()}'
            luts[name]=dict(init=attr(site,letter+'6LUT'),inputs=[pin(site,letter+str(i)) for i in range(1,7)])
            bind(pin(site,letter),name+'_o6')
            if site!='capture' and attr(site,'MUX_'+letter+'OUT')==1:
                bind(pin(site,letter+'MUX'),name+'_o5')

    def src(net):
        if net not in nets: raise ValueError(f'Unresolved driver for net {net}')
        return nets[net]
    init = 0
    d = []
    for i,(site,letter) in enumerate(FF_SITES):
        init |= attr(site,'FF'+letter+'_SRINIT')<<i
        d.append(src(pin(site,letter+'X' if attr(site,'MUX_FF'+letter) else letter)))
    destinations={}
    for let in 'ABCD':
        if attr('capture','MUX_FF'+let) or attr('capture','MUX_'+let+'OUT'):
            raise ValueError(f'Unsupported capture output mux on {let}')
        for suffix,output in [('Q','o6'),('MUX','o5')]:
            destinations[pin('capture',let+suffix)]=(
                'capture_'+let.lower()+'_'+output,attr('capture','FF'+let+('5' if suffix=='MUX' else '')+'_SRINIT'))
    outputs = [destinations[n] for n in sidecar['bram_address_nets']]
    addr_init = sum(v<<i for i,(_,v) in enumerate(outputs))
    enable = src(pin('capture','CE'))
    # Emit only cells in the register D/CE cone. An unconnected input may be
    # grounded only after demonstrating independence on all reachable LUT rows.
    used=set()
    expressions={}
    def visit(expr):
        if expr in used or expr.rsplit('_',1)[0] not in luts: return
        used.add(expr)
        gate,port=expr.rsplit('_',1)
        cell=luts[gate]
        inputs=[nets.get(n) for n in cell['inputs']]
        if port=='o5': inputs[5]="1'b0"
        truth=cell['init']
        permitted=[i for i in range(64) if all(
            e not in ("1'b0","1'b1") or (i>>j)&1==int(e[-1]) for j,e in enumerate(inputs))]
        for j,e in enumerate(inputs):
            if e is None:
                if any(((truth>>i)^(truth>>(i^(1<<j))))&1 for i in permitted):
                    raise ValueError(f'{expr} depends on an unresolved input {j+1}')
                inputs[j]="1'b0"
            else: visit(e)
        expressions[expr]=(truth,inputs)
    for expr in d+[enable]+[e for e,_ in outputs]: visit(expr)
    lines=['// Generated from the input bitstream and its routed connectivity.',
           'module s6_capture(input wire clk, input wire [7:0] dio,',
           '    input wire write_mode, compare0, compare1,',
           '    output logic [7:0] address, output logic [3:0] state_bits, output wire capture_enable,',
           '    output wire [3:0] next_state_bits);',
           f"    initial begin state_bits = 4'h{init:x}; address = 8'h{addr_init:02x}; end"]
    for gate,cell in sorted(luts.items()):
        if any(k.startswith(gate+'_') for k in used):
            lines.append(f"    localparam logic [63:0] {gate}_init = 64'h{cell['init']:016x};")
    for expr,(_,inputs) in expressions.items():
        gate=expr.rsplit('_',1)[0]
        lines.append('    wire '+expr+' = '+gate+'_init[{'+', '.join(reversed(inputs))+'}];')
    lines.extend(['    assign capture_enable = '+enable+';',
                  '    assign next_state_bits = {'+', '.join(reversed(d))+'};',
                  '    always @(posedge clk) begin', '        state_bits <= next_state_bits;',
                  '        if (capture_enable) address <= {'+', '.join(x[0] for x in reversed(outputs))+'};',
                  '    end','endmodule',''])

    # An independent transition and byte-level specification checks every
    # reachable state, all raw branch inputs, and every possible SRAM byte.
    checks=0
    for state,mode in STATES.items():
        for write,h,v in itertools.product((0,1), repeat=3):
            values={f'state_bits[{i}]':state>>i&1 for i in range(4)}
            values.update({"1'b0":0,"1'b1":1,'write_mode':write,'compare0':h,'compare1':v})
            for byte in range(256):
                values.update({f'dio[{i}]':byte>>i&1 for i in range(8)})
                for expr,(truth,inputs) in expressions.items():
                    index=sum(values[s]<<i for i,s in enumerate(inputs))
                    values[expr]=(truth>>index)&1
                nxt=sum(values[s]<<i for i,s in enumerate(d))
                if mode=='vga2': expected='wr0' if write else ('rd0' if h and v else 'id0')
                elif mode=='vga1': expected='vga2'
                else: expected=mode[:2]+str(int(mode[2])+1) if mode[2]!='2' else 'vga1'
                ce=int(mode in ('rd2','id2','wr2'))
                read=sum(values[s]<<i for i,(s,_) in enumerate(outputs))
                if STATES.get(nxt)!=expected or values[enable]!=ce or (ce and read!=(byte if mode=='rd2' else 0)):
                    raise ValueError(f'Physical state or bus divergence at {mode} byte {byte}')
                checks+=1
    if STATES.get(init)!='rd0' or addr_init!=0: raise ValueError('Unexpected configuration startup state')
    summary=dict(image_sha256=sidecar['image_sha256'],reset_state=init,states=STATES,reachable_states=len(STATES),
                 state_condition_byte_combinations=checks,address_nets=sidecar['bram_address_nets'],
                 capture_enable_net=pin('capture','CE'),pads=sidecar['pads'],
                 lut_init={k:f"{v['init']:016x}" for k,v in sorted(luts.items())},
                 external_boundaries=['pixel write mode','two display-range conditions','package DIO[7:0]','200 MHz clock'])
    return '\n'.join(lines),summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image',type=Path,default=CASES/'mandelbrot-video/upstream/mandlebrottop.bit')
    parser.add_argument('--map',type=Path,default=HERE/'capture-map.json')
    parser.add_argument('--out',type=Path,default=CASES/'mandelbrot-capture/capture.sv')
    parser.add_argument('--report',type=Path)
    a=parser.parse_args()
    model,report=emit(a.image,json.loads(a.map.read_bytes()))
    a.out.write_text(model)
    if a.report: a.report.write_text(json.dumps(report,indent=2)+'\n')
    print(f"Recovered {report['reachable_states']} states; passed {report['state_condition_byte_combinations']} state/branch/byte combinations.")


if __name__=='__main__': main()
