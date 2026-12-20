#!/usr/bin/env python3
"""Verify early and late life confirmations through the Linux clients' on-disk replays."""
from __future__ import annotations

import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import subprocess

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair
from id_lifetime_analysis import require
from remote_output_scene import COMMON, ROOM_SETUP


SCENE = COMMON + r'''
func stage(peer, label, events):
    send(peer, [{"GameNameInfo":{"game_name":label}}] + events)

''' + ROOM_SETUP + r'''
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go + ".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go): OS.delay_msec(5)
    var early := []
    for i in range(11, 21):
        early.append({"LifeInfo":{"entity_id":i, "alive":true}})
    for i in [11,12,13,15,16,16,17,18,19,20]:
        early.append({"LifeQueuedDeath":{"entity_id":i, "tick":1 if i == 17 else 90}})
    early.append({"LifeQueuedDeath":{"entity_id":20, "tick":156}})
    for i in [11,15,17]:
        early.append({"LifeInfo":{"entity_id":i, "alive":i == 15}})
    early.append({"EntityRemoved":{"entity_id":19}})
    stage(peer, "early", early)
    stage(peer, "queued", [])
    await create_timer(1.85).timeout
    stage(peer, "middle", [{"LifeInfo":{"entity_id":12,"alive":false}},
                           {"LifeInfo":{"entity_id":20,"alive":false}}])
    stage(peer, "waiting", [])
    await create_timer(1.25).timeout
    var late := []
    for i in [14,17,18,19,20]:
        late.append({"LifeInfo":{"entity_id":i, "alive":i == 18}})
    stage(peer, "late", late)
    stage(peer, "done", [{"GameStateInfo":{"game_state":"EndingGame"}}])
    for i in 90:
        await process_frame
        if main.find_child("EndGamePopUp", true, false).is_visible_in_tree():
            break
    print("RESULT ", JSON.stringify([peer.get_status()]))
    peer.disconnect_from_host()
    server.stop()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP


TRACE = r'''
const base = Process.getModuleByName(library).base;
const watch = (key, fn) => Interceptor.attach(base.add(sites[key]), fn);
let current;

function state(rc) {
    return rc ? [rc.readU64().toNumber(), rc.add(16).readS64().toNumber()] : null;
}

function note(name, ...args) {
    current.calls.push([name, state(current.life), state(current.tick), ...args]);
}

