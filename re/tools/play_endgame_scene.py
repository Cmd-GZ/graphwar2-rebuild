#!/usr/bin/env python3
"""Observe end-game labels and all ten layered icons in local rooms."""
import argparse
import json
import subprocess
from pathlib import Path

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, isolated_home, pair
from play_endgame_oracle import MANAGERS
from remote_output_scene import COMMON, ROOM_SETUP
from replay_start_scene import trace_selection


# Keep the real room handshake. Send subsequent packets as bytes, since the
# Godot JSON reader otherwise turns integer protocol fields into floats.
SCENE = COMMON + r'''
var popup
var seed
var outside
var original_fields
var on_show = []

func fields(parent):
    var items = []
    for name in ["TeamVictoryLabel", "SelfVictoryLabel"]:
        items.append(parent.find_child(name, true, false))
    for i in range(1, 11):
        var slot = parent.find_child("VictoryPlayerContainer%d" % i, true, false)
        var group = [slot]
        for key in ["SkinIcon", "FaceIcon", "HatIcon"]:
            group.append(slot.find_child(key, true, false))
        items.append(group)
    return items

func branch(parent):
    outside = Node.new()
    parent.add_child(outside)
    parent.move_child(outside, 0)
    for key in ["TeamVictoryLabel", "SelfVictoryLabel"]:
        var wrong = Control.new()
        wrong.name = key
        outside.add_child(wrong)
        var label = Label.new()
        label.name = key
        wrong.add_child(label)
    for i in range(1, 11):
        var wrong = Node2D.new()
        wrong.name = "VictoryPlayerContainer%d" % i
        outside.add_child(wrong)
        var slot = Control.new()
        slot.name = wrong.name
        wrong.add_child(slot)
        for key in ["SkinIcon", "FaceIcon", "HatIcon"]:
            var wrap = Node2D.new()
            wrap.name = key
            slot.add_child(wrap)
            var icon = TextureRect.new()
            icon.name = key
            wrap.add_child(icon)

func external_fields():
    var items = []
    for name in ["TeamVictoryLabel", "SelfVictoryLabel"]:
        items.append(outside.get_node(name).get_child(0))
    for i in range(1, 11):
        var slot = outside.get_node("VictoryPlayerContainer%d" % i).get_child(0)
        var group = [slot]
        for key in ["SkinIcon", "FaceIcon", "HatIcon"]:
            group.append(slot.get_node(key).get_child(0))
        items.append(group)
    return items

func prefill(items):
    items[0].text = "old team"
    items[1].text = "old self"
    for i in range(2, 12):
        items[i][0].visible = true
        for j in range(1, 4):
            items[i][j].texture = seed

func read_slots(items):
    var result = [items[0].text, items[1].text]
    for i in range(2, 12):
        var entry = [items[i][0].visible]
        for j in range(1, 4):
            var tex = items[i][j].texture
            if tex == seed:
                entry.append("old")
            else:
                entry.append(tex.resource_path if tex else "")
        result.append(entry)
    return result

func observe():
    var result = [read_slots(original_fields)]
    if outside:
        result.append(read_slots(external_fields()))
    return result

func shown():
    if popup.is_visible_in_tree():
        on_show.append(observe())
''' + ROOM_SETUP + r'''
    popup = main.find_child("EndGamePopUp", true, false)
    seed = main.find_child("PlayPauseButton", true, false).icon
    if not seed:
        push_error("no seed texture")
        quit(7)
        return
    original_fields = fields(popup)
    prefill(original_fields)
    match OS.get_environment("GW2_EXTRA"):
        "outer": branch(root)
        "inside": branch(main)
        "nested": branch(popup)
    if outside:
        prefill(external_fields())
    popup.visibility_changed.connect(shown)
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go+".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        await process_frame
    if peer.put_data(OS.get_environment("GW2_ROOM").hex_decode()) != OK:
        quit(6)
        return
    for i in 240:
        await process_frame
        if popup.visible:
            break
    print("RESULT ", JSON.stringify([popup.is_visible_in_tree(), on_show, observe()]))
    peer.disconnect_from_host()
    server.stop()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP


def run(home, program, script, events, extra="", js=None):
    go = home / "go"
    packets = [json.dumps(e, separators=(",", ":")).encode() for e in events]
    frames = b"".join(len(p).to_bytes(2, "big") + p for p in packets)
    env = dict(isolated_home(home), GW2_GO=str(go), GW2_ROOM=frames.hex(),
               GW2_EXTRA=extra)
    cmd = [*program, "--headless", "--disable-crash-handler", "--script", script,
           "--max-fps", "60", "--", "--broker-address=127.0.0.1:9",
           "--logger-port=0", "--crash-report-address=127.0.0.1:9"]
    msgs, log, status = trace_selection(home, cmd, env, go, js)
    if status or "ERROR:" in log or "panicked at" in log or "RESULT " not in log or "DONE" not in log:
        raise RuntimeError(f"{home.name} status={status} {log[-1500:]}")
    obs, = [json.loads(line[7:]) for line in log.splitlines() if line.startswith("RESULT ")]
    assert all(m["type"] == "send" for m in msgs), [m for m in msgs if m["type"] != "send"][:2]
    return obs, [m["payload"] for m in msgs]


TRACE = r'''
const base = Process.getModuleByName(library).base;
const watch = (off, callbacks) => Interceptor.attach(base.add(off), callbacks);
let current;

