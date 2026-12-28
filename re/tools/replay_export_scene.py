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
import shutil
import subprocess

import frame_capture as frames
from godot_pair import GODOT, REPO_ROOT, isolated_home, pair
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

# Both writers buffer H.264 before muxing. Read the number of buffered bytes
# at each encode_at entry and once more on add_frame return. Timestamps alone
# cannot distinguish a successful zero-length write from an encoded sample.
WRITES = r'''
let streamLen, stamp, types, block = null;
function point() {
    return [streamLen.readU64().toNumber(), stamp.readU64().toNumber()];
}
Interceptor.attach(base.add(writer.add), {
    onEnter(args) {
        streamLen = args[0].add(writer.stream + 16);
        stamp = args[0].add(writer.timestamp);
        block = [];
        types = [];
    },
    onLeave() {
        block.push(point());
        send({writes:block, types:types});
        block = null;
    }
});
Interceptor.attach(base.add(writer.encode), {
    onEnter(args) {
        if (block) {
            this.kind = args[1].add(writer.frame_type);
            block.push(point());
        }
    },
    onLeave() { if (this.kind) types.push(this.kind.readS32()); }
});
'''

# Zero-based indices with no H.264 bytes appended, within each output.
# These observations apply only to this input sequence and these viewports.
SIZES = {(768, 464): ((), (1,)), (640, 480): ((), ()), (960, 640): ((1,), (1,))}
# Compare against this run's Linux original, without assuming a skip pattern.
LIVE_SIZES = ((914, 522), (1280, 1024))


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def check_writes(rows, media, size, *, with_skips=False):
    no_output = []
    runs = [row for row in rows if isinstance(row, dict)]
    blocks = [row["writes"] for row in runs]
    for record in runs:
        block, types = record["writes"], record["types"]
        # OpenH264 reports videoFrameTypeSkip as 4, even on success.
        check(len(types) + 1 == len(block), record)
        for before, after, kind in zip(block, block[1:], types):
            check(kind in (1, 2, 3, 4) and (kind == 4) == (before[0] == after[0]),
                  ("frame type", before, after, kind))
    check([len(b) - 1 for b in blocks] == [1] * 4 + [30] * 3, "unexpected frame/encode counts")
    for i, (group, dt) in enumerate(((blocks[:4], 16), (blocks[4:], 500))):
        skipped, prev, index = [], [0, 0], 0
        for block in group:
            check(block[0] == prev, ("writer discontinuity", prev, block[0]))
            for curr in block[1:]:
                check(curr[1] == prev[1] + dt and curr[0] >= prev[0], ("encode", prev, curr))
                if curr[0] == prev[0]:
                    skipped.append(index)
                prev = curr
                index += 1
        check(index > len(skipped), (size, i, "no video output"))
        if size not in LIVE_SIZES:
            check(tuple(skipped) == SIZES[size][i], (size, i, "no output", skipped))
        no_output.append(tuple(skipped))
        check(media[i] == ("h264", *size, index - len(skipped)), (size, i, media))
    check(media[2:] == [("png", *size, 1)], media)
    calls = [row for row in rows if isinstance(row, list)]
    return (calls, tuple(no_output)) if with_skips else calls


