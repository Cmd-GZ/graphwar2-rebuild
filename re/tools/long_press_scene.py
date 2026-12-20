#!/usr/bin/env python3
"""Compare button registration and CanvasItem arguments in the two local builds.

Run inside a loopback-only network namespace. Each side runs in the same
Godot binary. Only this test's new nodes get a simulated start time, and the
field is restored after each draw. The supplied game never needs to be running.
The rebuild must include symbols and DWARF.
"""
import argparse
import json
from pathlib import Path
import subprocess
import struct

from godot_pair import REPO_ROOT, pair
from long_press_oracle import Oracle
from play_endgame_scene import run
from replay_start_scene import debug_layout

SCENE = r'''
extends SceneTree

func _initialize():
    call_deferred("run")

func run():
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go + ".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go): await create_timer(0.03).timeout
    var buttons = []
    for case in [0, 1, 2]:
        var p = Control.new()
        root.add_child(p)
        if case > 0:
            var rect = ColorRect.new() if case == 1 else Control.new()
            rect.name = "AnimationRect"
            p.add_child(rect)
            if case == 2:
                var nested = ColorRect.new()
                nested.name = "AnimationRect"
                rect.add_child(nested)
        var btn = ClassDB.instantiate("GraphwarButton")
        p.add_child(btn)
        var connected = []
        for name in ["pressed", "button_up", "button_down"]:
            if btn.is_connected(name, Callable(btn, name)): connected.append(name)
        buttons.append(connected)
        p.free()
    var rings = []
    for i in FRAME_COUNT:
        var p = Control.new()
        root.add_child(p)
        p.position = Vector2(10, 20) if i % 2 else Vector2(-40.4, 0.71)
        p.size = Vector2(60, 90) if i % 2 else Vector2(70.125, 91.3)
        var r = ClassDB.instantiate("GraphwarLongPressAnimation")
        p.add_child(r)
        r.position.x = -100.0 if i % 2 else 4000.0
        r.set_process(false)
        r.queue_redraw()
        await process_frame
        await process_frame
        rings.append([r.z_index, p.position.x, p.position.y, p.size.x, p.size.y, r.global_position.x])
        p.free()
    # Exercise the development-only controls separately from the paired draws.
    var extra = ClassDB.instantiate("GraphwarLongPressAnimation")
    if extra.has_method("press") and extra.has_method("advance"):
        for op in ["release", "press", "press", "release", "release"]:
            extra.call(op)
    extra.free()
    print("RESULT ", JSON.stringify([buttons, DisplayServer.window_get_size().x, rings], "", true, true))
    print("DONE")
    quit()
'''

TIMES = [t for t in (None, 0, 1, 125000000, 499999999, 500000000, 500000001, 1000000001,
                     12345678901) for _ in range(2)]

