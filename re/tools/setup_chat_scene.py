#!/usr/bin/env python3
"""Observe chat updates, popup closure and exit in an isolated two-sided room."""
import argparse
import json
import re
import subprocess
from pathlib import Path

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair
from play_endgame_scene import run
from remote_output_scene import COMMON, ROOM_SETUP
from replay_start_scene import debug_layout


SCENE = COMMON + r'''
var left
var right
var chat
var box
var seen := []

func note(stage):
    seen.append([stage, left.icon.resource_path, right.icon.resource_path,
                 chat.visible, box.get_parsed_text()])

func message(peer, body):
    send(peer, [{"ChatMessage":{"entity_id":32,"message":body}}])
    for i in 150:
        await process_frame
        if box.get_parsed_text().contains(body):
            break
    note(body)

''' + ROOM_SETUP + r'''
    left = main.find_child("ChatButtonSetup", true, false)
    right = main.find_child("ChatButtonPlay", true, false)
    chat = main.find_child("ChatPopUp", true, false)
    box = main.find_child("ChatBox", true, false)
    send(peer, [{"PlayerInfo":{"player_id":7,"connection_id":32}},
                {"NameInfo":{"entity_id":7,"name":"七"}},
                {"ColorInfo":{"entity_id":7,"color":{"r":254,"g":123,"b":7}}}])
    await create_timer(0.12).timeout
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go+".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        await process_frame
    for i in 3:
        await process_frame
    note("initial")
    await message(peer, "first")
    await message(peer, "second")
    left.emit_signal("pressed")
    note("open-setup")
    await message(peer, "third")
    right.emit_signal("pressed")
    note("close-play")
    right.emit_signal("pressed")
    note("open-play")
    chat.visible = false
    for i in 4:
        await process_frame
    note("outside")
    await message(peer, "fourth")
    press("exit_game_setup")
    for i in 8:
        await process_frame
    note("exit")
    print("RESULT ", JSON.stringify([setup.is_visible_in_tree(), seen]))
    peer.disconnect_from_host()
    server.stop()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP


REJOIN = COMMON + r'''
var seen := []
var initial : int
var chat
var screen

func observe(stage):
    var values = []
    for label in main.find_children("PlayerNameLabel", "Label", true, false):
        values.append([label.text, initial == label.get_instance_id()])
    seen.append([stage, screen.is_visible_in_tree(), is_instance_id_valid(initial),
                 values, chat.get_parsed_text()])

func settle(peer, events, stage):
    send(peer, events)
    await create_timer(0.14).timeout
    observe(stage)

''' + ROOM_SETUP + r'''
    chat = main.find_child("ChatBox", true, false)
    screen = setup
    var player = {"PlayerInfo":{"player_id":7,"connection_id":32}}
    var team = {"TeamInfo":{"entity_id":7,"team":"Team2"}}
    var color = {"ColorInfo":{"entity_id":7,"color":{"r":254,"g":123,"b":7}}}
    send(peer, [player, team, {"NameInfo":{"entity_id":7,"name":"七"}}, color,
                {"ChatMessage":{"entity_id":32,"message":"first"}}])
    await create_timer(0.17).timeout
    initial = main.find_child("PlayerNameLabel", true, false).get_instance_id()
    observe("in-room")
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go+".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        await process_frame
    press("exit_game_setup")
    for i in 8:
        await process_frame
    observe("exit")
    peer.disconnect_from_host()
    press("join_ip")
    await create_timer(0.1).timeout
    main.find_child("JoinIpIpLineEdit", true, false).text = "127.0.0.1:%d" % server.get_local_port()
    press("join_join_ip")
    while not server.is_connection_available():
        await process_frame
    peer = server.take_connection()
    peer.set_no_delay(true)
    await create_timer(0.12).timeout
    observe("connected")
    var mode = OS.get_environment("GW2_EXTRA")
    var state = {"GameStateInfo":{"game_state":"Setup"}}
    if mode == "other-team":
        team.TeamInfo.team = "Team1"
    if mode == "new-link":
        player.PlayerInfo.connection_id = 33
    if mode == "delay-player":
        await settle(peer, [state], "empty")
        await settle(peer, [player, team, color], "no-name")
    elif mode == "delay-team":
        await settle(peer, [state, player], "no-team")
        await settle(peer, [team, color], "no-name")
    elif mode == "hidden":
        await settle(peer, [player, team, color], "hidden")
        await settle(peer, [state], "no-name")
    else:
        await settle(peer, [player, team, color, state], "no-name")
    await settle(peer, [{"NameInfo":{"entity_id":7,"name":"B"}}], "name")
    await settle(peer, [{"ChatMessage":{"entity_id":player.PlayerInfo.connection_id,"message":"second"}}], "chat")
    print("RESULT ", JSON.stringify(seen))
    peer.disconnect_from_host()
    server.stop()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP


