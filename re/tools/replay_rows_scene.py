#!/usr/bin/env python3
"""Check replay row lifetime, actual button capture, and file replacement on click."""
import argparse
import gzip
import json
from pathlib import Path
import subprocess

from godot_pair import REPO_ROOT, isolated_home, pair
from remote_output_scene import COMMON
from replay_control_oracle import event, named, packed
from replay_start_scene import REPLAY_READY, debug_layout, trace_selection, write_replay


SCENE = COMMON + r'''
var box
var seen := {}
var frames := []

func snapshot():
    var rows = []
    for row in box.get_children():
        var key = row.get_instance_id()
        if not seen.has(key):
            seen[key] = seen.size()
        var data = [seen[key], row.is_visible_in_tree()]
        for label in ["ReplayName", "GameName"]:
            data.append(row.find_child(label, true, false).text)
        for key_name in ["AxisModeButton", "FunctionModeButton", "TurnModeButton", "TimeModeButton"]:
            var button = row.find_child(key_name, true, false)
            data.append([button.text, button.icon.resource_path if button.icon else null])
        for key_name in ["replay_path", "replay_file"]:
            data.append(row.get_meta(key_name) if row.has_meta(key_name) else null)
        rows.append(data)
    frames.append(rows)

func run():
    var src = OS.get_environment("GW2_CASES")
    var replace = OS.get_environment("GW2_REPLACE")
    DirAccess.make_dir_recursive_absolute("user://replays")
    for name in DirAccess.get_files_at(src):
        if DirAccess.copy_absolute(src+"/"+name, "user://replays/"+name) != OK:
            quit(5)
            return
    root.size = Vector2i(1600, 900) if replace.is_empty() else Vector2i(1920, 1160)
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    box = main.find_child("ReplaysContainer", true, false)
    for i in 8: await process_frame
    snapshot()
    for visit in 2:
        press("replay")
        snapshot()
        for i in 8:
            await process_frame
            snapshot()
            if visit == 0 and i == 1:
                press("exit_replay_lobby")
                snapshot()
        if visit == 0 and DirAccess.remove_absolute("user://replays/1767225600") != OK:
            quit(6)
            return
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go+".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        await process_frame
    for i in 3: await process_frame
    if not replace.is_empty() and DirAccess.copy_absolute(replace, "user://replays/9") != OK:
        quit(7)
        return
    snapshot()
    box.get_child(1).find_child("PlayReplayButton", true, false).emit_signal("pressed")
    await process_frame
    var pages = []
    for key in ["PlayScreen", "ReplayLobby", "ConnectingPopUp"]:
        pages.append(main.find_child(key, true, false).is_visible_in_tree())
    print("ROWS ", JSON.stringify([frames, pages]))
    for i in 8: await process_frame
    quit()
'''


TRACE = r'''
const base = Process.getModuleByName(library).base;
let sender;
Interceptor.attach(base.add(processEntry), {onEnter(args) {
    sender = [args[0].readPointer(), args[0].add(8).readPointer()];
}});
Interceptor.attach(base.add(pressed), {onEnter(args) {
    const subs = args[0].add(offset);
    const count = subs.add(16).readU64().toNumber();
    if (count !== 1 || !sender) throw Error("expected one callback on a populated row");
    const slot = subs.add(8).readPointer();
    const obj = slot.readPointer(), vt = slot.add(8).readPointer();
    const size = vt.add(8).readU64().toNumber();
    const align = vt.add(16).readU64().toNumber();
    const same = size === 40 && obj.readPointer().equals(sender[0]) &&
        obj.add(8).readPointer().equals(sender[1]);
    const name = same && obj.add(32).readU64().toNumber() === 1
        ? obj.add(24).readPointer().readUtf8String(1) : null;
    send([size, align, same, name, vt.sub(base).toString(), vt.add(32).readPointer().sub(base).toString()]);
}});
'''


