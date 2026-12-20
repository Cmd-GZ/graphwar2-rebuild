#!/usr/bin/env python3
"""Exercise the replay list, checkpoint buttons and pause icon in both Godot clients."""
import argparse
import gzip
import json
from pathlib import Path
import subprocess

from godot_pair import AUDIO_CLEANUP, ROOT, REPO_ROOT, isolated_home, pair

SNAPSHOT = REPO_ROOT / '.reference/replays/gw2-replays-snapshot/replays'
CASES = ('1782640359', '1782640520', '1782640836')

LOBBY = r'''extends SceneTree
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
    var fire = play.find_child("FireButton", true, false)
    print("ROW ", JSON.stringify([key, play.visible, timer.text, field.text, field.editable,
        button.is_visible_in_tree(), icon, plane.get_child_count(), AudioServer.is_bus_mute(0),
        fire.visible, fire.is_visible_in_tree(), fire.disabled]))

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
    if root.get_visible_rect().size != Vector2(1920, 1080):
        quit(3)
        return
'''

OPEN = LOBBY + r'''    if rows.get_child_count() != 1:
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

LINE_WATCH = r'''    var plane = play.find_child("GraphwarPlane", true, false)
    var axis = plane.find_children("*", "AxisDrawer", false, false)[0]
    var draws := [0, 0]
    var board_draw = func(): draws[0] += 1
    var axis_draw = func(): draws[1] += 1
    plane.draw.connect(board_draw)
    axis.draw.connect(axis_draw)
    var lines := []
    var watch = func(child):
        if child is Line2D and child.get_parent() == plane:
            lines.append(child)
    node_added.connect(watch)
'''

FIRST_LINE = r'''    # A new curve is added during draw. Read it before the next process
    # and again one frame later. Point counts vary with the actual clock.
    var initial = draws.duplicate()
    press(play, "play_pause")
    for i in 300:
        await process_frame
        if not lines.is_empty(): break
    if lines.is_empty():
        push_error("No new Line2D on the first shot")
        quit(6)
        return
    var line: Line2D = lines[0]
    for phase in ["new", "next"]:
        print("ROW ", JSON.stringify([phase, line.position.x, line.position.y,
            line.width, line.scale.x, line.scale.y, line.joint_mode, line.get_point_count(),
            plane.size.x, plane.size.y, draws[0] - initial[0], initial[1], draws[1]]))
        await process_frame
    node_added.disconnect(watch)
    plane.draw.disconnect(board_draw)
    axis.draw.disconnect(axis_draw)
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

CLOSE = r'''    # A live shot may still have a generator in the audio mixer.
    var playing = active_generators(scene)
    press(play, "ask_exit_play")
    for i in 5: await process_frame
    press(scene, "exit_play")
    for i in 5: await process_frame
    await finish_audio(scene, playing)
''' + AUDIO_CLEANUP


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
    assert [r[8] for r in rows] == [False] * 10 + [True] * 5, (name, case, rows)
    assert all(r[9:] == [True, False, False] for r in rows), (name, case, rows)
    if case == '1782640836':
        assert rows[0][3] == rows[6][3] == '-11.54' and rows[4][3] != rows[0][3]
    if case == '1782640520':
        assert [rows[i][2].strip() for i in (0, 4, 6, 14)] == ['5', '4', '5', '4']
    return rows


def check_lines(work, original, rebuilt):
    """The first new curve keeps the engine defaults through its creation frame."""
    (work / 'buttons.gd').write_text(OPEN + LINE_WATCH + PLAY + FIRST_LINE + CLOSE)
    for side, program in [('original', original), ('rebuilt', rebuilt)]:
        first, next_frame = capture(work, program, side + '-line', SNAPSHOT / CASES[2], fps=60)
        assert first[:7] == ['new', 0, 0, 10, 1, 1, 0], (side, first)
        w, h = first[8:10]
        assert w > 0 and h > 0 and next_frame[8:10] == [w, h], (side, first, next_frame)
        assert next_frame[0] == 'next' and next_frame[6] == 2, (side, next_frame)
        for value, expected in zip(next_frame[1:6], (w / 2, h / 2, .125, w / 50, -w / 50), strict=True):
            assert abs(value - expected) < 1e-5, (side, next_frame, expected)
        assert next_frame[7] >= first[7] >= 0 and next_frame[7] > 0, (side, first, next_frame)
        assert next_frame[10] == first[10] + 1 and first[10] > 1
        assert next_frame[11] > 0 and next_frame[11] == next_frame[12], (side, first, next_frame)
        print(f'{side}: Line2D creation and next frame matched, '
              f'{next_frame[10]} board draws, no extra axis redraws')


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


DETACHED = r'''    var extra = []
    for parent_node in [scene, root]:
        var branch = Control.new()
        parent_node.add_child(branch)
        var board = ClassDB.instantiate("GraphwarPlane")
        branch.add_child(board)
        board.size = Vector2(720, 380)
        extra.append(board)
    var boards = [play.find_child("GraphwarPlane", true, false)] + extra
'''
BOARDS = r'''    for k in 2:
        if k == 1: press(play, "⏭")
        for i in 24: await process_frame
        for board in boards:
            var layers = {}
            var drawer = board.find_children("*", "EntityDrawer", true, false)[0]
            for ch in drawer.get_children():
                if ch is Sprite2D:
                    var key = ch.texture.resource_path.get_file().get_basename()
                    if layers.has(key): push_error("Duplicate layer " + key)
                    layers[key] = ch.visible
            print("ROW ", JSON.stringify([k, board.owner != null, scene.is_ancestor_of(board), layers]))
    # Keep the three boards alive until their shared backend stops.
    extra[1].get_parent().reparent(scene)
'''


def check_roots(work, original, rebuilt):
    """Add one ownerless plane under the main scene and one under its parent."""
    (work / 'buttons.gd').write_text(OPEN + DETACHED + PLAY + BOARDS + CLOSE)
    expected = []
    for step in (0, 1):
        layers = dict(yellow=True, regular_eyes=True, soldier_helmet=True, target=not step)
        for owned, descendant in [(True, True), (False, True), (False, False)]:
            expected.append([step, owned, descendant, layers])
    for side, program in [('original', original), ('rebuilt', rebuilt)]:
        observed = capture(work, program, f'{side}-roots', SNAPSHOT / CASES[0], fps=60)
        assert observed == expected, (side, observed, expected)
        print(f'{side}: three planes, four layers, two visibility checkpoints matched')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--check-roots', action='store_true', help='also add two ownerless planes')
    parser.add_argument('--check-life', action='store_true', help='also isolate the LifeInfo visibility gate')
    parser.add_argument('--check-lines', action='store_true', help='inspect the first two Line2D frames')
    parser.add_argument('--check-teardown', action='store_true',
                        help='Repeat 1782640520 at four frame caps and check stream release')
    args = parser.parse_args()
    with pair(args.client) as (work, original, rebuilt):
        if args.check_roots:
            check_roots(work, original, rebuilt)
        if args.check_life:
            check_life(work, original, rebuilt)
        if args.check_lines:
            check_lines(work, original, rebuilt)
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
