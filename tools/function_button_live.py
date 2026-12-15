#!/usr/bin/env python3
"""Compare button presses and physical keys in both live scenes, including deferred text edits.

Run after installing the current gdext build in client/libgw2_rebuild.so.
The reference Godot logger needs local socket access even in headless mode.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
GODOT = ROOT / '.reference/godot/Godot_v4.7.2-stable_linux.x86_64'
GAME = ROOT / '.reference/game'
SCRIPT = Path(__file__).resolve().with_suffix('.gd')
PACK_HASH = '24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a'
SO_HASH = '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187'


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

def prepare_scene(base, original):
    home = base / 'user'
    home.mkdir(parents=True)
    run = base / 'game'
    run.mkdir()
    if original:
        lib = base / 'rust/target/debug/libgraphwarrust.so'
        lib.parent.mkdir(parents=True)
        lib.symlink_to(GAME / lib.name)
        pack = GAME / 'Graphwar.pck'
        for path, wanted in ((pack, PACK_HASH), (lib, SO_HASH)):
            if hashlib.sha256(path.read_bytes()).hexdigest() != wanted:
                raise ValueError(f'Unexpected reference file {path}')
        args = ['--main-pack', pack]
    else:
        args = ['--path', ROOT / 'client']
    return home, run, args


def observe(base, original, extra, events):
    home, run, args = prepare_scene(base, original)
    process = subprocess.run([GODOT, '--headless', '--fixed-fps', '60', '--quit-after', '5000',
                              *args, '--script', SCRIPT, '--', extra],
                             cwd=run, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90,
                             env=dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(home / 'data'),
                                      XDG_CONFIG_HOME=str(home / 'config'), XDG_CACHE_HOME=str(home / 'cache')),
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
    if original:
        # Positive controls guard against both sides silently dropping input.
        for key, u, upper in [(94, 0, '^'), (65, 178, '^2'), (65, 194, '^A'), (65, 0x207d, '^(')]:
            for editable in (True, False):
                expected = [f'12{upper}3', 2 + len(upper)]
                if traces[key, key, u, True, False, editable][:2] != [expected, expected]:
                    raise SystemExit(f'Original did not insert {upper} for {key}, U+{u:04X}')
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
    return traces


def main():
    work = ROOT / '.agent-work'
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as private:
        extra = Path(private) / 'positions.json'
        events = list(physical_cases())
        extra.write_text(json.dumps(dict(buttons=list(extra_cases()), physical=events), ensure_ascii=False))
        expected = observe(Path(private) / 'original', True, extra, events)
        actual = observe(Path(private) / 'rebuilt', False, extra, events)
    mismatches = [f'{k}: ELF={v} rebuilt={actual.get(k)}'
                  for k, v in expected.items() if actual.get(k) != v]
    if actual.keys() != expected.keys():
        raise SystemExit('Input cases differ between the two scenes')
    if mismatches:
        raise SystemExit(f'{len(mismatches)}/{len(expected)} different\n' + '\n'.join(mismatches[:20]))
    print(f'Function buttons: {len(expected) - len(events) - 32} cases × 3 samples, physical keys: {len(events)} × 2, '
          '32 focus-routing cases and submission match the supplied scene')


if __name__ == '__main__':
    main()
