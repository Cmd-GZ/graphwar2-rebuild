#!/usr/bin/env python3
"""Compare EntityDrawer::process on a replay with live, dead and unnamed objects."""
import argparse
import json
from pathlib import Path

from entity_ring_scene import (SCENE, LOOKUPS as DRAW_GET, NATIVE as DRAW_AT,
                               SUFFIXES as DRAW_SYM, scenario, symbols, trace)
from godot_pair import REPO_ROOT, pair
from replay_start_scene import debug_layout

SHARED = ("frame", "size", "overview", "position", "alive")
LOOKUPS = {k: DRAW_GET[k] for k in ("PlanePos", "Life", "Tick", "Soldier", "Color")}
LOOKUPS.update(Graphics=0x46a8e0, Name=0x46ba20)
NATIVE = {k: DRAW_AT[k] for k in SHARED}
NATIVE.update(process=0x4b4b60, skin=0x4bb6b0, face=0x4bb0a0, hat=0x4b9e70,
              label=0x4ba4a0, sprite=0x4b9530, text=0x4b9810, death=0x453a60,
              color=0x8b21a0, font=0x8b2450, redraw=0x8ab760, sprites=0x444570, labels=0x444380,
              visible=0x8ab200, free=0x8aea80)
SUFFIXES = {k: DRAW_SYM[k] for k in SHARED}
SUFFIXES.update(
    process="EntityDrawer as godot_core::gen::classes::control::re_export::IControl>::process",
    skin="EntityDrawer>::get_entity_skin_sprite", face="EntityDrawer>::get_entity_face_sprite",
    hat="EntityDrawer>::get_entity_hat_sprite", label="EntityDrawer>::get_entity_name_label",
    sprite="EntityDrawer>::update_sprite", text="EntityDrawer>::update_name_label",
    death="GraphwarLifeManager>::get_death_tick",
    color="RichTextLabel>::push_color", font="RichTextLabel>::push_font_size",
    redraw="CanvasItem>::queue_redraw", sprites="EntityDrawer>::remove_sprites_from_hashmap",
    labels="EntityDrawer>::remove_labels_from_hashmap", visible="CanvasItem>::set_visible",
    free="Node>::queue_free",
)

JS = r'''
const base = Process.getModuleByName(library).base;
const watch = (off, handlers) => Interceptor.attach(base.add(off), handlers);
let frame, root, complete = 0;
function event(name, id=null) {
    const refs = {};
    for (const [label, rc] of Object.entries(frame.cells)) {
        if (rc.isNull()) continue;
        const guard = rc.add(16).readS64().toNumber();
        if (guard !== 0) refs[label] = guard;
    }
    frame.events.push([name,id,refs]);
}
watch(at.frame, {
    onEnter(args) { root = args[0]; }
});
watch(at.process, {
    onEnter(args) {
        if (!root || complete >= 4) return;
        const cells = {};
        for (const name of ["backend","texture_loader","play_screen_control"]) {
            cells[name] = root.add(offset[name]).readPointer();
        }
        frame = {tid:this.threadId, cells, events:[], dirty:args[0].add(offset.kernel_dirty)};
        event("start",frame.dirty.readU8());
    },
    onLeave() {
        if (!frame) return;
        event("end",frame.dirty.readU8());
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
            event("get:"+name);
        },
        onLeave(ret) {
            if (this.add) frame.cells[name] = ptr(ret.toString());
        }
    });
}
for (const [name,off] of Object.entries(at)) {
    if (name === "frame" || name === "process") continue;
    watch(off, {onEnter(args) {
        if (!frame || frame.tid !== this.threadId) return;
        let value = null;
        if (name === "position") value = args[2].toUInt32();
        if (name === "color") value = [0,4,8,12].map(p => args[1].add(p).readU32());
        if (name === "font") value = args[1].toInt32();
        if (name === "visible") value = args[1].toUInt32() & 1;
        event(name, value);
    }});
}
'''


