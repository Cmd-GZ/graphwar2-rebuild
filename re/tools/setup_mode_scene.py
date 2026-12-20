#!/usr/bin/env python3
"""Compare mode and lock icons and direct title writes through the real room."""
import argparse
import json
import re
import subprocess
from pathlib import Path

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair
from play_endgame_scene import run
from remote_output_scene import COMMON, ROOM_SETUP
from replay_start_scene import debug_layout
from setup_mode_oracle import packets


SCENE = COMMON + r'''
var buttons := []
var edit
var seen := []

func note(tag):
    seen.append([tag, edit.text, edit.editable, buttons.map(func(b): return b.icon.resource_path)])

func flush():
    for i in 6:
        await process_frame

''' + ROOM_SETUP + r'''
    edit = main.find_child("RoomNameLineEdit", true, false)
    var ctrl = main.find_child("GraphwarSetupControl", true, false)
    for key in ["AxisModeButton","FunctionModeButton","TurnModeButton","TurnTimeButton","LockButton"]:
        buttons.append(setup.find_child(key, true, false))
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go+".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        await process_frame
    await flush()
    note("start")
    for step in JSON.parse_string(OS.get_environment("GW2_EXTRA")):
        send(peer, step[1])
        await flush()
        note(step[0])
    edit.text = "hold"
    await flush()
    note("remote")
    send(peer, [{"NewConnection":{"connection_id":77}},
                {"PlayerInfo":{"player_id":701,"connection_id":77}}])
    await flush()
    note("leader")
    edit.text = "draft"
    send(peer, [{"GameNameInfo":{"game_name":"room-七"}}])
    await flush()
    note("draft")
    ctrl.call("force_title_update")
    note("force")
    press("exit_game_setup")
    await flush()
    edit.text = "offline"
    ctrl.call("force_title_update")
    note("offline")
    print("RESULT ", JSON.stringify(seen))
    peer.disconnect_from_host()
    server.stop()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP

TRACE = r'''
const base = Process.getModuleByName(library).base;
const watch = (off, cb) => Interceptor.attach(base.add(off), cb);
let backend, loader, frame;
watch(tick, {onEnter(args) {
    backend = args[0].add(layout.backend).readPointer();
    loader = args[0].add(layout.texture_loader).readPointer();
}});
function event(name, ...values) {
    const refs = {};
    for (const [label, rc] of Object.entries(frame.cells)) {
        const count = rc.add(16).readS64().toNumber();
        if (count !== 0) refs[label] = count;
    }
    frame.log.push([name, refs, ...values]);
}
for (const [label, off] of Object.entries(methods)) {
    watch(off, {
        onEnter(args) {
            this.parent = frame;
            frame = {tid:this.threadId, cells:{backend, loader}, log:[]};
        },
        onLeave() {
            if (frame.cells.mode || label === 'force') send([label, frame.log]);
            frame = this.parent;
        }
    });
}
for (const [label, off] of Object.entries(managers)) {
    watch(off, {
        onEnter(args) {
            if (!frame || this.threadId !== frame.tid) return;
            frame.cells.modules = args[0].sub(24);
            this.observe = true;
            event(label);
        },
        onLeave(ret) {
            if (this.observe) frame.cells[label] = ptr(ret.toString());
        }
    });
}
for (const [name, off] of Object.entries(calls)) {
    watch(off, {onEnter(args) {
        if (!frame || frame.tid !== this.threadId) return;
        if (name === 'edit') event(name, args[1].toUInt32() & 1);
        else if (name === 'title') {
            const data = frame.cells.state.add(24 + layout.game_name);
            event(name, args[1].equals(data.add(8).readPointer()),
                  args[2].toUInt32() === data.add(16).readU64().toNumber());
        } else if (name.startsWith('key')) {
            const i = original ? args[0].sub(loader.add(0x38)).toInt32()/48 : Number(name[3]);
            if (!original && !args[1].equals(loader.add(24))) throw Error('wrong loader');
            event('key', i, args[original ? 1 : 2].readU8());
        } else if (name === 'clone' || name === 'write') {
            if (frame.cells.mode) event(name);
        } else event(name);
    }});
}
'''


def source(client=None):
    library = "libgraphwarrust.so"
    tick = 0x3a5760
    layout = dict(backend=0x1668, texture_loader=0x16a0, game_name=0)
    methods = dict(frame=0x4d3180, force=0x4c4850)
    managers = dict(mode=0x46abc0, turn=0x46b740, state=0x46be70)
    calls = dict(read=0x462c10, key0=0x47dc00, key1=0x47e020, key3=0x47dd60,
                 edit=0x8b8290, title=0x3ed260, clone=0x41ce80, write=0x3ec6f0)
    if client:
        library = "libgw2_rebuild.so"
        path = client / library
        layout = debug_layout(path, {
            "gw2_rebuild::graphwar_root_node::node_class::GraphwarRootNode": ("texture_loader", "backend"),
            "gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager": ("game_name",),
        })
        rows = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True).splitlines()

        def find(suffix, owner=""):
            hits = {int(r.split()[0], 16) for r in rows if owner in r and r.endswith(suffix)}
            assert len(hits) == 1, (suffix, hits)
            return hits.pop()

        tick, = [int(r.split()[0], 16) for r in rows
                 if re.search(r"(?:GraphwarRootNode as .*INode|INode for .*GraphwarRootNode)>::process$", r)]
        process, = [int(r.split()[0], 16) for r in rows
                    if re.search(r"(?:GraphwarSetupControl as .*IControl|IControl for .*GraphwarSetupControl)>::process$", r)]
        ctrl = "GraphwarSetupControl>::"
        methods = dict(frame=process, force=find(ctrl+"force_title_update"))
        managers = {k: find(f"::Graphwar{v}Manager>", "GraphwarModuleContainer>::get_module::<")
                    for k, v in (("mode", "Mode"), ("turn", "Turn"), ("state", "GameState"))}
        texture = "godot_core::gen::classes::texture_2d::re_export::Texture2D"
        calls = dict(read=find("GraphwarTurnManager>::get_turn_mode"),
                     edit=find("::LineEdit>::set_editable"), title=find("::LineEdit>::set_text::<&str>"),
                     clone=find(f"<godot_core::obj::raw_gd::RawGd<{texture}> as core::clone::Clone>::clone"),
                     write=find(f"::Button>::set_button_icon::<&godot_core::obj::gd::Gd<{texture}>>"))
        for i, key in enumerate(("axis", "function", "turn", "time")):
            calls[f"key{i}"] = find(f"TextureHandle>>::get_{key}_mode_texture")
    return "const {library,tick,layout,methods,managers,calls,original} = " + json.dumps(
        dict(library=library, tick=tick, layout=layout, methods=methods, managers=managers,
             calls=calls, original=client is None)) + ";\n" + TRACE


START = (3, 0, 0, 1, 0)
VALUES = [(0, 1, 0, 0, 1), (1, 1, 0, 0, 1), (1, 0, 0, 0, 1), (1, 0, 1, 0, 1),
          (1, 0, 1, 2, 1), (1, 0, 1, 2, 0), (2, 1, 0, 3, 1), (3, 0, 1, 4, 0),
          (1, 1, 0, 5, 1), (1, 1, 0, 5, 1), (3, 0, 1, 1, 0)]


def check_ui(rows):
    variants = [
        [f"axis_option_{n}" for n in range(4)], ["fx_option", "dx_dy_option"],
        ["turns_sequential", "turns_simultaneous"],
        ["turn_30s", "turn_1m", "turn_2m", "turn_3m", "turn_5m", "turn_inf"],
        ["unlock", "lock"],
    ]

    def icons(values):
        return [f"res://{names[v]}.svg" for names, v in zip(variants, values, strict=True)]

    last = icons(VALUES[-1])
    expected = [["start", "test", False, icons(START)]]
    expected.extend([str(i), str(i), False, icons(v)] for i, v in enumerate(VALUES))
    expected.extend([["remote", "10", False, last], ["leader", "10", True, last],
                     ["draft", "draft", True, last], ["force", "room-七", True, last],
                     ["offline", "offline", True, last]])
    for got, want in zip(rows, expected, strict=True):
        assert got == want, (got, want)


MODULE = dict(backend=1, modules=1)
LOADER = dict(backend=1, loader=1)
MODES = dict(LOADER, mode=1)
TITLE = [["state", MODULE], ["title", dict(backend=1, state=-1), True, True]]


def frame(before, after, leader):
    ops = [["mode", dict(LOADER, modules=1)], ["turn", dict(MODES, modules=1)]]
    for i in range(4):
        if i == 2:
            ops.append(["read", dict(MODES, turn=1)])
        if before[i] != after[i]:
            ops.extend([["key", MODES, i, after[i]], ["clone", MODES],
                        ["write", MODES], ["clone", MODES]])
    ops.append(["edit", dict(backend=1), int(leader)])
    if not leader:
        ops.extend(TITLE)
    ops.append(["state", dict(LOADER, modules=1)])
    if before[4] != after[4]:
        ops.extend([["clone", LOADER], ["write", LOADER], ["clone", LOADER]])
    return ["frame", ops]


def check_trace(rows):
    # Repeated idle frames have identical effects, but repeated writes are observable.
    member, leader = (frame(START, START, flag) for flag in (False, True))
    unique = []
    for row in rows:
        if row in (member, leader) and unique and row == unique[-1]:
            continue
        unique.append(row)
    expected = [member]
    for prev, new in zip([START] + VALUES[:-1], VALUES, strict=True):
        if prev != new:
            expected.extend([frame(prev, new, False), member])
    # Leaving hides the control and queues one refresh before our offline call.
    expected.extend([leader, ["force", TITLE], ["force", []], ["force", []]])
    assert len(unique) == len(expected), (len(unique), len(expected))
    for got, want in zip(unique, expected, strict=True):
        assert got == want, (got, want)
    return unique


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--ui-only", action="store_true", help="check a stripped client without hooks")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    args = parser.parse_args()
    data = json.dumps([[str(i), packets(v, str(i))] for i, v in enumerate(VALUES)])
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        script = work / "options.gd"
        script.write_text(SCENE)
        checked = []
        for side, prog, client in (("a", original, None), ("b", rebuilt, rebuilt[-1])):
            ui, rows = run(work / side, prog, script, [], data, js=None if args.ui_only else source(client))
            check_ui(ui)
            checked.append((ui, [] if args.ui_only else check_trace(rows)))
        assert checked[0] == checked[1]
        ui, trace = checked[0]
        print(len(ui), "stages including all five paths, editable state and forced title")
        if trace:
            print(len(trace), "updates,", sum(len(ops) for _, ops in trace),
                  "calls with borrow checks after coalescing identical idle frames")


if __name__ == "__main__":
    main()