def source(client=None):
    if client is None:
        offset = dict(backend=0x1668, play_screen_control=0x16c8, audio_control=0x16f0,
                      capture_countdown=0x15c8, is_saving_summary=0x1702, video_end_tick=0x16fc)
        sites = dict(button=0x3b0830, frame=0x3a5760, new=0x4f0bb0, previous=0x3d6bb0,
                     first=0x3d6a40, next=0x3d68b0, pause=0x3d7270, enable=0x3d9b50,
                     disable=0x3d9e40, hidden=0x4bf000, clip=0x515140, plane=0x4bded0, text=0x3d8fd0)
        lib = "libgraphwarrust.so"
        writer = dict(add=0x4f0e20, encode=0x485e80, stream=0, timestamp=0x14e0,
                      frame_type=0x68 + 0x1408)
    else:
        path = client / "libgw2_rebuild.so"
        lib = path.name
        offset = debug_layout(path, {
            "openh264::encoder::Encoder": ("bit_stream_info",),
            "openh264_sys2::generated::types::SFrameBSInfo": ("eFrameType",),
            "gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter": ("stream", "timestamp"),
            ROOT_TYPE:
                ("backend", "play_screen_control", "audio_control",
                 "capture_countdown", "is_saving_summary", "video_end_tick"),
        })
        names = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True).splitlines()

        def find(pattern):
            hits = {int(line.split()[0], 16) for line in names if re.search(pattern, line)}
            check(len(hits) == 1, (pattern, hits))
            return hits.pop()

        writer = dict(add=find(r"::GraphwarVideoWriter>?::add_frame$"),
                      encode=find(r"openh264::encoder::Encoder>?::encode_at::<.*YUVBuffer>$"),
                      stream=offset.pop("stream"), timestamp=offset.pop("timestamp"),
                      frame_type=offset.pop("bit_stream_info") + offset.pop("eFrameType"))
        sites = {
            "frame": find(r"(?:GraphwarRootNode as .*INode|INode for .*GraphwarRootNode)>::process$"),
            "button": find(r"::GraphwarRootNode>?::process_button_pressed$"),
            "new": find(r"::GraphwarVideoWriter>?::new$"),
            "clip": find(r"::GraphwarBackend>?::get_next_clip_checkpoint$"),
            "pause": find(r"::GraphwarReplayPlayer>?::pause$"),
            "hidden": find(r"::GraphwarAudioControl>::set_hidden_muted$"),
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
            sites[method] = find(r"::GraphwarReplayPlayer>?::go_to_" + method + r"_checkpoint$")
    config = dict(lib=lib, offset=offset, sites=sites, writer=writer)
    return "const {lib, offset, sites, writer} = " + json.dumps(config) + ";\n" + TRACE + WRITES


def streams(directory, no_video):
    results = []
    files = sorted(directory.glob("graphwar_*"))
    check([p.suffix for p in files] == ([".png"] if no_video else [".mp4", ".mp4", ".png"]), files)
    for path in files:
        probe = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-count_packets", "-show_entries",
                                "stream=codec_name,width,height,nb_read_frames,nb_read_packets", "-of", "json", path],
                               check=True, capture_output=True)
        check(not probe.stderr, (path, probe.stderr[-512:]))
        stream, = json.loads(probe.stdout)["streams"]
        check(int(stream["nb_read_packets"]) == int(stream["nb_read_frames"]), (path, stream))
        results.append((stream["codec_name"], stream["width"], stream["height"], int(stream["nb_read_frames"])))
    return results


def capture_environment(home, display):
    env = dict(isolated_home(home), DISPLAY=display, LP_NUM_THREADS="3", **frames.MESA_ENV)
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("DBUS_SESSION_BUS_ADDRESS", None)
    config = home / "CONFIG"
    config.mkdir()
    (home / "Pictures").mkdir()
    (config / "user-dirs.dirs").write_text('XDG_PICTURES_DIR="$HOME/Pictures"\n')
    return env


def capture_command(program, script, size):
    return [*program, "--display-driver", "x11", "--rendering-method", "gl_compatibility",
           "--audio-driver", "Dummy", "--windowed", "--resolution", "%dx%d" % size, "--max-fps", "40",
           "--disable-crash-handler", "--script", script, "--", "--broker-address=127.0.0.1:9",
           "--logger-port=0", "--crash-report-address=127.0.0.1:9"]


def run(home, program, script, display, trace, no_video=False, *, size=(768, 464)):
    go = home / "go"
    env = capture_environment(home, display)
    env.update(GW2_GO=str(go), GW2_STEPS=",".join(BUTTONS))
    path = home / "sample.gz"
    env["GW2_REPLAY"] = str(path)
    records = [(10, {"GameNameInfo": {"game_name": "Test"}})]
    records.extend((tick, {"GameStateInfo": {"game_state": state}}) for tick, state in STATES)
    with gzip.open(path, "wt", encoding="utf-8") as out:
        for tick, event in records:
            out.write(json.dumps(dict(event=event, tick=tick), separators=(",", ":")) + "\n")
    cmd = capture_command(program, script, size)
    rows, log, status = trace_selection(home, cmd, env, go, trace)
    if status or "ERROR:" in log or "panicked at" in log or "RESULT " not in log:
        raise RuntimeError(f"{home.name}: status={status}, {log[-1200:]}")
    steps, = [json.loads(line[7:]) for line in log.splitlines() if line.startswith("RESULT ")]
    check([key for key, _ in steps] == list(BUTTONS), steps)
    check(all(m["type"] == "send" for m in rows), rows)
    return steps, streams(home / "Pictures" / "Graphwar", no_video), [m["payload"] for m in rows]


