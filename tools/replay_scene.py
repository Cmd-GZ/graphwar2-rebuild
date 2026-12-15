#!/usr/bin/env python3
"""Exercise the replay list, checkpoint buttons and pause icon in both Godot clients."""
import argparse
import json
from pathlib import Path
import subprocess

from godot_pair import ROOT, isolated_home, pair

SNAPSHOT = ROOT / '.reference/replays/gw2-replays-snapshot/replays'
CASES = ('1782640359', '1782640520', '1782640836')

SCRIPT = r'''extends SceneTree
var scene
var play

func _initialize():
    start.call_deferred()

func press(where, key):
    for b in where.find_children("*", "GraphwarButton", true, false):
        if b.input_text == key:
            b.emit_signal("pressed")
            return
    push_error("Missing command " + key)

func snap(key):
    var field = play.find_child("GraphwarFunctionInput", true, false)
    var timer = play.find_child("TimerLabel", true, false)
    var button = play.find_child("PlayPauseButton", true, false)
    var icon = button.icon.resource_path.get_file().get_basename() if button.icon else ""
    var plane = play.find_child("GraphwarPlane", true, false)
    print("ROW ", JSON.stringify([key, play.visible, timer.text, field.text, field.editable,
        button.is_visible_in_tree(), icon, plane.get_child_count()]))

func start():
    # The two packs can have different headless viewport defaults.
    root.size = Vector2i(1920, 1080)
    root.content_scale_size = root.size
    var file = OS.get_environment("REPLAY_SOURCE")
    DirAccess.make_dir_recursive_absolute("user://replays")
    if DirAccess.copy_absolute(file, "user://replays/" + file.get_file()) != OK:
        quit(2)
        return
    scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(scene)
    play = scene.find_child("PlayScreen", true, false)
    var rows = scene.find_child("ReplaysContainer", true, false)
    for i in 6: await process_frame
    press(scene, "replay")
    for i in 15: await process_frame
    if rows.get_child_count() != 1 or root.get_visible_rect().size != Vector2(1920, 1080):
        quit(3)
        return
    rows.get_child(0).find_child("PlayReplayButton", true, false).emit_signal("pressed")
    for i in 5: await process_frame
    snap("open")
    for k in ["⏭", "⏭", "⏮︎", "play_pause", "play_pause", "⏮︎", "⏭"]:
        press(play, k)
        snap(k + " immediate")
        for i in 4: await process_frame
        snap(k)
    press(play, "ask_exit_play")
    for i in 5: await process_frame
    press(scene, "exit_play")
    for i in 5: await process_frame
    scene.queue_free()
    for i in 5: await process_frame
    print("DONE")
    quit()
'''


def observe(work, program, name, case):
    home = work / f'{name}-{case}'
    env = isolated_home(home)
    source = SNAPSHOT / case
    if not source.is_file():
        raise SystemExit(f'Missing replay {source}')
    env['REPLAY_SOURCE'] = str(source)
    proc = subprocess.run([*program, '--headless', '--max-fps', '120', '--quit-after', '600',
                           '--script', work / 'buttons.gd', '--', '--broker-address=127.0.0.1:9',
                           '--crash-report-address=127.0.0.1:9'], cwd=home, env=env, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    lines = proc.stdout.splitlines()
    if proc.returncode or 'DONE' not in lines or any(
            msg in proc.stdout for msg in ('ERROR:', 'panicked at', 'leaked at exit')):
        raise SystemExit(f'{name} {case} exit={proc.returncode}\n{proc.stdout[-2000:]}')
    rows = [json.loads(line[4:]) for line in lines if line.startswith('ROW ')]
    assert len(rows) == 15 and all(r[1] and not r[4] and r[5] for r in rows), (name, case, rows)
    assert [r[6] for r in rows[7:11]] == ['play_option', 'pause_option', 'pause_option', 'play_option']
    if case == '1782640836':
        assert rows[0][3] == rows[6][3] == '-11.54' and rows[4][3] != rows[0][3]
    if case == '1782640520':
        assert [rows[i][2].strip() for i in (0, 4, 6, 14)] == ['5', '4', '5', '4']
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', type=Path, default=ROOT / 'client')
    parser.add_argument('--check', action='store_true', required=True)
    args = parser.parse_args()
    with pair(args.client) as (work, original, rebuilt):
        (work / 'buttons.gd').write_text(SCRIPT)
        for case in CASES:
            a = observe(work, original, 'original', case)
            b = observe(work, rebuilt, 'rebuilt', case)
            for i, (x, y) in enumerate(zip(a, b, strict=True)):
                assert x == y, (case, i, x, y)
            print(case, len(a), 'replay UI samples matched', flush=True)


if __name__ == '__main__':
    main()