def hook(client=None, *, release=False):
    spec = dict(library='libgraphwarrust.so', processEntry=0x4c6f40, pressed=0x4ef560, offset=0x38)
    if client:
        library = client / 'libgw2_rebuild.so'
        # Release builds assert the compact GraphwarButton layout at compile time.
        offset = 0x38 if release else debug_layout(
            library, {'gw2_rebuild::graphwar_button::GraphwarButton': ('subscribers',)})['subscribers']
        lines = subprocess.check_output(['nm', '-C', '--defined-only', library], text=True).splitlines()

        def entry(owner, suffix):
            address, = [int(s.split()[0], 16) for s in lines if owner in s and s.endswith(suffix)]
            return address

        spec.update(library=library.name, offset=offset,
                    processEntry=entry('::GraphwarReplayScreenControl>', '>::process'),
                    pressed=entry('graphwar_button::', 'GraphwarButton>::pressed'))
    return f'const {{library,processEntry,pressed,offset}} = {json.dumps(spec)};\n' + TRACE


def setup(src):
    src.mkdir()
    for key, events in {
        'bad': [named('No timestamp')], '9': [named('Nine')], '-1': [named('Old')],
        '10': [named('Ten'), event('TurnLimit', 'turn_limit', 0)],
        '1767225600': [named('First'), event('AxisMode', 'axis_mode', 'OnlyMain'),
                       event('FunctionMode', 'function_mode', 'DiffEqFunction'),
                       event('TurnMode', 'turn_mode', 'SimultaneousTurns'),
                       event('TimeMode', 'time_mode', 'Timer3m'), named('中文')],
        '1234': [],
    }.items():
        if events:
            events.append(event('GameState', 'game_state', 'ExecutingResults', 2))
            for item in events:
                item['tick'] += 9
        (src / key).write_bytes(packed(events))
    (src.parent / 'replacement').write_bytes(packed([
        event('GameName', 'game_name', 'Replaced', 10), event('GameState', 'game_state', 'Connecting', 11)]))


# Restore the normal viewport during layout, before awaiting another frame.
NARROW = REPLAY_READY.replace("Vector2i(1920, 1160)", "Vector2i(64, 64)") + r'''
    var play = main.find_child("PlayMainHBox", true, false)
    plane = play.get_node("PlaneContainer")
    extra = plane.get_node("ExtraOptionsVBox/ExtraOptionsHBox")
    plane.resized.connect(record.bind("size"))
    extra.visibility_changed.connect(record.bind("visibility"))
    button.emit_signal("pressed")
    await process_frame
    print("BOUNDS ", JSON.stringify([records, root.size.x, root.size.y, snapshot()]))
    quit()

var plane
var extra
var records = []

func record(label):
    if records.size() >= 14:
        return
    records.append([label, plane.size.x, plane.size.y, extra.visible, extra.custom_minimum_size.y])
    if records.size() == 14:
        root.set_deferred("size", Vector2i(1600, 900))
'''


def command(program, script):
    return [*program, '--headless', '--disable-crash-handler', '--script', script, '--max-fps', '60',
            '--', '--broker-address=127.0.0.1:9', '--logger-port=0', '--crash-report-address=127.0.0.1:9']


def narrow(home, program, script):
    go = home / 'play'
    env = dict(isolated_home(home), GW2_GO=str(go))
    env['GW2_REPLAY'] = str(write_replay(home, ['ExecutingResults']))
    go.touch()
    proc = subprocess.run(command(program, script), cwd=home, env=env, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=15)
    if proc.returncode or 'ERROR:' in proc.stdout or 'panicked at' in proc.stdout:
        raise RuntimeError(f'{home.name}: {proc.stdout[-1200:]}')
    result, = [json.loads(s[7:]) for s in proc.stdout.splitlines() if s.startswith('BOUNDS ')]
    records, width, height, pages = result
    assert (width, height) == (1600, 900) and pages['PlayScreen'], result
    expected = []
    for w in [5, 56, 23, 56, 23, 56, 23]:
        expected.append(['size', w, 72, w == 56, 40])
        expected.append(['visibility', w, 72, w != 56, 40])
    assert records == expected, records
    return result


def run(home, program, script, replace, source):
    go = home / 'play'
    env = dict(isolated_home(home), GW2_GO=str(go), GW2_CASES=str(home.parent / 'cases'),
               GW2_REPLACE=str(home.parent / 'replacement') if replace else '')
    trace, log, status = trace_selection(home, command(program, script), env, go, source)
    if status or 'ERROR:' in log or 'panicked at' in log:
        raise RuntimeError(f'{home.name}: {log[-1400:]}')
    result, = [json.loads(s[5:]) for s in log.splitlines() if s.startswith('ROWS ')]
    return result, trace


