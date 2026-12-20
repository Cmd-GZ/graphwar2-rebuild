#!/usr/bin/env python3
"""Compare the actual Godot API table and selected callbacks against Linux 2.0.60.

Use a private loopback-only namespace. No account, store, SDK or advertising
service is used. Inject local signal results and replace the ad holder script
before adding the supplied scene to the tree.
"""
import argparse
import json
from pathlib import Path
import subprocess

from godot_pair import GODOT, ROOT, REPO_ROOT, isolated_home, pair

OUT = ROOT / 'fixtures/classdb_truth.jsonl'
SCRIPT = r'''extends SceneTree

class FakeAdHolder extends Control:
    signal ad_loaded
    var calls := []
    var ad_size := Vector2i.ZERO
    func create_ad_view():
        calls.append("create")
    func destroy_ad_view():
        calls.append("destroy")

func button(node, cmd):
    for b in node.find_children("*", "GraphwarButton", true, false):
        if b.get("input_text") == cmd:
            b.emit_signal("pressed")
            return true
    return false

func _initialize():
    if OS.get_environment("PROBE") == "scene":
        probe.call_deferred()
        return
    var api := {}
    var baseline := OS.get_environment("BASELINE")
    var omit = {} if baseline.is_empty() else JSON.parse_string(FileAccess.get_file_as_string(baseline))
    for name in ClassDB.get_class_list():
        if name in omit:
            continue
        if baseline.is_empty():
            api[name] = true
            continue
        api[name] = {
            "base": ClassDB.get_parent_class(name),
            "methods": ClassDB.class_get_method_list(name, true),
            "signals": ClassDB.class_get_signal_list(name, true),
            "properties": ClassDB.class_get_property_list(name, true),
            "instantiable": ClassDB.can_instantiate(name),
            "constants": ClassDB.class_get_integer_constant_list(name, true),
        }
    save_result(api)
    quit()

func save_result(data):
    var handle := FileAccess.open(OS.get_environment("RESULT"), FileAccess.WRITE)
    handle.store_string(JSON.stringify(data))
    handle.close()

func probe():
    var original := FileAccess.file_exists("res://Graphwar.gdextension")
    if DisplayServer.get_name() == "headless" and mini(root.size.x, root.size.y) < 100:
        root.size = Vector2i(1920, 1160)
    var path := "res://main.tscn" if original else "res://scenes/main.tscn"
    # Both processes have a private user://. Exercise the actual LineEdit signal
    # as well as the direct method call in the recorded ClassDB trace.
    const PROFILE := "user://player.config"
    var profile := FileAccess.open(PROFILE, FileAccess.WRITE)
    profile.store_string("name: 初始 Ω\nskin: yellow\nface: regular_eyes\nhat: soldier_helmet\nmuted: false\n")
    profile.close()
    var node = load(path).instantiate()
    var holder = node.get_node("Ad_holder")
    holder.set_script(FakeAdHolder)
    root.add_child(node)
    await process_frame
    await process_frame
    var ad = node.get_node("Ad_holder/GraphwarAdSwitch")
    var show = node.find_child("PlayerShowcase", true, false)
    var edit = node.find_child("PlayerNameLineEdit", true, false) as LineEdit
    if edit.text != "初始 Ω" or not edit.text_changed.is_connected(Callable(show, "on_text_change")):
        push_error("PlayerShowcase did not initialize the name and bind the editor")
        quit(6)
        return
    for text in ["", "玩家 Ω", "玩家 Ω"]:
        # Force the second identical edit to prove it persists again.
        profile = FileAccess.open(PROFILE, FileAccess.WRITE)
        profile.store_string("pending")
        profile.close()
        edit.text = text
        if FileAccess.get_file_as_string(PROFILE) != "pending":
            push_error("Programmatic assignment unexpectedly saved the name")
            quit(7)
            return
        edit.text_changed.emit(edit.text)
        if not FileAccess.get_file_as_string(PROFILE).begins_with("name: " + text + "\n"):
            push_error("PlayerShowcase failed to save the name during text_changed")
            quit(8)
            return
    var input = node.find_child("GraphwarFunctionInput", true, false)
    var setup = node.find_child("GraphwarSetupControl", true, false)
    var skin = show.get_node("../SkinBlock")
    var pending = show.get_node("../PendingBlock")
    var values := [["boot", holder.calls.duplicate()]]
    # The animation is registered but absent from the supplied main scene.
    var animation = ClassDB.instantiate("GraphwarLongPressAnimation")
    root.add_child(animation)
    var processing := {}
    var builtin = JSON.parse_string(FileAccess.get_file_as_string(OS.get_environment("BASELINE")))
    for instance in [node, animation] + node.find_children("*", "", true, false):
        var klass = instance.get_class()
        if not builtin.has(klass):
            if not processing.has(klass):
                processing[klass] = [0, 0]
            processing[klass][int(instance.is_processing())] += 1
    animation.free()
    values.append(["processing", processing])
    holder.calls.clear()
    for event in ["init", "purchase_denied", "purchase_pending", "purchase_confirmed", "purchase_pending", "purchase_denied", "purchase_confirmed"]:
        var result = null if event == "init" else node.call(event)
        values.append([event, result, ad.call("are_ads_enabled"), skin.visible, pending.visible,holder.calls.duplicate()])
        await process_frame
        values.append(["after", holder.calls.duplicate()])
        holder.calls.clear()
    values.append(["ad", ad.call("get_ad_unit_id")])
    var name_result = show.call("on_text_change", "Player Ω")
    values.append(["show", name_result])
    input.text = "sqrt ( x ) + 1"
    values.append(["force", input.call("force_update_cb"), input.text])
    values.append(["change", input.call("on_text_change", "x + 5"), input.text])
    values.append(["submit", input.call("on_text_submitted", "3"), input.text])
    values.append(["setup", setup.call("on_text_change", "Test"), setup.visible])
    var play = node.find_child("PlayScreen", true, false)
    for key in ["campaign", "level_0", "start_level", "ask_exit_play", "exit_play"]:
        var fired = button(node, key)
        for i in 180:
            await process_frame
            if i >= 3 and (key != "start_level" or play.visible) and (key != "exit_play" or not play.visible):
                break
        values.append([key, fired, play.visible, holder.calls.duplicate()])
        holder.calls.clear()
    save_result(values)
    # Exit can start unpop.mp3 (0.792 s) on the supplied Linux build.
    # Keep the tree alive for the sound to drain, after recording the result.
    await create_timer(1.0).timeout
    node.queue_free()
    for i in 4:
        await process_frame
    quit()
'''


