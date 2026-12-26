#!/usr/bin/env python3
"""Hold a local port through a menu action, release it, retry and leave.

Use the supplied Linux binary and a rebuilt client with the same engine.
The optional debug trace reads only the processes launched by this tool.
"""
import argparse
import json
from pathlib import Path
import re
import socket
import subprocess

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, isolated_home, pair
from id_lifetime_analysis import require
from replay_start_scene import debug_layout, trace_selection

BIND_ERROR = "src/graphwar_game_server.rs:175 - Server failed to bind: Address already in use (os error 98)"
LOCAL_ERROR = "src/graphwar_backend.rs:142 - Server failed to start, cannot connect client."
STOP = "src/graphwar_game_server.rs:336 - Game server thread stopping normally (self.running set to false)."
STAMP = r"\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d{3}(?:\d{3}){0,2})? UTC\] "

SCENE = r'''extends SceneTree

var scene

func _initialize():
    run.call_deferred()

func frames(count):
    for i in count:
        await process_frame

func press(cmd):
    for button in scene.find_children("*", "GraphwarButton", true, false):
        if button.get("input_text") == cmd:
            button.emit_signal("pressed")
            await frames(12)
            return
    push_error("missing command " + cmd)
    quit(1)

func run():
    root.size = Vector2i(1920, 1160)
    scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(scene)
    current_scene = scene
    await frames(5)
    var blocker = TCPServer.new()
    if blocker.listen(int(OS.get_environment("GW2_BUSY")), "::") != OK:
        quit(3)
        return
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go + ".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        await process_frame
    var campaign = OS.get_environment("GW2_CASE") == "campaign"
    var command = "start_level" if campaign else "create_game"
    if campaign:
        await press("campaign")
        await press("level_0")
    else:
        await press("multiplayer")
    observe_page("before")
    await press(command)
    await frames(16)
    observe_page("failed")
    blocker.stop()
    await press(command)
    var page = scene.find_child("PlayScreen" if campaign else "GameSetup", true, false)
    for i in 150:
        if page.is_visible_in_tree(): break
        await process_frame
    await frames(18)
    observe_page("retry")
    if page.is_visible_in_tree():
        if campaign: await press("ask_exit_play")
        await press("exit_play" if campaign else "exit_game_setup")
        await frames(24)
    observe_page("return")
    if not campaign: await press("exit_lan_lobby")
    await finish_audio(scene, active_generators(scene))

func observe_page(point):
    var row = [point]
    for key in ["LanLobby", "Campaign", "JoinLevelPopUp", "GameSetup", "PlayScreen", "ConnectingPopUp"]:
        var node = scene.find_child(key, true, false)
        if node != null and node.is_visible_in_tree():
            row.append(key)
    print("ROW ", JSON.stringify(row))
''' + AUDIO_CLEANUP

TRACE = r'''
const mod = Process.getModuleByName(lib).base;
let last, root;

function backend() {
    // RcBox header and RefCell guard precede the backend.
    return root.add(offset).readPointer().add(24);
}

function state(b) {
    return [b.add(96).readU32(), b.add(480).readPointer().isNull() ? 0 : 1,
            b.readU32(), b.sub(8).readS64().toNumber()];
}

Interceptor.attach(mod.add(sites.frame[0]), {
    onEnter(args) {
        root = ptr(args[0].toString());
    },
    onLeave() {
        const st = state(backend());
        const key = JSON.stringify(st);
        if (key !== last) {
            send(["frame", ...st]);
            last = key;
        }
    }
});
for (const name of ["start", "local", "setup", "client", "server", "clear", "disable"]) {
    for (const site of sites[name]) {
        Interceptor.attach(mod.add(site), {
            onEnter() {
                if (name === "clear" || name === "disable") {
                    send([name]);
                    return;
                }
                // The previous build returned a Vec via a hidden first argument.
                this.b = backend();
                send(["in", name, ...state(this.b)]);
            },
            onLeave() {
                if (this.b) send(["out", name, ...state(this.b)]);
            }
        });
    }
}
'''

def trace_source(client=None):
    lib = "libgraphwarrust.so"
    offset = 0x1668
    sites = dict(frame=[0x3a5760], start=[0x5148a0], local=[0x515590], setup=[0x5147b0],
                 client=[0x5147f0], server=[0x514860], clear=[0x4bded0], disable=[0x3d9e40])
    if client:
        lib = "libgw2_rebuild.so"
        path = client / lib
        layout = debug_layout(path, {
            "gw2_rebuild::graphwar_backend::GraphwarBackend": ("client", "server"),
        })
        offset = layout["backend"]
        require((layout["server"], layout["client"]) == (96, 480), str(layout))
        names = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True).splitlines()

        def find(pattern):
            # rustc may emit legacy or v0 symbol names. Include all specialized instances.
            addrs = sorted({int(line.split()[0], 16) for line in names if re.search(pattern, line)})
            require(addrs, str(pattern))
            return addrs

        for key, method in [("start", "start_server"), ("local", "start_client_to_local_server"),
                            ("setup", "setup_level"), ("client", "stop_client"), ("server", "stop_server")]:
            sites[key] = find(r" <?gw2_rebuild::graphwar_backend::GraphwarBackend>?::" + method + r"(?:::<|$)")
        sites["frame"] = find(r"(?:GraphwarRootNode as .*INode|INode for .*GraphwarRootNode)>::process$")
        sites["clear"] = find(r"::GraphwarPlane>?::clear_state$")
        sites["disable"] = find(r"::GraphwarPlayScreenControl>?::disable_replay_buttons(?:::<|$)")
        require(len(sites["frame"]) == len(sites["clear"]) == len(sites["disable"]) == 1, str(sites))
    return "const {lib,offset,sites} = " + json.dumps(dict(lib=lib, offset=offset, sites=sites)) + ";\n" + TRACE


