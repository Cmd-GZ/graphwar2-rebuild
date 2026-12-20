#!/usr/bin/env python3
"""Exercise real replay controls and encoder outputs on a private X server.

Use --trace-debug with a development library. A stripped player build is
checked through the same scene, mute timeline and exported streams.
"""
import argparse
import gzip
import json
from pathlib import Path
import re
import subprocess

import frame_capture as frames
from godot_pair import REPO_ROOT, isolated_home, pair
from replay_start_scene import ROOT_TYPE, REPLAY_READY, debug_layout, trace_selection
from self_audit_live import find_free_display_num


BUTTONS = ("⏭", "⏮︎", "save_clip", "save_summary", "save_clip", "save_screenshot")
STATES = [(11, "ExecutingResults"), (14, "WaitingForFunctions"),
          (16, "ExecutingResults"), (18, "WaitingForFunctions")]

SCENE = REPLAY_READY.replace("1920, 1160", "768, 464") + r'''
    if OS.get_system_dir(OS.SYSTEM_DIR_PICTURES) != OS.get_environment("HOME") + "/Pictures":
        quit(7)
        return
    button.emit_signal("pressed")
    for i in 5:
        await process_frame
    var steps = []
    for key in OS.get_environment("GW2_STEPS").split(",", false):
        # The original uses whole seconds for both MP4 names.
        if key == "save_summary":
            var now = int(Time.get_unix_time_from_system())
            while int(Time.get_unix_time_from_system()) == now:
                await process_frame
        press(key)
        var log = []
        for t in 9:
            await process_frame
            var visible = []
            for a in main.find_children("*", "GraphwarButton", true, false):
                if a.input_text in ["save_clip", "save_summary", "save_screenshot", "fire"] and a.is_visible_in_tree():
                    visible.append(a.input_text)
            var row = [AudioServer.is_bus_mute(0), visible]
            if log.is_empty() or log[-1][1] != row:
                log.append([t, row])
        steps.append([key, log])
    print("RESULT ", JSON.stringify(steps))
    quit()
'''

TRACE = r'''
const base = Process.getModuleByName(lib).base;
let root, calls;
function row(name) {
    function guard(k) {
        return root.add(offset[k]).readPointer().add(16).readS64().toNumber();
    }
    return [name, guard("backend"), guard("play_screen_control"), guard("audio_control"),
            root.add(offset.capture_countdown).readU32(), root.add(offset.is_saving_summary).readU8(),
            root.add(offset.video_end_tick).readU32()];
}
Interceptor.attach(base.add(sites.frame), {
    onEnter(args) { root = ptr(args[0].toString()); },
    onLeave() { root = null; }
});
Interceptor.attach(base.add(sites.button), {
    onEnter(args) { if (root) calls = [row("in")]; },
    onLeave() { if (calls) { calls.push(row("out")); send(calls); calls = null; } }
});
for (const [name,addr] of Object.entries(sites)) {
    if (name === "button" || name === "frame") continue;
    Interceptor.attach(base.add(addr), {
        onEnter(args) {
            if (calls) calls.push(row(name === "hidden" ? name+args[1].toInt32() : name));
        }
    });
}
'''

def source(client=None):
    if client is None:
        offset = dict(backend=0x1668, play_screen_control=0x16c8, audio_control=0x16f0,
                      capture_countdown=0x15c8, is_saving_summary=0x1702, video_end_tick=0x16fc)
        sites = dict(button=0x3b0830, frame=0x3a5760, new=0x4f0bb0, previous=0x3d6bb0,
                     first=0x3d6a40, next=0x3d68b0, pause=0x3d7270, enable=0x3d9b50,
                     disable=0x3d9e40, hidden=0x4bf000, clip=0x515140, plane=0x4bded0, text=0x3d8fd0)
        lib = "libgraphwarrust.so"
    else:
        path = client / "libgw2_rebuild.so"
        lib = path.name
        offset = debug_layout(path, {
            ROOT_TYPE:
                ("backend", "play_screen_control", "audio_control",
                 "capture_countdown", "is_saving_summary", "video_end_tick"),
        })
        names = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True).splitlines()

        def find(pattern):
            hits = {int(line.split()[0], 16) for line in names if re.search(pattern, line)}
            assert len(hits) == 1, (pattern, hits)
            return hits.pop()

        sites = {
            "frame": find(r"(?:GraphwarRootNode as .*INode|INode for .*GraphwarRootNode)>::process$"),
            "button": find(r"::GraphwarRootNode>?::process_button_pressed$"),
            "new": find(r"::GraphwarVideoWriter>?::new$"),
            "clip": find(r"::GraphwarBackend>?::get_next_clip_checkpoint$"),
            "pause": find(r"::GraphwarReplayPlayer>?::pause::.*GraphwarGameClient>$"),
            "hidden": find(r"::GraphwarAudioControl<.*>::set_hidden_muted$"),
            "plane": find(r"::GraphwarPlane>?::clear_state$"),
            "text": find(r"::GraphwarPlayScreenControl>?::clear_state$"),
        }
        # This extra call would be a regression. Only the diagnostic build
        # has callers that keep the old reset helper in the linked library.
        reset = r"::GraphwarPlayScreenControl>?::reset_for_match$"
        if any(re.search(reset, line) for line in names):
            sites["reset"] = find(reset)
        for method in ("enable", "disable"):
            sites[method] = find(r"::GraphwarPlayScreenControl>?::" + method + r"_replay_buttons$")
        for method in ("previous", "next", "first"):
            sites[method] = find(r"::GraphwarReplayPlayer>?::go_to_" + method + r"_checkpoint::<.*RootReplayTarget>$")
    return "const {lib, offset, sites} = " + json.dumps(dict(lib=lib, offset=offset, sites=sites)) + ";\n" + TRACE


