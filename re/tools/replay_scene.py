#!/usr/bin/env python3
"""Exercise the replay list, checkpoint buttons and pause icon in both Godot clients."""
import argparse
import gzip
import json
from pathlib import Path
import subprocess

from godot_pair import ROOT, REPO_ROOT, isolated_home, pair

SNAPSHOT = REPO_ROOT / '.reference/replays/gw2-replays-snapshot/replays'
CASES = ('1782640359', '1782640520', '1782640836')

OPEN = r'''extends SceneTree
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
'''

PLAY = r'''    rows.get_child(0).find_child("PlayReplayButton", true, false).emit_signal("pressed")
    for i in 5: await process_frame
'''

BUTTONS = r'''    snap("open")
    for k in ["⏭", "⏭", "⏮︎", "play_pause", "play_pause", "⏮︎", "⏭"]:
        press(play, k)
        snap(k + " immediate")
        for i in 4: await process_frame
        snap(k)
'''

WATCH = r'''    # This clip has a single soldier. Inspect each layer before the next one
    # enters the tree. A snapshot taken after process misses this distinction.
    var entered := []
    var watch := func(child):
        if not (child is Sprite2D or child is RichTextLabel): return
        var parent = child.get_parent()
        if not parent or not parent.is_class("EntityDrawer"): return
        if entered.size() >= 4: return
        var key = child.texture.resource_path.get_file().get_basename() if child is Sprite2D else "name"
        if key == "target": return
        var earlier := {}
        for layer in parent.get_children():
            if layer == child or not layer is Sprite2D: continue
            var name = layer.texture.resource_path.get_file().get_basename()
            if name != "target":
                earlier[name] = [layer.visible, layer.scale != Vector2.ONE]
        entered.append([key, earlier])
    node_added.connect(watch)
'''

LIFE = r'''    node_added.disconnect(watch)
    print("ROW ", JSON.stringify(["attach", entered]))
    var plane = play.find_child("GraphwarPlane", true, false)
    var drawer = plane.find_children("*", "EntityDrawer", true, false)[0]
    for step in 2:
        if step == 1: press(play, "⏭")
        for i in 24: await process_frame
        var layers := {}
        for child in drawer.get_children():
            var key = child.get_class()
            if child is Sprite2D:
                key = child.texture.resource_path.get_file().get_basename()
            if layers.has(key): push_error("Duplicate layer " + key)
            layers[key] = [child.visible, child.is_visible_in_tree()]
        print("ROW ", JSON.stringify([step, play.visible, drawer.is_visible_in_tree(), layers]))
'''

CLOSE = r'''    press(play, "ask_exit_play")
    for i in 5: await process_frame
    press(scene, "exit_play")
    for i in 5: await process_frame
    # All UI observations are complete. At high FPS the last pop can still be
    # referenced by AudioStreamPlaybackMP3 after the scene has left the tree.
    var sounds: Array[String] = []
    for path in ["res://sounds/", "res://assets/sounds/"]:
        for name in ["pop", "unpop", "squash", "spark", "explosion"]:
            var file_name = path + name + ".mp3"
            if ResourceLoader.has_cached(file_name):
                sounds.append(file_name)
    if sounds.size() != 5:
        push_error("Expected the five in-game effect streams, got " + str(sounds))
        quit(4)
        return
    scene.queue_free()
    var deadline := Time.get_ticks_msec() + 1500
    while not sounds.is_empty():
        await process_frame
        for i in range(sounds.size() - 1, -1, -1):
            if not ResourceLoader.has_cached(sounds[i]):
                sounds.remove_at(i)
        if not sounds.is_empty() and Time.get_ticks_msec() >= deadline:
            push_error("Effect streams still cached after scene teardown: " + str(sounds))
            quit(5)
            return
    print("DONE")
    quit()
'''


