#!/usr/bin/env python3
"""Play short campaign rounds and compare saved progress and entity lifetime at scene boundaries."""
import argparse
import json
from pathlib import Path
import subprocess

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, isolated_home, pair

TARGET_SLOPE = r'''func target_slope():
    var board = play.find_child("GraphwarPlane", true, false)
    var positions = []
    for spr in board.find_children("*", "Sprite2D", true, false):
        if spr.visible and spr.get_parent().is_class("EntityDrawer") and not positions.has(spr.position):
            positions.append(spr.position)
    assert(positions.size() == 2)
    var delta: Vector2 = positions[1] - positions[0]
    assert(abs(delta.x) > 0)
    return -delta.y / delta.x

'''

SCRIPT = r'''extends SceneTree
const SAVE := "user://campaign.save"
var node
var play
var popup
var campaign
var next_key
var first_sprites = []

func _initialize():
    run.call_deferred()

func board_counts(phase):
    var board = play.find_child("GraphwarPlane", true, false)
    var ids = []
    var freeing = 0
    var old = 0
    var visible = 0
    for spr in board.find_children("*", "Sprite2D", true, false):
        if spr.get_parent().is_class("EntityDrawer"):
            ids.append(spr.get_instance_id())
            freeing += int(spr.is_queued_for_deletion())
            old += int(first_sprites.has(spr.get_instance_id()))
            visible += int(spr.visible)
    if first_sprites.is_empty():
        first_sprites = ids
    print("BOARD ", JSON.stringify([phase, ids.size(), freeing, old, visible]))

func on_return():
    if campaign.visible:
        board_counts("show")

func watch_return():
    board_counts("before")
    campaign.visibility_changed.connect(on_return)

func finish_return():
    board_counts("return")
    campaign.visibility_changed.disconnect(on_return)

func track(event):
    var next = campaign.find_child(next_key, true, false)
    var file = FileAccess.get_file_as_bytes(SAVE).hex_encode() if FileAccess.file_exists(SAVE) else null
    var own = popup.find_child("SelfVictoryLabel", true, false)
    var team = popup.find_child("TeamVictoryLabel", true, false)
    var result = [own.text, team.text] if popup.visible else []
    var row = [event, play.visible, popup.visible, campaign.visible, next.visible, file, result]
    print("STEP ", JSON.stringify(row))

func press(parent, cmd):
    for b in parent.find_children("*", "GraphwarButton", true, false):
        if b.get("input_text") == cmd:
            b.emit_signal("pressed")
            return
    push_error("missing button " + cmd)

func run():
    var opts = JSON.parse_string(OS.get_environment("CASE"))
    next_key = "level_%d" % (int(opts[1].trim_prefix("level_")) + 1)
    if opts[0] != null:
        var f = FileAccess.open(SAVE, FileAccess.WRITE)
        f.store_string(opts[0])
        f.close()
    if DisplayServer.get_name() == "headless" and mini(root.size.x, root.size.y) < 100:
        root.size = Vector2i(1920, 1160)
    var path := "res://main.tscn" if FileAccess.file_exists("res://Graphwar.gdextension") else "res://scenes/main.tscn"
    node = load(path).instantiate()
    root.add_child(node)
    play = node.find_child("PlayScreen", true, false)
    popup = node.find_child("EndGamePopUp", true, false)
    campaign = node.find_child("Campaign", true, false)
    for i in 5:
        await process_frame
    track("boot")
    for key in ["campaign", opts[1], "start_level"]:
        press(node, key)
        for i in 240:
            await process_frame
            if i >= 4 and (key != "start_level" or play.visible):
                break
        track(key)
    for i in 75:
        await process_frame
    var field = play.find_child("GraphwarFunctionInput", true, false)
    if opts[2] == "restart":
        print("OPEN ", JSON.stringify([play.visible, field.text, field.editable, field.is_editing(), field.has_focus()]))
        press(play, "1")
        press(play, "8")
        for i in 5:
            await process_frame
        watch_return()
        await leave_first()
        finish_return()
        await restart(field, "18", true)
        await finish_audio(node, active_generators(node))
        return
    var slope = target_slope()
    var miss := "-20*x" if slope >= 0.0 else "20*x"
    field.text = "%.7f*x" % slope if opts[2] == "hit" else miss
    var submitted = field.text
    field.emit_signal("text_changed", field.text)
    for i in 5:
        await process_frame
    field.emit_signal("text_submitted", field.text)
    track("fire")
    for i in 510:
        await process_frame
        if popup.visible:
            break
    track("result")
    for i in 5:
        await process_frame
    track("reading")
    watch_return()
    if opts[3] == "exit":
        press(popup, "exit_play")
    for i in 600:
        await process_frame
        if campaign.visible and not play.visible:
            break
        if FileAccess.file_exists(SAVE) != (opts[0] != null):
            push_error("progress changed before return")
            break
    for i in 4:
        await process_frame
    track("campaign")
    finish_return()
    if opts[0] == null and opts[1] == "level_0":
        await restart(field, submitted, false)
    await finish_audio(node, active_generators(node))

''' + TARGET_SLOPE + r'''func leave_first():
    press(play, "ask_exit_play")
    var confirm = node.find_child("ConfirmPlayExitPopUp", true, false)
    for i in 60:
        await process_frame
        if confirm.is_visible_in_tree():
            break
    if not confirm.is_visible_in_tree():
        push_error("cannot confirm exit")
    press(confirm, "exit_play")
    for i in 240:
        await process_frame
        if campaign.visible and not play.visible:
            break
    for i in 5:
        await process_frame

func restart(field, original_text, exercise_keys):
    var label = play.find_child("OffsetLabel", true, false)
    var old_label = label.text
    if not campaign.visible or original_text.is_empty() or field.text != original_text:
        push_error("input lost on exit")
    var saw_disabled := false
    for cmd in ["level_0", "start_level"]:
        press(node, cmd)
        for i in 300:
            await process_frame
            if not play.visible and not field.editable:
                saw_disabled = true
            if i >= 5 and (cmd != "start_level" or play.visible):
                break
    for i in 75:
        await process_frame
    board_counts("restart")
    print("REOPEN ", JSON.stringify([play.visible, field.text == original_text, field.editable,
        field.is_editing(), field.has_focus(), saw_disabled, label.text == old_label]))
    if exercise_keys:
        press(play, "⇥")
        press(play, "+")
        press(play, "1")
        for i in 6:
            await process_frame
        print("KEYS ", JSON.stringify([field.text, field.editable, field.has_focus()]))
        # Pick a line sloping away from the randomly placed target.
        var slope = target_slope()
        for key in (["-", "2", "0", "*", "x"] if slope >= 0 else ["+", "2", "0", "*", "x"]):
            press(play, key)
        for i in 6:
            await process_frame
        var entered = field.text
        var fire = play.find_child("FireButton", true, false)
        fire.emit_signal("button_down")
        for i in 6:
            await process_frame
        fire.emit_signal("button_up")
        for i in 600:
            await process_frame
            if field.is_editing() or popup.visible:
                break
        print("NEXT ", JSON.stringify([entered in ["18+1-20*x", "18+1+20*x"], popup.visible,
            field.text == entered, field.editable, field.is_editing(), field.has_focus()]))
    await leave_first()
''' + AUDIO_CLEANUP


