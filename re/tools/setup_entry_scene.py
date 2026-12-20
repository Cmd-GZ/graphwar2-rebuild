#!/usr/bin/env python3
"""Compare setup row lifetimes and the raw row requests on isolated loopback."""
import argparse
from itertools import groupby
import json
from pathlib import Path
import re
import subprocess

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair
from remote_output_scene import COMMON, ROOM_SETUP


SCENE = COMMON + r'''
var incoming := PackedByteArray()
var sent := []
var seen := []
var previous := 0
var initial := 0
const ACTIONS = ["ChangeTeam", "RemovePlayer", "AddSoldier", "RemoveSoldier"]

func drain(peer):
    peer.poll()
    if peer.get_available_bytes():
        incoming.append_array(peer.get_data(peer.get_available_bytes())[1])
    while incoming.size() >= 2:
        var size = incoming[0] * 256 + incoming[1]
        if incoming.size() < size + 2: return
        var text = incoming.slice(2, 2 + size).get_string_from_utf8()
        sent.append(text)
        incoming = incoming.slice(2 + size)

func step(peer, label, events, click):
    var room = main.find_child("RoomNameLineEdit", true, false)
    send(peer, events + [{"GameNameInfo":{"game_name":label}}])
    while room.text != label:
        await process_frame
    await process_frame
    await process_frame
    var rows := []
    for team in ["Team1", "Team2"]:
        var container = main.find_child(team + "Container", true, false)
        for child in container.get_children():
            var name_label = child.find_child("PlayerNameLabel", true, false)
            if name_label == null: continue
            var id = child.get_instance_id()
            if initial == 0: initial = id
            rows.append([team, name_label.text, id == previous, id == initial])
            previous = id
            if click:
                for action in ACTIONS:
                    var button = child.find_child(action + "Button", true, false)
                    button.emit_signal("pressed")
    seen.append([label, rows])
    drain(peer)

''' + ROOM_SETUP + r'''
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go + ".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go): OS.delay_msec(5)
    var player = {"PlayerInfo":{"player_id":7,"connection_id":32}}
    var name_info = {"NameInfo":{"entity_id":7,"name":"七"}}
    var a = {"TeamInfo":{"entity_id":7,"team":"Team1"}}
    var b = {"TeamInfo":{"entity_id":7,"team":"Team2"}}
    await step(peer, "empty", [], false)
    await step(peer, "waiting", [player, name_info], false)
    await step(peer, "first", [a], true)
    await step(peer, "same", [a], false)
    await step(peer, "switch", [b], true)
    await step(peer, "unassigned", [{"RemoveTeam":{"entity_id":7}}], false)
    await step(peer, "assign", [b], true)
    await step(peer, "left", [{"EntityRemoved":{"entity_id":7}}], false)
    await step(peer, "rejoin", [player, name_info, a], true)
    # A time-based read can stop between a periodic request's length and payload.
    var sync_request = '{"TickRequest":{}}'
    var ticks = sent.count(sync_request)
    for _frame in range(150):
        await process_frame
        drain(peer)
        if sent.count(sync_request) > ticks and sent[-1] == sync_request and incoming.is_empty():
            break
    print("RESULT ", JSON.stringify([seen, sent, incoming.size(), ticks]))
    peer.disconnect_from_host()
    server.stop()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP

TRACE = r'''
const base = Process.getModuleByName(library).base;
const watch = (rva, fn) => Interceptor.attach(base.add(rva), fn);
let backend, loader, active;
watch(calls.tick, {onEnter(args) {
    backend = args[0].add(layout.backend).readPointer();
    loader = args[0].add(layout.texture_loader).readPointer();
}});
watch(calls.process, {
    onEnter() {
        if (backend) active = {id:this.threadId, cells:{backend, loader}, events:[]};
    },
    onLeave() { active = null; }
});
function inside(ctx) { return active && active.id === ctx.threadId; }
function record(name, ...data) {
    const guards = {};
    for (const [key, rc] of Object.entries(active.cells)) {
        const n = rc.add(16).readS64().toNumber();
        if (n) guards[key] = n;
    }
    active.events.push([name, guards, ...data]);
}
watch(calls.leader, {onEnter() {
    if (inside(this)) {
        record('leader');
        send(active.events);
        active = null;
    }
}});
for (const mgr of ['players','teams']) {
    watch(calls[mgr], {
        onEnter(args) {
            if (!inside(this) || active.soldiers) return;
            active.cells.modules = args[0].sub(24);
            record(mgr);
            this.tracked = true;
        },
        onLeave(ret) {
            if (this.tracked) active.cells[mgr] = ptr(ret.toString());
        }
    });
}
watch(calls.soldiers, {
    onEnter() {
        if (!inside(this)) return;
        active.soldiers = true;
        active.entry = false;
        record('soldiers');
    },
    onLeave() {
        if (inside(this)) active.soldiers = false;
    }
});
watch(calls.name, {
    onEnter() {
        if (!inside(this)) return;
        active.name = true;
        record('name');
    },
    onLeave() {
        if (inside(this)) active.name = false;
    }
});
for (const key of ['query','free','entry','rank','root','button','child','write']) {
    watch(calls[key], {onEnter(args) {
        if (!inside(this)) return;
        if (key === 'entry') active.entry = true;
        if (key === 'query') {
            record(active.soldiers ? 'soldier_team' : key, args[1].toUInt32());
        } else if (key === 'root' || key === 'button' || key === 'child') {
            if (!active.entry) return;
            const idx = original ? 3 : 2;
            if (key === 'button') record(key);
            else record(key, args[idx].readUtf8String(args[idx+1].toUInt32()));
        } else if (key === 'write') {
            if (active.name) {
                const p = args[1];
                record(key,p.add(8).readPointer().readUtf8String(p.add(16).readU64().toNumber()));
            }
        } else record(key);
    }});
}
'''


def source(client=None):
    from replay_start_scene import ROOT_TYPE, debug_layout

    library = 'libgraphwarrust.so'
    layout = dict(backend=0x1668, texture_loader=0x16a0)
    calls = dict(tick=0x3a5760, process=0x4d3180, leader=0x4c2b90,
                 players=0x46a490, teams=0x46b8b0, query=0x3c2120, free=0x8aea80,
                 entry=0x4c4c20, root=0x3ab590, child=0x3ad570, button=0x4098f0,
                 soldiers=0x4c2ef0, name=0x4c1e40, write=0x3ec130, rank=0x4c2140)
    if client:
        library = "libgw2_rebuild.so"
        path = client / library
        layout = debug_layout(path, {
            ROOT_TYPE: ("backend", "texture_loader")
        })
        rows = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True).splitlines()

        def site(suffix, owner=""):
            hits = {int(r.split()[0], 16) for r in rows if r.endswith(suffix) and owner in r}
            assert len(hits) == 1, (suffix, hits)
            return hits.pop()

        def process_type(name, trait):
            suffix = rf"(?:{name} as .*{trait}|{trait} for .*{name})>::process$"
            addr, = [int(r.split()[0], 16) for r in rows if re.search(suffix, r)]
            return addr

        # The two retain closures have a named parent even when the outer
        # method is inlined into process on Linux. See macos_retain.tsv.
        ctrl = "GraphwarSetupControl>::"
        for i in range(2):
            site(ctrl + "remove_old_players::{closure#" + str(i) + "}>",
                 "hashbrown::map::HashMap<u32, godot_core::obj::gd::Gd<")
        manager = "GraphwarModuleContainer>::get_module::<"
        calls = dict(tick=process_type("GraphwarRootNode", "INode"),
                     process=process_type("GraphwarSetupControl", "IControl"),
                     players=site("::GraphwarPlayerManager>", manager),
                     teams=site("::GraphwarTeamManager>", manager),
                     leader=site(ctrl+"is_leader_local"), query=site("GraphwarTeamManager>::get_team"),
                     free=site("::Node>::queue_free"), entry=site(ctrl+"connect_entry_buttons"),
                     root=site("::GraphwarRootNode>", "GraphwarNodes>::get_node_by_name::<"),
                     child=site("::GraphwarButton>", "GraphwarNodes>::get_node_by_name_rec::<"),
                     button=site("::GraphwarButton>::add_pressed_callback"),
                     soldiers=site(ctrl+"update_soldiers"), name=site(ctrl+"update_name"),
                     write=site("::Label>::set_text::<&alloc::string::String>"), rank=site(ctrl+"update_rank"))
    return "const {library,calls,layout,original} = " + json.dumps(
        dict(library=library, calls=calls, layout=layout, original=client is None)) + ";\n" + TRACE


ACTIONS = ["ChangeTeam", "RemovePlayer", "AddSoldier", "RemoveSoldier"]


def check_requests(requests, pending, previous_ticks):
    tick = '{"TickRequest":{}}'
    hello = '{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}'
    four = ['{"' + action + 'Request":{"player_id":7}}' for action in ACTIONS]
    assert pending == 0 and requests.count(tick) > previous_ticks, (requests, pending, previous_ticks)
    assert requests[0] == hello and requests[-1] == tick, requests
    assert [s for s in requests if s != tick] == [hello] + four * 4, requests


def check_ui(ui):
    rows, requests, pending, previous_ticks = ui
    a, b = [["Team1", "七", False, False]], [["Team2", "七", False, False]]
    expected = [["empty", []], ["waiting", []], ["first", [["Team1", "七", False, True]]],
                ["same", [["Team1", "七", True, True]]], ["switch", b], ["unassigned", []],
                ["assign", b], ["left", []], ["rejoin", a]]
    assert rows == expected, rows
    check_requests(requests, pending, previous_ticks)


def check_trace(raw):
    # Drop only repeated idle frames, keeping the full order within each pass.
    frames = [f for f, _ in groupby(raw)]
    assert [len(f) for f in frames] == [5, 6, 120, 13, 111, 13, 9, 6, 108, 13, 6, 5, 120, 13]
    searches = []
    sweeps = []
    first = dict(backend=1, modules=1)
    second = dict(first, loader=1)
    for events in frames:
        names = [e[0] for e in events]
        i = names.index('players', 1)
        assert events[:2] == [['players', first], ['teams', dict(first, players=1)]]
        sweeps.append(names[2:i])
        for row in events[2:i]:
            assert row[1] == dict(backend=1, players=1, teams=1), row
        assert events[i:i+2] == [['players', second], ['teams', dict(second, players=1)]]
        assert events[-1] == ['leader', dict(backend=1)]
        for row in events[i+2:-1]:
            assert row[1] == dict(backend=1, players=1, teams=2 if row[0] == 'soldier_team' else 1,
                                  loader=1), row
        if 'entry' in names:
            j, k = names.index('entry'), names.index('soldiers')
            assert events[j+1][0] == 'root' and events[j+1][2] == 'GraphwarRootNode'
            groups = [(row[:1] + row[2:], len(list(group))) for row, group in groupby(events[j+2:k])]
            searches.append(groups)
        if 'name' in names:
            assert names[-6:] == ['soldiers', 'soldier_team', 'name', 'write', 'rank', 'leader']
            assert events[-3][2] == "七"
        assert all(row[2] == 7 for row in events if row[0] in ('query', 'soldier_team'))
    keep, drop = ['query', 'query'], ['query', 'free', 'query']
    assert sweeps == [[], [], [], keep, drop, keep, drop, [], [], keep, ['free'], [], [], keep]
    a, b = (46, 4, 10, 43), (3, 44, 38, 6)
    for actual, counts in zip(searches, (a, b, b, a), strict=True):
        expected = []
        for action, n in zip(ACTIONS, counts, strict=True):
            expected.extend([(['child', action + 'Button'], n), (['button'], 1)])
        assert actual == expected, actual
    return frames


def main():
    from play_endgame_scene import run

    if not __debug__:
        raise SystemExit("Enable assertion checks")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--ui-only", action="store_true", help="check rows and packets without hooks")
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        script = work / 'entry.gd'
        script.write_text(SCENE, encoding="utf-8")
        traces = []
        for side, program, client in (('o', original, None), ('r', rebuilt, rebuilt[-1])):
            js = None if args.ui_only else source(client)
            ui, raw = run(work / side, program, script, [], js=js)
            check_ui(ui)
            if js:
                traces.append(check_trace(raw))
        print("9 setup states, 4 distinct rows, 17 raw action/handshake frames and a complete tick request matched")
        if traces:
            for frame, (left, right) in enumerate(zip(*traces, strict=True)):
                for k, (a, b) in enumerate(zip(left, right, strict=True)):
                    assert a == b, (frame, k, a, b)
            print(f"{len(traces[0])} state transitions, {sum(map(len, traces[0]))} calls with guards matched")


if __name__ == "__main__":
    main()
