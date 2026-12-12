#!/usr/bin/env python3
"""Compare button presses in both live scenes, including deferred text edits.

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


def observe(base, original, extra):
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
    process = subprocess.run([GODOT, '--headless', '--fixed-fps', '60', '--quit-after', '5000',
                              *args, '--script', SCRIPT, '--', extra],
                             cwd=run, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90,
                             env=dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(home / 'data'),
                                      XDG_CONFIG_HOME=str(home / 'config'), XDG_CACHE_HOME=str(home / 'cache')),
                             encoding='utf-8')
    log = process.stdout
    if process.returncode or 'ERROR:' in log or 'panicked at' in log:
        raise SystemExit('\n'.join(l for l in log.splitlines() if not l.startswith('KEY '))[-3000:])
    rows = [json.loads(l[4:]) for l in log.splitlines() if l.startswith('KEY ')]
    if (not rows or 'NODES [58,47]' not in log or f'DONE {len(rows)}' not in log or
            len(rows) < 1200 or len({tuple(row[0]) for row in rows}) != len(rows)):
        raise SystemExit(f'Incomplete {base.name} trace ({len(rows)})\n{log[:600]}\n{log[-300:]}')
    if 'SUBMIT [false,true," x + π "]' not in log:
        raise SystemExit(f'Unexpected {base.name} submit/focus result\n{log[-480:]}')
    return {tuple(test): states for test, *states in rows}


def main():
    work = ROOT / '.agent-work'
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as private:
        extra = Path(private) / 'positions.json'
        extra.write_text(json.dumps(list(extra_cases()), ensure_ascii=False))
        expected = observe(Path(private) / 'original', True, extra)
        actual = observe(Path(private) / 'rebuilt', False, extra)
    mismatches = [f'{k}: ELF={v} rebuilt={actual.get(k)}'
                  for k, v in expected.items() if actual.get(k) != v]
    if actual.keys() != expected.keys():
        raise SystemExit('Input cases differ between the two scenes')
    if mismatches:
        raise SystemExit(f'{len(mismatches)}/{len(expected)} different\n' + '\n'.join(mismatches[:20]))
    print(f'Function buttons: {len(expected)} cases × 3 text/caret samples and submit/focus match the supplied scene')


if __name__ == '__main__':
    main()
