#!/usr/bin/env python3
"""Compare button presses and physical keys in both live scenes, including deferred text edits.

Run after installing the current gdext build in client/libgw2_rebuild.so.
Use a private loopback-only network, including for the headless builds.
"""
import argparse
import json
from pathlib import Path
import subprocess

from godot_pair import ROOT, REPO_ROOT, isolated_home, pair

SCRIPT = Path(__file__).resolve().with_suffix('.gd')


def extra_cases():
    for line in (ROOT / 'fixtures/function_button_truth.jsonl').read_text().splitlines():
        row = json.loads(line)
        if row.get('node') == 7:
            for key in row['cases']:
                yield [key, row['text'], row['caret']]


def physical_cases():
    # Omit invalid Unicode and control characters from the actual engine.
    # Exercise every fold plus near misses, ordinary text and guard cases.
    for line in (ROOT / 'fixtures/function_input_truth.jsonl').read_text().splitlines():
        row = json.loads(line)
        u, label = row['unicode'], row['label']
        if not row['key'] or u > 0x10ffff or 0xd800 <= u <= 0xdfff or (0 < u < 32) or 127 <= u < 160:
            continue
        for editable in (True, False):
            # Keep a physical key even when no label was supplied.
            yield [label or 65, label, u, row['pressed'], row['echo'], editable]
    for keycode, label, unicode in [(65, 94, 0), (94, 65, 0), (94, 65, 178), (94, 94, 194)]:
        for editable in (True, False):
            yield [keycode, label, unicode, True, False, editable]


def observe(base, program, extra, events):
    env = isolated_home(base)
    process = subprocess.run([*program, '--headless', '--fixed-fps', '60', '--quit-after', '5000',
                              '--script', SCRIPT, '--', extra], cwd=base, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90,
                             encoding='utf-8')
    log = process.stdout
    if process.returncode or 'ERROR:' in log or 'panicked at' in log:
        raise SystemExit('\n'.join(l for l in log.splitlines() if not l.startswith(('KEY ', 'EVENT ', 'ROUTE ')))[-3000:])
    rows = [json.loads(l[4:]) for l in log.splitlines() if l.startswith('KEY ')]
    if (not rows or 'NODES [58,47]' not in log or f'DONE {len(rows)}' not in log or
            len(rows) < 1200 or len({tuple(row[0]) for row in rows}) != len(rows)):
        raise SystemExit(f'Incomplete {base.name} trace ({len(rows)})\n{log[:600]}\n{log[-300:]}')
    if 'SUBMIT [false,true," x + π "]' not in log:
        raise SystemExit(f'Unexpected {base.name} submit/focus result\n{log[-480:]}')
    physical = [json.loads(l[6:]) for l in log.splitlines() if l.startswith('EVENT ')]
    if [row[0] for row in physical] != events or not all(row[-1] for row in physical):
        raise SystemExit(f'Incomplete physical key trace in {base.name} ({len(physical)} events)')
    traces = {tuple(test): states for test, *states in physical}
    if len(traces) != len(events):
        raise SystemExit('Duplicated physical key trace')
    # Positive controls guard against both sides silently dropping input.
    for key, u, upper in [(94, 0, '^'), (65, 178, '^2'), (65, 194, '^A'), (65, 0x207d, '^(')]:
        for editable in (True, False):
            expected = [f'12{upper}3', 2 + len(upper)]
            if traces[key, key, u, True, False, editable][:2] != [expected, expected]:
                raise SystemExit(f'{base.name} did not insert {upper} for {key}, U+{u:04X}')
    routing = [json.loads(l[6:]) for l in log.splitlines() if l.startswith('ROUTE ')]
    if 'ROOT_INPUT [false,false,false]' not in log:
        raise SystemExit(f'{base.name} has extra root input handlers')
    if len(routing) != 32 or len({tuple(row[0]) for row in routing}) != len(routing):
        raise SystemExit(f'Incomplete focus probe in {base.name}')
    for test, now, idle in routing:
        if not test[0] and (now != ['sin(x)', 4] or idle != now):
            raise SystemExit(f'{base.name}: unfocused control edited by {test}')
        traces[tuple(test)] = [now, idle]
    if any(traces[True, 83, 83, ctrl][0] != ['sin(Sx)', 5] for ctrl in (False, True)):
        raise SystemExit(f'{base.name}: focused LineEdit lost uppercase text')

    traces.update({tuple(test): states for test, *states in rows})
    animation = [json.loads(l[5:]) for l in log.splitlines() if l.startswith('ANIM ')]
    print(f'{base.name}: animation ready Z, processing, next Z = {animation}')
    assert animation == [[10, True, 19]], animation
    fire = [json.loads(l[5:]) for l in log.splitlines() if l.startswith('FIRE ')]
    holds = [json.loads(l[5:]) for l in log.splitlines() if l.startswith('HOLD ')]
    assert fire == [['', 'fire', ['pressed', 'button_up', 'button_down'], 1, 0]], fire
    assert len(holds) == 15, holds
    # Guard against both scripts failing to tick, dispatching on down, or repeating.
    assert holds[0][1:] == [['', 0]] * 3 and holds[1][1:] == [['', 0], ['x', 1], ['x', 1]]
    assert holds[6][1:] == [['xβ', 2], ['xβπ', 3], ['xβπ', 3]]
    assert holds[9][1:] == [['xβπβ', 4], ['xβπβy', 5], ['xβπβy', 5]]
    assert holds[-1][1:] == [['xβπβyy', 6]] * 3
    fonts = [json.loads(l[5:]) for l in log.splitlines() if l.startswith('FONT ')]
    # The original and rebuilt headless projects have different viewport widths.
    assert [row[0] for row in fonts] == [4096, 16384, 0], fonts
    for _, _, override, effective in fonts[:2]:
        assert override == 0 and 0 < effective != 91, fonts
    _, width, override, effective = fonts[2]
    assert override == int(width) // 30 == effective > 0, fonts
    return traces, holds


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    args = parser.parse_args()
    with pair(args.client) as (work, original, client):
        extra = work / 'positions.json'
        events = list(physical_cases())
        extra.write_text(json.dumps(dict(buttons=list(extra_cases()), physical=events), ensure_ascii=False))
        expected, holds = observe(work / 'original', original, extra, events)
        actual, rebuilt = observe(work / 'rebuilt', client, extra, events)
        assert holds == rebuilt, (holds, rebuilt)
    mismatches = [f'{k}: ELF={v} rebuilt={actual.get(k)}'
                  for k, v in expected.items() if actual.get(k) != v]
    if actual.keys() != expected.keys():
        raise SystemExit('Input cases differ between the two scenes')
    if mismatches:
        raise SystemExit(f'{len(mismatches)}/{len(expected)} different\n' + '\n'.join(mismatches[:20]))
    print(f'Function buttons: {len(expected) - len(events) - 32} cases × 3 samples, physical keys: {len(events)} × 2, '
          '32 focus-routing cases, submission and 15 FireButton steps × 3 match the supplied scene, 3 font checks passed')


if __name__ == '__main__':
    main()