def run(work, program, label, case):
    directory = work / label
    env = isolated_home(directory)
    env['CASE'] = json.dumps(case)
    proc = subprocess.run([*program, '--headless', '--disable-crash-handler', '--script',
                           work / 'campaign.gd', '--max-fps', '60'],
                          cwd=directory, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=42, text=True)
    rows = [json.loads(r[5:]) for r in proc.stdout.splitlines() if r.startswith('STEP ')]
    for row in rows:
        if row[5] is not None:
            row[5] = bytes.fromhex(row[5]).decode('utf-8')
    # Both builds can emit Godot's polygon diagnostic on a generated board.
    # Report it separately. The scene traces compare the input state within each run.
    polygon = 'ERROR: Invalid polygon data, triangulation failed.'
    if polygon in proc.stdout:
        print(f'{label}: {proc.stdout.count(polygon)} polygon diagnostics', flush=True)
    errors = [line for line in proc.stdout.splitlines() if 'ERROR:' in line and line != polygon]
    quick = case[2] == 'restart'
    if proc.returncode or errors or 'DONE' not in proc.stdout.splitlines() or len(rows) != (4 if quick else 8):
        raise RuntimeError(f'{label}: {proc.stdout[-2800:]}')
    board = [json.loads(r[6:]) for r in proc.stdout.splitlines() if r.startswith('BOARD ')]
    restart = case[0] is None and case[1] == 'level_0'
    assert len(board) == (4 if restart else 3), (label, board)
    _, count, _, _, visible = board[0]
    assert count > 0 and board[:3] == [
        ['before', count, 0, 0, visible],
        ['show', count, 0, count, visible],
        ['return', count, 0, count, visible],
    ], (label, board)
    if restart:
        assert board[3] == ['restart', count, 0, 0, count], (label, board)
    print(f'{label}: sprites {board}', flush=True)
    if restart:
        def trace(key):
            val, = [json.loads(r[len(key) + 1:]) for r in proc.stdout.splitlines() if r.startswith(key + ' ')]
            return val

        reopened = trace('REOPEN')
        assert reopened == [True, True, False, False, False, True, True], (label, reopened)
        if quick:
            assert trace('OPEN') == [True, '', True, True, True]
            assert trace('KEYS') == ['18+1', False, False]
            assert trace('NEXT') == [True, False, True, True, True, True], (label, trace('NEXT'))
        print(f'{label}: reopened {reopened}, keypad and next turn={quick}', flush=True)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    args = parser.parse_args()
    with pair(args.client) as (work, original, player):
        (work / 'campaign.gd').write_text(SCRIPT)
        early = (None, 'level_0', 'restart', 'exit')
        early_scene = run(work, original, 'original-early', early)
        assert early_scene == run(work, player, 'player-early', early)
        for i, case in enumerate([
            (None, 'level_0', 'hit', 'exit'),
            (None, 'level_0', 'hit', 'auto'),
            ('level_3', 'level_0', 'hit', 'exit'),
            ('level_6', 'level_7', 'miss', 'auto'),
        ]):
            a = run(work, original, f'original-{i}', case)
            b = run(work, player, f'player-{i}', case)
            print(case, a[-3], a[-1], flush=True)
            assert a == b, (case, a, b)
            old, level, aim, _ = case
            won = aim == 'hit'
            assert a[-3][0:3] == ['result', True, True] and a[-3][4] == (old == 'level_3'), a
            labels = ['YOU WON', 'Team 1 Victory!'] if won else ['YOU lOST', 'Team 2 Victory!']
            assert a[-3][6] == labels, a
            assert a[-3][1:] == a[-2][1:] and all(r[5] == old for r in a[:-1]), a
            assert a[-1] == ['campaign', False, False, True, won, old or level, []], a


if __name__ == '__main__':
    main()
