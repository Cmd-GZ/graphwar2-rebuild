#!/usr/bin/env python3
"""Compare real Godot editing, focus, offset labels and JSON requests in a loopback room."""
import argparse
import difflib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from function_button_live import GODOT, ROOT, prepare_scene

SCRIPT = Path(__file__).resolve().with_suffix('.gd')
FIXTURE = ROOT / 'fixtures/input_room_live.jsonl'
CASES = {
    'edit': 'waiting typed submitted ready while_not_editing focus division changed '
            'resubmitted keypad keypad1 held flying focus_again more extra',
    'late': 'waiting before released after',
    'offset': 'waiting assigned swapped move clear unknown position read_only resume late_team',
}


def run(original, case):
    with tempfile.TemporaryDirectory() as tmp:
        home, work, args = prepare_scene(Path(tmp), original)
        proc = subprocess.run(
            [GODOT, '--headless', '--max-fps', '120', '--quit-after', '3000', *args, '--script', SCRIPT,
             '--', '--broker-address=127.0.0.1:9', '--crash-report-address=127.0.0.1:9'],
            cwd=work, timeout=30, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8',
            env=dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(home / 'data'),
                     XDG_CONFIG_HOME=str(home / 'conf'), XDG_CACHE_HOME=str(home / 'cache'),
                     GW2_BROKER_ADDR='off', GW2_INPUT_PROBE=case))
    lines = proc.stdout.splitlines()
    if (proc.returncode or 'DONE ' + case not in lines or
            any(s in proc.stdout for s in ('ERROR:', 'panicked at', 'FAIL '))):
        raise ValueError(f'{case}, original={original}\n{proc.stdout[-2400:]}')
    hello, = [json.loads(s[6:]) for s in lines if s.startswith('HELLO ')]
    if not {'NewConnectionRequest', 'NewPlayerRequest', 'TickRequest'} <= set(hello):
        raise ValueError(f'Incomplete handshake in {case}: {hello}')
    samples = [json.loads(s[7:]) for s in lines if s.startswith('SAMPLE ')]
    if [s[0] for s in samples] != CASES[case].split() or not all(s[1] for s in samples):
        raise ValueError(f'Incomplete play screen trace in {case}')
    for label, play, editable, editing, focus, text, offset, packets in samples:
        yield dict(case=case, label=label, play=play, editable=editable, editing=editing,
                   focus=focus, text=text, offset=offset, packets=packets)


def observe(original):
    rows = [row for case in CASES for row in run(original, case)]
    if original:
        # Avoid blessing a disconnected run or a test that never edited anything.
        lookup = {(r['case'], r['label']): r for r in rows}
        held = lookup['edit', 'held']
        if ([next(iter(json.loads(p))) for p in held['packets']] !=
                ['FunctionUpdateRequest', 'FunctionFireRequest'] * 2 or
                held['text'] != 'x/2+1' or lookup['late', 'before']['editable'] or
                lookup['late', 'after']['text'] != '61' or lookup['offset', 'late_team']['offset'] != ' - 3.000 '):
            raise ValueError('Original controls failed')
    print(f'{"reference" if original else "rebuild"}: {len(rows)} states, '
          f'{sum(len(r["packets"]) for r in rows)} function requests')
    return ''.join(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n' for row in rows)


def compare(expected, actual, label):
    if actual != expected:
        diff = difflib.unified_diff(expected.splitlines(True), actual.splitlines(True),
                                    fromfile='reference', tofile=label, n=0)
        raise SystemExit(''.join(diff)[:4000])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true', help='update the fixture from the Linux original')
    args = parser.parse_args()
    truth = observe(True)
    if args.write:
        FIXTURE.write_text(truth)
    else:
        compare(truth, FIXTURE.read_text(), 'fixture')
    compare(truth, observe(False), 'rebuild')


if __name__ == '__main__':
    main()
