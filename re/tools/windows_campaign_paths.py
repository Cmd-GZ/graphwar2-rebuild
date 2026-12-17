#!/usr/bin/env python3
"""Recompute campaign point vectors with the native Windows x64 2.0.60 DLL.

The Linux server trace supplies the corrected expression, start position and
obstacle cutoff. This measures the PE parser and sampler. It does not rerun
the PE server's collision, room or scoring code.
"""
import argparse
import json
from pathlib import Path
import struct
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from windows_path_probe import Oracle, ROOT, bits
REPO_ROOT = ROOT.parent

OUTPUT = ROOT / 'fixtures/windows_campaign_paths.jsonl'


def digest(points):
    h = 0xcbf29ce484222325
    for value in b''.join(struct.pack('<QQ', *p) for p in points):
        h = ((h ^ value) * 0x100000001b3) & 0xffffffffffffffff
    return f'{h:016x}'


def rows(oracle):
    def trace(name):
        path = ROOT / f'fixtures/{name}_truth.jsonl'
        return map(json.loads, path.read_text(encoding='utf-8').splitlines())

    modes = {}
    for room in trace('campaign_open'):
        if room.get('skip') == 0:
            modes[room['level']] = next(
                (e['FunctionModeInfo']['function_mode'] for e in room['pending']
                 if 'FunctionModeInfo' in e), 'NormalFunction')
    for case, row in enumerate(trace('campaign_cycle')):
        mode = modes[row['level']]
        assert mode in ('NormalFunction', 'DiffEqFunction')
        for step in row['steps']:
            shots = step['after']['shots']
            paths = [s for s in shots if s[0] == 'path']
            starts = [s['FunctionPoints'] for s in step['stream'] if 'FunctionPoints' in s]
            assert len(paths) == len(starts) <= 1
            if not paths:
                continue
            start, = starts
            (_, owner, n, linux), = paths
            info = next(e['FunctionInfo'] for e in reversed(step['stream']) if 'FunctionInfo' in e)
            assert info['owner_id'] == start['owner_id'] == owner
            tokens = oracle.parse(info['corrected_function'])
            # All 15 traces use a single Team1 shooter per turn.
            points = oracle.path(tokens, start['start_x'], start['start_y'], 0.01,
                                 0, int(mode == 'DiffEqFunction'))
            obstacles = [s for s in shots if s[0] == 'obstacle']
            if obstacles:
                (_, sid, index, x, y), = obstacles
                assert (owner, n) == (sid, index + 1)
                assert points[index] == (x, y)
                points = points[:index+1]
            assert len(points) == n and points[-1][0] == bits(start['end_x'])
            yield dict(case=case, level=row['level'], tick=step['tick'], owner=owner, count=n,
                       linux=linux, windows=digest(points))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--original', type=Path,
                        default=REPO_ROOT / '.reference/windows/graphwarrust-2.0.60.dll')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--check', action='store_true')
    action.add_argument('--write', action='store_true')
    args = parser.parse_args()
    if not __debug__:
        parser.error('Enable Python assertions')
    oracle = Oracle(args.original)
    oracle.smoke()
    cases = list(rows(oracle))
    assert len(cases) == 40 and len({r['case'] for r in cases}) == 15
    data = ''.join(json.dumps(r, separators=(',', ':')) + '\n' for r in cases)
    if args.check:
        if OUTPUT.read_text(encoding='utf-8') != data:
            sys.exit('Windows campaign path records differ')
    else:
        OUTPUT.write_text(data, encoding='utf-8', newline='\n')
    print(f'{len(cases)} PE paths, {sum(r["count"] for r in cases)} points, '
          f'{sum(r["windows"] != r["linux"] for r in cases)} digests differ from Linux')


if __name__ == '__main__':
    main()
