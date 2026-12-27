#!/usr/bin/env python3
"""Check the Windows extension against the supplied ZIP under Wine, on loopback only.

The exported executable supplies the embedded PCK. Both sides use the same
Windows Godot editor for external scripts. A separate Wine prefix is disposable.
"""
import argparse
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
from zipfile import ZipFile

from build_client import check_engine_output
from client_assets import stage_sounds, verify_client, verify_sounds
from classdb_scene import OUT, SCRIPT, compare, definitions
from godot_pair import REPO_ROOT, isolated_home
from itch_reference import check_archive
from logger_scene import SCRIPT as LOG_SCRIPT

GODOT_SHA = 'ab1824f85bfd8e0e4128182c000c4003a3e042245b2967848d089b2a04b22424'


def prepare(work, args):
    check_archive('windows', args.zip)
    assert sha256(args.engine.read_bytes()).hexdigest() == GODOT_SHA
    (work / 'plain').mkdir()
    (work / 'plain/project.godot').write_text('config_version=5\n')
    original = work / 'original'
    original.mkdir()
    with ZipFile(args.zip) as archive:
        # Names, sizes and hashes have all been pinned by check_archive.
        for name in archive.namelist():
            (original / name).write_bytes(archive.read(name))
    player = work / 'player'
    shutil.copytree(args.client, player, ignore=shutil.ignore_patterns(
        '*.so', '*.dylib', '*.dll', '.godot', '.gw2-ready'))
    # A new DLL may be paired with a client cached before res://sounds/.
    verify_client(player / 'assets')
    if not (player / 'sounds').exists() and not (player / 'assets/sounds/.gdignore').exists():
        stage_sounds(player)
    verify_sounds(player)
    shutil.copyfile(REPO_ROOT / 'build_support/client_smoke.gd', player / 'smoke.gd')
    shutil.copyfile(args.dll, player / 'gw2_rebuild.dll')
    if args.runtime:
        for name in ('libc++.dll', 'libunwind.dll'):
            shutil.copyfile(args.runtime / name, player / name)
    # Godot searches next to the executable for exported native libraries.
    for folder in (work, original):
        shutil.copyfile(args.engine, folder / 'engine.exe')
    (work / 'probe.gd').write_text(SCRIPT)
    (work / 'live.gd').write_text(LOG_SCRIPT)


def verify(work, env, reference_scene):
    player = ['engine.exe', '--path', 'player']
    original = ['original/engine.exe', '--main-pack', 'original/Graphwar.exe']
    probe = ['--script', 'C:/check/probe.gd', '--max-fps', '60']

    def run(label, command, scene=False):
        log = work / (label + '.log')
        out = work / (label + '.json')
        options = dict(env, PROBE='scene' if scene else 'api', RESULT=f'C:/check/{out.name}',
                       BASELINE='' if label == 'empty' else 'C:/check/empty.json')
        with log.open('wb') as f:
            running = subprocess.run(['wine', *command, '--headless'], cwd=work,
                                     stdout=f, stderr=subprocess.STDOUT, env=options, timeout=100)
        text = log.read_text(errors='replace')
        check_engine_output(label, log, running.returncode, text)
        print(label, 'OK', flush=True)
        if '--script' in command and label != 'smoke':
            return json.loads(out.read_text())

    run('import', player + ['--import'])
    run('smoke', player + ['--script', 'res://smoke.gd'])
    run('empty', ['engine.exe', '--path', 'plain', *probe])
    ref = definitions(run('reference', original + probe))
    api = definitions(run('api', player + probe))
    callbacks = run('player-callbacks', player + probe, True)
    # The original DLL itself can fault on shutdown after opening a log listener.
    # Keep original scene execution opt-in. Never accept a crash as a clean exit.
    expected = json.loads(OUT.read_text().splitlines()[-1])['callbacks']
    if reference_scene:
        expected = run('original-callbacks', original + probe, True)
    compare(ref, api, expected, callbacks, exact=True)
    print(len(ref), 'classes,', sum(len(row['methods']) for row in ref.values()),
          'methods,', len(callbacks), 'scene observations', flush=True)

    for active in (False, True):
        label = 'connected' if active else 'closed'
        finish = work / label
        log = work / (label + '.log')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        connection = HTTPConnection('127.0.0.1', port, timeout=4)
        options = dict(env, GW2_LOG_FINISH=f'C:/check/{label}', GW2_LOG_SECOND='no')
        command = ['wine', *player, '--headless', '--max-fps', '60', '--script',
                   'C:/check/live.gd', '--', f'--logger-port={port}']
        with log.open('wb') as f:
            proc = subprocess.Popen(command, env=options, cwd=work, stdout=f, stderr=subprocess.STDOUT)
            try:
                for _ in range(400):
                    if b'LOGGER_FETCH' in log.read_bytes():
                        break
                    if proc.poll() is not None:
                        raise RuntimeError(log.read_text(errors='replace')[-900:])
                    time.sleep(0.05)
                else:
                    raise TimeoutError('waiting for startup marker')
                connection.request('GET', '/log')
                response = connection.getresponse()
                assert response.status == 200 and b'probe #1 ' in response.read()
                assert connection.sock is not None
                if not active:
                    connection.close()
                finish.touch()
                check_engine_output(label, log, proc.wait(25), log.read_text(errors='replace'))
                print('exit with HTTP connection', label, 'OK', flush=True)
            finally:
                connection.close()
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--engine', type=Path, required=True)
    parser.add_argument('--dll', type=Path, required=True)
    parser.add_argument('--runtime', type=Path, help='llvm-mingw runtime folder for the video build')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / '.gw2-build/client')
    parser.add_argument('--zip', type=Path, default=Path.home() / 'Downloads/Graphwar_II_windows.zip')
    parser.add_argument('--reference-scene', action='store_true', help='also run original callbacks in Wine')
    args = parser.parse_args()
    if not __debug__ or {name for _, name in socket.if_nameindex()} != {'lo'}:
        raise SystemExit('Use a private loopback-only network namespace and enable assertions.')
    staging = REPO_ROOT / '.agent-work'
    staging.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging, prefix='check-win-') as path:
        base = Path(path)
        prefix = base / 'prefix'
        env = dict(isolated_home(base / 'home'), WINEPREFIX=str(prefix), WINEDEBUG='-all',
                   WINEDLLOVERRIDES='winemenubuilder.exe=d;mscoree,mshtml=')
        subprocess.run(['wineboot', '--init'], check=True, env=env, timeout=120)
        try:
            work = prefix / 'drive_c/check'
            work.mkdir()
            prepare(work, args)
            verify(work, env, args.reference_scene)
        finally:
            subprocess.run(['wineserver', '-w'], env=env, check=True, timeout=60)


if __name__ == '__main__':
    main()