def streams(directory, no_video):
    results = []
    files = sorted(directory.glob("graphwar_*"))
    assert [p.suffix for p in files] == ([".png"] if no_video else [".mp4", ".mp4", ".png"]), files
    for path in files:
        raw = subprocess.check_output(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                                       "stream=codec_name,width,height,nb_read_frames", "-of", "json", path])
        stream, = json.loads(raw)["streams"]
        results.append((stream["codec_name"], stream["width"], stream["height"], int(stream["nb_read_frames"])))
    return results


def run(home, program, script, display, trace, no_video=False):
    go = home / "go"
    env = dict(isolated_home(home), GW2_GO=str(go), GW2_STEPS=",".join(BUTTONS),
               DISPLAY=display, LP_NUM_THREADS="3", **frames.MESA_ENV)
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("DBUS_SESSION_BUS_ADDRESS", None)
    config = home / "CONFIG"
    config.mkdir()
    (home / "Pictures").mkdir()
    (config / "user-dirs.dirs").write_text('XDG_PICTURES_DIR="$HOME/Pictures"\n')
    path = home / "sample.gz"
    env["GW2_REPLAY"] = str(path)
    records = [(10, {"GameNameInfo": {"game_name": "Test"}})]
    records.extend((tick, {"GameStateInfo": {"game_state": state}}) for tick, state in STATES)
    with gzip.open(path, "wt", encoding="utf-8") as out:
        for tick, event in records:
            out.write(json.dumps(dict(event=event, tick=tick), separators=(",", ":")) + "\n")
    cmd = [*program, "--display-driver", "x11", "--rendering-method", "gl_compatibility",
           "--audio-driver", "Dummy", "--windowed", "--resolution", "768x464", "--max-fps", "40",
           "--disable-crash-handler", "--script", script, "--", "--broker-address=127.0.0.1:9",
           "--logger-port=0", "--crash-report-address=127.0.0.1:9"]
    rows, log, status = trace_selection(home, cmd, env, go, trace)
    if status or "ERROR:" in log or "panicked at" in log or "RESULT " not in log:
        raise RuntimeError(f"{home.name}: status={status}, {log[-1200:]}")
    steps, = [json.loads(line[7:]) for line in log.splitlines() if line.startswith("RESULT ")]
    assert [key for key, _ in steps] == list(BUTTONS), steps
    assert all(m["type"] == "send" for m in rows), rows
    return steps, streams(home / "Pictures" / "Graphwar", no_video), [m["payload"] for m in rows]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--trace-debug", action="store_true")
    mode.add_argument("--no-video", action="store_true", help="Exercise the fallback without video-codecs")
    args = parser.parse_args()
    with pair(args.client) as (work, original, rebuilt):
        script = work / "replay_buttons.gd"
        script.write_text(SCENE, encoding="utf-8")
        live = source(args.client) if args.trace_debug else None
        xvfb, display, env, log = frames.start_xvfb(find_free_display_num(192, 240), work / "display.log")
        try:
            if not frames.wait_display(display, env):
                raise RuntimeError("Private Xvfb did not start.")
            a, media, calls = run(work / "original", original, script, display, source())
            b, files, seen = run(work / "rebuilt", rebuilt, script, display, live, args.no_video)
        finally:
            frames.kill_proc(xvfb)
            log.close()
    assert len(calls) == len(BUTTONS)
    assert [row[-1][-1] for row in calls] == [0, 0, 14, 18, 18, 18], calls
    assert [r[0] for r in calls[4]] == ["in", "new", "disable", "hidden1", "pause", "clip",
                                        "enable", "hidden0", "out"], calls[4]
    assert [n for _, _, _, n in media] == [4, 89, 1], media
    if args.no_video:
        assert b[:2] == a[:2] and b[-1] == a[-1], (a, b)
        assert all(row == a[0][1] for _, row in b[2:5]), b
        assert files == media[-1:], (files, media)
        print("No video-codecs: controls and mute unchanged, only the screenshot was saved.")
        return
    assert a == b and media == files, (a, b, media, files)
    print("Visibility and mute changes:", [[t for t, _ in log] for _, log in a])
    print("Decoded media:", files)
    if args.trace_debug:
        assert len(seen) == len(calls)
        for key, expected, got in zip(BUTTONS, calls, seen):
            assert expected == got, (key, expected, got)
        print(len(calls), "presses,", sum(map(len, calls)), "matching observations")


if __name__ == "__main__":
    main()