def capture(work, program, name, source, fps=120):
    home = work / f'{name}-{source.name}'
    env = isolated_home(home)
    if not source.is_file():
        raise SystemExit(f'Missing replay {source}')
    env['REPLAY_SOURCE'] = str(source)
    proc = subprocess.run([*program, '--headless', '--verbose', '--max-fps', str(fps), '--quit-after', '600',
                           '--script', work / 'buttons.gd', '--', '--broker-address=127.0.0.1:9',
                           '--crash-report-address=127.0.0.1:9'], cwd=home, env=env, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    lines = proc.stdout.splitlines()
    if proc.returncode or 'DONE' not in lines or any(
            msg in proc.stdout for msg in ('ERROR:', 'panicked at', 'leaked at exit')):
        raise SystemExit(f'{name} {source.name} exit={proc.returncode}\n{proc.stdout[-2000:]}')
    return [json.loads(line[4:]) for line in lines if line.startswith('ROW ')]


def observe(work, program, name, case, fps=120):
    rows = capture(work, program, name, SNAPSHOT / case, fps)
    assert len(rows) == 15 and all(r[1] and not r[4] and r[5] for r in rows), (name, case, rows)
    assert [r[6] for r in rows[7:11]] == ['play_option', 'pause_option', 'pause_option', 'play_option']
    if case == '1782640836':
        assert rows[0][3] == rows[6][3] == '-11.54' and rows[4][3] != rows[0][3]
    if case == '1782640520':
        assert [rows[i][2].strip() for i in (0, 4, 6, 14)] == ['5', '4', '5', '4']
    return rows


def check_life(work, original, rebuilt):
    """Change only LifeInfo in disposable copies of a stationary-target replay."""
    (work / 'buttons.gd').write_text(OPEN + WATCH + PLAY + LIFE + CLOSE)
    with gzip.open(SNAPSHOT / CASES[0], 'rb') as src:
        lines = src.readlines()
    records = [json.loads(line) for line in lines]
    changes = [(r['tick'], info['entity_id'], info['alive']) for r in records
               if (info := r['event'].get('LifeInfo'))]
    assert changes == [(15, 348, True), (15, 350, True)] * 2 + [(3515, 350, False)]
    for variant, target in [('reference', [True, False]), ('absent', [True, True]),
                            ('dead', [False, False]), ('late', [True, False])]:
        clip = work / CASES[0]
        with gzip.open(clip, 'wb') as out:
            for row, line in zip(records, lines, strict=True):
                life = row['event'].get('LifeInfo')
                if life and (variant == 'absent' or (variant == 'late' and life['alive'])):
                    continue
                if life and variant == 'dead':
                    row = dict(row, event={'LifeInfo': dict(life, alive=False)})
                    line = json.dumps(row, separators=(',', ':')).encode() + b'\n'
                out.write(line)
        # Alive layers have already been positioned and scaled. Dead layers have
        # been hidden and retain their initial scale. Target order varies.
        order = ('yellow', 'regular_eyes', 'soldier_helmet', 'name')
        expected = [['attach', [
            [key, {k: [variant != 'dead'] * 2 for k in order[:i]}]
            for i, key in enumerate(order)
        ]]]
        for step, shown in enumerate(target):
            layers = {key: [variant != 'dead'] * 2 for key in
                      ('yellow', 'regular_eyes', 'soldier_helmet', 'RichTextLabel')}
            layers['target'] = [shown] * 2
            expected.append([step, True, True, layers])
        for side, program in [('original', original), ('rebuilt', rebuilt)]:
            observed = capture(work, program, f'{side}-{variant}', clip)
            assert observed == expected, (variant, side, observed, expected)
        print(f'LifeInfo {variant}: layer creation order and both visibility checkpoints matched')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--check-life', action='store_true', help='also isolate the LifeInfo visibility gate')
    parser.add_argument('--check-teardown', action='store_true',
                        help='Repeat 1782640520 at four frame caps and check stream release')
    args = parser.parse_args()
    with pair(args.client) as (work, original, rebuilt):
        if args.check_life:
            check_life(work, original, rebuilt)
        (work / 'buttons.gd').write_text(OPEN + PLAY + BUTTONS + CLOSE)
        for case in CASES:
            a = observe(work, original, 'original', case)
            b = observe(work, rebuilt, 'rebuilt', case)
            for i, (x, y) in enumerate(zip(a, b, strict=True)):
                assert x == y, (case, i, x, y)
            print(case, len(a), 'replay UI samples matched', flush=True)
        if args.check_teardown:
            for i, fps in enumerate((60, 120, 180, 240) * 4):
                for label, program in [('original', original), ('rebuilt', rebuilt)]:
                    # Keep the per-run checks. Timer and interpolation samples depend on FPS.
                    observe(work, program, f'{label}-{i}-{fps}', '1782640520', fps)
            print('1782640520: all five streams released in 16 runs per client', flush=True)


if __name__ == '__main__':
    main()
