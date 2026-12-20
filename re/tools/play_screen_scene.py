#!/usr/bin/env python3
"""Trace the original and rebuilt play panel on an isolated Godot replay."""
import argparse
import gzip
import json
from pathlib import Path
import subprocess

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair, isolated_home
from replay_start_scene import REPLAY_READY, trace_selection
from play_screen_process_oracle import LOOKUP

SCENE = REPLAY_READY + r'''
    button.emit_signal("pressed")
    for i in 5:
        await process_frame
    var play = main.find_child("PlayScreen", true, false)
    var timer = play.find_child("TimerLabel", true, false)
    var lines = play.find_child("ViewFunctionsLabel", true, false)
    var pause = play.find_child("PlayPauseButton", true, false)
    var y = play.find_child("YButton", true, false)
    var readings = []
    for cmd in ["", "toggle_view_functions", "⏭", "⏭", "toggle_view_functions", "⏮︎", "play_pause", "play_pause"]:
        if cmd:
            press(cmd)
        for i in 3:
            await process_frame
        var text = lines.get_parsed_text()
        var path = pause.icon.resource_path if pause.icon else ""
        readings.append([cmd, timer.text, text, path.get_file(), y.disabled])
    print("PANEL ", JSON.stringify(readings))
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP

SITES = dict(play=0x3dcbb0, timer=0x3ec130, blank=0x3ec410, clear=0x8b2f10, entry=0x3d9590,
             clone=0x41ce80, icon=0x8af910, set_icon=0x3ec6f0, disabled=0x89a2d0, set_disabled=0x89a820)

JS = r'''
const base = Process.getModuleByName(library).base;
const watch = (off, handlers) => Interceptor.attach(base.add(off), handlers);
let frame;
function event(name) {
    const refs = {};
    for (const [label, rc] of Object.entries(frame.cells)) {
        const guard = rc.add(16).readS64().toNumber();
        if (guard !== 0) refs[label] = guard;
    }
    frame.events.push([name,refs]);
}
watch(at.play, {
    onEnter(args) {
        frame = {tid:this.threadId, cells:{backend:args[1].sub(24),play:args[0].sub(24),
                 loader:args[0].add(16).readPointer()},events:[]};
        event("start");
    },
    onLeave() {
        event("end");
        if (frame.events.length > 2) send(frame.events);
        frame = null;
    }
});
for (const [name,off] of Object.entries(get)) {
    watch(off, {
        onEnter(args) {
            if (!frame || frame.tid !== this.threadId) return;
            this.add = name;
            frame.cells.modules = args[0].sub(24);
            event("get:"+name);
        },
        onLeave(ret) {
            if (this.add) frame.cells[name] = ptr(ret.toString());
        }
    });
}
for (const [name,off] of Object.entries(at)) {
    if (name === "play") continue;
    watch(off, {onEnter(args) {
        if (!frame || frame.tid !== this.threadId) return;
        event(name === "blank" ? "timer" : name);
    }});
}
'''


def symbols(path):
    rows = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True).splitlines()

    def find(text):
        hits = [line for line in rows if line.endswith(text)]
        assert len(hits) == 1, (text, hits[:2])
        return int(hits[0].split()[0], 16)

    at = dict(play=find("GraphwarPlayScreenControl>::process"),
              timer=find("::Label>::set_text::<&str>"),
              clear=find("::RichTextLabel>::clear"),
              entry=find("::append_function_entry::<gw2_rebuild::graphwar_play_screen_control::LiveRichTextSink>"),
              clone=find("<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::texture_2d::re_export::Texture2D> as core::clone::Clone>::clone"),
              icon=find("::Button>::get_button_icon"), set_icon=find("::Button>::set_button_icon::<&godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>>"),
              disabled=find("::BaseButton>::is_disabled"), set_disabled=find("::BaseButton>::set_disabled"))
    get = {}
    for key in LOOKUP:
        type_name = {"Tick": "GraphwarTickHandler", "History": "FunctionHistoryRecorder"}.get(
            key, "Graphwar" + key + "Manager")
        lines = [line for line in rows if "GraphwarModuleContainer>::get_module::<" in line
                 and line.endswith("::" + type_name + ">")]
        assert len(lines) == 1, (key, lines)
        get[key] = int(lines[0].split()[0], 16)
    return at, get


def recording(home):
    path = home / "panel.gz"
    records = [
        (100, {"GameNameInfo": {"game_name": "Test"}}),
        (100, {"GameStateInfo": {"game_state": "Setup"}}),
        (100, {"NewConnection": {"connection_id": 42}}),
        (100, {"TurnModeInfo": {"turn_mode": "SequentialTurns"}}),
        (100, {"PlayerInfo": {"connection_id": 42, "player_id": 7}}),
        (100, {"NameInfo": {"entity_id": 7, "name": "Pilot"}}),
        (100, {"TeamInfo": {"entity_id": 7, "team": "Team1"}}),
        (100, {"SoldierInfo": {"soldier_id": 107, "player_id": 7}}),
        (100, {"TurnInfo": {"soldier_id": 107, "player_id": 7}}),
        (100, {"ColorInfo": {"entity_id": 7, "color": {"r": 7, "g": 121, "b": 238}}}),
        (100, {"EndOfTurnInfo": {"end_of_turn_tick": 3700, "time_mode": "Timer1m"}}),
        (100, {"GameStateInfo": {"game_state": "WaitingForFunctions"}}),
        (100, {"FunctionInfo": {"owner_id": 107, "function": "x+2", "corrected_function": "x+3"}}),
        (120, {"FunctionModeInfo": {"function_mode": "DiffEqFunction"}}),
        (120, {"GameStateInfo": {"game_state": "ExecutingResults"}}),
        (125, {"GameStateInfo": {"game_state": "WaitingForFunctions"}}),
        (125, {"FunctionInfo": {"owner_id": 107, "function": "x+4", "corrected_function": "x+5"}}),
        (140, {"GameStateInfo": {"game_state": "ExecutingResults"}}),
        (560, {"GameStateInfo": {"game_state": "WaitingForFunctions"}}),
        (560, {"FunctionModeInfo": {"function_mode": "NormalFunction"}}),
        (560, {"FunctionInfo": {"owner_id": 107, "function": "x+6", "corrected_function": "x+7"}}),
        (560, {"EndOfTurnInfo": {"end_of_turn_tick": 0, "time_mode": "TimerInf"}}),
    ]
    with gzip.open(path, "wt", encoding="utf-8") as out:
        for tick, event in records:
            out.write(json.dumps(dict(event=event, tick=tick), separators=(",", ":"))+"\n")
    return path


def run(home, program, script, ui_only, client=None):
    env = isolated_home(home)
    go = home / "go"
    env.update(GW2_GO=str(go), GW2_REPLAY=str(recording(home)))
    if ui_only:
        library, at, get = None, {}, {}
    elif client:
        library = "libgw2_rebuild.so"
        at, get = symbols(client / library)
    else:
        library = "libgraphwarrust.so"
        at, get = SITES, LOOKUP
    js = "const {library,at,get} = " + json.dumps(dict(library=library,at=at, get=get)) + ";\n" + JS
    cmd = [*program, "--headless", "--disable-crash-handler", "--script", script,
           "--max-fps", "60", "--", "--broker-address=127.0.0.1:9",
           "--logger-port=0", "--crash-report-address=127.0.0.1:9"]
    messages, log, status = trace_selection(home, cmd, env, go, None if ui_only else js)
    if status or "ERROR:" in log or "panicked at" in log or "PANEL " not in log or "DONE" not in log:
        raise RuntimeError(f"{home.name} status={status} {log[-1300:]}")
    obs = json.loads(next(line[6:] for line in log.splitlines() if line.startswith("PANEL ")))
    assert all(m["type"] == "send" for m in messages), [m for m in messages if m["type"] != "send"][:2]
    return obs, [m["payload"] for m in messages]


def compare(ref, got, ui_only):
    expected, frames = ref
    observed, actual = got
    assert len(expected) == len(observed) == 8
    assert [x[1] for x in expected] == ["00:59"] * 3 + ["     "] * 2 + ["00:59"] * 3
    assert [x[4] for x in expected] == [False] * 3 + [True] * 2 + [False] * 3
    assert [x[2].replace("\u200b", "") for x in expected] == [
        "", "Pilot: dy/dx = x+3\n", "Pilot: dy/dx = x+5\nPilot: dy/dx = x+3\n",
        "Pilot: f(x) = x+6\nPilot: f(x) = x+5\nPilot: f(x) = x+3\n", "", "", "", "",
    ]
    for n, (a, b) in enumerate(zip(expected, observed)):
        assert a[:3] == b[:3] and a[4] == b[4], (n, a, b)
        if n == 6:
            # The pause texture has no SVG import remap in the local project.
            assert a[3] == "pause_option.svg" and b[3] in (a[3], "pause_option.ctex")
        else:
            assert a[3] == b[3] == "play_option.svg", (n, a, b)
    print("8 panel checkpoints matched including timer, functions, Y and icon selection")
    if ui_only:
        return
    assert len(frames) == len(actual) == 30, (len(frames), len(actual))
    # Read one handle from the loader, clone it for comparison, and pass
    # a handle to set_button_icon only when the texture has changed.
    assert sum(e[0] == "clone" for row in frames for e in row) == 62
    assert sum(e[0] == "set_icon" for row in frames for e in row) == 2
    assert sum(e[0] == "entry" for row in frames for e in row) == 6
    for n, (a, b) in enumerate(zip(frames, actual)):
        assert a[0] == ["start", {"backend": 1, "play": -1}]
        assert a == b, (n, a, b)
    print(f"{len(frames)} frames, {sum(map(len, frames))} play panel observations matched")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--ui-only", action="store_true", help="skip instrumentation for a stripped build")
    args = parser.parse_args()
    with pair(args.client) as (work, original, rebuild):
        script = work / "panel.gd"
        script.write_text(SCENE, encoding="utf-8")
        ref = run(work / "original", original, script, args.ui_only)
        got = run(work / "rebuild", rebuild, script, args.ui_only, args.client)
        compare(ref, got, args.ui_only)


if __name__ == "__main__":
    main()
