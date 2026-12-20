#!/usr/bin/env python3
"""Exercise setup control registration and input handlers across the window."""
import argparse
import json
import re
import subprocess
from pathlib import Path

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair
from play_endgame_scene import run
from remote_output_scene import COMMON, ROOM_SETUP


SCENE = COMMON + r'''
var room_edits = []
var chat_edits = []
var popups = []
var boxes = []
var seen = []

func collect(branch):
    # An identically named Node2D must not shadow its typed child.
    room_edits.append(branch.find_children("RoomNameLineEdit", "LineEdit", true, false)[0])
    chat_edits.append(branch.find_children("ChatLineEdit", "LineEdit", true, false)[0])
    popups.append(branch.find_children("ChatPopUp", "Control", true, false)[0])
    boxes.append(branch.find_children("ChatBox", "RichTextLabel", true, false)[0])

func observe(tag):
    seen.append([tag, room_edits.map(func(edit): return edit.text),
                 chat_edits.map(func(edit): return edit.text),
                 popups.map(func(p): return p.visible),
                 boxes.map(func(box): return box.get_parsed_text())])

func outside():
    var panel = Control.new()
    panel.name = "Alternative"
    root.add_child(panel)
    for key in ["RoomNameLineEdit", "ChatLineEdit", "ChatPopUp", "ChatBox"]:
        var wrong = Node2D.new()
        wrong.name = key
        panel.add_child(wrong)
        var child
        if key == "ChatPopUp":
            child = Control.new()
            child.visible = false
        elif key == "ChatBox":
            child = RichTextLabel.new()
        else:
            child = LineEdit.new()
        child.name = key
        wrong.add_child(child)
    collect(panel)
    return panel

''' + ROOM_SETUP.replace("    root.add_child(main)", r'''
    var mode = OS.get_environment("GW2_EXTRA")
    var ctrl = main.find_child("GraphwarSetupControl", true, false)
    var orig_parent = ctrl.get_parent()
    collect(main)
    if mode == "rename":
        ctrl.name = "TestRoom"
    if mode == "before":
        outside()
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go + ".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        OS.delay_msec(5)
    root.add_child(main)
    if mode == "normal":
        chat_edits[0].text = "draft"
        chat_edits[0].emit_signal("text_submitted", "not sent")
        room_edits[0].emit_signal("text_changed", "offline")
        observe("offline")
    if mode == "after":
        root.move_child(outside(), 0)
    if mode == "reparent":
        var separate = Control.new()
        root.add_child(separate)
        ctrl.reparent(separate)
    if mode == "late-name":
        ctrl.name = "TestRoom"
''') + r'''
    send(peer, [{"PlayerInfo":{"player_id":7,"connection_id":32}},
                {"NameInfo":{"entity_id":7,"name":"七"}},
                {"ColorInfo":{"entity_id":7,"color":{"r":254,"g":123,"b":7}}},
                {"GameNameInfo":{"game_name":"Room-35"}},
                {"ChatMessage":{"entity_id":32,"message":"first"}}])
    await create_timer(0.2).timeout
    observe("received")
    ctrl.find_child("ChatButtonSetup", true, false).emit_signal("pressed")
    observe("toggle")
    for edit in chat_edits:
        edit.text = "draft"
        edit.emit_signal("text_submitted", "hello")
    observe("submit")
    for edit in room_edits:
        edit.text = "replace"
        edit.emit_signal("text_changed", "Room±")
    await create_timer(0.14).timeout
    observe("frame")
    for edit in room_edits: edit.text = "force"
    ctrl.call("force_title_update")
    observe("forced")
    # Restore scene ownership so the root is still mounted during cleanup.
    if mode == "reparent":
        ctrl.reparent(orig_parent)
    print("RESULT ", JSON.stringify(seen))
    peer.disconnect_from_host()
    server.stop()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP


TRACE = r'''
const base = Process.getModuleByName(library).base;
const watch = (site, obj) => Interceptor.attach(base.add(site), obj);
let active;
function record(op) {
    const readers = active.backend ? active.backend.add(16).readS64().toNumber() : 0;
    active.events.push([op, readers]);
}
for (const [name, site] of Object.entries(methods)) {
    watch(site, {
        onEnter() {
            this.outer = active;
            active = {name, tid:this.threadId, events:[], binds:0};
            if (name === 'chat' || name === 'name') {
                this.display = watch(calls.display, {onEnter(args) {
                    if (this.threadId !== active.tid) return;
                    if (original) {
                        const ret = this.returnAddress.sub(base).toInt32();
                        if (ret !== 0x4c294c && ret !== 0x4c461e) return;
                    } else if (!active.backend) return;
                    record('display');
                }});
            }
        },
        onLeave() {
            if (this.display) this.display.detach();
            if (active.backend && active.backend.add(16).readS64().toNumber() !== 0)
                throw Error('backend guard not released');
            send([name,active.events]);
            active = this.outer;
        }
    });
}