def run(work, name, cmd, scene=False):
    directory = work / name
    env = isolated_home(directory)
    result = directory / 'result.json'
    env.update(RESULT=str(result), PROBE='scene' if scene else 'api',
               BASELINE='' if name == 'empty' else str(work / 'empty/result.json'))
    proc = subprocess.run([*cmd, '--headless', '--verbose', '--disable-crash-handler', '--script',
                           work / 'probe.gd', '--max-fps', '60'],
                          cwd=directory, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=30, text=True)
    if proc.returncode or not result.exists() or 'ERROR:' in proc.stdout:
        raise RuntimeError(f'{name}: {proc.stdout[-3200:]}')
    return json.loads(result.read_text())


def definitions(classes):
    for name, definition in classes.items():
        for group in ('methods', 'signals', 'properties'):
            items = definition[group]
            for member in items:
                # Method IDs depend on registration order in this process.
                member.pop('id', None)
            definition[group] = {item['name']: item for item in items}
            assert len(items) == len(definition[group]), (name, group)
    return classes


def compare(api, client, expected, actual, *, exact=False):
    differences = []
    extras = {}
    for name, row in api.items():
        candidate = client.get(name, {})
        for key in ('base', 'instantiable', 'constants'):
            if row[key] != candidate.get(key):
                differences.append(f'{name}.{key}: {candidate.get(key)!r} != {row[key]!r}')
        for group in ('methods', 'signals', 'properties'):
            members = candidate.get(group, {})
            extras[group] = extras.get(group, 0) + len(members.keys() - row[group].keys())
            for member, item in row[group].items():
                found = members.get(member, {})
                if found != item:
                    fields = [k for k in item if found.get(k) != item[k]]
                    differences.append(f'{name}.{member}: {fields or "extra fields"}')
    if exact:
        for name in sorted(client.keys() - api.keys()):
            differences.append(f'additional class: {name}')
        for name in sorted(api.keys() & client.keys()):
            for group in ('methods', 'signals', 'properties'):
                more = client[name][group].keys() - api[name][group].keys()
                if more:
                    differences.append(f'{name}: additional {group}: {sorted(more)}')
    if actual != expected:
        differences.append(f'scene: got {actual!r}, expected {expected!r}')
    if differences:
        raise SystemExit('\n'.join(differences))
    print('Additional classes:', len(client.keys() - api.keys()), 'additional members on original classes:', extras)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    parser.add_argument('--exact', action='store_true', help='also reject extra classes and members')
    args = parser.parse_args()
    if args.write and args.exact:
        parser.error('--exact requires --check')
    with pair(args.client) as (work, original, client):
        (work / 'probe.gd').write_text(SCRIPT)
        (work / 'plain').mkdir()
        (work / 'plain/project.godot').write_text('config_version=5\n')
        run(work, 'empty', [GODOT, '--path', work / 'plain'])
        api = definitions(run(work, 'original', original))
        expected = run(work, 'ref-scene', original, True)
        assert expected[1][0] == 'processing' and expected[1][1].keys() == api.keys(), expected[1]
        assert all(item[1] for item in expected[-5:]), expected
        assert expected[-3][2:] == [True, ['destroy']] and expected[-1][2:] == [False, ['create']], expected
        rows = [dict(name=k, **v) for k, v in sorted(api.items())] + [{'callbacks': expected}]
        text = ''.join(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n' for row in rows)
        print(f'{len(api)} classes, {sum(len(v["methods"]) for v in api.values())} methods, {len(expected)} scene observations')
        if args.write:
            OUT.write_text(text)
        else:
            assert text == OUT.read_text(), f'original changed: {OUT.name}'
            compare(api, definitions(run(work, 'rebuild', client)), expected,
                    run(work, 'live-scene', client, True), exact=args.exact)


if __name__ == '__main__':
    main()
