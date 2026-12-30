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


# Supplied Linux scene at 60 FPS. Each step records the text synchronously,
# after one idle frame and after a second one with no auto-repeat.
HOLD_STEPS = (
    ('button_down button_up', '', ''),
    ('button_down', '', 'x'),
    ('wait', 'x', 'x'),
    ('pressed', 'xβ', 'xβ'),
    ('button_up', 'xβ', 'xβ'),
    ('clear button_down', 'xβ', 'xβ'),
    ('set', 'xβ', 'xβπ'),
    ('replace', 'xβπ', 'xβπ'),
    ('button_up', 'xβπ', 'xβπ'),
    ('button_down pressed', 'xβπβ', 'xβπβy'),
    ('button_up', 'xβπβy', 'xβπβy'),
    ('button_down button_down', 'xβπβy', 'xβπβyy'),
    ('button_up', 'xβπβyy', 'xβπβyy'),
    ('clear button_down button_up', 'xβπβyy', 'xβπβyy'),
    ('set', 'xβπβyy', 'xβπβyy'),
)


def check_button_samples(scene, animation, fire, holds, fonts):
    if animation != [[10, True, 19]]:
        raise SystemExit(f'{scene}: unexpected animation {animation}')
    if fire != [['', 'fire', ['pressed', 'button_up', 'button_down'], 1, 0]]:
        raise SystemExit(f'{scene}: unexpected FireButton wiring {fire}')
    if len(holds) != len(HOLD_STEPS):
        raise SystemExit(f'{scene}: incomplete hold sequence ({len(holds)})')
    for index, (step, now, idle) in enumerate(HOLD_STEPS):
        expected = [step, [now, len(now)], [idle, len(idle)], [idle, len(idle)]]
        if holds[index] != expected:
            raise SystemExit(f'{scene}: hold {index} expected {expected}, got {holds[index]}')
    # The original and rebuilt headless projects have different viewport widths.
    if [row[0] for row in fonts] != [4096, 16384, 0]:
        raise SystemExit(f'{scene}: incomplete font sequence {fonts}')
    for _, _, override, effective in fonts[:2]:
        if override != 0 or effective <= 0 or effective == 91:
            raise SystemExit(f'{scene}: stale font override {fonts}')
    _, width, override, effective = fonts[2]
    if not override == int(width) // 30 == effective > 0:
        raise SystemExit(f'{scene}: unexpected font size {fonts}')


def check_forward_delete(scene, rows):
    """Pin both the synchronous and deferred results observed in the game."""
    single = {
        "1+x": ["1+x"] * 4,
        "π+x": ["π+", "π", "", ""],
        "1+π": ["1+"] * 4,
        "πsin(": ["πsin", "πsi", "πs", "π"],
    }
    burst = {"1+x": "1+x", "π+x": "", "1+π": "", "πsin(": "π"}
    middle = {"1+x": ["1x", "1", "1", "1"], "1+π": ["1π", "1", "1", "1"]}
    expected = {}
    for mode, cases in (
        ("keyboard", {text: [text] * 4 for text in single}),
        ("button", single),
        ("burst", {text: [result] for text, result in burst.items()}),
        ("middle", middle),
    ):
        for text, changes in cases.items():
            steps = [[text, 1 if mode == "middle" else len(text)]]
            for value in changes:
                after = [value, 1 if mode == "middle" else len(value)]
                immediate = after if mode == "middle" else steps[-1]
                steps.extend([immediate, after, after])
            expected[(mode, text)] = steps
    if len(rows) != len(expected):
        raise SystemExit(f"{scene}: incomplete Delete trace ({len(rows)})")
    for mode, text, edits in rows:
        key = (mode, text)
        steps = [[value, column] for value, column, focused in edits if focused is True]
        if len(steps) != len(edits) or key not in expected or steps != expected.pop(key):
            raise SystemExit(f"{scene}: unexpected Delete trace {key}: {edits}")


