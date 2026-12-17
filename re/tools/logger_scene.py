#!/usr/bin/env python3
"""Compare the original Linux game library and the rebuild in Godot.

Run inside a private network namespace with only loopback. Both processes
serve synthetic messages in a temporary HOME. Never use a normal user profile.
"""
import argparse
from http.client import HTTPConnection
from pathlib import Path
import re
import subprocess
import time

from godot_pair import ROOT, REPO_ROOT, isolated_home, pair

SCRIPT = r'''extends SceneTree

func _initialize():
    run.call_deferred()

func run():
    var original := FileAccess.file_exists("res://Graphwar.gdextension")
    if DisplayServer.get_name() == "headless" and mini(root.size.x, root.size.y) < 100:
        root.size = Vector2i(1920, 1160)
    var path := "res://main.tscn" if original else "res://scenes/main.tscn"
    var node = load(path).instantiate()
    root.add_child(node)
    await process_frame
    await process_frame
    node.call("log", "probe #1 整行\nprobe #2.")
    node.call("log", "")
    for method in ClassDB.class_get_method_list("GraphwarRootNode", true):
        if method.name == "log":
            print("LOG_BIND ", method.flags, " ", method.args[0].name, " ", method.args[0].type)
    if OS.get_environment("GW2_LOG_SECOND") == "yes":
        # A newer instance replaces the thread-local target. The old logger
        # still serves the original port. The second instance has no frame pump.
        var second = ClassDB.instantiate("GraphwarRootNode")
        node.call("log", "sent via prior node")
        second.free()
        node.call("log", "after second.free")
        node.call("request_permissions_result", "FIELD", false)
    print("LOGGER_FETCH")
    for i in 600:
        if FileAccess.file_exists(OS.get_environment("GW2_LOG_FINISH")):
            quit()
            return
        await process_frame
    quit(1)
'''
STAMP = re.compile(rb'\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d{3}(?:\d{3}){0,2})? UTC\] ')
CASES = (('GET', '/log'), ('GET', '/LOG'), ('GET', '/log/'), ('GET', '/log?x'),
         ('POST', '/log'), ('GET', '/log'))


def request(port, method, path):
    client = HTTPConnection('127.0.0.1', port, timeout=3)
    try:
        client.request(method, path)
        result = client.getresponse()
        body = result.read()
        assert int(result.getheader('Content-Length')) == len(body)
        return result.status, result.getheader('Content-Type'), body
    finally:
        client.close()


def observe_output(home, program, script, env, title, args):
    """Capture console and HTTP output separately after an isolated paired scene is ready."""
    finish = home / 'done'
    env['GW2_LOG_FINISH'] = str(finish)
    command = [*program, '--headless', '--script', script, '--max-fps', '100', '--',
               '--logger-port=46721', '--crash-report-address=127.0.0.1:9', *args]
    log = home / 'godot.log'
    with log.open('wb') as stream:
        proc = subprocess.Popen(command, cwd=home, env=env, stdout=stream, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 15
        while f'{title.upper()}_DONE'.encode() not in log.read_bytes():
            if proc.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f'{home.name}\n{log.read_text()[-1800:]}')
            time.sleep(0.025)
        status, _, body = request(46721, 'GET', '/log')
        assert status == 200 and f'{title} test completed'.encode() in body
    finally:
        finish.touch()
        try:
            proc.wait(4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    raw = log.read_bytes()
    if proc.returncode or b'ERROR:' in raw or b'panicked at' in raw:
        raise RuntimeError(raw[-1450:])
    return STAMP.sub(b'[UTC] ', raw).decode().splitlines(), body


def run(directory, cmd, script, port):
    env = isolated_home(directory)
    env.update(GW2_LOG_FINISH=str(directory / 'done'), GW2_LOG_SECOND='yes' if port is not None else 'no')
    cmd += ['--headless', '--disable-crash-handler', '--script', str(script), '--max-fps', '60']
    if port is not None:
        cmd += ['--', '--logger-port', str(port)]
    log = directory / 'godot.log'
    with log.open('wb') as stream:
        proc = subprocess.Popen(cmd, cwd=directory, env=env, stdout=stream, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 15
        while b'LOGGER_FETCH' not in log.read_bytes():
            if proc.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError(log.read_text()[-1800:])
            time.sleep(0.02)
        results = [request(port or 46868, *case) for case in CASES]
        assert b'LOG_BIND 1 message 4' in log.read_bytes(), log.read_text()[-1200:]
        assert results[0] == results[4] == results[5], results
        assert results[0][:2] == (200, 'text/plain; charset=UTF-8')
        assert all(r == (400, None, b'') for r in results[1:4]), results
        normalized = STAMP.sub(b'[UTC] ', results[0][2]).decode()
        print(directory.name, port, repr(normalized), flush=True)
        return normalized
    finally:
        (directory / 'done').touch()
        try:
            proc.wait(7)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise
        if proc.returncode:
            raise RuntimeError(log.read_text()[-1800:])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    args = parser.parse_args()
    with pair(args.client) as (work, original, client):
        script = work / 'logger.gd'
        script.write_text(SCRIPT)
        for port in (None, 46721):
            reference = run(work / f'original-{port}', original.copy(), script, port)
            actual = run(work / f'rebuild-{port}', client.copy(), script, port)
            assert '[UTC] src/graphwar_root_node.rs:1302 - Root node ready\n' in reference
            suffix = '[UTC] probe #1 整行\nprobe #2.\n[UTC] \n'
            if port is not None:
                suffix += '[UTC] src/graphwar_root_node.rs:861 - Request permissions returned. FIELD = false.\n'
            assert reference.endswith(suffix)
            assert reference == actual
    print('2 ports, 2 builds, 6 requests per run, normalized log text matches')


if __name__ == '__main__':
    main()
