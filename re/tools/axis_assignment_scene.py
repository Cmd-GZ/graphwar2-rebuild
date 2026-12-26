#!/usr/bin/env python3
"""Observe the first visible AxisDrawer draw in separate isolated Godot runs.

Use PYTHONPATH=re/tools and --static first. --check requires a private network
namespace with only loopback up and an imported unstripped Linux player build.
Neither the replay nor the campaign sets the drawer property directly.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
from contextlib import contextmanager

from godot_pair import AUDIO_CLEANUP, FILES, GAME, GODOT, isolated_home, pair

ENGINE = "8d106cbe6144c2dc7e881d61d2429c1a8a76e6b22ef48bd5e48dcf934953f71e"
PLAYER = "libgw2_rebuild.so"
ORIGINAL = "libgraphwarrust.so"
CASES = ("replay-OnlyMain", "replay-EveryUnit", "campaign")
LINE_COUNTS = (0, 2, 20, 102)


def require(value, *details):
    if not value:
        raise ValueError(details)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def sites(path):
    """Identify both post-store sites in a pinned original or unstripped player."""
    def ops(start, size):
        command = ["objdump", "-d", "-Mintel", "--no-show-raw-insn",
                   f"--start-address={start}", f"--stop-address={start+size}", path]
        rows = subprocess.check_output(command, text=True).splitlines()
        return [(int(m[1], 16), " ".join(m[2].split())) for row in rows
                if (m := re.match(r"^\s*([0-9a-f]+):\s+(.*)$", row))]

    if path.name == ORIGINAL:
        require(digest(path) == FILES[ORIGINAL], "original SHA-256")
        init = ops(0x410f60, 0x300)
        plane = ops(0x4b5df0, 0x1590)
        offsets = dict(root=0x3a5760, plane=0x4b5df0, virtual=[0x4e0130],
                       body=0x4e05b0, line=0x8abff0, rect=0x8ac350, free=0x40e780)
    else:
        rows = subprocess.check_output(["nm", "-CS", "--defined-only", path], text=True)
        names = [(s[3], int(s[0], 16), int(s[1], 16)) for row in rows.splitlines()
                 if len(s := row.split(None, 3)) == 4 and s[2].lower() == "t"]

        def find(suffix):
            values = {(pc, n) for name, pc, n in names if name.endswith(suffix)}
            require(len(values) == 1, "need unstripped optimized player", suffix, values)
            return values.pop()

        owner = "::<gw2_rebuild::axis_drawer::AxisDrawer>"
        init = ops(*find("::callbacks::create" + owner))
        draw = find("GraphwarPlane as godot_core::gen::classes::control::re_export::IControl>::draw")
        plane = ops(*draw)
        virtual = sorted({pc for name, pc, _ in names if name.startswith("<gw2_rebuild::axis_drawer::AxisDrawer as ")
                          and name.endswith("ImplementsGodotVirtual>::__virtual_call::virtual_fn")})
        require(len(virtual) == 3, "expected three virtual callbacks", virtual)
        offsets = dict(root=find("GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::process")[0],
                       plane=draw[0], virtual=virtual, line=find("::CanvasItem>::draw_line_full")[0],
                       rect=find("::CanvasItem>::draw_rect_full")[0], free=find("::callbacks::free" + owner)[0])
    created, = [i for i, (_, op) in enumerate(init) if op == "movups XMMWORD PTR [r14],xmm0"
                and init[i-1][1] == "movups XMMWORD PTR [r14+0x10],xmm1"]
    copied, = [i for i, (_, op) in enumerate(plane)
               if op.startswith("mov BYTE PTR [rax+0x18],")
               and any("BYTE PTR [rax+0x31]" in s for _, s in plane[max(i-28, 0):i])]
    offsets.update(created=init[created+1][0], written=plane[copied+1][0])
    require(init[created+1][1].startswith("lea rax,[rip") and
            plane[copied+1][1] == "add rsi,0x10", "unexpected post-store registers")
    if path.name == ORIGINAL:
        require((offsets["created"], offsets["written"]) == (0x411169, 0x4b6cf1), offsets)
    return offsets


JS = r'''
const base = Process.getModuleByName(library).base;
const watch = (pc, hooks) => Interceptor.attach(base.add(pc), hooks);
const log = [];
let frame = 0, storage, cell, parent, child;
function check(ok, msg) { if (!ok) throw new Error(msg); }
function event(kind, extra = {}) {
    const row = {index:log.length, frame, kind, mode:cell.add(24).readU8(), ...extra};
    log.push(row);
    return row;
}
watch(at.root, {onEnter(){ ++frame; }});
// Capture the registered create callback's constructed InstanceStorage just
// after both halves are copied, before Godot receives the object binding.
watch(at.created, function() {
    check(!storage, "extra AxisDrawer");
    storage = ptr(this.context.r14.toString());
    cell = storage.readPointer();
    check(cell.add(40).readPointer().equals(cell), "invalid AxisDrawer cell");
    event("init", {id:cell.add(16).readU64().toString()});
});
watch(at.plane, {
    onEnter() {
        check(!parent && !child, "unexpected nested canvas draw");
        parent = this.threadId;
        event("plane");
    },
    onLeave() {
        event("plane-end");
        parent = null;
    }
});
// Sample the committed field even on a same-value write.
watch(at.written, function() {
    check(this.threadId === parent && this.context.rax.equals(cell), "wrong axis target");
    event("write");
});
// The optimized player's IControl::draw can be inlined. Monitor its three
// registered virtuals and identify draws by the unconditional white rectangle.
for (const pc of at.virtual) watch(pc, {
    onEnter(args) {
        check(args[0].equals(storage) && !child && !parent, "unexpected axis virtual");
        child = {tid:this.threadId, start:log.length, mode:cell.add(24).readU8(),
                 pc:pc.toString(16), rect:0, lines:0, body:0};
    },
    onLeave() {
        const v = child;
        child = null;
        if (!v.rect && !v.lines && !v.body) return;
        check(log.length === v.start && v.mode === cell.add(24).readU8(), "mode changed in draw");
        check(v.rect === 1 && (!at.body || v.body === 1), "missing axis draw");
        event("axis", {pc:v.pc, lines:v.lines});
    }
});
if (at.body) watch(at.body, {onEnter(args) {
    check(child && args[0].equals(cell), "wrong IControl::draw receiver");
    ++child.body;
}});
for (const [name, key] of [["line","lines"],["rect","rect"]]) watch(at[name], {onEnter() {
    if (child && child.tid === this.threadId) ++child[key];
}});
watch(at.free, {onEnter(args) {
    if (args[1].equals(storage)) event("free");
}});
Interceptor.flush();
rpc.exports = {snapshot() {return log;}};
'''


SCENE = r'''extends SceneTree
var main: Node
var play: Control
var plane: Control
var axis: Control
var stage := "boot"
var signals := []

func _initialize():
    run.call_deferred()

func record(kind):
    signals.append([kind, stage, Engine.get_process_frames(), play.is_visible_in_tree(),
        plane.is_visible_in_tree(), axis.is_visible_in_tree(), axis.size.x, axis.size.y])

func press(where, key):
    for button in where.find_children("*", "GraphwarButton", true, false):
        if button.get("input_text") == key:
            button.emit_signal("pressed")
            return
    push_error("Missing button " + key)
    quit(3)

func settle(n):
    for i in n:
        await process_frame

func run():
    var flow := OS.get_environment("GW2_FLOW")
    var go := OS.get_environment("GW2_GO")
    if flow.begins_with("replay"):
        DirAccess.make_dir_recursive_absolute("user://replays")
        if DirAccess.copy_absolute(OS.get_environment("GW2_REPLAY"), "user://replays/1767225600") != OK:
            quit(4)
            return
    if DisplayServer.get_name() == "headless":
        root.size = Vector2i(1200, 800)
    FileAccess.open(go + ".ready", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        await process_frame
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    play = main.find_child("PlayScreen", true, false)
    plane = play.find_child("GraphwarPlane", true, false)
    axis = plane.get_child(0)
    if not axis.is_class("AxisDrawer") or play.visible:
        quit(5)
        return
    var id := str(axis.get_instance_id())
    plane.draw.connect(record.bind("plane"))
    axis.draw.connect(record.bind("axis"))
    axis.visibility_changed.connect(record.bind("visibility"))
    root.add_child(main)
    current_scene = main
    await settle(8)
    stage = "menu"
    if flow == "campaign":
        for key in ["campaign", "level_0"]:
            press(main, key)
            await settle(7)
        stage = "opening"
        press(main, "start_level")
    else:
        press(main, "replay")
        var box = main.find_child("ReplaysContainer", true, false)
        for i in 240:
            await process_frame
            if box.get_child_count() == 1:
                break
        await settle(5)
        if box.get_child_count() != 1:
            quit(6)
            return
        stage = "opening"
        box.get_child(0).find_child("PlayReplayButton", true, false).emit_signal("pressed")
    for i in 300:
        await process_frame
        if axis.is_visible_in_tree():
            break
    if not axis.is_visible_in_tree():
        quit(7)
        return
    await settle(12)
    if DisplayServer.get_name() != "headless":
        await RenderingServer.frame_post_draw
    record("settled")
    stage = "exit"
    press(play, "ask_exit_play")
    if flow == "campaign":
        var confirm = main.find_child("ConfirmPlayExitPopUp", true, false)
        for i in 100:
            await process_frame
            if confirm.is_visible_in_tree():
                break
        if not confirm.is_visible_in_tree():
            quit(8)
            return
        press(confirm, "exit_play")
    for i in 180:
        await process_frame
        if not play.is_visible_in_tree():
            break
    await settle(4)
    if play.is_visible_in_tree():
        quit(9)
        return
    axis.visibility_changed.disconnect(record.bind("visibility"))
    print("TRACE ", JSON.stringify([id, DisplayServer.get_name(), signals]))
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP.replace('    print("DONE")', r'''    var gate := OS.get_environment("GW2_GO")
    FileAccess.open(gate + ".done", FileAccess.WRITE).close()
    while not FileAccess.file_exists(gate + ".quit"):
        await process_frame
    print("DONE")''')


def recording(mode):
    events = [{"GameNameInfo": {"game_name": "Synthetic axis"}},
              {"GameStateInfo": {"game_state": "Setup"}},
              {"NewConnection": {"connection_id": 42}},
              {"AxisModeInfo": {"axis_mode": mode}},
              {"GameStateInfo": {"game_state": "ExecutingResults"}}]
    return gzip.compress(b"".join(json.dumps(dict(tick=tick, event=event), separators=(",", ":")).encode()
                                  + b"\n" for tick, event in enumerate(events, 100)), mtime=0)


def trace(home, cmd, env, source):
    import frida
    go = home / "go"
    path = home / "engine.log"
    messages = []
    with path.open("wb") as output, subprocess.Popen(cmd, cwd=home, env=env, stdout=output,
                                                    stderr=subprocess.STDOUT) as proc:
        def wait(suffix):
            until = time.monotonic() + 40
            while not go.with_suffix(suffix).exists():
                if proc.poll() is not None or time.monotonic() > until:
                    raise RuntimeError((home.name, suffix, messages, path.read_text(errors="replace")[-3500:]))
                time.sleep(0.03)
        try:
            wait(".ready")
            session = frida.attach(proc.pid)
            # As in replay_start_scene, the attachment lives until this child exits.
            script = session.create_script(source)
            script.on("message", lambda message, data: messages.append(message))
            script.load()
            require(not messages, messages)
            go.touch()
            wait(".done")
            events = script.exports_sync.snapshot()
            go.with_suffix(".quit").touch()
            status = proc.wait(timeout=12)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    log = path.read_text(errors="replace")
    require(not messages and status == 0 and "DONE" in log.splitlines()
            and not any(s in log for s in ("ERROR:", "panicked at", "leaked at exit")),
            home.name, messages, status, log[-3000:])
    scene, = [json.loads(line[6:]) for line in log.splitlines() if line.startswith("TRACE ")]
    return scene, events


def inspect(scene, events, target):
    instance, driver, signals = scene
    require(events[0]["kind"] == "init" and events[0]["id"] == instance
            and events[-1]["kind"] == "free", "instance or lifetime", events)
    callbacks = [e for e in events if e["kind"] in ("plane", "axis")]
    draws = [s for s in signals if s[0] in ("plane", "axis")]
    require([e["kind"] for e in callbacks] == [s[0] for s in draws], "signal order", callbacks, draws)
    writes = [e for e in events if e["kind"] == "write"]
    require(writes and writes[-1]["mode"] == target, "unexpected final parent mode", writes, target)
    visible = []
    value = events[0]["mode"]
    for e in events:
        if e["kind"] == "write":
            value = e["mode"]
        require(e["mode"] == value, "unobserved mode change", e)
    for e, s in zip(callbacks, draws):
        if e["kind"] == "axis":
            require(e["lines"] == LINE_COUNTS[e["mode"]], "line count", e)
            if s[1] == "opening" and all(s[3:6]):
                visible.append((e, s))
    require(visible, "no visible opening draw", signals)
    first, frame = visible[0]
    return dict(driver=driver, init=events[0]["mode"], first_write=writes[0],
                first_visible=first, size=frame[6:], assigned_before=writes[0]["index"] < first["index"],
                opening_draws=len(visible), last_visible_mode=visible[-1][0]["mode"])


@contextmanager
def render(work, window):
    if not window:
        yield ["--headless"], {}
        return
    import frame_capture as capture
    from self_audit_live import find_free_display_num
    proc, display, env, log = capture.start_xvfb(find_free_display_num(192, 240), work / "display.log")
    try:
        require(capture.wait_display(display, dict(env, DISPLAY=display)), "Xvfb")
        yield ["--display-driver", "x11", "--rendering-method", "gl_compatibility", "--windowed",
               "--resolution", "1200x800"], dict(capture.MESA_ENV, DISPLAY=display, LP_NUM_THREADS="2")
    finally:
        capture.kill_proc(proc)
        log.close()


def run(home, program, script, flow, library, source, display):
    env = isolated_home(home)
    for key in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS"):
        env.pop(key, None)
    runtime = home / "runtime"
    runtime.mkdir(mode=0o700)
    env.update(display[1], XDG_RUNTIME_DIR=str(runtime), GW2_GO=str(home / "go"), GW2_FLOW=flow)
    mode = flow.partition("-")[2] or "EveryUnit"
    if flow.startswith("replay-"):
        replay = home / "synthetic.gz"
        replay.write_bytes(recording(mode))
        env["GW2_REPLAY"] = str(replay)
    cmd = [*program, *display[0], "--audio-driver", "Dummy", "--disable-crash-handler",
           "--max-fps", "45", "--script", script, "--", "--broker-address=127.0.0.1:9",
           "--crash-report-address=127.0.0.1:9", "--logger-port=0", "--broadcast-port=0"]
    scene, events = trace(home, cmd, env, source)
    print(json.dumps(dict(flow=flow, library=library, scene=scene, events=events)), flush=True)
    result = inspect(scene, events, {"EveryUnit": 3, "OnlyMain": 1}[mode])
    print("SUMMARY", flow, library, json.dumps(result), flush=True)
    return result


def source(path):
    at = sites(path)
    print(path.name, digest(path), json.dumps(at), flush=True)
    return "const {library,at} = " + json.dumps(dict(library=path.name, at=at)) + ";\n" + JS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--static", action="store_true", help="only resolve hook sites, never launch Godot")
    action.add_argument("--check", action="store_true", help="observe and validate each side")
    parser.add_argument("--client", type=Path, required=True, help="imported unstripped optimized player")
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--xvfb", action="store_true", help="private software X11 renderer instead of headless")
    parser.add_argument("--expect-aligned", action="store_true", help="also fail on initial or first draw mismatch")
    args = parser.parse_args()
    require(digest(GODOT) == ENGINE, "expected Godot 4.7.2")
    if args.static:
        for path in (GAME / ORIGINAL, args.client / PLAYER):
            subprocess.run(["node", "--check", "-"], input=source(path), text=True, check=True)
        return
    with pair(args.client, snapshot_client=True) as (work, original, player):
        gd = work / "axis.gd"
        gd.write_text(SCENE)
        programs = [(original, work / ORIGINAL), (player, work / "client" / PLAYER)]
        programs = [(cmd, path.name, source(path)) for cmd, path in programs]
        with render(work, args.xvfb) as display:
            for i, flow in enumerate(args.case or CASES):
                a, b = [run(work / f"{i}-{name}", cmd, gd, flow, name, js, display)
                        for cmd, name, js in programs]
                require(a["init"] == 3 and a["driver"] == b["driver"], "unexpected original or driver", a, b)
                def comparable(v):
                    return [v["init"], v["first_write"]["mode"], v["assigned_before"],
                            v["first_visible"]["mode"], v["first_visible"]["lines"], v["last_visible_mode"]]
                print("COMPARE", flow, comparable(a), comparable(b), flush=True)
                if args.expect_aligned:
                    require(comparable(a) == comparable(b), "opening mismatch", a, b)


if __name__ == "__main__":
    main()
