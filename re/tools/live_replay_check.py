#!/usr/bin/env python3
"""Exercise real Godot saves and replay playback in a fresh user directory."""
import argparse
import gzip
import json
import os
from pathlib import Path
import subprocess
import tempfile

from bit_exact_attrib import require_snapshot

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
GODOT = REPO_ROOT / '.reference/godot/Godot_v4.7.2-stable_linux.x86_64'


def prepare_menu(home):
    truth = ROOT / 'fixtures/replay_control_truth.jsonl'
    groups = [json.loads(line) for line in truth.read_text().splitlines()]
    sample = groups[0]
    menu = home / 'menu'
    menu.mkdir()
    for name in ('zero', 'limit'):
        data = sample['inputs'][name]
        (menu / name).write_bytes(gzip.compress(b''.join(
            json.dumps(event).encode() + b'\n' for event in data), mtime=0))
    (home / 'replace').write_bytes(gzip.compress(
        json.dumps(sample['replacements'][1][0]).encode() + b'\n', mtime=0))
    records = {step['file']: [step['replay'], step['game'], step['text']]
               for group in groups if group['source'] == 'snapshot'
               for step in group['steps'] if step['result'] == 'added'}
    (home / 'rows.json').write_text(json.dumps(records))


def menu_snapshot(snapshot, required=False):
    if not snapshot.exists() and not snapshot.is_symlink():
        if required or os.environ.get('GW2_REQUIRE_REPLAY_SNAPSHOT') == '1':
            raise FileNotFoundError('Missing required frozen replay snapshot')
        print('SKIP frozen replay menu rows (snapshot unavailable)')
        return ''
    require_snapshot(snapshot)
    return str(snapshot)


def check(home, client=REPO_ROOT / 'client', required=False, *, polygons=False):
    snapshot = menu_snapshot(REPO_ROOT / '.reference/replays/gw2-replays-snapshot/replays', required)
    prepare_menu(home)
    env = dict(os.environ, HOME=str(home), GW2_TEMP_REPLAY_HOME=str(home),
               GW2_SCREEN_SNAPSHOT=snapshot,
               XDG_DATA_HOME=str(home / 'data'), XDG_CONFIG_HOME=str(home / 'config'),
               XDG_CACHE_HOME=str(home / 'cache'), LIBGL_ALWAYS_SOFTWARE='1')
    if polygons:
        from replay_polygons import observed_roundtrip, verify_roundtrip
        run, rows = observed_roundtrip(home, client, env)
    else:
        run = subprocess.run([env.get('GODOT') or str(GODOT), '--headless', '--path', str(client),
                              '--script', str(ROOT / 'tools/replay_roundtrip.gd')],
                             env=env, cwd=REPO_ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             timeout=70, text=True)
    log = run.stdout
    print(log, end='')
    run.check_returncode()
    if polygons:
        verify_roundtrip(rows, log)
    assert 'REPLAY_EFFECTS_READY' in log
    assert 'REPLAY_SETUP_READY' in log
    assert 'REPLAY_ROUNDTRIP_READY' in log and 'REPLAY_CALLBACKS_READY' in log
    if snapshot:
        assert [line for line in log.splitlines() if line.startswith('REPLAY_ROWS ')] == ['REPLAY_ROWS 390']
    # The original scans before the directory exists. See verification §217.
    missing = 'ERROR: Couldn\'t open directory at path "user://replays/".'
    assert log.count('FIRST_SCAN_BEGIN') == log.count('FIRST_SCAN_END') == 1
    scan = log.split('FIRST_SCAN_BEGIN', 1)[1].split('FIRST_SCAN_END', 1)[0]
    assert 'FIRST_SCAN_END' in log[log.index('FIRST_SCAN_BEGIN'):]
    assert [line for line in log.splitlines() if 'ERROR:' in line] == [missing]
    assert missing in scan and 'at: get_files_at ' in scan
    assert not any(key in log for key in ('panicked at', 'SIGSEGV', 'leaked at exit'))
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client',
                        help='imported development project to run in a fresh user directory')
    parser.add_argument('--require-snapshot', action='store_true',
                        help='require the frozen replay menu comparison in addition to live recording')
    parser.add_argument('--trace-polygons', action='store_true',
                        help='observe live debug triangles on the pinned engine in network isolation')
    args = parser.parse_args()
    work = REPO_ROOT / '.agent-work'
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='recording-', dir=work) as tmp:
        check(Path(tmp), args.client.resolve(strict=True), args.require_snapshot, polygons=args.trace_polygons)
