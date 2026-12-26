#!/usr/bin/env python3
"""Compare play panel construction and toggles before the first game."""
import argparse
import json
from pathlib import Path
import subprocess

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair, isolated_home
from remote_output_scene import COMMON
from replay_start_scene import debug_layout, trace_selection
from play_screen_scene import recording

SCENE = COMMON + r'''
func sibling(outer, key, target):
    var wrong = Node.new()
    wrong.name = key
    outer.add_child(wrong)
    target.name = key
    wrong.add_child(target)
    return target

func run():
    DirAccess.make_dir_recursive_absolute("user://replays")
    if DirAccess.copy_absolute(OS.get_environment("GW2_REPLAY"), "user://replays/1767225600") != OK:
        quit(5)
        return
    root.size = Vector2i(1920, 1160)
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    var play = main.find_child("PlayScreen", true, false)
    var label = play.find_child("ViewFunctionsLabel", true, false)
    var view = play.find_child("ViewFunctionButton", true, false)
    var names = play.find_child("ShowNames", true, false)
    var timer = play.find_child("TimerLabel", true, false)
    var pause = play.find_child("PlayPauseButton", true, false)
    var y = play.find_child("YButton", true, false)
    if OS.get_environment("GW2_OUTER") == "1":
        var outer = Node.new()
        root.add_child(outer)
        # Put a wrong type and then a valid match before the actual game.
        label = sibling(outer, label.name, RichTextLabel.new())
        timer = sibling(outer, timer.name, Label.new())
        view = sibling(outer, view.name, Button.new())
        names = sibling(outer, names.name, Button.new())
        pause = sibling(outer, pause.name, Button.new())
        y = sibling(outer, y.name, Button.new())
    y.disabled = true
    label.text = "Before ready"
    label.z_index = -1
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go+".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        await process_frame
    root.add_child(main)
    current_scene = main
    var results = []
    for cmd in ["", "toggle_view_functions", "toggle_names", "toggle_view_functions", "toggle_names"]:
        if cmd:
            press(cmd)
            for i in 2:
                await process_frame
        results.append([label.z_index, label.get_parsed_text(), view.icon.resource_path if view.icon else "",
                        names.icon.resource_path if names.icon else ""])
    for i in 8:
        await process_frame
    press("replay")
    var box = main.find_child("ReplaysContainer", true, false)
    while box.get_child_count() == 0:
        await process_frame
    for i in 3:
        await process_frame
    var button = box.get_child(0).find_child("PlayReplayButton", true, false)
    button.emit_signal("pressed")
    for i in 6:
        await process_frame
    press("⏭")
    for i in 3:
        await process_frame
    results.append([timer.text, pause.icon.resource_path if pause.icon else "", y.disabled])
    press("⏭")
    for i in 3:
        await process_frame
    results.append([timer.text, pause.icon.resource_path if pause.icon else "", y.disabled])
    print("START ", JSON.stringify(results))
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP

SITES = dict(mount=0x3dc7f0, view=0x3dc630, names=0x3dc470, subscribe=[0x514b40],
             set_icon=0x3ec6f0, clear=0x8b2f10,
             keys={"view": (0x47e020, 0x88), "names": (0x47ef40, 0x89)}, arg=1)

JS = r'''
const base = Process.getModuleByName(library).base;
const watch = (off, handlers) => Interceptor.attach(base.add(off), handlers);
let panel, loader, applying, mounting;
const guard = rc => rc.add(16).readS64().toNumber();
function emit(name, backend) {
    send([name, panel.add(8).readU64().toNumber(), guard(panel), guard(loader), backend ? guard(backend) : 0]);
}
watch(at.mount, {
    onEnter() { mounting = this.threadId; },
    onLeave() { mounting = null; }
});
for (const k of ["view","names"]) {
    watch(at[k],{
        onEnter(args) {
            applying = this.threadId;
            panel = args[0].sub(24);
            loader = args[0].add(16).readPointer();
            emit(k);
        },
        onLeave() { applying = null; }
    });
}
// Observe the original inline hash lookup or the debug build's typed getter.
for (const [name, [pc, field]] of Object.entries(at.keys)) watch(pc, {onEnter(args) {
    if (applying !== this.threadId) return;
    const key = args[at.arg];
    send(["key", name, key.equals(panel.add(24+field)), key.readU8(), guard(loader)]);
}});
watch(at.set_icon,{onEnter(){
    if (applying === this.threadId) emit("icon");
}});
watch(at.clear,{onEnter(){
    if (mounting === this.threadId) emit("clear");
}});
for (const off of at.subscribe) watch(off,{onEnter(args){
    if (mounting === this.threadId) emit("subscribe",args[0].sub(24));
}});
'''


def debug(library):
    rows = subprocess.check_output(["nm", "-anC", library], text=True).splitlines()

    def find(text):
        hits = [line for line in rows if line.endswith(text)]
        assert len(hits) == 1, (text, hits[:2])
        return int(hits[0].split()[0], 16)

    layout = debug_layout(library, {
        "gw2_rebuild::graphwar_play_screen_control::GraphwarPlayScreenControl":
            ("view_functions", "show_names"),
    })
    at = dict(mount=find("GraphwarPlayScreenControl>::new"),
              view=find("GraphwarPlayScreenControl>::update_view_function_button_texture"),
              names=find("GraphwarPlayScreenControl>::update_names_button_texture"),
              subscribe=[int(s.split()[0], 16) for s in rows if "GraphwarBackend>::subscribe_to_event::" in s
                         and "GraphwarPlayScreenControl>" in s and " t <gw2_rebuild::graphwar_backend" in s],
              keys={"view": (find("::GraphwarTextureLoader>::get_view_function_texture"), layout["view_functions"]),
                    "names": (find("::GraphwarTextureLoader>::get_names_button_texture"), layout["show_names"])},
              arg=2, clear=find("::RichTextLabel>::clear"),
              set_icon=find("::Button>::set_button_icon::<&godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>>"))
    assert len(at["subscribe"]) == 2, at
    return at


def run(home, program, script, outer, ui_only, client=None):
    env = isolated_home(home)
    go = home / "go"
    env.update(GW2_GO=str(go), GW2_OUTER=str(outer), GW2_REPLAY=str(recording(home)))
    js = None
    if not ui_only:
        library = "libgw2_rebuild.so" if client else "libgraphwarrust.so"
        at = debug(client / library) if client else SITES
        js = "const {library,at} = " + json.dumps(dict(library=library, at=at)) + ";\n" + JS
    cmd = [*program, "--headless", "--disable-crash-handler", "--script", script,
           "--max-fps", "60", "--", "--broker-address=127.0.0.1:9",
           "--logger-port=0", "--crash-report-address=127.0.0.1:9"]
    messages, log, status = trace_selection(home, cmd, env, go, js)
    if status or "ERROR:" in log or "panicked at" in log or "START " not in log or "DONE" not in log:
        raise RuntimeError(f"{home.name} status={status} {log[-1300:]}")
    obs, = [json.loads(line[6:]) for line in log.splitlines() if line.startswith("START ")]
    assert all(m["type"] == "send" for m in messages), [m for m in messages if m["type"] != "send"][:2]
    return obs, [m["payload"] for m in messages]


def compare(ref, got, ui_only):
    expected, trace = ref
    actual, calls = got
    assert len(expected) == len(actual) == 7
    views = ["view_recent_functions", "view_all_functions"]
    names = ["hide_names", "view_names"]
    for i, (v, n) in enumerate([(0, 1), (1, 1), (1, 0), (0, 0), (0, 1)]):
        assert expected[i] == [10, "Before ready", f"res://{views[v]}.svg", f"res://{names[n]}.svg"]
        assert actual[i] == expected[i], (i, actual[i], expected[i])
    assert expected[5:] == actual[5:] == [
        ["00:59", "res://play_option.svg", False], ["     ", "res://play_option.svg", True]
    ]
    print("5 initialization and toggle checks, 2 playback states matched")
    if ui_only:
        return
    events = []
    for weak, view, names in ((2, 0, 1), (4, 1, 0), (4, 0, 1)):
        for name, value in (("view", view), ("names", names)):
            events.extend([[name, weak, -1, 0, 0], ["key", name, True, value, 1], ["icon", weak, -1, 1, 0]])
        if weak == 2:
            events.extend([["subscribe", 3, 0, 0, -1], ["subscribe", 4, 0, 0, -1]])
    assert trace == events, trace
    assert calls == trace, calls
    print(f"{len(trace)} calls matched with panel, loader and backend guards")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--ui-only", action="store_true", help="skip instrumentation for a stripped build")
    args = parser.parse_args()
    with pair(args.client) as (work, original, rebuild):
        script = work / "mount.gd"
        script.write_text(SCENE, encoding="utf-8")
        for outer in (0, 1):
            print("Sibling controls" if outer else "Standard hierarchy")
            ref = run(work / f"original{outer}", original, script, outer, args.ui_only)
            got = run(work / f"rebuild{outer}", rebuild, script, outer, args.ui_only, args.client)
            compare(ref, got, args.ui_only)


if __name__ == "__main__":
    main()
