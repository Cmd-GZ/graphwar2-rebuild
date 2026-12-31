#!/usr/bin/env python3
"""Compare replay selection, frame order and the opening screen in loopback-only Godot."""
import argparse
import ast
import gzip
import json
import os
import re
import subprocess
import time
from pathlib import Path

import frida

from godot_pair import REPO_ROOT, pair, isolated_home
from remote_output_scene import COMMON

STATES = ("Connecting", "Setup", "WaitingForFunctions", "CalculatingResults",
          "SynchronizingResults", "ExecutingResults", "EndingGame", "Disconnected")
REPLAY_READY = COMMON + r'''
func snapshot():
    var result := {}
    for key in ["ReplayLobby", "PlayScreen", "GameSetup", "ConnectingPopUp", "DisconnectedPopUp", "EndGamePopUp", "MainMenu"]:
        result[key] = main.find_child(key, true, false).is_visible_in_tree()
    result["master_mute"] = AudioServer.is_bus_mute(0)
    return result

var changes = []
func note_visibility(page):
    changes.append([page.name, page.is_visible_in_tree()])

func run():
    DirAccess.make_dir_recursive_absolute("user://replays")
    if DirAccess.copy_absolute(OS.get_environment("GW2_REPLAY"), "user://replays/1767225600") != OK:
        quit(5)
        return
    root.size = Vector2i(1920, 1160)
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    for i in 8:
        await process_frame
    press("replay")
    var box = main.find_child("ReplaysContainer", true, false)
    while box.get_child_count() == 0:
        await process_frame
    for i in 3:
        await process_frame
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go+".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        await process_frame
    var button = box.get_child(0).find_child("PlayReplayButton", true, false)
'''

SCENE = REPLAY_READY + r'''
    var before = snapshot()
    for key in before:
        if key == "master_mute":
            continue
        var page = main.find_child(key, true, false)
        page.visibility_changed.connect(note_visibility.bind(page))
    for i in int(OS.get_environment("GW2_CLICKS")):
        button.emit_signal("pressed")
    var after = [snapshot()]
    for i in 9:
        await process_frame
        after.append(snapshot())
    if OS.get_environment("GW2_TOGGLE") == "yes":
        var buttons := []
        for i in 2:
            press("play_pause")
            for j in 3:
                await process_frame
            buttons.append(AudioServer.is_bus_mute(0))
        print("TOGGLES ", JSON.stringify(buttons))
    print("OPEN ", JSON.stringify([before, after, changes]))
    quit()
'''

LINUX = {
    'layout': dict(backend=0x1668, play_screen_control=0x16c8, audio_control=0x16f0, app_mode=0x1704,
                   previous_game_state=0x1705, client=0x1e0),
    'symbols': dict(frame=0x3a5760, start=0x514f20, step=0x3d68b0, enable=0x3d9b50,
                    client=0x5147f0, server=0x514860, process=0x515dc0, play=0x3dcbb0,
                    lobby=0x4c6f40, audio=0x4bfe10, toggle=0x3d6080, paused=0x3d7630, hidden=0x4bf000,
                    show=0x3af850, clear=0x4bded0),
    'library': 'libgraphwarrust.so',
}

TRACE = r'''
const base = Process.getModuleByName(library).base;
let root = null, frame = 0;
let calls = [];
function state() {
    const rc = root.add(layout.backend).readPointer();
    const panel = root.add(layout.play_screen_control).readPointer();
    return [root.add(layout.app_mode).readU8(), root.add(layout.previous_game_state).readU8(),
            rc.add(16).readS64().toNumber(), panel.add(16).readS64().toNumber(),
            rc.add(24+layout.client).readPointer().isNull() ? 0 : 1];
}
Interceptor.attach(base.add(symbols.frame), {
    onEnter(args) {
        root = ptr(args[0].toString());
        calls = [["in", ...state()]];
    },
    onLeave() {
        if (calls.some(a => a[0] === "start") || frame) {
            ++frame;
            if (frame < 4) send([...calls, ["out", ...state()]]);
        }
        root = null;
    }
});
for (const [name, off] of Object.entries(symbols)) {
    if (name === 'frame') continue;
    Interceptor.attach(base.add(off), {
        onEnter(args) {
            if (!root) return;
            if (name === 'toggle' || name === 'paused' || name === 'hidden') {
                const audio = root.add(layout.audio_control).readPointer().add(16).readS64().toNumber();
                if (name === 'paused' && audio !== -1) return;
                send([name, state()[2], audio, name === 'hidden' ? args[1].toUInt32() & 1 : null]);
                return;
            }
            const what = name === 'show' ? args[1].readUtf8String(args[2].toInt32()) : name;
            calls.push([what, ...state()]);
        }
    });
}
'''


ROOT_TYPE = "gw2_rebuild::graphwar_root_node::GraphwarRootNode"