TRACE = r'''
const base = Process.getModuleByName(library).base;
const attach = (site, cb) => Interceptor.attach(base.add(site), cb);
const original = library === 'libgraphwarrust.so';
let active, index = 0, arc = false;
const inside = self => active && active.thread === self.threadId;
// 0x89fa23 -> 0x887f30 reads object_method_bind_ptrcall from the original
// gdext bindings. Pass only its engine-relative address to the second process.
const main = Process.mainModule;
const api = original ? base.add(0x9ba6b0).readPointer().add(0x410).readPointer() : main.base.add(offset);
if (!Process.getModuleByAddress(api).base.equals(main.base)) throw Error("Unexpected Godot interface");
send(['engine', api.sub(main.base).toUInt32()]);
attach(ready, {
    onEnter() { active = {thread:this.threadId, items:[], handles:[]}; },
    onLeave() { send(['button', active.items]); active = null; }
});
attach(draw, {
    onEnter(args) {
        if (index >= times.length) throw Error("Unexpected draw");
        const p = args[0].add(state), n = times[index++];
        const off = p.add(8).readU32();
        if (off !== 1000000000 && off !== 4294967295) throw Error("Unexpected inactive state");
        this.saved = p.readByteArray(12);
        active = {thread:this.threadId, items:[], n, off, p};
        if (n !== null) {
            p.writeU64(1);
            p.add(8).writeU32(789);
        }
    },
    onLeave() {
        if (!this.saved) return;
        const after = active.p.add(8).readU32();
        active.p.writeByteArray(this.saved);
        if (after !== active.off && after !== 789) throw Error("Unexpected timer state");
        send(['draw', active.n, after === active.off, active.items]);
        active = null;
    }
});
function drop(args) {
    if (!inside(this) || !active.handles) return;
    const i = active.handles.indexOf(args[0].toString());
    if (i >= 0) active.items.push('drop' + i);
}
if (original) {
    Interceptor.attach(base.add(0x9ba6b0).readPointer().add(0xb10).readPointer(), {onEnter:drop});
} else {
    attach(sites.drop, {onEnter:drop});
    delete sites.drop;
}
for (const [key, site] of Object.entries(helpers)) {
    attach(site, {
        onEnter(args) { active = {thread:this.threadId, items:[], p:args[0].add(state)}; },
        onLeave() { send([key, active.items]); active = null; }
    });
}
for (const [key, site] of Object.entries(sites)) {
    attach(site, {
        onEnter(args) {
            if (!inside(this)) return;
            if (key === 'connect') active.handles.push(args[3].toString());
            if (key === 'clock') this.tick = active.n;
            if (key === 'arc') arc = true;
            active.items.push(key);
            if (key === 'redraw') active.items.push(active.p.add(8).readU32() < 1000000000);
        },
        onLeave(ret) {
            if (key === 'arc') arc = false;
            if (this.tick != null) {
                ret.replace(ptr(Math.floor(this.tick / 1000000000)));
                this.context.rdx = ptr(this.tick % 1000000000);
            }
        }
    });
}
Interceptor.attach(api, {
    onEnter(args) {
        if (!arc || !inside(this)) return;
        // Packed Godot arguments. Preserve float bits, including signed zero.
        const p = i => args[2].add(8 * i).readPointer();
        const f = i => p(i).readU64().toString(16);
        const vec = (i, n) => Array.from({length:n}, (_, j) => p(i).add(4 * j).readU32());
        active.items.push([...vec(0, 2), f(1), f(2), f(3), f(6), ...vec(5, 4),
                           p(4).readS64().toNumber(), p(7).readU8()]);
    }
});
'''


def source(client=None, offset=0):
    library = "libgraphwarrust.so"
    ready, draw, state = 0x4e3f20, 0x4d8100, 24
    sites = dict(button=0x44b0b0, callable=0x4362f0, base_mut=0x4dd630, connect=0x3a0fb0,
                 parent=0x8ae770, parent_cast=0x447d10, rec=0x3aed10, control=0x44ac60, clock=0x8f3a20, arc=0x8abca0,
                 mut=0x4b19b0, pos=0x890e40, size=0x8925f0, window=0x89da80, global_pos=0x8920e0)
    helpers = {}
    if client:
        library = "libgw2_rebuild.so"
        path = client / library
        rows = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True).splitlines()

        def one(suffix, owner=""):
            hits = {int(r.split()[0], 16) for r in rows if owner in r and r.endswith(suffix)}
            assert len(hits) == 1, (suffix, owner, hits)
            return hits.pop()

        def field(ctrl, method):
            return one("::WithBaseField>::" + method, ctrl + " as ")

        ready = one("::IButton>::ready", "GraphwarButton as ")
        draw = one("::IControl>::draw", "GraphwarLongPressAnimation as ")
        name = "gw2_rebuild::graphwar_long_press_animation::GraphwarLongPressAnimation"
        state = debug_layout(path, {name: ("started",)})["started"]
        sites = dict(button=field("GraphwarButton", "to_gd"),
                     base_mut=field("GraphwarButton", "base_mut"),
                     callable=one("GraphwarButton>>::callable::<&str>"),
                     connect=one("::Object>::connect::<&str>"), parent=one("::Node>::get_parent"),
                     parent_cast=one("::Node>", "::Node>>::upcast::<"),
                     drop=one("::Callable as core::ops::drop::Drop>::drop"),
                     rec=one("::ColorRect>", "GraphwarNodes>::get_node_by_name_rec::<"),
                     control=field("GraphwarLongPressAnimation", "to_gd"),
                     clock=one("<std::time::Instant>::elapsed"), arc=one("::CanvasItem>::draw_arc_full"),
                     mut=field("GraphwarLongPressAnimation", "base_mut"),
                     pos=one("::Control>::get_position"), size=one("::Control>::get_size"),
                     window=one("::DisplayServer>::window_get_size"),
                     global_pos=one("::Control>::get_global_position"))
        if any(r.endswith("GraphwarLongPressAnimation>::press") for r in rows):
            helpers = {k: one("GraphwarLongPressAnimation>::" + k) for k in ("start", "stop")}
            sites["redraw"] = one("::CanvasItem>::queue_redraw")
    info = dict(library=library, ready=ready, draw=draw, sites=sites, helpers=helpers,
                times=TIMES, state=state, offset=offset)
    return ("const {library,ready,draw,sites,helpers,times,state,offset} = "
            + json.dumps(info) + ";\n" + TRACE), bool(helpers)


