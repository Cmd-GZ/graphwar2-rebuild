#!/usr/bin/env python3
"""Compare desktop AdContainer and LineEdit signals against Linux 2.0.60.

Use a private loopback-only namespace. Keep the original holder script and
inject sizes locally without loading an ad or connecting to a mobile SDK.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess

from dump_ui_report import parse
from godot_pair import ROOT, REPO_ROOT, isolated_home, pair


SCRIPT = r'''extends SceneTree

var changes := []

func _initialize():
    probe.call_deferred()

func sizes(phase, views):
    var result := []
    for view in views:
        var size = view.custom_minimum_size
        result.append([size.x, size.y])
    print("TRACE ", JSON.stringify([phase, result]))

func sample(phase, edit):
    print("TRACE ", JSON.stringify([phase, edit.text, edit.caret_column, changes]))
    changes.clear()

func probe():
    var scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(scene)
    current_scene = scene
    await process_frame
    await process_frame

    # Reuse the historic filter, without installing an autoload or running its routes.
    if OS.has_environment("GW2_INVENTORY"):
        var script = GDScript.new()
        script.source_code = FileAccess.get_file_as_string(OS.get_environment("GW2_INVENTORY"))
        if script.reload() != OK:
            quit(1)
            return
        var inventory = script.new()
        inventory.root = scene
        inventory._dump("boot_all_screens")
        inventory.free()

    var holder = scene.get_node("Ad_holder")
    var views = scene.find_children("AdContainer", "MarginContainer", true, false)
    var bindings := []
    for view in views:
        var update = Callable(view, "_update_size")
        bindings.append([holder.ad_loaded.is_connected(update),
            view.visibility_changed.is_connected(update),
            view.visibility_changed.is_connected(Callable(view, "_on_visibility_changed"))])
    print("TRACE ", JSON.stringify(["ads", holder.get_node("GraphwarAdSwitch").are_ads_enabled(),
        holder.ad_size == Vector2i.ZERO, holder.ad_loaded.get_connections().size(), bindings]))
    holder.ad_size = Vector2i(123, 45)
    holder.ad_loaded.emit()
    sizes("loaded", views)
    holder.ad_size = Vector2i(67, 89)
    for view in views:
        view.visibility_changed.emit()
    sizes("visible", views)
    # A second, deferred size read would copy zero on the following frame.
    holder.ad_size = Vector2i.ZERO
    await process_frame
    sizes("later", views)
    holder.ad_loaded.emit()
    sizes("reset", views)

    var play = scene.find_child("PlayScreen", true, false)
    var edit = play.find_child("GraphwarFunctionInput", true, false)
    print("TRACE ", JSON.stringify(["input", edit.text_changed.is_connected(Callable(edit, "on_text_change"))]))
    edit.text_changed.connect(func(value): changes.append(value))
    edit.insert_text_at_caret("x")
    sample("insert", edit)
    await process_frame
    sample("settled", edit)
    edit.delete_char_at_caret()
    sample("delete", edit)
    edit.delete_char_at_caret()
    sample("empty", edit)
    for key in ["sin(", "⌫"]:
        for button in play.find_children("*", "GraphwarButton", true, false):
            if button.input_text == key:
                button.emit_signal("pressed")
                break
        sample("press " + key, edit)
        await process_frame
        sample("after " + key, edit)
    quit()
'''


def check_inventory(log):
    (_, nodes, connections), = parse(log)
    scripts = [n['script'] for n in nodes if n['script'] != '-']
    methods = Counter(c for group in connections.values() for c in group)
    classified = Counter()
    for connection, count in methods.items():
        signal, method = connection.split('->')
        if '::' in method:
            classified['engine'] += count
        elif signal in ('pressed', 'button_up', 'button_down') and signal == method:
            classified['button'] += count
        elif signal.startswith('purchase_'):
            classified['purchase'] += count
        elif signal == 'ad_loaded':
            classified['ads'] += count
        else:
            classified['other'] += count
    check('boot', [858, 117, 43, 2724, dict(engine=1851, button=846, purchase=9, ads=12, other=6)],
          [len(nodes), len(scripts), len(set(scripts)), sum(methods.values()), classified])
    print('Original boot:', len(nodes), 'nodes,', len(set(scripts)), 'scripts, filtered connections:', dict(classified))


def observe(work, program, name):
    script = work / 'signals.gd'
    script.write_text(SCRIPT, encoding='utf-8')
    env = isolated_home(work / name)
    env.pop('GW2_INVENTORY', None)
    if name == 'reference':
        env['GW2_INVENTORY'] = str(ROOT / 'tools/dump_ui.gd')
    proc = subprocess.run(
        [*program, '--headless', '--max-fps', '60', '--quit-after', '180',
         '--script', script, '--', '--broker-address=127.0.0.1:9', '--crash-report-address=127.0.0.1:9'],
        cwd=work, timeout=25, env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, encoding='utf-8')
    if proc.returncode or 'ERROR:' in proc.stdout or 'panicked at' in proc.stdout:
        raise ValueError(f'{name}\n{proc.stdout[-2400:]}')
    if name == 'reference':
        log = work / 'boot.log'
        log.write_text(proc.stdout, encoding='utf-8')
        check_inventory(log)
    return [json.loads(line[6:]) for line in proc.stdout.splitlines() if line.startswith('TRACE ')]


def check(name, expected, actual):
    if len(actual) != len(expected):
        raise ValueError(f'{name}: incomplete trace {actual}')
    for want, got in zip(expected, actual):
        if want != got:
            raise ValueError(f'{name}: expected {want}, got {got}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    args = parser.parse_args()
    with pair(args.client) as (work, original, client):
        reference = observe(work, original, 'reference')
        check('reference', [
            ['ads', False, True, 12, [[True, True, False]] * 12],
            ['loaded', [[123, 45]] * 12], ['visible', [[67, 89]] * 12],
            ['later', [[67, 89]] * 12], ['reset', [[0, 0]] * 12],
            ['input', True], ['insert', 'x', 1, []], ['settled', 'x', 1, []],
            ['delete', '', 0, ['']], ['empty', '', 0, []],
            ['press sin(', 'sin(', 4, []], ['after sin(', 'sin(', 4, []],
            ['press ⌫', 'sin(', 4, []], ['after ⌫', '', 0, ['sin', 'si', 's', '']],
        ], reference)
        check('rebuild', reference, observe(work, client, 'rebuild'))
        print('Matched 12 ad containers, immediate size updates and LineEdit signal order.')


if __name__ == '__main__':
    main()