def debug_layout(library, extra_types=None):
    """Read the actual member offsets from this development build's DWARF."""
    types = {
        ROOT_TYPE:
            ("backend", "play_screen_control", "audio_control", "app_mode", "previous_game_state"),
        "gw2_rebuild::graphwar_backend::GraphwarBackend": ("client",),
    }
    types.update(extra_types or {})
    attrs = {}
    cmd = ["gdb", "-nx", "--batch", "-iex", "set auto-load off", "-ex", "set language rust"]
    for t, fields in types.items():
        cmd += ["-ex", f"python print('FIELDS', [(f.name,f.bitpos//8) for f in "
                f"gdb.lookup_type('{t}').fields() if f.name in {fields!r}])"]
    layout = subprocess.check_output([*cmd, library], text=True,
                                     env=dict(os.environ, DEBUGINFOD_URLS=""))
    for line in layout.splitlines():
        if line.startswith("FIELDS "):
            attrs.update(ast.literal_eval(line[7:]))
    assert attrs.keys() == set().union(*types.values()), attrs
    return attrs


def debug_symbols(library, extra_types=None):
    """Find the live replay entry points in an unstripped development library."""
    attrs = debug_layout(library, extra_types)
    pats = {
        "frame": ("GraphwarRootNode as ", "process"),
        "start": ("GraphwarBackend>", "start_client_to_replay"),
        "step": ("GraphwarReplayPlayer>", "go_to_next_checkpoint"),
        "enable": ("GraphwarPlayScreenControl>", "enable_replay_buttons"),
        "client": ("GraphwarBackend>", "stop_client"),
        "server": ("GraphwarBackend>", "stop_server"),
        "process": ("GraphwarBackend>", "process"),
        "play": ("GraphwarPlayScreenControl>", "process"),
        "lobby": ("::GraphwarReplayScreenControl>", "process"),
        "audio": ("GraphwarAudioControl>", "process"),
        "toggle": ("GraphwarReplayPlayer>", "toggle_pause"),
        "paused": ("GraphwarReplayPlayer>", "is_paused"),
        "hidden": ("GraphwarAudioControl>", "set_hidden_muted"),
        "show": ("::GraphwarRootNode>", "switch_to"),
        "clear": ("::GraphwarPlane>", "clear_state"),
    }
    symbols = {}
    for line in subprocess.check_output(["nm", "-C", "--defined-only", library], text=True).splitlines():
        if " <gw2_rebuild::graphwar_" not in line:
            continue
        address, _, name = line.split(None, 2)
        match = re.match(r"<gw2_rebuild::(.+?)>::(\w+)(?:$|::<)", name)
        if not match or name.endswith("}"):
            continue
        for key, (owner, method) in pats.items():
            if owner in match[1] + '>' and match[2] == method:
                if key == "start":
                    # Only the development entry takes the root's observer closure.
                    player = "<gw2_rebuild::graphwar_backend::GraphwarBackend>::start_client_to_replay"
                    if name != player and "::graphwar_root_node::" not in name:
                        continue
                assert key not in symbols, (key, name)
                symbols[key] = int(address, 16)
    assert symbols.keys() == pats.keys(), pats.keys() - symbols.keys()
    return attrs, symbols


def trace_source(target):
    return "const {layout, symbols, library} = " + json.dumps(target) + ";\n" + TRACE


def write_replay(home, states):
    path = home / "synthetic.gz"
    records = [(10, {"GameNameInfo": {"game_name": "test"}})]
    for i, state in enumerate(states):
        records.append((11+i, {"GameStateInfo": {"game_state": state}}))
    with gzip.open(path, "wt", encoding="utf-8") as out:
        for tick, event in records:
            out.write(json.dumps(dict(event=event, tick=tick), separators=(',', ':')) + '\n')
    return path


def trace_selection(home, cmd, env, go, source, *, stderr=subprocess.STDOUT, timeout=15, load_trace=None):
    """Attach only to this run's child after its scene signals readiness."""
    rows = []
    with subprocess.Popen(cmd, cwd=home, env=env, stdout=subprocess.PIPE,
                          stderr=stderr, text=True) as proc:
        try:
            deadline = time.monotonic() + 15
            while (not go.with_suffix('.ok').exists() and proc.poll() is None
                   and time.monotonic() < deadline):
                time.sleep(0.03)
            if not go.with_suffix('.ok').exists():
                raise RuntimeError(f"{home.name}: scene did not become ready")
            if source:
                session = frida.attach(proc.pid)
                trace = session.create_script(source)
                if load_trace is None:
                    trace.on('message', lambda msg, data: rows.append(msg))
                    trace.load()
                else:
                    load_trace(trace, rows)
            go.touch()
            log = proc.communicate(timeout=timeout)[0]
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    return rows, log, proc.returncode