TRACE = r'''
const base = Process.getModuleByName(library).base;
let loader;
const watch = (site, cb) => Interceptor.attach(base.add(site), cb);
const readers = () => loader.add(16).readS64().toNumber();
watch(tick, {onEnter(args) {loader = args[0].add(offset).readPointer();}});
let active;
for (const [name, site] of Object.entries(methods)) {
    watch(site, {
        onEnter(args) {
            this.parent = active;
            active = {name, id: this.threadId, ops: []};
        },
        onLeave() {
            if (active.name !== 'frame' || active.ops.length)
                send([active.name, active.ops, readers()]);
            active = this.parent;
        }
    });
}
for (const [name, site] of Object.entries(calls)) {
    watch(site, {onEnter(args) {
        if (!active || active.id !== this.threadId || !loader) return;
        if (active.name === 'frame' && !['get', 'read'].includes(name)
            && !active.ops.some(r => r[0] === 'get')) return;
        const op = [name, readers()];
        if (name === 'get') {
            if (original && !args[0].equals(loader.add(0x248))) return;
            if (!original && !args[1].equals(loader.add(24))) throw Error('different loader');
            op.push(original ? args[1].readU8() : args[2].toUInt32() & 255);
        }
        if (name === 'visible') op.push(args[1].toUInt32() & 1);
        active.ops.push(op);
    }});
}
'''


def source(client=None):
    library = "libgraphwarrust.so"
    tick, offset = 0x3a5760, 0x16a0
    methods = dict(click=0x4d1f10, message=0x4d2600, clear=0x4c1ae0, frame=0x4d3180)
    calls = dict(get=0x47ea80, clone=0x41ce80, icon=0x3ec6f0, clear=0x8b2f10,
                 visible=0x8ab200, read=0x8aac90)
    if client:
        library = "libgw2_rebuild.so"
        path = client / library
        offset = debug_layout(path, {
            "gw2_rebuild::graphwar_root_node::node_class::GraphwarRootNode": ("texture_loader",)
        })["texture_loader"]
        rows = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True).splitlines()

        def site(suffix):
            hits = {int(r.split()[0], 16) for r in rows if r.endswith(suffix)}
            assert len(hits) == 1, (suffix, hits)
            return hits.pop()

        frames = [int(r.split()[0], 16) for r in rows
                  if re.search(r"(?:GraphwarRootNode as .*INode|INode for .*GraphwarRootNode)>::process$", r)]
        tick, = frames
        process, = [int(r.split()[0], 16) for r in rows
                    if re.search(r"(?:GraphwarSetupControl as .*IControl|IControl for .*GraphwarSetupControl)>::process$", r)]
        ctrl = "GraphwarSetupControl>::"

        def callback(index):
            (address,) = {
                int(r.split()[0], 16) for r in rows if "GraphwarSetupControl" in r
                and r.endswith(">::ready::{closure#" + str(index) + "}")
            }
            return address

        methods = dict(click=callback(5), message=callback(7),
                       clear=site(ctrl+"clear_state"), frame=process)
        texture = "godot_core::gen::classes::texture_2d::re_export::Texture2D"
        calls = dict(get=site("TextureHandle>>::get_chat_texture"),
                     clone=site(f"<godot_core::obj::raw_gd::RawGd<{texture}> as core::clone::Clone>::clone"),
                     icon=site(f"::Button>::set_button_icon::<&godot_core::obj::gd::Gd<{texture}>>"),
                     clear=site("::RichTextLabel>::clear"), visible=site("::CanvasItem>::set_visible"),
                     read=site("::CanvasItem>::is_visible"))
    return "const {library,tick,offset,methods,calls,original} = " + json.dumps(
        dict(library=library, tick=tick, offset=offset, methods=methods, calls=calls,
             original=not client)) + ";\n" + TRACE


