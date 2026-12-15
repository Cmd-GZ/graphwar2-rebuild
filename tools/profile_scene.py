#!/usr/bin/env python3
"""Compare startup, visible player names and on-disk config edits in the two Linux clients."""
import argparse
import json
from pathlib import Path
import subprocess

from godot_pair import ROOT, isolated_home, pair

SCRIPT = r'''extends SceneTree

const CONFIG := "user://player.config"

func disk():
    return FileAccess.get_file_as_string(CONFIG) if FileAccess.file_exists(CONFIG) else null

func _initialize():
    run.call_deferred()

func run():
    var text = JSON.parse_string(OS.get_environment("CONTENTS"))
    if text != null:
        var f = FileAccess.open(CONFIG, FileAccess.WRITE)
        f.store_string(text)
        f.close()
    var path := "res://main.tscn" if FileAccess.file_exists("res://Graphwar.gdextension") else "res://scenes/main.tscn"
    var scene = load(path).instantiate()
    root.add_child(scene)
    await process_frame
    await process_frame
    var field = scene.find_child("PlayerNameLineEdit", true, false)
    var saves := [[field.text, disk()]]
    for key in ["player_settings", "toggle_mute", "rename", "toggle_mute"]:
        if key == "rename":
            field.text = "测试 Ω"
            field.emit_signal("text_changed", field.text)
        else:
            var found := false
            for b in scene.find_children("*", "GraphwarButton", true, false):
                if b.get("input_text") == key:
                    b.emit_signal("pressed")
                    found = true
                    break
            assert(found, key)
        for i in 4:
            await process_frame
        saves.append([field.text, disk()])
    scene.queue_free()
    await process_frame
    await process_frame
    saves.append(disk())
    print("PROFILE ", JSON.stringify(saves))
    quit()
'''

DATA = (
    (None, {}),
    (None, {'USER': 'User Ω'}),
    ('name:\nmuted: true\n', {'USERNAME': 'From name', 'USER': 'other'}),
    (' name:  一 二 :三 \r\nskin: red\r\nface: regular_eyes\nhat: no_hat\nmuted: true\n', {}),
    ('name: stale\nname: fresh\nignored: 9\nmuted: TRUE\n', {}),
    ('name:\n', {'USERNAME': '', 'USER': 'fallback'}),
)


def check(work, program, label, text, variables):
    directory = work / label
    env = isolated_home(directory)
    for k in ('USER', 'USERNAME'):
        env.pop(k, None)
    env.update(variables)
    env['CONTENTS'] = json.dumps(text)
    proc = subprocess.run([*program, '--headless', '--disable-crash-handler', '--script',
                           work / 'profile.gd', '--max-fps', '60'],
                          cwd=directory, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=40, text=True)
    matches = [r[8:] for r in proc.stdout.splitlines() if r.startswith('PROFILE ')]
    if proc.returncode or len(matches) != 1 or 'ERROR:' in proc.stdout:
        raise RuntimeError(f'{label}: {proc.stdout[-2400:]}')
    return json.loads(matches[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--client', type=Path, default=ROOT / 'client')
    args = parser.parse_args()
    with pair(args.client) as (work, original, player):
        (work / 'profile.gd').write_text(SCRIPT)
        expected_names = ('player', 'User Ω', 'From name', '一 二', 'fresh', '')
        assert len(DATA) == len(expected_names)
        for i, (text, env) in enumerate(DATA):
            a = check(work, original, f'original-{i}', text, env)
            b = check(work, player, f'player-{i}', text, env)
            assert a == b, (i, a, b)
            assert a[0] == a[1] == [expected_names[i], text]
            assert a[2][1].startswith('name: ' + expected_names[i] + '\n')
            assert a[3][0] == '测试 Ω' and a[3][1].startswith('name: 测试 Ω\n')
            assert a[4][1] == a[5]
            endings = [a[k][1].splitlines()[-1] for k in (2, 3, 4)]
            assert endings[0] == endings[1] and set(endings) == {'muted: true', 'muted: false'}
            print(i, repr(a[0][0]), 'startup, menu, mute, name, mute, free match', flush=True)


if __name__ == '__main__':
    main()