def run(home, program, script, states, clicks, target):
    toggle = states == ["ExecutingResults"] and clicks == 1
    go = home / "go"
    env = dict(isolated_home(home), GW2_GO=str(go), GW2_CLICKS=str(clicks))
    env['GW2_TOGGLE'] = "yes" if toggle else "no"
    env['GW2_REPLAY'] = str(write_replay(home, states))
    cmd = [*program, "--headless", "--disable-crash-handler", "--script", script,
           "--max-fps", "60", "--", "--broker-address=127.0.0.1:9", "--logger-port=0",
           "--crash-report-address=127.0.0.1:9"]
    rows, log, status = trace_selection(home, cmd, env, go, trace_source(target) if target else None)
    if status or "ERROR:" in log or "panicked at" in log or "OPEN " not in log:
        raise RuntimeError(f"{home.name}: {log[-1850:]}")
    data, = [json.loads(line[5:]) for line in log.splitlines() if line.startswith("OPEN ")]
    assert all(m['type'] == 'send' for m in rows), rows[:3]
    if toggle:
        values, = [json.loads(line[8:]) for line in log.splitlines() if line.startswith("TOGGLES ")]
        assert values == [False, True], values
    trace = [m["payload"] for m in rows]
    buttons = [r for r in trace if isinstance(r[0], str)]
    if target:
        expected = []
        if toggle:
            for mute in (0, 1):
                expected.extend([["toggle", -1, 0, None], ["paused", 1, -1, None],
                                 ["hidden", 1, -1, mute]])
        assert buttons == expected, (home.name, buttons)
    return data, [r for r in trace if isinstance(r[0], list)]


def checked_frames(frames, opening, clicks, *, native):
    assert len(frames) == 3
    none = frames[0][0][2]
    # Use the empty client at the menu as a witness for this build's None byte.
    assert none in ((8,) if native else (8, 255))
    controls = ["process", "play", "lobby", "audio"]
    locks = {"start": (-1, 0), "step": (-1, 0), "enable": (0, -1),
             "process": (-1, 0), "play": (1, -1), "audio": (1, 0)}
    first = ["start", "step", "enable"] * clicks + controls
    if 1 <= opening <= 5:
        first.append("PlayScreen")
    if opening == 1:
        first.append("clear")
    # Original disconnect inlines teardown. The development build calls both
    # methods, so compare its client slot at frame exit and at the next entry.
    if not native and opening == 7:
        first.extend(("client", "server"))
    old, client = none, 0
    normalized = []
    for index, calls in enumerate(frames):
        names = ["in", *(controls if index else first), "out"]
        assert [r[0] for r in calls] == names, (names, calls)
        for name, mode, prev, back, panel, present in calls:
            if name == "step":
                client = 1
            if name == "out":
                old = opening if index == 0 or opening != 7 else none
            if opening == 7 and name in ("out", "server"):
                client = 0
            assert (mode, prev, present) == (4, old, client), (name, mode, prev, present)
            if name in ("client", "server"):
                continue
            assert (back, panel) == locks.get(name, (0, 0)), (name, back, panel)
            normalized.append((name, mode, None if old == none else old, back, panel, present))
    return normalized


def screens(data, opening):
    before, after, changes = data
    assert [k for k, v in before.items() if v] == ["ReplayLobby"]
    assert after[0] == before and len(after) == 10 and all(r == after[1] for r in after[1:])
    expected = (["ConnectingPopUp", "ReplayLobby"] if opening == 0
                else ["PlayScreen"] if opening < 6 else ["ReplayLobby"])
    assert sorted(k for k, v in after[1].items() if v) == expected, (opening, after[1])
    # The order of hiding the lobby and showing play depends on HashMap iteration.
    assert sorted(changes) == sorted([k, v] for k, v in after[1].items() if before[k] != v)
    return before, after, sorted(changes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--trace-debug", action="store_true",
                        help="Also compare native calls in the unstripped development build")
    args = parser.parse_args()
    target = None
    if args.trace_debug:
        library = args.client / "libgw2_rebuild.so"
        layout, symbols = debug_symbols(library)
        target = dict(layout=layout, symbols=symbols, library=library.name)
    cases = [([i], 1, i) for i in range(8)]
    cases += [([5, 6], 1, 5), ([2, 6], 2, 6), ([5], 2, 5)]
    with pair(args.client) as (work, original, rebuilt):
        script = work / "open.gd"
        script.write_text(SCENE)
        for i, (sequence, clicks, opening) in enumerate(cases):
            states = [STATES[n] for n in sequence]
            a, original_frames = run(work / f"original-{i}", original, script, states, clicks, LINUX)
            b, our_frames = run(work / f"rebuilt-{i}", rebuilt, script, states, clicks, target)
            native = checked_frames(original_frames, opening, clicks, native=True)
            if target:
                assert checked_frames(our_frames, opening, clicks, native=False) == native
            assert screens(a, opening) == screens(b, opening), (states, a, b)
            print(states, f"presses={clicks}", STATES[opening], "matched", flush=True)


if __name__ == "__main__":
    main()