function note(name) {
    const guards = {};
    for (const [owner, rc] of Object.entries(current.cells)) {
        const count = rc.add(16).readS64().toNumber();
        if (count !== 0) guards[owner] = count;
    }
    current.events.push([name, guards]);
}

watch(sites.update, {
    onEnter(args) {
        current = {tid:this.threadId, events:[], cells:{
            play:args[0].sub(24), backend:args[1].sub(0x1f8),
            loader:args[0].add(16).readPointer(), modules:args[1].add(64).readPointer()
        }};
        note('update');
    },
    onLeave() {
        note('end');
        send(current.events);
        current = null;
    }
});
for (const [name,off] of Object.entries(managers)) {
    watch(off, {
        onEnter() {
            if (!current || current.tid !== this.threadId) return;
            this.record = true;
            note('get:' + name);
        },
        onLeave(ret) {
            if (this.record) current.cells[name] = ptr(ret.toString());
        }
    });
}
for (const [name,off] of Object.entries(sites)) {
    if (name === "update") continue;
    watch(off, {
        onEnter(args) {
            if (!current || current.tid !== this.threadId) return;
            let action = name;
            if (name === "visible") action += ":" + (args[1].toInt32() & 1);
            if (name === "control" && library === "libgraphwarrust.so") {
                const pc = this.returnAddress.sub(base).toUInt32();
                if (pc >= 0x3acb00 && pc < 0x3ad000) return;
            }
            if (name === "label" && library === "libgraphwarrust.so") {
                const pc = this.returnAddress.sub(base).toUInt32();
                if (pc >= 0x3ac770 && pc < 0x3acb00) return;
            }
            if (name === "icon") action += ":" + args[1].toUInt32() + ":" + args[2].toUInt32();
            if (name === "team") action += ":" + args[1].toUInt32();
            note(action);
        }
    });
}
'''


def trace_source(client=None):
    library = "libgraphwarrust.so"
    sites = dict(update=0x3da130, icon=0x3db3e0, tie=0x3d9000, text=0x3ec410,
                 label=0x3ac770, control=0x3acb00, visible=0x8ab200,
                 apply=0x3a01a0, clone=0x41ce80, team=0x3c2120, positions=0x3c66a0)
    managers = MANAGERS
    if client:
        library = "libgw2_rebuild.so"
        rows = subprocess.check_output(
            ["nm", "-C", "--defined-only", client / library], text=True).splitlines()

        def unique(suffix, owner=""):
            hits = {int(line.split()[0], 16) for line in rows
                    if owner in line and line.endswith(suffix)}
            assert len(hits) == 1, (suffix, owner, hits)
            return hits.pop()

        child = "GraphwarNodes>::get_child_node_by_name::<"
        sites = dict(
            update=unique("GraphwarPlayScreenControl>::update_end_game_pop_up"),
            icon=unique("GraphwarPlayScreenControl>::add_player_victory_icon"),
            tie=unique("GraphwarPlayScreenControl>::add_tie_icon"),
            text=unique("::Label>::set_text::<&str>"),
            label=unique("::Label>", child),
            control=unique("::Control>", child),
            visible=unique("::CanvasItem>::set_visible"),
            apply=unique("::Object>::call::<&str>"),
            clone=unique("<godot_core::obj::raw_gd::RawGd<godot_core::gen::classes::"
                         "texture_2d::re_export::Texture2D> as core::clone::Clone>::clone"),
            team=unique("GraphwarTeamManager>::get_team"),
            positions=unique("GraphwarPlanePosManager>::get_all_positions"),
        )
        managers = {k: unique("::Graphwar" + k + "Manager>",
                              "GraphwarModuleContainer>::get_module::<") for k in MANAGERS}
    return "const {library,sites,managers} = " + json.dumps(
        dict(library=library, sites=sites, managers=managers)) + ";\n" + TRACE


def player(pid, team, look):
    yield {"PlayerInfo": dict(player_id=pid, connection_id=pid+50)}
    yield {"NameInfo": dict(entity_id=pid, name=f"P{pid}")}
    if team:
        yield {"TeamInfo": dict(entity_id=pid, team=team)}
    for kind, name in zip(("Skin", "Face", "Hat"), look, strict=True):
        if name is not None:
            yield {kind+"GraphicsInfo": dict(entity_id=pid, graphics_str=name)}


TEN_SKINS = ["blue", "gray", "pink", "purple", "red", "green", "yellow", "brown", "arrow", "calico"]


def cases():
    full = ["yellow", "regular_eyes", "soldier_helmet"]
    second = ["green", "no_face", "no_hat"]
    team1 = "Team 1 Victory!"
    team2 = "Team 2 Victory!"
    tie = "Tie!"
    alive = [{"TeamInfo": dict(entity_id=11, team="Team1")},
             {"LifeInfo": dict(entity_id=11, alive=True)}]
    pos = [{"TeamInfo": dict(entity_id=21, team="Team2")},
           {"PosInfo": dict(entity_id=21, pos_x=1.0, pos_y=2.0, radius=0.5)},
           {"SkinGraphicsInfo": dict(entity_id=21, graphics_str="target")}]
    human = list(player(10, "Team1", full))
    yield "winner", human + alive, team1, [full]
    raw = ["skins/yellow", " regular_eyes", "hats/soldier_helmet"]
    yield "raw", [*player(10, "Team1", raw), *alive], team1, [["", "", ""]]
    partial = [None, "regular_eyes", "bad_hat"]
    yield "partial", [*player(10, "Team1", partial), *alive], team1, [["", "regular_eyes", ""]]
    owner = [*player(10, "Team1", [None]*3),
             {"SoldierInfo": dict(soldier_id=11, player_id=10)},
             {"SkinGraphicsInfo": dict(entity_id=11, graphics_str="green")},
             {"PosInfo": dict(entity_id=11, pos_x=0.0, pos_y=1.0, radius=0.25)}, *alive]
    yield "owner", owner, team1, [["", "", ""]]
    yield "pair", [*human, *player(20, "Team1", second), *alive], team1, [full, second]
    ten = [row for pid, skin in enumerate(TEN_SKINS, 30)
           for row in player(pid, "Team1", [skin, "regular_eyes", "soldier_helmet"])]
    yield "ten", ten + alive, team1, [[skin, *full[1:]] for skin in TEN_SKINS]
    yield "fallback", [*human, *pos, {"LifeInfo": dict(entity_id=21, alive=True)}], team2, [["target", "", ""]]
    yield "tie", human, tie, [["empty_set", "", ""]]
    yield "tie-pos", pos, tie, [["empty_set", "", ""]]
    yield "no-team", list(player(10, None, full)), tie, []
    yield "no-roster", alive, team1, []
    for key in ("outer", "inside", "nested"):
        yield key, human + alive, team1, [full]


def finish(events):
    return events + [{"GameStateInfo": dict(game_state=s)} for s in ("WaitingForFunctions", "EndingGame")]


def check_ui(key, ui, title, winners):
    visible, shown, current = ui
    assert visible and shown == [current], (key, ui)
    assert len(current) == (2 if key in ("outer", "inside", "nested") else 1)
    actual = current[0 if key == "outer" else -1]
    if len(current) == 2:
        untouched = current[1 if key == "outer" else 0]
        assert untouched == ["old team", "old self"] + [[True, "old", "old", "old"]]*10, (key, untouched)
    assert actual[:2] == [title, "YOU DID NOT WIN" if title == "Tie!" else ""], (key, actual)
    assert len(actual) == 12
    looks = []
    for i, (active, *names) in enumerate(actual[2:]):
        assert active == (i < len(winners)), (key, i, actual)
        if active:
            stems = [Path(name).stem for name in names]
            paths = [f"res://{folder}/{stem}.svg" if stem else ""
                     for stem, folder in zip(stems, ("skins", "faces", "hats"), strict=True)]
            if stems[0] == "empty_set":
                paths[0] = "res://empty_set.svg"
            assert names == paths, (key, names, paths)
            looks.append(stems)
        else:
            assert names == ["", "", ""], (key, i, names)
    assert sorted(looks) == sorted(winners), (key, looks, winners)
    return looks


def checked_trace(key, msgs, looks):
    events, = msgs
    guards = {"play": -1, "backend": -1}
    assert events[0] == ["update", guards] and events[-1] == ["end", guards], (key, events[:2])
    names = [event[0] for event in events]
    assert names[1:3] == ["label", "label"]
    assert names[10:90] == (["control"]*4 + ["visible:0"] + ["apply"]*3)*10
    assert names.count("apply") == 30 + sum(bool(v) for row in looks for v in row)
    assert names.count("clone") == names.count("apply") - 30
    assert names.count("visible:1") == len(looks)
    assert names.count("positions") == int(key in ("fallback", "tie-pos", "no-team", "no-roster"))
    assert names.count("tie") == int(key in ("tie", "tie-pos"))
    for _, state in events[8:-1]:
        assert state["GameState"] == 1
    icons = [name.split(":")[1:] for name in names if name.startswith("icon:")]
    if key in ("pair", "ten"):
        # Distinct HashMaps may visit the same winners in different orders.
        # Check the association inside each process before comparing slots.
        players = [name.split(":")[1] for name in names if name.startswith("team:")]
        by_id = ({"10": "yellow", "20": "green"} if key == "pair"
                 else {str(i): s for i, s in enumerate(TEN_SKINS, 30)})
        assert sorted(players) == sorted(by_id), players
        assert icons == [[pid, str(i+1)] for i, pid in enumerate(players)], icons
        assert [row[0] for row in looks] == [by_id[pid] for pid in players]
        slot = {pid: f"#{i+1}" for i, pid in enumerate(players)}
        for event in events:
            if event[0].startswith(("team:", "icon:")):
                kind, pid, *rest = event[0].split(":")
                event[0] = ":".join([kind, slot[pid], *rest])
        return events
    if key in ("tie", "tie-pos", "no-team", "no-roster"):
        assert not icons
    else:
        assert icons == [["21" if key == "fallback" else "10", "1"]], (key, icons)
    return events


def main():
    if not __debug__:
        raise SystemExit("Enable assertion checks")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--ui-only", action="store_true", help="use the stripped release without hooks")
    args = parser.parse_args()
    sources = (None, None) if args.ui_only else (trace_source(), trace_source(args.client))
    with pair(args.client) as (work, original, rebuild):
        script = work / "victory.gd"
        script.write_text(SCENE, encoding="utf-8")
        count = observations = 0
        for key, rows, title, winners in cases():
            traces = []
            for label, program, js in (("original", original, sources[0]), ("client", rebuild, sources[1])):
                ui, msgs = run(work / f"{label}-{key}", program, script, finish(rows), key, js)
                looks = check_ui(key, ui, title, winners)
                if js:
                    traces.append(checked_trace(key, msgs, looks))
            if traces:
                for i, (a, b) in enumerate(zip(*traces, strict=True)):
                    assert a == b, (key, i, a, b)
                observations += len(traces[0])
            print(f"{key}: both labels and all ten slots matched at popup and next frame", flush=True)
            count += 1
        print(f"{count} rooms checked, {observations} call and borrow observations")


if __name__ == "__main__":
    main()