def check_chat(result, traced):
    (visible, ui), trace = result
    assert not visible
    expected = [
        ("initial", 0, 0, False), ("first", 2, 2, False), ("second", 2, 2, False),
        ("open-setup", 1, 2, True), ("third", 1, 2, True), ("close-play", 1, 0, False),
        ("open-play", 1, 1, True), ("outside", 0, 0, False),
        ("fourth", 2, 2, False), ("exit", 0, 0, False),
    ]
    paths = [f"res://{p}.svg" for p in ("no_chat", "view_chat", "no_chat_new_chat")]
    text = ""
    for (stage, a, b, popup), sample in zip(expected, ui, strict=True):
        if stage in {"first", "second", "third", "fourth"}:
            text = f"七: {stage}\n" + text
        if stage == "exit":
            text = ""
        assert sample == [stage, paths[a], paths[b], popup, text], sample
    if not traced:
        assert not trace
        return []

    def icon(key):
        # One clone in the getter and another in the Godot argument conversion.
        return [["get", 1, key], ["clone", 1], ["icon", 1], ["clone", 1]]

    def click(key):
        return ["click", icon(key) + [["visible", 0, key]], 0]

    # The frame count varies with the renderer. Check every idle read before
    # comparing the discrete updates, including the one external popup close.
    events = []
    reads = 0
    for method, ops, after in trace:
        if method == "frame":
            assert ops[0] == ["read", 1] and after == 0, ops
            reads += 1
            if len(ops) == 1:
                continue
        events.append([method, ops, after])
    assert reads >= 5, reads
    unread = ["message", icon(2)*2, 0]
    silent = ["message", [], 0]
    assert events == [
        unread, silent, click(1), silent, click(0), click(1),
        ["frame", [["read", 1]] + icon(0)*2, 0], unread,
        ["clear", [["clear", 1]] + icon(0)*2 + [["visible", 1, 0]], 1],
    ], events
    return events


def check_rejoin(mode, rows):
    same = mode in {"same", "new-link", "hidden"}
    previous = "七: first\n"
    old = [["七", True]]
    want = [
        ["in-room", True, True, old, previous],
        ["exit", False, True, old, ""],
        ["connected", False, True, old, ""],
    ]
    if mode == "hidden":
        want.append(["hidden", False, True, old, ""])
    if mode in {"delay-team", "delay-player"}:
        want.append(["no-team" if mode == "delay-team" else "empty", True, False, [], ""])
    want.extend([
        ["no-name", True, same, old if same else [["", False]], ""],
        ["name", True, same, [["B", same]], ""],
        ["chat", True, same, [["B", same]], "B: second\n" + previous],
    ])
    assert rows == want, (mode, rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--ui-only", action="store_true", help="compare stripped builds without hooks")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        script = work / "chat.gd"
        script.write_text(SCENE)
        checked = []
        for name, prog, client in (("left", original, None), ("right", rebuilt, rebuilt[-1])):
            js = None if args.ui_only else source(client)
            result = run(work / name, prog, script, [], js=js)
            checked.append((result[0], check_chat(result, bool(js))))
        assert checked[0] == checked[1]
        changes = checked[0][1]
        print("10 chat stages,", len(changes), "traced callbacks/updates,",
              sum(len(ops) for _, ops, _ in changes), "calls after removing idle frames")
        script.write_text(REJOIN)
        count = 0
        for mode in ("same", "delay-player", "delay-team", "other-team", "new-link", "hidden"):
            left, _ = run(work / (mode+"-a"), original, script, [], mode)
            right, _ = run(work / (mode+"-b"), rebuilt, script, [], mode)
            check_rejoin(mode, left)
            assert left == right, (mode, left, right)
            count += len(left)
        print("6 rejoin sequences,", count, "matched stages including row identity and history")


if __name__ == "__main__":
    main()