def checked_trace(trace, campaign, native):
    # No client at main menu. Infer the empty niche from this build's own frame.
    empty = trace[0][1]
    require(empty != 1 and (not native or empty == 4), str(trace))
    frames, calls = [], []
    for row in trace:
        if len(row) == 1:
            calls.append(row)
            continue
        server, client, replay, guard = row[-4:]
        require(server in (1, empty) and replay == 2, str(row))
        state = [int(server != empty), client]
        if row[0] == "frame":
            require(guard == 0, str(row))
            frames.append(state)
        else:
            require(guard == -1, str(row))
            calls.append(row[:2] + state)
    require(frames == [[0, 0], [1, 0], [1, 1], [0, 0]], str((frames, trace)))
    expected = []
    for retry in (0, 1):
        expected += [["in", "start", retry, 0], ["out", "start", 1, 0],
                     ["in", "local", 1, 0], ["out", "local", 1, retry]]
        if campaign:
            expected += [["in", "setup", 1, retry], ["out", "setup", 1, retry]]
    # The scheduling of the first frame with a client varies with the handshake.
    expected += [["clear"], ["in", "client", 1, 1], ["out", "client", 1, 0],
                 ["in", "server", 1, 0], ["out", "server", 0, 0]]
    require(calls == expected, str((calls, expected)))
    return empty, frames, calls


def run(home, program, source, case, native):
    go = home / "go"
    with socket.socket(socket.AF_INET6) as sk:
        sk.bind(("::", 0))
        port = sk.getsockname()[1]
    env = dict(isolated_home(home), GW2_GO=str(go), GW2_CASE=case, GW2_BUSY=str(port))
    script = home / "create.gd"
    script.write_text(SCENE)
    args = [*program, "--headless", "--disable-crash-handler", "--script", script, "--max-fps", "60",
            "--", "--broker-address=127.0.0.1:9", "--logger-port=0", "--crash-report-address=127.0.0.1:9",
            f"--server-port={port}"]
    err = home / "stderr.log"
    with err.open("w") as stderr:
        result, log, status = trace_selection(home, args, env, go, source, stderr=stderr)
    errors = err.read_text()
    if status or "ERROR:" in log + errors or "panicked at" in log + errors or "ROW " not in log:
        raise RuntimeError(f"{home.name}: {log[-1200:]} {errors[-800:]}")
    rows = [json.loads(line[4:]) for line in log.splitlines() if line.startswith("ROW ")]
    require(all(msg["type"] == "send" for msg in result), str(result))
    campaign = case == "campaign"
    entry = ["Campaign", "JoinLevelPopUp"] if campaign else ["LanLobby"]
    require(rows == [["before", *entry], ["failed", *entry], ["retry", "PlayScreen" if campaign else "GameSetup"],
                    ["return", entry[0]]], str(rows))
    events = [msg["payload"] for msg in result]
    if source:
        empty, frames, calls = checked_trace(events, campaign, native)
        print(f"{home.name}: None={empty:#x} frames={frames} calls={calls}", flush=True)
    for msg in (BIND_ERROR, LOCAL_ERROR, STOP):
        require(msg not in errors and log.count(msg) == 1 and
                re.search("^" + STAMP + re.escape(msg) + "$", log, re.M) is not None,
                f"{home.name}: expected one timestamped stdout line for {msg!r}: {log[-1400:]} {errors[-400:]}")
    require(log.index('ROW ["retry"') < log.index(STOP) < log.index('ROW ["return"'),
            f"{home.name}: shutdown outside retry/return interval")
    require(log.index('ROW ["before"') < log.index(BIND_ERROR) < log.index(LOCAL_ERROR) < log.index('ROW ["failed"'),
            f"{home.name}: expected bind failure, then client connection failure")
    return rows, calls if source else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--trace-debug", action="store_true", help="also check rebuilt DWARF and callback order")
    args = parser.parse_args()
    debug = trace_source(args.client) if args.trace_debug else None
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        for case in ("lobby", "campaign"):
            rows, calls = run(work / f"original-{case}", original, trace_source(), case, True)
            actual, order = run(work / f"rebuilt-{case}", rebuilt, debug, case, False)
            require(actual == rows and (not debug or order == calls), f"{case}: page or callback order mismatch")
            print(f"{case}: occupied port, failed bind and local log, successful retry and return OK", flush=True)


if __name__ == "__main__":
    main()
