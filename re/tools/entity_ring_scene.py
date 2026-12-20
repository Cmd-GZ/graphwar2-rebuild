#!/usr/bin/env python3
"""Compare real Godot ring draw order and manager borrows on Linux."""
import argparse
import gzip
import json
from pathlib import Path
import subprocess

from godot_pair import REPO_ROOT, isolated_home, pair
from replay_start_scene import REPLAY_READY, trace_selection, debug_layout

SCENE = REPLAY_READY + r'''
    button.emit_signal("pressed")
    for i in 16:
        await process_frame
    if not main.find_child("PlayScreen", true, false).is_visible_in_tree():
        quit(3)
        return
    print("RINGS")
    quit()
'''

LOOKUPS = dict(PlanePos=0x46ad30, Life=0x46c2c0, Turn=0x46b740,
               LocalPlayer=0x46c430, ComputerPlayer=0x46b460, Soldier=0x46a770,
               GameState=0x46be70, Color=0x46b5d0, Tick=0x46aa50, Team=0x46b8b0)
NATIVE = dict(frame=0x3a5760, draw=0x4b2890, size=0x8925f0, overview=0x4be6e0, turns=0x463340,
              transform=0x8ad940, tick=0x519530, position=0x3c62b0, alive=0x454950, turn=0x462b50,
              hash=0x47dec0, arc=0x8abca0, arrow=0x4b9a70)
SUFFIXES = dict(
    frame="GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::process",
    draw="EntityDrawer as godot_core::gen::classes::control::re_export::IControl>::draw",
    size="::control::re_export::Control>::get_size",
    overview="GraphwarDrawUtil>::get_team_overview",
    turns="GraphwarTurnManager>::get_current_turn_players",
    transform="CanvasItem>::draw_set_transform_full",
    tick="GraphwarTickHandler>::get_fractional_tick",
    position="GraphwarPlanePosManager>::get_position",
    alive="GraphwarLifeManager>::get_alive", turn="GraphwarTurnManager>::is_on_turn",
    owner="GraphwarSoldierManager>::get_soldier_owner", color="GraphwarColorManager>::get_color",
    arc="CanvasItem>::draw_arc_full", arrow="EntityDrawer>::draw_offset_triangle",
)

JS = r'''
const base = Process.getModuleByName(library).base;
const watch = (off, handlers) => Interceptor.attach(base.add(off), handlers);
let frame, backend, complete = 0;
function event(name, id) {
    const refs = {};
    for (const [label, rc] of Object.entries(frame.cells)) {
        const guard = rc.add(16).readS64().toNumber();
        if (guard !== 0) refs[label] = guard;
    }
    frame.events.push([name, id, refs]);
}
watch(at.frame, {
    onEnter(args) { backend = args[0].add(offset).readPointer(); }
});
watch(at.draw, {
    onEnter(args) {
        if (!backend || complete >= 3) return;
        frame = {tid:this.threadId, cells:{backend}, events:[]};
    },
    onLeave() {
        if (!frame) return;
        event("end",null);
        if (frame.events.some(e => e[0] === "alive")) {
            ++complete;
            send(frame.events);
        }
        frame = null;
    }
});
for (const [name,off] of Object.entries(get)) {
    watch(off, {
        onEnter(args) {
            if (!frame || frame.tid !== this.threadId) return;
            this.add = name;
            frame.cells.modules = args[0].sub(24);
            event("get:"+name,null);
        },
        onLeave(ret) {
            if (this.add) frame.cells[name] = ptr(ret.toString());
        }
    });
}
for (const [name,off] of Object.entries(at)) {
    if (name === "frame" || name === "draw") continue;
    watch(off, {onEnter(args) {
        if (!frame || frame.tid !== this.threadId) return;
        let id = null;
        if (name === "hash") {
            const ret = this.returnAddress.sub(base).toUInt32();
            if (ret === 0x4b3310 || ret === 0x4b33d9 || ret === 0x4b37b9) {
                event(ret === 0x4b33d9 ? "color" : "owner", args[1].readU32());
            }
            return;
        }
        if (name === "position") id = args[2].toUInt32();
        if (name === "alive" || name === "turn") id = args[1].toUInt32();
        if (name === "owner" || name === "color") id = args[1].toUInt32();
        event(name, id);
    }});
}
'''


def symbols(path, suffixes, lookups):
    names = subprocess.check_output(["nm", "-CS", "--defined-only", path], text=True).splitlines()

    def find(suffix):
        lines = [row.split()[0] for row in names if row.endswith(suffix)]
        assert len(lines) == 1, (suffix, lines)
        return int(lines[0], 16)

    sites = {key: find(suffix) for key, suffix in suffixes.items()}
    getters = {}
    for key in lookups:
        typ = "Graphwar" + key + ("Handler" if key == "Tick" else "Manager")
        values = [line for line in names if "GraphwarModuleContainer>::get_module::<" in line
                  and line.endswith("::" + typ + ">")]
        assert len(values) == 1, (key, values)
        getters[key] = int(values[0].split()[0], 16)
    return sites, getters


