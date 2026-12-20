#!/usr/bin/env python3
"""Exit a moving replay through the visible button and open it again on the same root."""
import argparse
import json
from itertools import groupby
from pathlib import Path

from audio_frame_scene import run
from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair


SCENE = r'''
    for i in 3:
        await process_frame
    button.emit_signal("pressed")
    for i in 6:
        await process_frame
    press("play_pause")
    for i in 310:
        await process_frame
        if not active_generators(main).is_empty():
            break
    var old = active_generators(main)
    if old.size() != 1:
        quit(8)
        return
    var tracks = [info(old)]
    var play = main.find_child("PlayScreen", true, false)
    var actions := []
    for node in play.find_children("*", "GraphwarButton", true, false):
        if node.is_visible_in_tree() and node.input_text == "ask_exit_play":
            actions.append(node)
    if actions.size() != 1:
        quit(9)
        return
    actions[0].emit_signal("pressed")
    for i in 221:
        await process_frame
        if i in [5, 220]:
            tracks.append(info(old))
    var entry = box.get_child(0).find_child("PlayReplayButton", true, false)
    if not entry.is_visible_in_tree():
        quit(10)
        return
    entry.emit_signal("pressed")
    for i in 2:
        await process_frame
    tracks.append(info(old))
    for i in 150:
        await process_frame
        if not is_instance_id_valid(old[0]):
            break
    tracks.append(info(old))
    print("RESULT ", JSON.stringify(tracks))
    await finish_audio(main, old)

func info(old):
    var tracks = []
    for child in main.get_children():
        if not child is AudioStreamPlayer or child.is_queued_for_deletion():
            continue
        var name = "humm" if child.stream is AudioStreamGenerator else child.stream.resource_path.get_file()
        tracks.append([name, child.playing])
    return [snapshot(), tracks, active_generators(main) == old, is_instance_id_valid(old[0])]
''' + AUDIO_CLEANUP


TRACE = r'''
const base = Process.getModuleByName(library).base;
Interceptor.attach(base.add(symbols.frame), {
    onEnter(args) { this.root = ptr(args[0].toString()); },
    onLeave() {
        const b = this.root.add(layout.backend).readPointer();
        const a = this.root.add(layout.audio_control).readPointer();
        const ready = !b.add(24+layout.client).readPointer().isNull();
        send([ready, a.add(40).readU64().toNumber()]);
    }
});
'''


def hooks(client):
    from replay_start_scene import LINUX, debug_symbols

    cfg = LINUX
    if client:
        name = 'libgw2_rebuild.so'
        layout, symbols = debug_symbols(client / name)
        cfg = dict(layout=layout, symbols=symbols, library=name)
    return 'const {layout, symbols, library} = ' + json.dumps(cfg) + ';\n' + TRACE


def check(snapshots, rows):
    assert len(snapshots) == 5, snapshots
    for i, (screen, tracks, same, valid) in enumerate(snapshots):
        lobby = i in (1, 2)
        assert screen['ReplayLobby'] == lobby and screen['PlayScreen'] != lobby, screen
        if i <= 2:
            assert same and valid and tracks[-2:] == [['spark.mp3', False], ['humm', True]], tracks
            assert len(tracks) == 3 and tracks[0][0] == 'explosion.mp3'
        else:
            assert not same and all(path == 'pop.mp3' for path, _ in tracks), tracks
    assert not snapshots[-1][-1], 'previous playback still alive'
    if rows is not None:
        groups = [(ready, [n for _, n in frames]) for ready, frames in groupby(rows, key=lambda r: r[0])]
        assert [ready for ready, _ in groups] == [False, True, False, True], groups
        assert groups[2][1] == [2] * 221, groups[2]
        assert groups[3][1][0] == 1, groups[3]


def main():
    from replay_start_scene import REPLAY_READY

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    parser.add_argument('--ui-only', action='store_true')
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, orig, ours):
        script = work / 'exit_audio.gd'
        script.write_text(REPLAY_READY + SCENE)
        for name, program, target in [('original', orig, None), ('rebuilt', ours, ours[-1])]:
            trace = None if args.ui_only else hooks(target)
            data, rows = run(work / name, program, script, trace, 'slope')
            check(data, rows if trace else None)
            print(name, '5 snapshots, same generator after 221 frames in lobby, released on replay start',
                  '(UI only)' if not trace else '(2 queued without a client)')


if __name__ == '__main__':
    main()