def check_bad_deletes(scene, rows):
    """Mutate the captured traces, including the delay relative to the button press."""
    def reject(changed):
        try:
            check_forward_delete(scene, changed)
        except SystemExit:
            return
        raise SystemExit(f"{scene}: accepted a corrupted Delete trace")

    samples = transitions = 0
    for i, (mode, text, edits) in enumerate(rows):
        before, rest = rows[:i], rows[i + 1:]
        reject(before + rest)
        reject(before + [rows[i - 1]] + rest)
        for j, (value, column, _) in enumerate(edits):
            first, last = edits[:j], edits[j + 1:]
            samples += 1
            for replacement in ([], [[value, column, False]], [[value + 'x', column, True]],
                                [[value, int(column == 0), True]]):
                reject(before + [[mode, text, first + replacement + last]] + rest)
            if j and edits[j] != edits[j - 1]:
                transitions += 1
                swapped = first[:-1] + [edits[j], first[-1]] + last
                reject(before + [[mode, text, swapped]] + rest)
    print(f"{scene}: rejected missing and repeated rows, four changes per sample ({samples}) "
          f"and {transitions} shifted transitions")


def observe(base, program, extra, events, negative=False):
    env = isolated_home(base)
    process = subprocess.run([*program, '--headless', '--fixed-fps', '60', '--quit-after', '5000',
                              '--script', SCRIPT, '--', extra], cwd=base, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90,
                             encoding='utf-8')
    log = process.stdout
    lines = log.splitlines()

    def records(tag):
        prefix = tag + " "
        return [json.loads(line[len(prefix):]) for line in lines if line.startswith(prefix)]

    if process.returncode or 'ERROR:' in log or 'panicked at' in log:
        raise SystemExit('\n'.join(line for line in lines if not line.startswith(('KEY ', 'EVENT ', 'ROUTE ')))[-3000:])
    rows = records('KEY')
    if (lines.count('NODES [58,47]') != 1 or
            [line for line in lines if line.startswith('DONE ')] != [f'DONE {len(rows)}'] or
            any(len(row) != 4 for row in rows) or len(rows) < 1238 or len({tuple(row[0]) for row in rows}) != len(rows)):
        raise SystemExit(f'Incomplete {base.name} trace ({len(rows)})\n{log[:600]}\n{log[-300:]}')
    if 'SUBMIT [false,true," x + π "]' not in log:
        raise SystemExit(f'Unexpected {base.name} submit/focus result\n{log[-480:]}')
    deletes = records('EDGE')
    check_forward_delete(base.name, deletes)
    if negative:
        check_bad_deletes(base.name, deletes)
    physical = records('EVENT')
    if [row[0] for row in physical] != events or not all(len(row) == 4 and row[-1] for row in physical):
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
    routing = records('ROUTE')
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

    buttons = {tuple(test): states for test, *states in rows}
    if traces.keys() & buttons.keys():
        raise SystemExit(f'{base.name}: overlapping routing and button trace keys')
    traces.update(buttons)
    animation = records('ANIM')
    print(f'{base.name}: animation ready Z, processing, next Z = {animation}')
    fire = records('FIRE')
    holds = records('HOLD')
    fonts = records('FONT')
    check_button_samples(base.name, animation, fire, holds, fonts)
    return traces


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    parser.add_argument('--negative', action='store_true', help='Also reject corrupted Delete sequences')
    args = parser.parse_args()
    with pair(args.client) as (work, original, client):
        extra = work / 'positions.json'
        events = list(physical_cases())
        extra.write_text(json.dumps(dict(buttons=list(extra_cases()), physical=events), ensure_ascii=False))
        expected = observe(work / 'original', original, extra, events, args.negative)
        actual = observe(work / 'rebuilt', client, extra, events, args.negative)
    mismatches = [f'{k}: ELF={v} rebuilt={actual.get(k)}'
                  for k, v in expected.items() if actual.get(k) != v]
    if actual.keys() != expected.keys():
        raise SystemExit('Input cases differ between the two scenes')
    if mismatches:
        raise SystemExit(f'{len(mismatches)}/{len(expected)} different\n' + '\n'.join(mismatches[:20]))
    print(f'Function buttons: {len(expected) - len(events) - 32} cases × 3 samples, physical keys: {len(events)} × 2, '
          '32 focus-routing cases, 14 Delete sequences, submission and 15 FireButton steps × 3 match the supplied scene, 3 font checks passed')


if __name__ == '__main__':
    main()