def scenario(mode):
    records = [
        {"GameNameInfo": {"game_name": "Rings"}},
        {"GameStateInfo": {"game_state": "Setup"}},
        {"NewConnection": {"connection_id": 42}},
        {"TurnModeInfo": {"turn_mode": mode}},
    ]
    for i, owner in enumerate((7, 11, 13, 17, 19)):
        sid = owner + 100
        team = "Team1" if i % 2 == 0 else "Team2"
        records.extend([
            {"PlayerInfo": {"connection_id": 42 if i < 2 else 43, "player_id": owner}},
            {"NameInfo": {"entity_id": owner, "name": "P%d" % owner}},
            {"TeamInfo": {"entity_id": owner, "team": team}},
            {"TeamInfo": {"entity_id": sid, "team": team}},
            {"SoldierInfo": {"soldier_id": sid, "player_id": owner}},
            {"ColorInfo": {"entity_id": owner, "color": {"r": 60, "g": 121, "b": 238}}},
            {"SkinGraphicsInfo": {"entity_id": sid, "graphics_str": "yellow"}},
            {"LifeInfo": {"entity_id": sid, "alive": owner != 17}},
            {"PosInfo": {"entity_id": sid, "pos_x": i * 3.0, "pos_y": 1.5, "radius": 0.5}},
        ])
        if owner == 11:
            records.append({"BotAdded": {"connection_id": 42, "player_id": owner, "level": 3}})
        if owner != 19:
            records.append({"TurnInfo": {"player_id": owner, "soldier_id": sid}})
    if mode == "SequentialTurns":
        records.append({"TurnInfo": {"player_id": 7, "soldier_id": 107}})
    records.append({"GameStateInfo": {"game_state": "ExecutingResults"}})
    return records


def recording(home, records):
    path = home / "rings.gz"
    with gzip.open(path, "wt", encoding="utf-8") as out:
        for i, event in enumerate(records):
            out.write(json.dumps(dict(event=event, tick=100+i), separators=(",", ":")) + "\n")
    return path


def run(home, program, script, mode, client=None):
    if client:
        library = "libgw2_rebuild.so"
        path = client / library
        offset = debug_layout(path)["backend"]
        at, get = symbols(path, SUFFIXES, LOOKUPS)
    else:
        library = "libgraphwarrust.so"
        offset, at, get = 0x1668, NATIVE, LOOKUPS
    info = dict(library=library, offset=offset, at=at, get=get)
    js = "const {library,offset,at,get} = " + json.dumps(info) + ";\n" + JS
    return trace(home, program, script, scenario(mode), js)


def trace(home, program, script, records, js):
    go = home / "go"
    env = isolated_home(home)
    env.update(GW2_GO=str(go), GW2_REPLAY=str(recording(home, records)))
    cmd = [*program, "--headless", "--disable-crash-handler", "--script", script,
           "--max-fps", "60", "--", "--broker-address=127.0.0.1:9",
           "--logger-port=0", "--crash-report-address=127.0.0.1:9"]
    messages, log, status = trace_selection(home, cmd, env, go, js)
    if status or "RINGS" not in log or "ERROR:" in log or "panicked at" in log:
        raise RuntimeError(f"{home.name} status={status} {log[-1150:]}")
    assert all(m["type"] == "send" for m in messages), [m for m in messages if m["type"] != "send"][:2]
    return [m["payload"] for m in messages]


def split(events, mode):
    # The position HashMap may iterate in a different order across processes.
    assert events[-1] == ["end", None, {}]
    prefix, chunks = [], {}
    group = prefix
    for e in events[:-1]:
        if e[0] == "position":
            assert e[1] not in chunks
            chunks[e[1]] = group = []
        group.append(e)
    managers = [key for key in LOOKUPS if key != "Team"]
    assert [name for name, _, _ in prefix] == [
        "size", "overview", "get:LocalPlayer", "get:ComputerPlayer", "get:Team", "get:Turn",
        "turns", "transform", *("get:" + key for key in managers), "tick",
    ], prefix
    refs = dict.fromkeys(["backend", *managers], 1)
    assert prefix[-1][2] == refs
    assert chunks.keys() == {107, 111, 113, 117, 119}
    for sid, chunk in chunks.items():
        expected = ["position", "alive", "turn"]
        active = sid != 119 if mode == "SimultaneousTurns" else sid == 107
        if not active:
            expected.append("turns")
        if sid != 117:
            expected.extend(["owner", "color"])
            if active:
                expected.extend(["arc"] * 3 + ["owner"])
                if sid == 107:
                    expected.extend(["arrow"] * 3)
        assert [e[0] for e in chunk] == expected, (mode, sid, chunk)
        for name, key, guards in chunk:
            assert guards == refs, (name, guards)
            if name in ("position", "alive", "turn", "owner", "color"):
                assert key == (sid - 100 if name == "color" else sid), (name, key)
    return prefix, chunks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client",
                        help="Godot project with an unstripped debug library")
    args = parser.parse_args()
    with pair(args.client) as (work, original, rebuild):
        script = work / "rings.gd"
        script.write_text(SCENE, encoding="utf-8")
        for mode in ("SimultaneousTurns", "SequentialTurns"):
            ref = run(work / ("original-" + mode), original, script, mode)
            got = run(work / ("debug-" + mode), rebuild, script, mode, args.client)
            assert len(ref) == len(got) == 3, (len(ref), len(got))
            for a, b in zip(ref, got):
                assert split(a, mode) == split(b, mode), (a, b)
            print(f"{mode}: 3 draws, 5 positions per draw, {sum(map(len, ref))} observations matched")


if __name__ == "__main__":
    main()