watch('remote', {
    onEnter(args) {
        if (current) throw Error('nested dispatch');
        current = {tid: this.threadId, tag: args[0].readU8(), calls: []};
    },
    onLeave() {
        if (current.life) {
            // Both modules still belong to the client after the temporary handles are gone.
            note('return');
            send([current.tag, current.calls]);
        }
        current = null;
    }
});
for (const stage of ['life', 'tick']) {
    watch(stage, {
        onEnter() { this.record = Boolean(current && current.tid === this.threadId); },
        onLeave(retval) {
            if (!this.record) return;
            current[stage] = ptr(retval.toString());
            note(stage);
        }
    });
}
for (const action of ['alive', 'queue']) {
    watch(action, {
        onEnter(args) {
            if (!current || current.tid !== this.threadId) return;
            if (!current.life || !current.life.add(24).equals(args[0])) throw Error('wrong life receiver');
            const value = action === 'queue' ? args[2].toUInt32() : args[2].toUInt32() & 255;
            note(action, args[1].toUInt32(), value);
        }
    });
}
'''


def source(client=None):
    library = "libgraphwarrust.so"
    sites = dict(remote=0x3E2830, life=0x46D6A0, tick=0x46D040, alive=0x454B40, queue=0x453DE0)
    if client is not None:
        library = "libgw2_rebuild.so"
        lines = subprocess.check_output(["nm", "-C", str(client / library)], text=True).splitlines()

        def site(suffix):
            found, = [int(s.split()[0], 16) for s in lines if
                      ' t <gw2_rebuild::' in s and s.endswith(suffix)]
            return found

        def module(kind):
            return site("GraphwarModuleContainer>::get_module_wk::<gw2_rebuild::" + kind + ">")

        sites = dict(remote=site("GraphwarRemoteEventHandler>::handle_server_remote_event"),
                     life=module("graphwar_life_manager::GraphwarLifeManager"),
                     tick=module("graphwar_tick_handler::GraphwarTickHandler"),
                     alive=site("GraphwarLifeManager>::set_alive"),
                     queue=site("GraphwarLifeManager>::set_queued_death"))
    return "const {library,sites} = " + json.dumps(dict(library=library, sites=sites)) + ";\n" + TRACE


def check_calls(calls):
    paths = Counter((tag, tuple(entry[0] for entry in steps)) for tag, steps in calls)
    require(paths == {(27, ("life", "tick", "alive", "return")): 15,
                      (27, ("life", "return")): 5,
                      (28, ("life", "queue", "return")): 11,
                      (30, ("life", "return")): 1}, f"unexpected dispatch paths {paths}")
    for i, (_, steps) in enumerate(calls):
        for name, life_ref, clock_ref, *_ in steps:
            last = name == "return"
            writing = name in ("alive", "queue")
            require(life_ref == [1 if last else 2, -1 if writing else 0],
                    f"dispatch {i}, {name}: life references {life_ref}")
            clock = None
            if name != "life" and len(steps) == 4:
                clock = [3 if last else 4, 0]
            require(clock_ref == clock, f"dispatch {i}, {name}: clock references {clock_ref}")


def life(i, alive=False):
    return {"LifeInfo": dict(entity_id=i, alive=alive)}


def expected():
    # A marker precedes every batch. The queued notifications themselves are not recorded.
    return [
        ("early", [life(i, True) for i in range(11, 21)] + [{"EntityRemoved": {"entity_id": 19}}]),
        ("queued", [life(i) for i in (11, 12, 13, 15, 16, 16, 18, 20)]),
        ("middle", [life(12)]),
        ("waiting", [life(20)]),
        ("late", [life(14), life(18, True), life(19), life(20)]),
        ("done", [{"GameStateInfo": {"game_state": "EndingGame"}}]),
    ]


def check(rows: list[dict]) -> list[int]:
    marks = [(i, row["tick"], row["event"]["GameNameInfo"]["game_name"]) for i, row in enumerate(rows)
             if "GameNameInfo" in row["event"]]
    require([name for _, _, name in marks] == ["test"] + [name for name, _ in expected()], "room markers")
    require([r["event"] for r in rows[:marks[1][0]]] ==
            [{"GameStateInfo": {"game_state": s}} for s in ("Connecting", "Setup")] +
            [{"GameNameInfo": {"game_name": "test"}}], "initial room events")
    require(all(a["tick"] <= b["tick"] for a, b in zip(rows, rows[1:])), "tick reversal")
    _, early, queued, middle, waiting, late, done = [t for _, t, _ in marks]
    require(1 < early <= queued < 90 < middle <= waiting < 156 < late <= done, f"wrong timing {marks}")
    for n, (name, events) in enumerate(expected(), start=1):
        end = marks[n + 1][0] if n + 1 < len(marks) else len(rows)
        observed = rows[marks[n][0] + 1:end]
        require([r["event"] for r in observed] == events, f"{name}: unexpected events {observed}")
        if name in ("queued", "waiting"):
            due = 90 if name == "queued" else 156
            require(all(r["tick"] == due for r in observed), f"{name}: wrong death tick")
    return [early, middle, late]


def main():
    from play_endgame_scene import run

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--trace", action="store_true", help="Check module ownership in a debug build")
    args = ap.parse_args()
    traces = []
    with pair(args.client, snapshot_client=True) as (work, original, rebuilt):
        script = work / "life.gd"
        script.write_text(SCENE)
        for name, program in (("original", original), ("rebuilt", rebuilt)):
            home = work / name
            js = source(None if name == "original" else rebuilt[-1]) if args.trace else None
            state, calls = run(home, program, script, [], js=js)
            if js:
                check_calls(calls)
                traces.append(calls)
            require(state == [2], f"{name}: lost connection")
            path, = (p for p in home.rglob("replays/*") if p.is_file())
            with gzip.open(path) as stream:
                rows = [json.loads(line) for line in stream]
            print(name, len(rows), "recorded events, markers", check(rows))
    if args.trace:
        require(traces[0] == traces[1], "different life dispatch order or arguments")
        print(len(traces[0]), "life lookups matched, including handle and borrow counts")


if __name__ == "__main__":
    main()