def sample():
    events = scenario("SimultaneousTurns")
    events = [e for e in events if e.get("NameInfo", {}).get("entity_id") != 19]
    additions = [
        {"FaceGraphicsInfo": {"entity_id": 107, "graphics_str": "regular_eyes"}},
        {"HatGraphicsInfo": {"entity_id": 107, "graphics_str": "soldier_helmet"}},
        {"TargetInfo": {"target_id": 131}},
        {"PosInfo": {"entity_id": 131, "pos_x": -4.0, "pos_y": -2.0, "radius": 0.5}},
        {"SkinGraphicsInfo": {"entity_id": 131, "graphics_str": "target"}},
    ]
    return events[:-1] + additions + events[-1:]


def run(home, program, script, client=None):
    if client:
        path = client / "libgw2_rebuild.so"
        offset = debug_layout(path, {
            "gw2_rebuild::graphwar_root_node::node_class::GraphwarRootNode":
                ("backend", "texture_loader", "play_screen_control"),
            "gw2_rebuild::entity_drawer::node_class::EntityDrawer": ("kernel_dirty",),
        })
        at, get = symbols(path, SUFFIXES, LOOKUPS)
        library = path.name
    else:
        library = "libgraphwarrust.so"
        offset = dict(backend=0x1668, texture_loader=0x16a0,
                      play_screen_control=0x16c8, kernel_dirty=0x108)
        at, get = NATIVE, LOOKUPS
    info = dict(library=library, offset=offset, at=at, get=get)
    js = "const {library,offset,at,get} = " + json.dumps(info) + ";\n" + JS
    return trace(home, program, script, sample(), js)


def decompose(events):
    """Only normalize the independent position and four cache map iterations."""
    assert events[0][0] == "start" and events[-1] == ["end", 0, {}]
    assert events[-2] == ["redraw", None, {"backend": 1}]
    phases = [[]]
    entities = {}
    group = phases[0]
    for event in events[:-2]:
        key, i, guards = event
        if key == "get:PlanePos" and "PlanePos" in guards:
            phases.append([event])
            continue
        if key in ("sprites", "labels"):
            phases.append([event, {}])
            assert guards["PlanePos"] == 2
            continue
        if key == "position":
            if len(phases) == 1:
                assert i not in entities
                entities[i] = group = []
            else:
                assert guards["PlanePos"] == 2
                cache = phases[-1][1]
                assert i not in cache
                cache[i] = event
                continue
        assert len(phases) == 1, event
        group.append(event)

    assert len(phases) == 6
    assert [e[0] for e in phases[0]] == ["start", "get:PlanePos", "get:Life", "get:Tick"]
    assert [e[0][0] for e in phases[2:]] == ["sprites"] * 3 + ["labels"]
    assert entities.keys() == {107, 111, 113, 117, 119, 131}
    assert [set(e[1]) for e in phases[2:]] == [set(entities), {107}, {107}, {107, 111, 113, 117}]
    for i, chunk in entities.items():
        ops = [e[0] for e in chunk]
        assert ops[:2] == ["position", "alive"]
        if events[0][1]:
            tail = ops[ops.index("get:Color")+1:]
            if i in (119, 131):
                assert not tail, (i, tail)
            else:
                assert tail[:3] == ["color", "size", "font"], (i, tail)
        assert ("death" in ops) == (i == 117)
    return phases, entities


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client",
                        help="project with an unstripped debug library")
    args = parser.parse_args()
    with pair(args.client) as (work, original, rebuild):
        script = work / "process.gd"
        script.write_text(SCENE, encoding="utf-8")
        ref = run(work / "original", original, script)
        actual = run(work / "debug", rebuild, script, args.client)
    assert len(ref) == len(actual) == 4
    assert {events[0][1] for events in ref} == {0, 1}
    for n, (a, b) in enumerate(zip(ref, actual)):
        left, right = decompose(a), decompose(b)
        assert left[0] == right[0], (n, left[0], right[0])
        for i in left[1]:
            assert left[1][i] == right[1][i], (n, i, left[1][i], right[1][i])
    print(f"4 process calls, 6 positions, {sum(map(len, ref))} observations matched")


if __name__ == "__main__":
    main()
