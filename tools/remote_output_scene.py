#!/usr/bin/env python3
"""Compare stdout, debug logger separation and disconnect popup in a loopback room."""
import argparse
import gzip
import json
from pathlib import Path
import subprocess
import time

from godot_pair import ROOT, isolated_home, pair
from logger_scene import STAMP, request

COMMON = r'''extends SceneTree

var main: Node

func _initialize():
    call_deferred("run")

func press(command: String):
    for node in main.find_children("*", "GraphwarButton", true, false):
        if node.input_text == command:
            node.emit_signal("pressed")
            return
    quit(2)

'''

ROOM = r'''func send(peer: StreamPeerTCP, events: Array):
    var data = PackedByteArray()
    for event in events:
        var packet = JSON.stringify(event).to_utf8_buffer()
        data.append(packet.size() >> 8)
        data.append(packet.size() & 255)
        data.append_array(packet)
    if peer.put_data(data) != OK:
        quit(3)

func run():
    var server = TCPServer.new()
    if server.listen(0, "127.0.0.1") != OK:
        quit(4)
        return
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    await create_timer(0.2).timeout
    press("multiplayer")
    press("join_ip")
    await create_timer(0.1).timeout
    main.find_child("JoinIpIpLineEdit", true, false).text = "127.0.0.1:%d" % server.get_local_port()
    press("join_join_ip")
    while not server.is_connection_available():
        await process_frame
    var peer = server.take_connection()
    peer.set_no_delay(true)
    await create_timer(0.12).timeout
    send(peer, [{"GameStateInfo":{"game_state":"Setup"}}, {"GameNameInfo":{"game_name":"test"}}])
    var setup = main.find_child("GameSetup", true, false)
    while not setup.is_visible_in_tree():
        await process_frame
    send(peer, [{"TickRequest":{}}, {"NewPlayerRequest":{"connection_id":10}}])
    await create_timer(0.15).timeout
    var reason = JSON.parse_string(OS.get_environment("GW2_TEST_REASON"))
    send(peer, [{"ConnectionRemoved":{"connection_id":10,"reason":reason}}])
    var popup = main.find_child("DisconnectedPopUp", true, false)
    var label = popup.find_child("DisconnectedLabel", true, false)
    while not popup.is_visible_in_tree():
        await process_frame
    await process_frame
    print("POPUP ", JSON.stringify(label.text))
    main.call("log", "remote test completed")
    print("REMOTE_DONE")
    while not FileAccess.file_exists(OS.get_environment("GW2_LOG_FINISH")):
        await process_frame
    peer.disconnect_from_host()
    server.stop()
    quit()
'''


REPLAY = r'''
func run():
    DirAccess.make_dir_recursive_absolute("user://replays")
    if DirAccess.copy_absolute(OS.get_environment("GW2_REPLAY"), "user://replays/1767225600") != OK:
        quit(5)
        return
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    await create_timer(0.15).timeout
    press("replay")
    var box = main.find_child("ReplaysContainer", true, false)
    while box.get_child_count() == 0:
        await process_frame
    await process_frame
    var button = box.get_child(0).find_child("PlayReplayButton", true, false)
    button.emit_signal("pressed")
    await create_timer(0.7).timeout
    main.call("log", "remote test completed")
    print("REMOTE_DONE")
    while not FileAccess.file_exists(OS.get_environment("GW2_LOG_FINISH")):
        await process_frame
    quit()
'''


def synthetic_game(directory):
    messages = [
        (10, {"GameNameInfo": {"game_name": "test"}}),
        (10, {"GameStateInfo": {"game_state": "WaitingForFunctions"}}),
        (11, {"TickRequest": {}}),
        (12, {"NewPlayerRequest": {"connection_id": 10}}),
        (160, {"GameStateInfo": {"game_state": "EndingGame"}}),
    ]
    path = directory / "synthetic.gz"
    with gzip.open(path, "wt", encoding="utf-8") as out:
        for tick, event in messages:
            out.write(json.dumps(dict(event=event, tick=tick), separators=(',', ':')) + '\n')
    return path


def run(directory, cmd, script, reason, replay=False):
    env = isolated_home(directory)
    if replay:
        env['GW2_REPLAY'] = str(synthetic_game(directory))
    finish = directory / 'done'
    env.update(GW2_LOG_FINISH=str(finish), GW2_TEST_REASON=json.dumps(reason, ensure_ascii=False))
    cmd = [*cmd, '--headless', '--script', str(script), '--max-fps', '100', '--',
           '--logger-port=46721', '--broker-address=127.0.0.1:9', '--crash-report-address=127.0.0.1:9']
    log = directory / 'godot.log'
    with log.open('wb') as stream:
        proc = subprocess.Popen(cmd, cwd=directory, env=env, stdout=stream, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 12
        while b'REMOTE_DONE' not in log.read_bytes():
            if proc.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(log.read_text()[-1450:])
            time.sleep(0.025)
        status, _, body = request(46721, 'GET', '/log')
        assert status == 200 and b'remote test completed' in body
        assert b'graphwar_remote_event_handler.rs:' not in body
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
    lines = STAMP.sub(b'[UTC] ', raw).decode().splitlines()
    popup = None
    if not replay:
        popup, = [json.loads(s[6:]) for s in lines if s.startswith('POPUP ')]
    printed = [s for s in lines if 'graphwar_remote_event_handler.rs:' in s]
    print(directory.name, repr(popup), len(printed), "diagnostic lines", flush=True)
    return popup, printed


def expected_lines(replay=False, reason=None):
    fixture = ROOT / 'fixtures/remote_output_truth.jsonl'
    rows = [json.loads(s) for s in fixture.read_text().splitlines()]
    selects = [(1, None), (8, None)]
    if not replay:
        selects.append((6, reason))
    expected = []
    for tag, text in selects:
        line, = [row['line'] for row in rows if not row['upstream']
                 and row['tag'] == tag and row['reason'] == text]
        expected.append(STAMP.sub(b'[UTC] ', line.encode()).decode().rstrip('\n'))
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.add_argument('--client', type=Path, default=ROOT / 'client')
    args = parser.parse_args()
    with pair(args.client) as (work, original, client):
        script = work / 'remote.gd'
        script.write_text(COMMON + REPLAY)
        reference = run(work / 'original-replay', original, script, None, replay=True)
        actual = run(work / 'rebuild-replay', client, script, None, replay=True)
        assert reference == actual == (None, expected_lines(replay=True))
        script.write_text(COMMON + ROOM)
        for i, reason in enumerate((None, '', '测试 🎲', 'line 1\n"line 2"\\\t\r')):
            reference = run(work / f'original-{i}', original, script, reason)
            actual = run(work / f'rebuild-{i}', client, script, reason)
            label = 'You have been disconnected.' if reason is None else reason
            assert reference == actual == (label, expected_lines(reason=reason))


if __name__ == '__main__':
    main()
