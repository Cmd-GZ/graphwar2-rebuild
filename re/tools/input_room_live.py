#!/usr/bin/env python3
"""Compare real Godot editing, focus, offset labels and JSON requests in a loopback room."""
import argparse
import difflib
import json
from pathlib import Path
import subprocess

from godot_pair import ROOT, REPO_ROOT, isolated_home, pair

SCRIPT = Path(__file__).resolve().with_suffix('.gd')
FIXTURE = ROOT / 'fixtures/input_room_live.jsonl'
CASES = {
    'edit': 'waiting typed submitted ready while_not_editing focus division changed '
            'resubmitted keypad keypad1 held flying focus_again more extra',
    'late': 'waiting before released after',
    'offset': 'waiting assigned swapped move clear unknown position read_only resume late_team',
}


def run_scene(work, program, original, case):
    home = work / (('reference-' if original else 'client-') + case)
    proc = subprocess.run(
        [*program, '--headless', '--max-fps', '120', '--quit-after', '3000',
         '--script', SCRIPT, '--', '--broker-address=127.0.0.1:9', '--crash-report-address=127.0.0.1:9'],
        cwd=work, timeout=35, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8',
        env=dict(isolated_home(home), GW2_INPUT_PROBE=case))
    lines = proc.stdout.splitlines()
    if (proc.returncode or 'DONE ' + case not in lines or
            any(s in proc.stdout for s in ('ERROR:', 'panicked at', 'FAIL '))):
        raise ValueError(f'{case}, original={original}\n{proc.stdout[-2400:]}')
    hello, = [json.loads(s[6:]) for s in lines if s.startswith('HELLO ')]
    if not {'NewConnectionRequest', 'NewPlayerRequest', 'TickRequest'} <= set(hello):
        raise ValueError(f'Incomplete handshake in {case}: {hello}')
    return lines


def run(work, program, original, case):
    lines = run_scene(work, program, original, case)
    samples = [json.loads(s[7:]) for s in lines if s.startswith('SAMPLE ')]
    if [s[0] for s in samples] != CASES[case].split() or not all(s[1] for s in samples):
        raise ValueError(f'Incomplete play screen trace in {case}')
    for label, play, editable, editing, focus, text, offset, packets in samples:
        yield dict(case=case, label=label, play=play, editable=editable, editing=editing,
                   focus=focus, text=text, offset=offset, packets=packets)


def exit_popup(work, program, original):
    lines = run_scene(work, program, original, 'popup')
    states = [json.loads(s[6:]) for s in lines if s.startswith('POPUP ')]
    labels = ['open', 'CalculatingResults', 'SynchronizingResults', 'ExecutingResults',
              'WaitingForFunctions', 'Setup']
    if [s[0] for s in states] != labels:
        raise ValueError(f'Incomplete popup trace: {states}')
    if original and states != [[s, True, True] for s in labels[:-1]] + [['Setup', False, False]]:
        raise ValueError(f'Unexpected original popup trace: {states}')
    print('reference' if original else 'rebuild', 'exit confirmation:', [s[2] for s in states])
    return states


def controls(work, program, original):
    # The cached label gates *both* lookups, including the icon retry.
    # Compare the logical resource names. Imported file suffixes differ.
    samples = []
    for case in ('cache', 'missing_label', 'missing_fx'):
        lines = run_scene(work, program, original, case)
        actual = [json.loads(s[6:]) for s in lines if s.startswith('PROBE ')]
        normal = 'fx_option' if case != 'missing_fx' else None
        diff = 'dx_dy_option' if case != 'missing_fx' else None
        expected = [
            ['before', 'IN', 'OUT', None, None],
            ['setup', 'IN', 'OUT', None, None],
            ['waiting', 'IN', 'OUT' if case == 'missing_label' else ' - 6.000 ', None, normal],
            ['refreshed', 'IN', ' - 6.000 ', None, normal],
            ['renamed', 'IN', ' + 3.000 ', None, None],
            ['diff', 'IN', ' ', None, diff],
            ['normal', 'IN', ' + 3.000 ', None, normal],
        ]
        if actual != expected:
            raise ValueError(f'{case} original={original}: {actual} expected {expected}')
        samples.extend(actual)
    print(f'{"reference" if original else "rebuild"}: {len(samples)} control and icon observations')
    return samples


def observe(work, program, original):
    rows = [row for case in CASES for row in run(work, program, original, case)]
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
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    args = parser.parse_args()
    with pair(args.client) as (work, original, client):
        truth = observe(work, original, True)
        if args.write:
            FIXTURE.write_text(truth)
        else:
            compare(truth, FIXTURE.read_text(), 'fixture')
        compare(truth, observe(work, client, False), 'rebuild')
        if controls(work, original, True) != controls(work, client, False):
            raise ValueError('Control caching differs')
        if exit_popup(work, original, True) != exit_popup(work, client, False):
            raise ValueError('Exit confirmation visibility differs')


if __name__ == '__main__':
    main()
