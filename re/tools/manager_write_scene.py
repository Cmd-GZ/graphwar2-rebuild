#!/usr/bin/env python3
"""Observe clock references, data locks and queue borrows during room updates."""
import argparse
import gzip
import json
from pathlib import Path
import subprocess

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair
from id_lifetime_analysis import require
from remote_output_scene import COMMON, ROOM_SETUP


SCENE = COMMON + ROOM_SETUP + r'''    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go + ".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go): OS.delay_msec(5)
    if peer.put_data(OS.get_environment("GW2_ROOM").hex_decode()) != OK:
        quit(6)
        return
    for i in 120:
        await process_frame
        if main.find_child("EndGamePopUp", true, false).is_visible_in_tree():
            break
    print("RESULT ", JSON.stringify([peer.get_status()]))
    peer.disconnect_from_host()
    server.stop()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP


def packets():
    return [
        {"GameStateInfo": {"game_state": "WaitingForFunctions"}},
        {"SoldierInfo": {"soldier_id": 210, "player_id": 20}},
        {"TeamInfo": {"entity_id": 210, "team": "Team1"}},
        {"PosInfo": {"entity_id": 210, "pos_x": -3., "pos_y": -1., "radius": 0.35}},
        {"ClearObstacles": {}},
        {"AddObstacle": {"pos_x": 1., "pos_y": 2., "radius": 1.5}},
        {"DestroyObstacle": {"pos_x": 1., "pos_y": 2., "radius": 0.5}},
        {"QueueDestroyObstacle": {"pos_x": 1., "pos_y": 3., "radius": 0.5, "tick": 4000}},
        {"DestroyObstacle": {"pos_x": 1., "pos_y": 3., "radius": 0.5}},
        {"FunctionActive": {"owner_id": 210, "active_tick": 110}},
        {"FunctionInfo": {"owner_id": 210, "function": "x", "corrected_function": None}},
        {"FunctionInfo": {"owner_id": 210, "function": "x", "corrected_function": "x+2"}},
        {"FunctionActive": {"owner_id": 210, "active_tick": 100}},
        {"FunctionPoints": {"owner_id": 210, "start_x": -3., "start_y": -1., "end_x": 1.}},
        {"GameStateInfo": {"game_state": "EndingGame"}},
    ]


TRACE = r'''
const base = Process.getModuleByName(library).base;
const watch = (key, callbacks) => Interceptor.attach(base.add(sites[key]), callbacks);
let current;

function read(cell) {
    return cell ? [cell.readU64().toNumber(), cell.add(16).readS64().toNumber()] : null;
}
function sample(label) {
    const s = current;
    s.calls.push([label, read(s.manager), read(s.clock), s.data.add(16).readU32(), read(s.queue)[1]]);
}
for (const name of ['position', 'clear', 'add', 'destroy', 'queue', 'set', 'active', 'points']) {
    watch(name, {
        onEnter(args) {
            if (current) throw Error('nested write');
            const receiver = args[0];
            current = {tid: this.threadId, manager: receiver.readPointer(),
                       data: receiver.add(name === 'position' ? 16 : 24).readPointer(),
                       queue: receiver.add(8).readPointer(), calls: []};
            if (!current.manager.add(24).equals(receiver)) throw Error('wrong manager');
            sample(name);
        },
        onLeave() {
            sample('return');
            send(current.calls);
            current = null;
        }
    });
}
watch('tick', {
    onEnter() { this.record = Boolean(current && current.tid === this.threadId); },
    onLeave(ret) {
        if (!this.record) return;
        current.clock = ptr(ret.toString());
        sample('tick');
    }
});
watch('publish', {
    onEnter(args) {
        if (!current || current.tid !== this.threadId) return;
        if (!current.queue.add(24).equals(args[0])) throw Error('wrong queue');
        sample('event');
    }
});
'''


def source(client):
    library = "libgraphwarrust.so"
    sites = dict(position=0x3c64c0, clear=0x3f19a0, add=0x3f17a0, destroy=0x3f1b30, queue=0x3f20f0,
                 set=0x455e30, active=0x456b80, points=0x456810, tick=0x46d040, publish=0x3d3530)
    if client:
        library = "libgw2_rebuild.so"
        lines = subprocess.check_output(["nm", "-C", "--defined-only", client / library], text=True).splitlines()

        def site(*suffixes):
            addr, = [int(row.split()[0], 16) for row in lines if
                     " t <gw2_rebuild::" in row and row.endswith(suffixes)]
            return addr

        obstacles = "GraphwarObstacleManager>::"
        functions = "GraphwarFunctionManager>::"
        sites = dict(position=site("GraphwarPlanePosManager>::set_position"),
                     clear=site(obstacles + "clear_obstacles"), add=site(obstacles + "add_obstacle"),
                     destroy=site(obstacles + "destroy_obstacle"), queue=site(obstacles + "queue_destroy_obstacle"),
                     set=site(functions + "set_function"), active=site(functions + "set_function_active_tick"),
                     # The previous build also has a distinct Vec-only test entry.
                     points=site(functions + "set_function_points",
                                 functions + "set_function_points::<core::option::Option<alloc::vec::Vec<(f64, f64)>>>"),
                     tick=site("GraphwarModuleContainer>::get_module_wk::<gw2_rebuild::"
                               "graphwar_tick_handler::GraphwarTickHandler>"),
                     publish=site("GraphwarEventQueue>::add_event"))
    return f'const library = {json.dumps(library)}, sites = {json.dumps(sites)};\n' + TRACE


def check_trace(rows):
    names = ["position", "clear", "add", "destroy", "queue", "active", "set", "set", "active", "points"]
    require([calls[0][0] for calls in rows] == names, "unexpected write order")
    for i, (name, calls) in enumerate(zip(names, rows)):
        manager = [3 if name in ("clear", "add", "destroy", "queue") else 2, -1]
        wanted = [[name, manager, None, 0, 0]]
        clock = None
        if name == "set":
            clock = [4, 0]
            wanted.append(["tick", manager, clock, 0, 0])
        if i != 5:  # The first activation arrives before the function exists.
            locked = int(name in ("clear", "set", "active", "points"))
            wanted.append(["event", manager, clock, locked, -1])
        wanted.append(["return", manager, [3, 0] if clock else None, 0, 0])
        require(calls == wanted, f"{name}: expected {wanted}, observed {calls}")


def check_save(events):
    # The pending crater, its echo and the premature activation were not recorded.
    items = packets()
    emitted = [{"GameStateInfo": {"game_state": s}} for s in ("Connecting", "Setup")]
    emitted += [{"GameNameInfo": {"game_name": "test"}}, *items[:7], *items[10:]]
    emitted[-2]["FunctionPoints"]["end_x"] = 0.9974999999999663
    require(events == emitted, f"different recorded events: {events}")


def main():
    from play_endgame_scene import run

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--wire-only", action="store_true", help="Compare saves without reading rebuilt debug symbols")
    args = ap.parse_args()
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        script = work / "updates.gd"
        script.write_text(SCENE)
        for name, program in (("original", original), ("rebuilt", rebuilt)):
            home = work / name
            js = source(None) if name == "original" else (None if args.wire_only else source(rebuilt[-1]))
            status, calls = run(home, program, script, packets(), js=js)
            require(status == [2], f"{name}: lost connection")
            if js:
                check_trace(calls)
            path, = (p for p in home.rglob("replays/*") if p.is_file())
            with gzip.open(path) as stream:
                events = [json.loads(line)["event"] for line in stream]
            check_save(events)
            print(name, len(events), "events,", len(calls) if js else "untraced", "writes")


if __name__ == "__main__":
    main()
