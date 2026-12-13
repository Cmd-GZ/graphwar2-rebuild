#!/usr/bin/env python3
"""Exercise real Godot saves and replay playback in a fresh user directory."""
import gzip
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
GODOT = ROOT / '.reference/godot/Godot_v4.7.2-stable_linux.x86_64'


def check(home):
    env = dict(os.environ, HOME=str(home), GW2_TEMP_REPLAY_HOME=str(home),
               XDG_DATA_HOME=str(home / 'data'), XDG_CONFIG_HOME=str(home / 'config'),
               XDG_CACHE_HOME=str(home / 'cache'), LIBGL_ALWAYS_SOFTWARE='1')
    run = subprocess.run([env.get('GODOT') or str(GODOT), '--headless', '--path', str(ROOT / 'client'),
                          '--script', str(ROOT / 'tools/replay_roundtrip.gd')],
                         env=env, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         timeout=70, text=True)
    log = run.stdout
    print(log, end='')
    run.check_returncode()
    assert 'REPLAY_ROUNDTRIP_READY' in log
    assert not any(key in log for key in ('ERROR:', 'panicked at', 'SIGSEGV', 'leaked at exit'))
    markers = {}
    for line in log.splitlines():
        key, _, value = line.partition(' ')
        if key in ('REPLAYS', 'AUTO', 'EXIT'):
            assert key not in markers
            markers[key] = value
    directory = Path(markers['REPLAYS']).resolve()
    assert directory.is_relative_to(home) and markers['AUTO'] != markers['EXIT']
    assert sorted(p.name for p in directory.iterdir()) == sorted([markers['AUTO'], markers['EXIT']])
    for key in ('AUTO', 'EXIT'):
        name = markers[key]
        assert name.isdigit()
        data = (directory / name).read_bytes()
        assert data[:10] == bytes.fromhex('1f8b08000000000000ff')
        plain = gzip.decompress(data)
        assert plain.endswith(b'\n')
        events = [json.loads(line) for line in plain.splitlines()]
        assert all(list(row) == ['event', 'tick'] and len(row['event']) == 1 for row in events)
        kinds = [next(iter(row['event'])) for row in events]
        assert not any(t.endswith('Request') for t in kinds)
        states = [row['event']['GameStateInfo']['game_state'] for row in events
                  if 'GameStateInfo' in row['event']]
        assert states[0] == 'Connecting' and 'WaitingForFunctions' in states
        assert events[0]['tick'] == 1
        if key == 'AUTO':
            assert states[-1] == 'EndingGame' and kinds[-1] == 'GameStateInfo'
            assert 'FunctionFire' in kinds and 'FunctionPoints' in kinds
        else:
            assert 'EndingGame' not in states
        print(key, len(events), 'events', len(data), 'bytes', states)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Checks require assertions')
    work = ROOT / '.agent-work'
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='recording-', dir=work) as tmp:
        check(Path(tmp))
