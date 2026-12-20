#!/usr/bin/env python3
"""Compare live replay layout changes with competing typed controls in the scene tree."""
import argparse
import json
from pathlib import Path

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair
from play_layout_oracle import NAMES
from play_screen_scene import run
from replay_start_scene import REPLAY_READY


EXTRA = r'''
    var names = @NAMES@
    var widgets = []
    var other = Node.new()
    if mode == "normal":
        other.free()
    else:
        root.add_child(other)
        for key in names:
            var wrong = Node2D.new()
            wrong.name = key
            other.add_child(wrong)
            var item = Control.new()
            item.name = key
            item.visible = widgets.size() < 3
            wrong.add_child(item)
            widgets.append(item)
            item.visibility_changed.connect(note_visibility.bind(item))
        if mode == "during":
            widgets[0].visibility_changed.connect(func(): root.move_child(other, -1), CONNECT_ONE_SHOT)
'''.replace("@NAMES@", json.dumps(NAMES))

SCENE = REPLAY_READY.replace("func run():", 'func run():\n    var mode = "@MODE@"').replace(
    "    root.add_child(main)", EXTRA + "    root.add_child(main)"
).replace('    press("replay")', '    changes.clear()\n    press("replay")') + r'''
    var panel = main.find_child("PlayScreen", true, false)
    var inner = []
    for key in names:
        inner.append(panel.find_child(key, true, false))
    var samples = []
    for cmd in ["", "open", "ask_exit_play", "exit_play", "exit_replay_lobby"]:
        if cmd == "open":
            button.emit_signal("pressed")
        elif cmd:
            if mode == "between" and cmd == "ask_exit_play":
                root.move_child(other, -1)
            press(cmd)
        for i in 5:
            await process_frame
        samples.append([cmd, widgets.map(func(n): return n.visible), inner.map(func(n): return n.visible)])
    print("PANEL ", JSON.stringify([samples, changes]))
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP


def check_reference(mode, result):
    play = [True] * 3 + [False] * 2
    replay = [not item for item in play]
    on = [[name, flag] for name, flag in zip(NAMES, replay, strict=True)]
    off = [[name, flag] for name, flag in zip(NAMES, play, strict=True)]
    signals = {"normal": [], "extra": on + off, "between": on, "during": on[:1]}
    samples = []
    for cmd in ["", "open", "ask_exit_play", "exit_play", "exit_replay_lobby"]:
        leaving = cmd == "exit_replay_lobby"
        if mode == "normal":
            outside, inside = [], play if leaving else replay
        elif mode == "during":
            # The first write moves the other subtree behind the main scene.
            # Opening the recording runs the whole switch a second time.
            outside = replay[:1] + play[1:]
            inside = play[:1] + replay[1:] if not cmd else play if leaving else replay
        else:
            outside = play if mode == "extra" and leaving else replay
            inside = play
        samples.append([cmd, outside, inside])
    assert result == [samples, signals[mode]], (mode, result)


def main():
    if not __debug__:
        raise SystemExit("Enable assertion checks")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    args = parser.parse_args()
    with pair(args.client) as (work, original, rebuild):
        script = work / "layout.gd"
        for mode in ("normal", "extra", "between", "during"):
            script.write_text(SCENE.replace("@MODE@", mode), encoding="utf-8")
            ref, _ = run(work / f"original-{mode}", original, script, True)
            got, _ = run(work / f"rebuild-{mode}", rebuild, script, True)
            check_reference(mode, ref)
            assert got == ref, (mode, ref, got)
            print(f"{mode}: {len(ref[0])} replay stages, {len(ref[1])} sibling signals matched")


if __name__ == "__main__":
    main()