def scalar(bits):
    """The GDExtension interface widens scalar f32 arguments to f64."""
    value, = struct.unpack("<f", struct.pack("<I", bits))
    return format(struct.unpack("<Q", struct.pack("<d", value))[0], "x")


def check(ui, rows, helpers):
    buttons, width, rings = ui
    assert buttons == [["pressed", "button_up", "button_down"]] * 3
    assert len(rings) == len(TIMES)
    assert len(rows) == len(buttons) + len(rings) + (5 if helpers else 0), rows[:3]
    reg = ["button", "callable", "base_mut", "button", "connect"] * 3
    for count, row in zip([2, 1, 2], rows[:3], strict=True):
        order = reg + ["button", "parent", "parent_cast"] + ["rec"] * count + ["drop2", "drop1", "drop0"]
        assert row == ["button", order], row
    oracle = Oracle()
    for idx, (n, sample) in enumerate(zip(TIMES, rings, strict=True)):
        z, x, y, w, h, gx = sample
        assert z == 10 and (gx < int(width / 2)) == bool(idx % 2)
        orig = oracle.frame(n, width, gx, (x, y), (w, h))
        items = []
        if n is not None:
            items = ["control", "parent", "pos", "control", "parent", "size", "window",
                     "control", "global_pos", "clock"]
            for args in orig["arcs"]:
                packed = args[:2] + list(map(scalar, args[2:6])) + args[6:]
                items += ["mut", "control", "arc", packed]
        row = rows[3 + idx]
        assert row == ["draw", n, orig["stopped"], items], (idx, row, items)
    if helpers:
        for row, op in zip(rows[-5:], ["stop", "start", "start", "stop", "stop"], strict=True):
            assert row == [op, ["mut", "control", "redraw", op == "start"]], row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, orig, ours):
        script = work / "controls.gd"
        script.write_text(SCENE.replace("FRAME_COUNT", str(len(TIMES))), encoding="utf-8")
        offset = 0
        for name, program, client in (("original", orig, None), ("rebuild", ours, ours[-1])):
            js, helpers = source(client, offset)
            ui, trace = run(work / name, program, script, [], js=js)
            assert trace[0][0] == "engine"
            check(ui, trace[1:], helpers)
            if not client:
                offset = trace[0][1]
                reference = ui, trace
            else:
                assert (ui, trace[:4 + len(TIMES)]) == reference
            print(name, "3 ready traces, 18 draws and 32 packed arcs", "+ 5 developer controls" if helpers else "")


if __name__ == "__main__":
    main()
