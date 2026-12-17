#!/usr/bin/env python3
"""Replay sender attribution and title changes in both Godot clients."""
import argparse
import json
from pathlib import Path
import subprocess

from godot_pair import ROOT, REPO_ROOT, isolated_home, pair
from input_room_live import compare

SCRIPT = REPO_ROOT / 'client/tools/setup_messages_check.gd'
TRACE = ROOT / 'fixtures/setup_messages_truth.jsonl'
TITLES = ROOT / 'fixtures/setup_titles.json'


def observe(work, program, original):
    home = work / ('reference' if original else 'client')
    proc = subprocess.run(
        [*program, '--headless', '--max-fps', '120', '--quit-after', '3000',
         '--script', SCRIPT, '--', '--broker-address=127.0.0.1:9', '--crash-report-address=127.0.0.1:9'],
        cwd=work, timeout=35, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8',
        env=dict(isolated_home(home), GW2_SETUP_TRACE=str(TRACE)))
    if (proc.returncode or '0 failed, 21 steps' not in proc.stdout or
            any(s in proc.stdout for s in ('ERROR:', 'panicked at'))):
        raise ValueError(f'Room trace failed, original={original}\n{proc.stdout[-2400:]}')
    rows, = [json.loads(s[7:]) for s in proc.stdout.splitlines() if s.startswith('TITLES ')]
    if [row[0] for row in rows] != list(range(9)):
        raise ValueError('Missing title observations')
    print(f'{"reference" if original else "rebuild"}: 21 sender and leader frames, {len(rows)} titles')
    return json.dumps(rows, ensure_ascii=False, indent=2) + '\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    args = parser.parse_args()
    with pair(args.client) as (work, original, client):
        truth = observe(work, original, True)
        if args.write:
            TITLES.write_text(truth)
        else:
            compare(truth, TITLES.read_text(), 'fixture')
        compare(truth, observe(work, client, False), 'rebuild')
