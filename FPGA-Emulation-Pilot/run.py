#!/usr/bin/env python3
"""Compile an FPGA pin model and check timestamped vectors in CPU-free Renode."""
import argparse
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import struct
import tempfile
from spartan6 import mandelbrot_image
from gowin import apicula, ff_probe, frames, lut_probe
from lattice import icestorm, trellis
from xilinx import spartan6 as s6_combine, virtex2, virtex4, xray
import clockplan
import netlist_entry

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / 'runtime'
SAMPLE = re.compile(r'fpga-sample (\w+) ns=(\d+) a=(\d+) b=(\d+) value=(\d+) oe=(\d+)(?: edges=([\d,]*))?')
GOWIN_IMPORTERS = {module.FRONTEND: module for module in (lut_probe, ff_probe)}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def program(name):
    result = shutil.which(name)
    if not result:
        raise ValueError(f'Could not locate {name}')
    return str(Path(result).resolve())


def run_logged(command, directory, log, timeout, env=None):
    with log.open('wb') as stream:
        # Renode's console leaves as soon as its input ends, even in the middle of a script: a run
        # started without a terminal would be cut short. An open pipe keeps it going.
        process = subprocess.Popen(command, cwd=directory, env=env, stdin=subprocess.PIPE, stdout=stream,
                                   stderr=subprocess.STDOUT)
        try:
            process.wait(timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise
        finally:
            process.stdin.close()
    if process.returncode:
        raise ValueError(f'{Path(command[0]).name} exited with {process.returncode}. See {log}')


def word(value):
    number = int(value, 0)
    if not 0 <= number <= 0xffffffff:
        raise ValueError(f'Pin value must fit in 32 bits: {value}')
    return number


def input_rows(path):
    with path.open(newline='') as stream:
        rows = list(csv.DictReader(stream))
    labels = set()
    prior = 0
    for row in rows:
        label = row['label']
        when = int(row['time_ns'])
        if not prior <= when < 2**64 or not re.fullmatch(r'\w+', label, re.ASCII) or label in labels:
            raise ValueError(f'Invalid sample name or timestamp at {row}')
        if bool(row['outputs']) != bool(row['enable']):
            raise ValueError(f'Both output value and enable mask are needed at {label}')
        if not (row['drive'] or row['outputs']):
            raise ValueError(f'Empty action at {label}')
        for field in ('drive', 'outputs', 'enable'):
            if row[field]:
                row[field] = word(row[field])
            else:
                row[field] = None
        row['time_ns'] = when
        labels.add(label)
        prior = when
    if not any(row['outputs'] is not None for row in rows):
        raise ValueError(f'No expected outputs in {path}')
    return rows


TRACE_HEADER = struct.Struct('<8sQQQ')
TRACE_WORD = struct.Struct('<II')


class TraceMismatch(ValueError):
    def __init__(self, index, ns, value, mask, expected, expected_mask):
        self.sample = dict(index=index, time_ns=ns, value=value, enable=mask,
                           expected_value=expected, expected_enable=expected_mask)
        super().__init__(f'Trace divergence at sample {index}, {ns} ns: value=0x{value:08x}, '
                         f'enable=0x{mask:08x}, expected 0x{expected:08x}/0x{expected_mask:08x}')


def trace_settings(case, config):
    start, period, count = (config[k] for k in ('arm_ns', 'period_ns', 'count'))
    if any(type(n) is not int for n in (start, period, count)) or (
            start < 0 or period < 1 or count < 1 or start + period * count >= 2**64):
        raise ValueError(f'Invalid capture schedule in {case}')
    return start, period, count, case / config['golden_gzip']


def check_trace(path, settings):
    start, period, count, golden = settings
    header = TRACE_HEADER.pack(b'FPGAPIN1', start + period, period, count)
    if path.stat().st_size != len(header) + count * TRACE_WORD.size:
        raise ValueError(f'Incomplete trace at {path}')
    with path.open('rb') as observed, gzip.open(golden, 'rb') as expected:
        if observed.read(len(header)) != header or expected.read(len(header)) != header:
            raise ValueError('Trace clocks or record counts differ from the capture schedule')
        for offset in range(0, count, 8192):
            size = min(count - offset, 8192) * TRACE_WORD.size
            actual, wanted = observed.read(size), expected.read(size)
            if len(wanted) != size:
                raise ValueError(f'Truncated golden trace at {golden}')
            if actual == wanted:
                continue
            for i, ((value, mask), (ref, ref_mask)) in enumerate(zip(
                    TRACE_WORD.iter_unpack(actual), TRACE_WORD.iter_unpack(wanted))):
                if mask != ref_mask or ((ref ^ value) & mask):
                    index = offset + i
                    raise TraceMismatch(index, start+(index+1)*period, value, mask, ref, ref_mask)
        if expected.read(1):
            raise ValueError(f'Trailing records in {golden}')
    return dict(first_ns=start+period, period_ns=period, samples=count, sha256=digest(path),
                golden_gzip_sha256=digest(golden), passed=True)


def import_bitstream(case, spec, image, output):
    source_image = image or case / spec['image']
    if spec['frontend'] == mandelbrot_image.FRONTEND:
        route_map = case / spec['map']
        inputs = [route_map, ROOT / 'spartan6/decode_capture.py', Path(mandelbrot_image.__file__)]
        recovered, memories, report = mandelbrot_image.build(source_image, route_map, output, spec['modules'])
    elif spec['frontend'] in GOWIN_IMPORTERS:
        importer = GOWIN_IMPORTERS[spec['frontend']]
        maps = [case / file for file in spec['maps']]
        constraints = case / spec['constraints']
        inputs = [constraints, Path(importer.__file__), Path(frames.__file__), *maps,
                  *(p.with_name('routed.json') for p in maps)]
        recovered, memories, report = importer.build(source_image, maps, constraints, output)
    elif spec['frontend'] == apicula.FRONTEND:
        constraints = case / spec['constraints']
        inputs = [constraints, Path(apicula.__file__)]
        recovered, memories, report = apicula.build(source_image, constraints, output, spec['part'])
    elif spec['frontend'] == icestorm.FRONTEND:
        constraints = case / spec['constraints']
        inputs = [constraints, Path(icestorm.__file__)]
        recovered, memories, report = icestorm.build(source_image, constraints, output, spec.get('device'))
    elif spec['frontend'] == trellis.FRONTEND:
        constraints = case / spec['constraints']
        inputs = [constraints, Path(trellis.__file__)]
        recovered, memories, report = trellis.build(source_image, constraints, output, spec['package'],
                                                    spec.get('device'))
    elif spec['frontend'] == xray.FRONTEND:
        constraints = case / spec['constraints']
        inputs = [constraints, Path(xray.__file__)]
        recovered, memories, report = xray.build(source_image, constraints, output, spec['part'])
    elif spec['frontend'] == s6_combine.FRONTEND:
        constraints = case / spec['constraints']
        inputs = [constraints, Path(s6_combine.__file__)]
        recovered, memories, report = s6_combine.build(source_image, constraints, output, spec['part'])
    elif spec['frontend'] == virtex2.FRONTEND:
        constraints = case / spec['constraints']
        inputs = [constraints, Path(virtex2.__file__), Path(s6_combine.__file__)]
        recovered, memories, report = virtex2.build(source_image, constraints, output, spec['part'])
    elif spec['frontend'] == virtex4.FRONTEND:
        constraints = case / spec['constraints']
        inputs = [constraints, Path(virtex4.__file__), Path(virtex2.__file__), Path(s6_combine.__file__)]
        recovered, memories, report = virtex4.build(source_image, constraints, output, spec['part'])
    else:
        raise ValueError(f"Unknown bitstream frontend: {spec['frontend']}")
    report['filename'] = source_image.name
    return recovered, memories, report, inputs


def run_case(case, output, verilator, renode, timeout, image=None, vector_file=None, libraries=()):
    manifest = json.loads((case / 'case.json').read_text())
    if 'clocks' not in manifest:
        hz_a, hz_b = manifest['clock_hz']
        if not 0 < hz_a <= 500000000 or not 0 <= hz_b <= 500000000:
            raise ValueError(f'Invalid clock frequencies in {case}')
    sources = [case / file for file in manifest['hdl']]
    vectors = vector_file or case / 'vectors.csv'
    rows = input_rows(vectors)
    output.mkdir()
    assets = [case / file for file in manifest.get('assets', [])]
    imported = None
    inputs = []
    spec = manifest.get('bitstream')
    if spec is not None:
        recovered, memories, imported, inputs = import_bitstream(case, spec, image, output)
        if {p.name for p in assets} & {p.name for p in memories}:
            raise ValueError('A case asset shadows a generated bitstream memory')
        sources.extend(recovered)
        inputs.extend(memories)
    elif image:
        raise ValueError(f'{case.name} has no bitstream frontend for --image')
    # Clock and timing checks on the decoded image: an issue the case does not accept fails it.
    checked = None
    wanted = manifest.get('timing')
    if wanted is not None:
        if spec is None or spec['frontend'] not in (apicula.FRONTEND, xray.FRONTEND):
            raise ValueError(f'{case.name}: timing checks need an image read by the {apicula.FRONTEND} or '
                             f'{xray.FRONTEND} frontend')
        if spec['frontend'] == apicula.FRONTEND:
            from gowin import timing as delays
        else:
            from xilinx import timing as delays
        clocks = {name: float(hz) for name, hz in wanted['clocks'].items()}
        ports = [port for made in imported.get('clock_synthesisers', [])
                 for port in ([made['port']] if 'port' in made else made.get('ports', {}).values())]
        if len(ports) == 1 and 'clocks' not in manifest and hz_b:
            clocks.setdefault(ports[0], float(hz_b))             # clock B is wired to the PLL output
        derate = float(wanted.get('derate', 1.0))
        checked = delays.analyse(output, clocks, wanted.get('related', ()), derate, wanted.get('phases'))
        accept = wanted.get('accept', [])
        checked['unaccepted'] = [issue for issue in checked['issues'] if not any(re.match(text, issue) for text in accept)]
        if wanted.get('act_out'):
            # inputs that miss setup read old data in the run, as far as their long paths matter
            checked['acted_out'] = delays.act_out(output, clocks, derate)
    netlist = manifest.get('netlist')
    if netlist is not None:
        extra, imported = netlist_entry.build(netlist['frontend'], case / netlist['file'], list(libraries),
                                              netlist['top'], output)
        sources.extend(extra)
        inputs.append(Path(netlist_entry.__file__))
    elif libraries:
        raise ValueError(f'{case.name} has no netlist frontend for --library')
    for asset in assets:
        shutil.copyfile(asset, output / asset.name)
    capture = trace_settings(case, manifest['capture']) if 'capture' in manifest else None
    clocks_plan = clockplan.plan(manifest, imported)
    (output / 'fpga_clocks.h').write_text(clockplan.header(clocks_plan))
    # A fitted netlist leaves unused cell pins open, which is not an error there.
    lenient = ['-Wno-PINMISSING', '-Wno-PINCONNECTEMPTY'] if netlist is not None else []
    model = output / 'obj' / 'fpga.so'
    run_logged([verilator, '--cc', '--exe', '--build', '-j', '2', '--top-module', 'fpga_top',
                '--Mdir', model.parent, '-CFLAGS', f'-std=c++17 -fPIC -I{output}', '-LDFLAGS', '-shared',
                *lenient, '-o', model.name, *sources, RUNTIME / 'model.cpp'], output, output / 'build.log', timeout)

    # The platform and script live together so paths with spaces work with Renode's $ORIGIN.
    for name in ('FpgaPins.cs', 'board.repl'):
        shutil.copyfile(RUNTIME / name, output / name)
    commands = ['include $ORIGIN/FpgaPins.cs', 'mach create "FPGA"',
                'machine LoadPlatformDescription $ORIGIN/board.repl',
                f'sysbus.fpga LoadClocks {json.dumps(str(model))} "{clockplan.spec(clocks_plan)}" {json.dumps(str(output))}']
    actions = {}
    for row in rows:
        events = actions.setdefault(row['time_ns'], [])
        if row['drive'] is not None:
            events.append(f"sysbus.fpga Drive {row['drive']}")
        if row['outputs'] is not None:
            events.append(f'sysbus.fpga Sample {json.dumps(row["label"])}')
    if capture:
        arm, period, count, _ = capture
        trace_arg = json.dumps(str(output / 'trace.bin'))
        actions.setdefault(arm, []).append(f'sysbus.fpga BeginTrace {trace_arg} {period} {count}')
        actions.setdefault(arm + period*count, []).append('sysbus.fpga FinishTrace')
    previous = 0
    for now, events in sorted(actions.items()):
        if now != previous:
            commands.append(f'sysbus.fpga RunForNanoseconds {now - previous}')
        commands.extend(events)
        previous = now
    commands.append('sysbus.fpga Unload')
    (output / 'run.resc').write_text('\n'.join(commands) + '\n')
    log = output / 'renode.log'
    with tempfile.TemporaryDirectory(prefix='fpga-renode-') as tmp:
        run_logged([renode, '--disable-gui', '--plain', '--console', '--config', Path(tmp) / 'config',
                    '--execute', 'include @run.resc; quit'], output, log, timeout,
                   dict(os.environ, TMPDIR=tmp, TMP=tmp, TEMP=tmp))
    transcript = log.read_text(errors='replace')
    captures = SAMPLE.findall(transcript)
    expected = [r for r in rows if r['outputs'] is not None]
    if ('[ERROR]' in transcript or 'There was an error' in transcript or '$readmem file not found' in transcript
            or [s[0] for s in captures] != [r['label'] for r in expected]):
        raise ValueError(f'Incomplete Renode run. See {log}')
    checks = []
    for (label, *fields), row in zip(captures, expected):
        ns, a, b, pins, oe = map(int, fields[:5])
        counted = [int(n) for n in fields[5].split(',')] if fields[5] else [a, b]
        target = row['time_ns']
        # every clock must have made exactly the rising edges its frequency and phase give
        clocks = [clockplan.rising_edges(c, target) for c in clocks_plan]
        passed = (target == ns and counted == clocks and oe == row['enable']
                  and ((pins ^ row['outputs']) & oe) == 0)
        checks.append(dict(label=label, time_ns=ns, rising_edges=counted, expected_edges=clocks, value=pins, enable=oe,
                           expected_value=row['outputs'], expected_enable=row['enable'], passed=passed))
    files = [case / 'case.json', vectors, *sources, *assets, *inputs, RUNTIME / 'model.cpp', RUNTIME / 'FpgaPins.cs', RUNTIME / 'board.repl',
             Path(clockplan.__file__)]
    def file_key(path):
        if vector_file and path == vector_file:
            return f'vectors/{path.name}'
        if path.parent == output:
            return f'generated/{path.name}'
        if path.parent == RUNTIME:
            return f'runtime/{path.name}'
        return os.path.relpath(path, case)
    result = dict(case=case.name, title=manifest['title'], clock_hz=[c['hz'] for c in clocks_plan],
                  clocks=[dict(port=c['port'], hz=c['hz'], first_rise_ns=round(float(c['rise'] * 10**9), 4), duty=float(c['duty']), how=c['how'],
                               **({'rounded_from_hz': float(c['exact_hz'])} if c['rounded'] else {})) for c in clocks_plan],
                  scope=manifest['scope'],
                  sha256={file_key(p): digest(p) for p in files}, samples=checks, passed=all(r['passed'] for r in checks))
    if imported:
        result['netlist' if netlist is not None else 'bitstream'] = imported
    if checked is not None:
        result['timing'] = checked
        result['passed'] = result['passed'] and not checked['unaccepted']
    if capture:
        try:
            result['capture'] = check_trace(output / 'trace.bin', capture)
        except (ValueError, OSError, EOFError) as error:
            result['passed'] = False
            result['capture'] = dict(passed=False, error=str(error))
            if isinstance(error, TraceMismatch):
                result['capture']['first_mismatch'] = error.sample
    (output / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    if not result['passed']:
        if capture and not result['capture']['passed']:
            raise ValueError(f"{result['capture']['error']}. See {output / 'result.json'}")
        if checked is not None and checked['unaccepted']:
            raise ValueError(f"{case.name}: {len(checked['unaccepted'])} clock or timing issues the case does not accept, "
                             f"first: {checked['unaccepted'][0]}. See {output / 'result.json'}")
        first = next(r for r in checks if not r['passed'])
        raise ValueError(f"{case.name} diverged at {first['label']} ({first['time_ns']} ns). See {output / 'result.json'}")
    if checked is not None:
        print(f"{case.name}: clock and timing checks passed, {len(checked['issues'])} accepted issues", flush=True)
    print(f'{case.name}: {len(checks)} Renode samples passed', flush=True)
    return dict(case=case.name, samples=len(checks), trace_samples=capture[2] if capture else 0, passed=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', action='append', help='built-in case name or path to a case directory')
    parser.add_argument('--image', type=Path, help='supply an image for one explicitly selected bitstream case')
    parser.add_argument('--vectors', type=Path, help='supply independent pin expectations for one explicitly selected case')
    parser.add_argument('--library', type=Path, action='append', default=[],
                        help='vendor simulation library for one explicitly selected netlist case')
    parser.add_argument('--renode', default=os.environ.get('RENODE', 'renode'))
    parser.add_argument('--verilator', default=os.environ.get('VERILATOR', 'verilator'))
    parser.add_argument('--out', type=Path, default=ROOT / 'build', help='parent directory for independent runs')
    parser.add_argument('--timeout', type=int, default=150, help='maximum seconds per compiler or simulator process')
    args = parser.parse_args()
    try:
        verilator, renode = map(program, (args.verilator, args.renode))
        if args.timeout <= 0:
            raise ValueError('Provide a positive timeout in seconds.')
        cases = sorted(path for path in (ROOT / 'cases').iterdir()
                       if path.is_dir() and (path / 'case.json').is_file())
        if args.case:
            cases = [Path(c).resolve() if Path(c).is_dir() else ROOT / 'cases' / c for c in args.case]
        if len({c.name for c in cases}) != len(cases):
            raise ValueError('Select each case directory name once per run.')
        if (args.image or args.vectors or args.library) and (not args.case or len(cases) != 1):
            raise ValueError('--image, --vectors and --library require exactly one explicit --case')
        args.out.mkdir(parents=True, exist_ok=True)
        out = Path(tempfile.mkdtemp(prefix='run-', dir=args.out.resolve()))
        print(f'Results in {out}', flush=True)
        summaries = [run_case(c, out / c.name, verilator, renode, args.timeout, args.image, args.vectors,
                              [p.resolve() for p in args.library]) for c in cases]
        (out / 'summary.json').write_text(json.dumps(summaries, indent=2) + '\n')
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
