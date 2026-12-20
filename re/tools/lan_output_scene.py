#!/usr/bin/env python3
"""Check queued UDP announcements and the real room rows in two isolated Godot processes."""
import argparse
import json
from pathlib import Path

from godot_pair import REPO_ROOT, isolated_home, pair
from logger_scene import observe_output
from remote_output_scene import COMMON


SCENE = COMMON + r'''
var list
var rows_seen := {}

func announce(peer, title, count, locked, port=62031):
    var data = {
        "room_name": title, "game_state": "Setup", "current_player_count": count,
        "address": "192.0.2.1:%d" % port, "axis_mode": "EveryUnit", "locked": locked,
        "function_mode": "NormalFunction", "turn_mode": "SequentialTurns", "time_mode": "Timer1m",
    }
    if peer.put_packet(JSON.stringify(data).to_utf8_buffer()) != OK:
        quit(7)

func sender():
    var peer = PacketPeerUDP.new()
    if peer.bind(0, "::1") != OK or peer.set_dest_address("::1", 42968) != OK:
        quit(6)
    return peer

func snapshot(stage):
    var data = []
    for row in list.get_children():
        var name_node = row.find_child("RoomName", true, false)
        if not name_node or not name_node.is_visible_in_tree():
            continue
        var join = row.find_child("JoinButton", true, false)
        var count = row.find_child("PlayerCount", true, false)
        var images = []
        for name in ["AxisModeButton", "FunctionModeButton", "TurnModeButton", "TimeModeButton"]:
            var icon = row.find_child(name, true, false).icon
            images.append(icon.resource_path if icon else "")
        var id = row.get_instance_id()
        if not rows_seen.has(id):
            rows_seen[id] = rows_seen.size()
        data.append([name_node.text, count.text, join.disabled, images, rows_seen[id], join.has_meta("room_address")])
    data.sort_custom(func(a, b): return a[0] < b[0])
    print("ROOMS ", JSON.stringify([stage, data]))

func run():
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    list = main.find_child("GraphwarLanVBox", true, false)
    for i in 8: await process_frame
    press("multiplayer")
    for i in 5: await process_frame
    press("show_local")
    for i in 5: await process_frame
    snapshot("empty")
    var a = sender()
    var b = sender()
    if a.put_packet(PackedByteArray([255])) != OK or a.put_packet("{有中文".to_utf8_buffer()) != OK:
        quit(8)
        return
    announce(a, "A", 1, false)
    announce(a, "B", 2, true)
    if a.put_packet("null".to_utf8_buffer()) != OK:
        quit(8)
        return
    announce(a, "C", 3, false)
    announce(b, "D", 4, true)
    for i in 12:
        await process_frame
        snapshot(str(i))
    press("show_global")
    for i in 5: await process_frame
    snapshot("global")
    press("show_local")
    for i in 5: await process_frame
    snapshot("local")
    press("exit_lan_lobby")
    for i in 5: await process_frame
    press("multiplayer")
    for i in 5: await process_frame
    press("show_local")
    for i in 5: await process_frame
    snapshot("again")
    var first = TCPServer.new()
    var second = TCPServer.new()
    if first.listen(0, "::1") != OK or second.listen(0, "::1") != OK:
        quit(9)
        return
    announce(a, "Old", 5, true, first.get_local_port())
    for i in 5: await process_frame
    snapshot("old")
    announce(a, "New", 6, false, second.get_local_port())
    for i in 5: await process_frame
    snapshot("new")
    var join = list.find_child("JoinButton", true, false)
    if not join or join.disabled or not join.is_visible_in_tree():
        quit(10)
        return
    join.emit_signal("pressed")
    while not first.is_connection_available() and not second.is_connection_available():
        await process_frame
    print("JOIN ", JSON.stringify([first.is_connection_available(), second.is_connection_available()]))
    main.call("log", "lan test completed")
    print("LAN_DONE")
    while not FileAccess.file_exists(OS.get_environment("GW2_LOG_FINISH")):
        await process_frame
    quit()
'''


def run(home, program, script, *, dev=False):
    lines, body = observe_output(home, program, script, isolated_home(home), 'lan',
                                 ['--broker-address=127.0.0.1:9'])
    assert b'graphwar_lan_broadcaster_v6.rs:' not in body
    logs = [s for s in lines if '] src/graphwar_lan_broadcaster_v6.rs:' in s]
    prefix = '[UTC] src/graphwar_lan_broadcaster_v6.rs:97 - Failed to deserialize '
    assert logs == [prefix + '{有中文.', prefix + 'null.'], logs
    assert [s for s in lines if s.startswith('JOIN ')] == ['JOIN [false,true]']
    frames = [json.loads(s[6:]) for s in lines if s.startswith('ROOMS ')]
    expected = [('empty', [])]
    titles = [[], [], ['A'], ['B'], ['B'], ['C']] + [['C', 'D']] * 6
    expected.extend((str(i), values) for i, values in enumerate(titles))
    expected += [('global', []), ('local', ['C', 'D']), ('again', []), ('old', ['Old']), ('new', ['New'])]
    names = ['A', 'B', 'C', 'D', 'Old', 'New']
    result = []
    for (label, entries), (stage, wanted) in zip(frames, expected, strict=True):
        assert label == stage and [e[0] for e in entries] == wanted, (label, entries)
        if stage == 'local':
            # HashMap iteration can swap the two newly created rows.
            assert {e[4] for e in entries} == {2, 3}, entries
        for name, count, locked, icons, row_id, meta in entries:
            assert count == f"  {names.index(name)+1}  " and locked == (name in ('B', 'D', 'Old'))
            assert meta == dev, (name, meta, dev)
            if stage != 'local':
                assert row_id == (4 if name in ('Old', 'New') else int(name == 'D')), entries
            assert all(icons) and len(icons) == 4
            result.append((stage, name, count, locked, icons))
    print(f'{home.name}: {len(frames)} snapshots, two warnings on stdout, joined updated port, dev metadata={dev}')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    parser.add_argument('--player', action='store_true', help='require a client without room_address metadata')
    parser.add_argument('--check', action='store_true', required=True)
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        script = work / 'lan.gd'
        script.write_text(SCENE)
        reference = run(work / 'original', original, script)
        actual = run(work / 'rebuilt', rebuilt, script, dev=not args.player)
        assert actual == reference, [(x, y) for x, y in zip(reference, actual) if x != y][:2]


if __name__ == '__main__':
    main()