def check_pair(a, b, media, files, calls, seen, args, size):
    calls, skipped = check_writes(calls, media, size, with_skips=True)
    check(len(calls) == len(BUTTONS), calls)
    check([row[-1][-1] for row in calls] == [0, 0, 14, 18, 18, 18], calls)
    check([r[0] for r in calls[4]] == ["in", "new", "disable", "hidden1", "pause", "clip",
                                      "enable", "hidden0", "out"], calls[4])
    if args.no_video:
        check(b[:2] == a[:2] and b[-1] == a[-1], (a, b))
        check(all(row == a[0][1] for _, row in b[2:5]), b)
        check(files == media[-1:], (files, media))
        print("No video-codecs: controls and mute unchanged, only the screenshot was saved.")
        return
    check(a == b and media == files, (a, b, media, files))
    print("Visibility and mute changes:", [[t for t, _ in log] for _, log in a])
    print("Decoded media:", files, "original no bytes at", skipped)
    if args.trace_debug:
        seen, skips = check_writes(seen, files, size, with_skips=True)
        check(skips == skipped, (size, "debug no output", skips, skipped))
        check(len(seen) == len(calls), seen)
        for key, expected, got in zip(BUTTONS, calls, seen):
            check(expected == got, (key, expected, got))
        print(len(calls), "presses,", sum(map(len, calls)), "matching observations")


def placeholder_pair(work, template, client):
    """Use the same synthetic scene for both Linux libraries, in disposable copies."""
    from clean_player import verify_placeholders

    verify_placeholders(template / "assets")
    player = "libgw2_rebuild.so"
    reference = "libgraphwarrust.so"
    check(not (template / reference).exists(), "expected a plain smoke scene")
    left = shutil.copytree(template, work / "original-scene")
    right = shutil.copytree(left, work / "player-scene")
    extension = left / "gw2rebuild.gdextension"
    text = extension.read_text(encoding="utf-8")
    check(text.count("res://" + player) == 2, "unexpected Linux extension registration")
    extension.write_text(text.replace("res://" + player, "res://" + reference), encoding="utf-8")
    (left / player).unlink()
    shutil.copyfile(work / reference, left / reference)
    shutil.copyfile(client / player, right / player)
    return [GODOT, "--path", left], [GODOT, "--path", right]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    viewports = parser.add_mutually_exclusive_group()
    viewports.add_argument("--check-sizes", action="store_true", help="Check all three encoder output patterns")
    viewports.add_argument("--compare-sizes", action="store_true", help="Compare 914x522 and 1280x1024 on Linux")
    viewports.add_argument("--smoke-scene", type=Path,
                           help="Compare the same two sizes in an android_smoke.py scene on Linux")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--trace-debug", action="store_true")
    mode.add_argument("--no-video", action="store_true", help="Exercise the fallback without video-codecs")
    args = parser.parse_args()
    with pair(args.client) as (work, original, rebuilt):
        if args.smoke_scene:
            original, rebuilt = placeholder_pair(work, args.smoke_scene, args.client)
            print("Synthetic scene with original and rebuilt Linux libraries.")
        script = work / "replay_buttons.gd"
        live = source(args.client) if args.trace_debug else None
        xvfb, display, env, log = frames.start_xvfb(find_free_display_num(192, 240), work / "display.log")
        try:
            if not frames.wait_display(display, env):
                raise RuntimeError("Private Xvfb did not start.")
            sizes = [(768, 464)]
            if args.check_sizes:
                sizes = SIZES
            elif args.compare_sizes or args.smoke_scene:
                sizes = LIVE_SIZES
            for size in sizes:
                suffix = "%dx%d" % size
                script.write_text(SCENE.replace("768, 464", "%d, %d" % size), encoding="utf-8")
                a, media, calls = run(work / ("original-" + suffix), original, script, display, source(), size=size)
                b, files, seen = run(work / ("rebuilt-" + suffix), rebuilt, script, display, live,
                                     args.no_video, size=size)
                check_pair(a, b, media, files, calls, seen, args, size)
        finally:
            frames.kill_proc(xvfb)
            log.close()


if __name__ == "__main__":
    main()
