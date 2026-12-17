#!/usr/bin/env python3
"""Observe real local-room joins through the same scene buttons on both Linux libraries.

Run in a private network namespace with only loopback up. Compare transitions,
not timing, random names, allocated ports or the number of frames per response.
"""
import argparse
import json
from pathlib import Path
import subprocess

from godot_pair import ROOT, REPO_ROOT, isolated_home, pair

OUT = ROOT / 'fixtures/host_scene_truth.jsonl'

SCRIPT = r'''extends SceneTree
var node
var setup
var teams := []

func _initialize():
    run.call_deferred()

func snapshot():
    var screens := []
    for control in setup.get_parent().get_children():
        if control is Control and control.visible:
            screens.append(control.name)
    var roster := []
    for side in teams:
        var entries := []
        for label in side.find_children("PlayerNameLabel", "Label", true, false):
            entries.append(not label.text.is_empty())
        roster.append(entries)
    return [screens, roster]

func press(cmd):
    for b in node.find_children("*", "GraphwarButton", true, false):
        if b.get("input_text") == cmd:
            # exit_play also occurs in the endgame popup. Use the confirmation button.
            if cmd == "exit_play" and not b.is_visible_in_tree():
                continue
            if not b.is_visible_in_tree() or b.disabled:
                push_error("disabled or hidden " + cmd)
            b.emit_signal("pressed")
            return
    push_error("missing " + cmd)

func settled(cmd, previous, current):
    match cmd:
        "create_game":
            return current == [["GameSetup"], [[true], []]]
        "add_bot_2":
            return current == [["GameSetup"], [[true], [true]]]
        "start_game":
            return previous[1][1].is_empty() or current[0].has("PlayScreen")
    return true

func run():
    if DisplayServer.get_name() == "headless" and mini(root.size.x, root.size.y) < 100:
        root.size = Vector2i(1920, 1160)
    var path := "res://main.tscn" if FileAccess.file_exists("res://Graphwar.gdextension") else "res://scenes/main.tscn"
    node = load(path).instantiate()
    root.add_child(node)
    setup = node.find_child("GameSetup", true, false)
    for side in ["Team1Container", "Team2Container"]:
        teams.append(setup.find_child(side, true, false))
    for i in 8:
        await process_frame
    for cmd in ["multiplayer", "create_game", "start_game", "add_bot", "add_bot_2", "start_game",
                "ask_exit_play", "exit_play", "create_game", "exit_game_setup", "create_game", "exit_game_setup"]:
        var before = snapshot()
        press(cmd)
        if snapshot() != before:
            push_error("synchronous state change during pressed: " + cmd)
        var rows := []
        var elapsed := []
        var start := Time.get_ticks_msec()
        # A finite observation window for the one-player start. Allow
        # positive transitions more time when the machine is busy.
        while Time.get_ticks_msec() - start < 5000:
            await process_frame
            var state = snapshot()
            if rows.is_empty() or rows.back() != state:
                rows.append(state)
                elapsed.append(Time.get_ticks_msec() - start)
            if Time.get_ticks_msec() - start >= 550 and settled(cmd, before, state):
                break
        print("STEP ", JSON.stringify([cmd, rows, elapsed]))
    quit()
'''


def observe(work, program, name):
    script = work / 'host.gd'
    script.write_text(SCRIPT)
    proc = subprocess.run(
        [*program, '--headless', '--resolution', '1920x1080', '--max-fps', '120',
         '--quit-after', '3000', '--script', script, '--',
         '--broker-address=127.0.0.1:9', '--crash-report-address=127.0.0.1:9'],
        cwd=work, timeout=35, env=isolated_home(work / name),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8')
    if proc.returncode or 'ERROR:' in proc.stdout or 'panicked at' in proc.stdout:
        raise ValueError(f'{name}\n{proc.stdout[-3600:]}')
    steps = []
    for line in proc.stdout.splitlines():
        if line.startswith('STEP '):
            cmd, states, times = json.loads(line[5:])
            print(name, cmd, times, 'ms', states)
            steps.append((cmd, states))
    if len(steps) != 12 or sum(len(states) for _, states in steps) != 24:
        raise ValueError(f'{name}: incomplete scene trace: {steps}')
    return steps


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true', help='record the original scene only')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    args = parser.parse_args()
    with pair(args.client) as (work, original, client):
        reference = observe(work, original, 'reference')
        text = ''.join(json.dumps(dict(button=key, states=states), separators=(',', ':')) + '\n'
                       for key, states in reference)
        if args.write:
            OUT.write_text(text)
        elif OUT.read_text() != text:
            raise ValueError(f'original transition trace differs from {OUT.name}')
        rebuild = observe(work, client, 'rebuild')
        for exp, got in zip(reference, rebuild, strict=True):
            if exp != got:
                raise ValueError((exp, got))
        print('Local room', len(reference), 'presses,', sum(len(s) for _, s in reference), 'states')


if __name__ == '__main__':
    main()