ORDER = [('bad', '', 'No timestamp'), ('9', '1970-01-01 00:00:09', 'Nine'),
         ('1767225600', '2026-01-01 00:00:00', '中文'), ('10', '1970-01-01 00:00:10', 'Ten'),
         ('-1', '1969-12-31 23:59:59', 'Old')]


def check(result, trace, replace, *, original=False, dev=False, ui_only=False, late=False):
    frames, pages = result
    if not ui_only:
        message, = trace
        assert message['type'] == 'send', message
        callback = message['payload']
        if original:
            assert callback[4:] == ['0x95f150', '0x4c69a0'], callback
        if not dev:
            assert callback[:4] == [40, 8, True, '9'], callback
    assert pages == [not replace, replace, replace], pages
    counts = [0, 0, 1, 2, 2, 3, 3, 4, 5, 5, 5, 5, 1, 2, 2, 3, 4, 4, 4, 4, 4]
    for i, (rows, count) in enumerate(zip(frames, counts, strict=True)):
        assert len(rows) == count, (i, rows)
        expected = ORDER if i < 12 else ORDER[:2] + ORDER[3:]
        for j, row in enumerate(rows):
            key, date, name = expected[j]
            if late and key == '1767225600':
                name = 'Last 甲'
                icons = ['axis_option_0', 'dx_dy_option', 'turns_simultaneous', 'turn_inf']
                assert row[4:8] == [['', f'res://{icon}.svg'] for icon in icons], (i, row)
            assert row[:4] == [j if i < 12 else j + 5, not 5 <= i < 12, date, name], (i, row)
            assert all(not text and icon for text, icon in row[4:7]), (i, row)
            if key == '10':
                assert row[7] == ['0', None], (i, row)
            else:
                assert row[7][0] == '' and row[7][1], (i, row)
            meta = row[8:]
            assert meta == ([f'user://replays/{key}', key] if dev else [None, None]), (i, meta)
            del row[8:]
    return frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    parser.add_argument('--player', action='store_true', help='require no dev metadata and a direct capture')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--release', action='store_true', help='use the optimized layout and local symbols')
    mode.add_argument('--ui-only', action='store_true', help='skip callback tracing for a stripped rebuild')
    parser.add_argument('--check-narrow', action='store_true', help='also bound the default headless layout')
    parser.add_argument('--late-modes', action='store_true', help='place all mode changes after 64 KiB')
    args = parser.parse_args()
    if not __debug__:
        parser.error('requires assertions')
    with pair(args.client) as (work, original, rebuilt):
        script = work / 'rows.gd'
        script.write_text(SCENE)
        setup(work / 'cases')
        if args.late_modes:
            from replay_row_boundary import NAME, sample
            head, tail, _ = sample()
            (work / 'cases' / NAME).write_bytes(gzip.compress(head + tail, compresslevel=0, mtime=0))
        source = None if args.ui_only else hook(args.client, release=args.release)
        for replace in (False, True):
            ref = run(work / f'original-{replace}', original, script, replace, hook())
            got = run(work / f'rebuilt-{replace}', rebuilt, script, replace, source)
            expected = check(*ref, replace, original=True, late=args.late_modes)
            actual = check(*got, replace, dev=not args.player, ui_only=args.ui_only, late=args.late_modes)
            assert actual == expected, next((i, a, b) for i, (a, b) in enumerate(zip(actual, expected)) if a != b)
            print(f'replace={replace} {len(expected)} snapshots, pages={got[0][1]}, '
                  f'player={args.player}, late={args.late_modes}, capture={got[1][0]["payload"][:4] if source else "skipped"}')
        if args.check_narrow:
            script = work / 'small.gd'
            script.write_text(NARROW)
            expected = narrow(work / 'small-original', original, script)
            assert narrow(work / 'small-rebuilt', rebuilt, script) == expected
            print('14 size/visibility signals at 64x64, playback resumed after restoring 1600x900')


if __name__ == '__main__':
    main()
