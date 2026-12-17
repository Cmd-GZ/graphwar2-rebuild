#!/usr/bin/env python3
"""Compare real manual and Global join buttons against the supplied Linux game.

No backend helper is called. Collect the visible controls at each press and on
every change, without depending on network delay or counting identical frames.
"""
import argparse
import json
from pathlib import Path
import subprocess

from godot_pair import ROOT, REPO_ROOT, isolated_home, pair

SCRIPT = ROOT / 'tools/join_scene.gd'
CASES = ('cancel', 'refused', 'decline', 'eof', 'setup', 'global')
REQUEST = b'\x00E{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}'
VERSION = b'\x005{"VersionInfo":{"version":"2.0.60","system":"linux"}}'


def run(home, program, case):
    env = isolated_home(home)
    env.pop('GW2_BROKER_ADDR', None)
    env.pop('GW2_BROKER_URL', None)
    env['GW_JOIN_CASE'] = case
    broker = 41261 if case == 'global' else 9
    cmd = [*program, '--headless', '--script', SCRIPT, '--max-fps', '100', '--quit-after', '1600',
           '--', f'--broker-address=127.0.0.1:{broker}', '--crash-report-address=127.0.0.1:9']
    proc = subprocess.run(cmd, cwd=home, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          timeout=30, text=True)
    lines = proc.stdout.splitlines()
    if proc.returncode or 'DONE' not in lines or any(
            s in proc.stdout for s in ('ERROR:', 'leaked at exit', 'panicked at')):
        raise RuntimeError(f'{home.name} exit={proc.returncode}\n{proc.stdout[-2200:]}')
    rows = [json.loads(line[4:]) for line in lines if line.startswith('ROW ')]
    request = [bytes.fromhex(line[5:]) for line in lines if line.startswith('WIRE ')]
    hello = [bytes.fromhex(line[7:]) for line in lines if line.startswith('BROKER ')]
    reasons = [json.loads(line[7:]) for line in lines if line.startswith('REASON ')]
    assert request == ([] if case == 'refused' else [REQUEST])
    assert hello == ([VERSION] if case == 'global' else [])
    assert reasons == {'decline': ['No entry'], 'refused': ['You have been disconnected.']}.get(case, [])
    return rows


def check(case, rows):
    lobby, join = ['LanLobby'], ['LanLobby', 'JoinIpPopUp']
    connecting = (lobby if case == 'global' else join) + ['ConnectingPopUp']
    path = [['MainMenu'], lobby]
    if case != 'global':
        path.append(join)
    path.append(connecting)
    if case in ('setup', 'global'):
        assert [s for step, s, _ in rows if step == 'partial'] == [connecting]
        path.append(['GameSetup'])
    if case in ('refused', 'decline'):
        path.append(connecting + ['DisconnectedPopUp'])
    if case == 'eof':
        assert [s for step, s, _ in rows if step == 'eof'] == [connecting]
    if case == 'cancel':
        assert [v for step, _, v in rows if step == 'join_join_ip'] == [
            '', '127.0.0.1', ' <room>', '<room> ', '<room>']
    assert [s for step, s, _ in rows if step == 'frame'] == [*path, lobby], (case, rows)
    for previous, (step, current, _) in zip(rows, rows[1:]):
        if step != 'frame':
            assert previous[1] == current, (step, previous, current)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--check', required=True, action='store_true')
    ap.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    args = ap.parse_args()
    with pair(args.client) as (work, original, client):
        for case in CASES:
            expected = run(work / ('original-' + case), original, case)
            check(case, expected)
            actual = run(work / ('client-' + case), client, case)
            assert actual == expected, (case, expected, actual)
            print(case, len(actual), 'join observations', flush=True)


if __name__ == '__main__':
    main()
