#!/usr/bin/env python3
"""Check sender attribution, room titles and player rows in both Godot clients."""
import argparse
import json
from pathlib import Path
import re
import subprocess

from godot_pair import ROOT, REPO_ROOT, isolated_home, pair
from input_room_live import compare

TITLES = ROOT / 'fixtures/setup_titles.json'


def run(work, program, side, case, key, steps):
    home = work / f'{side}-{case}'
    script = REPO_ROOT / f'client/tools/setup_{case}_check.gd'
    trace = ROOT / f'fixtures/setup_{case}_truth.jsonl'
    env = isolated_home(home)
    env[key] = str(trace)
    proc = subprocess.run(
        [*program, '--headless', '--max-fps', '120', '--quit-after', '3000',
         '--script', script, '--', '--broker-address=127.0.0.1:9', '--crash-report-address=127.0.0.1:9'],
        cwd=work, timeout=35, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8',
        env=env)
    result = re.findall(rf'^SETUP_{case.upper()} ([1-9]\d*) passed, 0 failed, {steps} steps$',
                        proc.stdout, re.MULTILINE)
    if (proc.returncode or len(result) != 1 or
            any(s in proc.stdout for s in ('ERROR:', 'panicked at'))):
        raise ValueError(f'Room {case} failed, {side}\n{proc.stdout[-2400:]}')
    print(f'{side}: {steps} {case} steps, {result[0]} checks')
    return proc.stdout


def observe(work, program, side):
    run(work, program, side, 'rows', 'GW2_SETUP_ROWS', 60)
    output = run(work, program, side, 'messages', 'GW2_SETUP_TRACE', 21)
    rows, = [json.loads(s[7:]) for s in output.splitlines() if s.startswith('TITLES ')]
    if [row[0] for row in rows] != list(range(9)):
        raise ValueError('Missing title observations')
    print(f'{side}: {len(rows)} titles')
    return json.dumps(rows, ensure_ascii=False, indent=2) + '\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    args = parser.parse_args()
    with pair(args.client) as (work, original, client):
        truth = observe(work, original, 'reference')
        if args.write:
            TITLES.write_text(truth)
        else:
            compare(truth, TITLES.read_text(), 'fixture')
        compare(truth, observe(work, client, 'rebuild'), 'rebuild')