function inside(ctx) { return active && active.tid === ctx.threadId; }
if (original) {
    watch(calls.bind, {
        onEnter() { this.enabled = inside(this); },
        onLeave() {
            if (!this.enabled) return;
            active.backend = this.context.rdx.add(0x1668).readPointer();
            record(active.binds++ ? 'loader' : 'backend');
        }
    });
} else {
    watch(calls.backend, {
        onEnter() { this.enabled = inside(this); },
        onLeave(ret) {
            if (!this.enabled) return;
            active.backend = ptr(ret.toString());
            record('backend');
        }
    });
    watch(calls.loader, {onEnter() { if (inside(this)) record('loader'); }});
}
const index = original ? 3 : 2;
for (const [type, site] of Object.entries(lookup)) {
    watch(site, {onEnter(args) {
        if (!inside(this)) return;
        const length = args[index+1].toUInt32();
        if (length > 64) throw Error('invalid key length '+length);
        const key = args[index].readUtf8String(length);
        record(type+' '+key);
    }});
}
for (const name of ['parent','button','clear','send_chat','request_name']) {
    watch(calls[name], {onEnter() {
        if (inside(this)) record(name);
    }});
}
for (const [name, sites] of Object.entries(signals)) {
    for (const site of sites) {
        watch(site, {onEnter(args) {
            if (inside(this)) record(name+' '+args[1].readUtf8String(args[2].toUInt32()));
        }});
    }
}
'''


def source(client=None):
    library = "libgraphwarrust.so"
    methods = dict(ready=0x4cf670, name=0x4c27f0, chat=0x4c44b0, process=0x4d3180)
    calls = dict(bind=0x4095a0, parent=0x8ae770, button=0x4098f0, clear=0x8b8ae0,
                 send_chat=0x5172d0, request_name=0x5175b0, display=0x89d700)
    lookup = dict(GraphwarRootNode=0x3ab590, LineEdit=0x3ab490, Control=0x3ab190,
                  RichTextLabel=0x3ab790, GraphwarButton=0x3aaea0)
    signals = dict(connect=[0x3a0fb0], subscribe=[0x514b40])
    if client:
        library = 'libgw2_rebuild.so'
        rows = subprocess.check_output(["nm", "-C", "--defined-only", client / library], text=True).splitlines()

        def site(suffix, owner=""):
            hits = {int(r.split()[0], 16) for r in rows if owner in r and r.endswith(suffix)}
            assert len(hits) == 1, (suffix, hits)
            return hits.pop()

        def lifecycle(name):
            match, = [int(r.split()[0], 16) for r in rows if re.search(
                r"(?:GraphwarSetupControl as .*IControl|IControl for .*GraphwarSetupControl)>::"+name+"$", r)]
            return match

        ctrl = "GraphwarSetupControl>::"
        methods = dict(ready=lifecycle("ready"), process=lifecycle("process"),
                       name=site(ctrl+"on_text_change"), chat=site(ctrl+"on_chat_submitted"))
        calls = dict(backend=site("GraphwarRootNode>::get_graphwar_backend"),
                     loader=site("GraphwarRootNode>::get_texture_loader"),
                     parent=site("::Node>::get_parent"), button=site("GraphwarButton>::add_pressed_callback"),
                     clear=site("::LineEdit>::clear"), send_chat=site("GraphwarGameClient>::send_chat_message"),
                     request_name=site("GraphwarGameClient>::request_game_name_change"),
                     display=site("::GString as alloc::string::ToString>::to_string"))
        lookup = {t:site(f"::{t}>","GraphwarNodes>::get_node_by_name::<") for t in lookup}
        signals = dict(connect=[site("::Object>::connect::<&str>")],
                       subscribe=[int(r.split()[0], 16) for r in rows if "GraphwarSetupControl" in r
                                  and "GraphwarBackend>::subscribe_to_event::<" in r])
        assert len(signals["subscribe"]) == 2
    return "const {library,methods,calls,lookup,signals,original} = " + json.dumps(
        dict(library=library, methods=methods, calls=calls, lookup=lookup, signals=signals,
             original=client is None)) + ";\n" + TRACE


def check_trace(rows):
    root = [["GraphwarRootNode GraphwarRootNode", 0], ["backend", 0]]
    order = ["loader", "LineEdit RoomNameLineEdit", "connect text_changed", "connect visibility_changed"]
    for name in ("AxisMode", "FunctionMode", "TurnMode", "TurnTime", "Lock"):
        order.extend(["GraphwarButton " + name + "Button", "button"])
    order.extend(["GraphwarButton ChatButtonSetup", "GraphwarButton ChatButtonPlay", "button", "button",
                  "parent", "Control ChatPopUp", "parent", "RichTextLabel ChatBox",
                  "parent", "LineEdit ChatLineEdit", "connect text_submitted"])
    subscriptions = [["subscribe " + key, -1] for key in ("game_state_info_event", "chat_message_event")]
    expected = [
        ["ready", root + [[call, 0] for call in order] + subscriptions],
        ["chat", root + [["clear", -1]]],
        ["name", root + [["display", -1]]],
        ["chat", root + [["display", -1], ["send_chat", -1], ["clear", -1]]],
        ["name", root + [["display", -1], ["request_name", -1]]],
    ]
    frames = [row for row in rows if row[0] == "process"]
    assert frames
    for _, ops in frames:
        assert ops == root + [["loader", 1]], ops
    signals = [row for row in rows if row[0] != "process"]
    assert signals == expected, signals
    return signals + frames[:1]


def check_ui(mode, ui):
    stages = ["received", "toggle", "submit", "frame", "forced"]
    if mode == "normal":
        stages.insert(0, "offline")
    multiple = mode in ("before", "after")
    for tag, sample in zip(stages, ui, strict=True):
        if tag == "offline":
            assert sample == [tag, ["Graphwar Game"], [""], [False], [""]], sample
            continue
        primary = ["Room-35", "", tag != "received", "七: first\n"]
        handles = [primary]
        if multiple:
            untouched = "Graphwar Game" if mode == "before" else ""
            other = [{"frame": "replace", "forced": "force"}.get(tag, untouched),
                     "" if tag in ("received", "toggle") else "draft", False, ""]
            handles.insert(0 if mode == "before" else 1, other)
        expected = [tag] + [list(pair) for pair in zip(*handles)]
        assert sample == expected, (mode, sample, expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--ui-only", action="store_true", help="Use the stripped player binary.")
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        script = work / "setup_bindings.gd"
        script.write_text(SCENE)
        modes = ("normal", "rename", "before", "after", "reparent", "late-name")
        stages = 0
        for mode in modes:
            observations = []
            for side, program, client in (("a", original, None), ("b", rebuilt, rebuilt[-1])):
                traced = mode == "normal" and not args.ui_only
                ui, rows = run(work / (mode + side), program, script, [], mode,
                               js=source(client) if traced else None)
                check_ui(mode, ui)
                observations.append((ui, check_trace(rows) if traced else []))
            assert observations[0] == observations[1], mode
            ui, trace = observations[0]
            stages += len(ui)
            if trace:
                print(len(trace[0][1]), "registration calls,", sum(len(ops) for _, ops in trace[1:-1]),
                      "input calls, three root/backend/loader calls per frame")
        print(len(modes), "window layouts,", stages, "stages including offline input")


if __name__ == "__main__":
    main()
