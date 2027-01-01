"""Observe rejected triangles in the isolated 4.7.2 Linux replay fixtures only.

The live observer reads data without replacing particles. The control run uses
effect_scene's explicit substitutions. Keep regular replay acceptance separate.
"""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import socket
import struct
import subprocess

import effect_scene as effects
from effect_area import polygon
from entity_ring_scene import SUFFIXES, symbols
from godot_pair import GODOT, pair
from replay_start_scene import trace_selection

LIBRARY = "libgw2_rebuild.so"


def sites(library):
    lookup = {name: SUFFIXES[name] for name in ("frame", "draw", "tick")}
    lookup.update(
        effect="EffectDrawer as godot_core::gen::classes::control::re_export::IControl>::draw",
        particle="EffectData>::particle_primitive",
        arcs="EntityDrawer>::draw_arcs",
        arrows="EntityDrawer>::draw_arrows",
        head="gw2_rebuild::entity_drawer::arrow_head",
        angles="gw2_rebuild::entity_drawer::segment_angles",
    )
    found, _ = symbols(library, lookup, ())
    if len(set(found.values())) != len(lookup):
        raise ValueError("ambiguous debug symbols")
    return found


# Only an active, same-thread call of canvas_item_add_polygon can be associated
# with a rejection. A new primitive supersedes an expired particle without
# consuming a submission number. No pointers or replay contents are exported.
TRACE = r"""
((at, emit) => {
    const base = Process.getModuleByName("libgw2_rebuild.so").base;
    const watch = (key, h) => Interceptor.attach(base.add(at[key]), h);
    const ptrs = new Map(), calls = new Map(), first = new Set();
    let frames = 0, draws = 0, index = 0;
    const words = (p,n) => Array.from({length:n}, (_,i) => p.add(8*i).readU64().toString(16));
    const seq = (p,n) => Array.from({length:n}, (_,i) => p.add(4*i).readU32());
    function require(ok, message) { if (!ok) throw Error(message); }
    watch("frame", {onEnter() { frames++; }});
    for (const kind of ["effect","draw"]) {
        watch(kind, {
            onEnter(a) {
                require(!ptrs.has(this.threadId), "nested drawer");
                ptrs.set(this.threadId, {kind, owner:a[0], frame:frames, draw:++draws, serial:0});
            },
            onLeave() { ptrs.delete(this.threadId); }
        });
    }
    watch("particle", {onEnter(a) {
        const d = ptrs.get(this.threadId);
        if (!d || d.kind !== "effect") return;
        d.pending = null;
        const group = a[1], particle = a[2], tick = a[3].toUInt32();
        if (particle.add(40).readU8() !== 1) return;
        // Group, particle, tick are the RSI, RDX, ECX arguments to the
        // unoptimized EffectData method. Keep their identity until emission.
        d.pending = {group, particle, tick};
    }});
    function effectInfo(d) {
        require(d.pending, "missing particle");
        const {group, particle:p, tick} = d.pending;
        d.pending = null;
        const table = d.owner.add(56), ctrl = table.readPointer();
        const mask = table.add(8).readU64().toNumber();
        const slot = ctrl.sub(group.sub(8)).toUInt32()/64 - 1;
        require(Number.isInteger(slot) && slot >= 0 && slot <= mask &&
                ctrl.sub((slot+1)*64).add(8).equals(group) &&
                ctrl.add(slot).readU8() < 128, "not a live group");
        const origin = group.add(8).readPointer();
        const particleIndex = p.sub(origin).toUInt32()/48;
        require(Number.isInteger(particleIndex) &&
                particleIndex < group.add(16).readU64().toNumber() &&
                origin.add(48*particleIndex).equals(p), "not an indexed particle");
        return {kind:"effect", tick, group:group.sub(8).readU32(),
                start:group.add(40).readU32(), particle:particleIndex, phase:p.add(40).readU8(),
                center:words(group.add(24),2), tip:words(p,2), velocity:words(p.add(16),2),
                birth:p.add(32).readU32(), duration:p.add(36).readU32()};
    }
    watch("tick", {onEnter(a) {
        const d = ptrs.get(this.threadId);
        if (d && d.kind === "draw") d.tick = a[0].add(64).readU32();
    }});
    watch("arcs", {onEnter(a) {
        const d = ptrs.get(this.threadId);
        if (!d || d.kind !== "draw") return;
        require(d.owner.equals(a[0]), "ring owner");
        d.entity = a[1].toUInt32();
        d.ring = words(a[2].add(16),4);
    }});
    watch("arrows", {
        onEnter(a) {
            const d = ptrs.get(this.threadId);
            if (!d || d.kind !== "draw") return;
            require(d.owner.equals(a[0]) && d.tick !== undefined &&
                    d.ring.join() === words(a[1].add(16),4).join(), "arrow input");
            d.arrow = {next:0};
            this.drawer = d;
        },
        onLeave() {
            const d = this.drawer;
            if (!d) return;
            require(d.arrow.next === 3 && !d.arrow.head, "three arrow submissions");
            d.arrow = null;
        }
    });
    for (const name of ["angles","head"]) {
        watch(name, {
            onEnter(a) {
                const d = ptrs.get(this.threadId);
                if (!d || !d.arrow) return;
                this.arrow = d.arrow;
                this.result = a[0];
            },
            onLeave() {
                if (this.arrow) this.arrow[name] = words(this.result, name === "angles" ? 3 : 6);
            }
        });
    }
    function arrowInfo(d) {
        const a = d.arrow;
        require(a && a.head && a.angles && a.next < 3, "missing arrow geometry");
        const arm = a.next++, vertices = a.head;
        a.head = null;
        return {kind:"arrow", entity:d.entity, tick:d.tick, arm, center:d.ring.slice(0,2),
                radius:d.ring[2], fractional:d.ring[3], angle:a.angles[arm], vertices};
    }
    function points(array, rejection) {
        const data = array.add(8).readPointer();
        const n = data.isNull() ? 0 : data.sub(16).readU64().toNumber();
        if (rejection) rejection.vertexCount = n;
        return n === 3 ? seq(data, 6) : null;
    }
    Interceptor.attach(ptr(0x3ba2880), {
        onEnter(a) {
            const d = ptrs.get(this.threadId);
            const item = {submission:++index, kind:"other", words:points(a[2])};
            require(!calls.has(this.threadId), "nested polygon");
            calls.set(this.threadId, {arg:a[2], item});
            if (!d) return;
            Object.assign(item, {frame:d.frame, draw:d.draw, ordinal:++d.serial},
                          d.kind === "effect" ? effectInfo(d) : arrowInfo(d));
            require(item.words, "nontriangle player submission");
            if (!first.has(item.kind)) {
                first.add(item.kind);
                emit({event:"sample", item});
            }
        },
        onLeave() { calls.delete(this.threadId); }
    });
    function redactAddr(addr) {
        if (!addr || addr.isNull()) return "null";
        try {
            const m = Process.findModuleByAddress(addr);
            if (!m) {
                const r = Process.findRangeByAddress(addr);
                return r ? ("anonymous+" + addr.sub(r.base).toString()) : "unmapped";
            }
            let name = m.name || "";
            if (/^(?:memfd:)?frida-agent(?:-64)?\.so$/.test(name)) name = "frida-agent";
            else if (name !== "libgw2_rebuild.so" && name !== "libgraphwarrust.so" &&
                     name !== "Godot_v4.7.2-stable_linux.x86_64" && name !== "Graphwar.x86_64" &&
                     name !== "libc.so.6") name = "other-file";
            return name + "+" + addr.sub(m.base).toString();
        } catch (_) { return "unknown"; }
    }
    Interceptor.attach(ptr(0x3ba2c28), {onEnter() {
        const current = calls.get(this.threadId), arg = this.context.rbx;
        const d = ptrs.get(this.threadId);
        const details = {};
        const actual = points(arg, details);
        const same = current && current.arg.equals(arg) && actual &&
                     current.item.words && actual.join() === current.item.words.join();
        const extra = {threadId: this.threadId};
        if (!same || current.item.kind === "other") {
            const bt = [];
            try {
                const raw = Thread.backtrace(this.context, Backtracer.ACCURATE);
                for (let i = 0; i < raw.length && bt.length < 12; i++) bt.push(redactAddr(raw[i]));
            } catch (_) {}
            extra.backtrace = bt;
            if (current) {
                extra.currentKind = current.item.kind;
                extra.currentSubmission = current.item.submission;
            }
            if (d) {
                extra.drawerKind = d.kind;
                extra.drawerFrame = d.frame;
                extra.drawerDraw = d.draw;
            }
        }
        emit(Object.assign({event:"reject", item:same ? current.item : {kind:"unpaired"},
                            actual, vertexCount:details.vertexCount}, extra));
    }});
C35_SNAPSHOT
})(C35_SITES,C35_EMIT);
"""

# Take a synchronous snapshot at a scene barrier, before the child exits.
SNAPSHOT = """
    rpc.exports = {snapshot() {
        return {frames, draws, submissions:index, openDraws:ptrs.size,
                openCalls:calls.size, rows:c35};
    }};
"""


def source(library, control=False, *, buffered=False):
    if control and buffered:
        raise ValueError("the controlled frame owns its own buffer")
    script = TRACE.replace("C35_SITES", json.dumps(sites(library))).replace(
        "C35_EMIT", "row => c35.push(row)" if control or buffered else "row => send(row)"
    )
    if buffered:
        return "const c35 = [];\n" + script.replace("C35_SNAPSHOT", SNAPSHOT)
    return script.replace("C35_SNAPSHOT\n", "")


def doubles(words):
    return [struct.unpack("<d", struct.pack("<Q", int(w, 16)))[0] for w in words]


def check_item(item):
    assert all(item[key] > 0 for key in ("draw", "submission", "ordinal")), item
    assert 0 <= item["tick"] < 2**32 and item["frame"] >= 0
    if item["kind"] == "arrow":
        assert item["arm"] in (0, 1, 2) and item["entity"] >= 0
        pts = doubles(item["vertices"])
        radius, angle, fractional = doubles(
            [item["radius"], item["angle"], item["fractional"]]
        )
        assert math.isclose(
            angle, fractional / 120 + item["arm"] * (2 * math.pi / 3), abs_tol=1e-12
        )
        x, y = doubles(item["center"])
        # Check all three vertices, including the order of the two base corners.
        inner = radius * 1.5
        spread = math.pi / 15
        assert len(pts) == 6 and inner >= 0
        for i, (r, theta) in enumerate(
            (
                (inner, angle),
                (inner + 0.5, angle - spread),
                (inner + 0.5, angle + spread),
            )
        ):
            assert math.isclose(
                pts[i * 2], x + r * math.cos(theta), rel_tol=0, abs_tol=1e-12
            )
            assert math.isclose(
                pts[i * 2 + 1], y + r * math.sin(theta), rel_tol=0, abs_tol=1e-12
            )
        words = list(struct.unpack("<6I", struct.pack("<6f", *pts)))
    else:
        assert item["kind"] == "effect" and item["phase"] == 1
        assert (item["birth"] + item["duration"]) & 0xFFFFFFFF >= item["tick"]
        words = list(polygon(doubles(item["tip"]), doubles(item["center"])))
    assert item["words"] == words, (item, words)


def check_trace(rows, expected_errors, *, both):
    samples, rejected = set(), []
    for r in rows:
        assert r["event"] in ("sample", "reject"), r
        item = r["item"]
        check_item(item)
        if r["event"] == "sample":
            assert item["kind"] not in samples
            samples.add(item["kind"])
        else:
            # Old captures have no count. A new one must describe the same triangle.
            assert type(r.get("vertexCount", 3)) is int and r.get("vertexCount", 3) == 3
            assert item["words"] == r["actual"]
            assert not rejected or item["submission"] > rejected[-1]["submission"]
            rejected.append(item)
    assert {"effect", "arrow"}.issubset(samples) if both else "effect" in samples
    assert len(rejected) == expected_errors, (len(rejected), expected_errors)
    return rejected


def engine_only():
    if not __debug__ or {n for _, n in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Run with assertions enabled in a loopback-only namespace")
    if sha256(GODOT.read_bytes()).hexdigest() != effects.ENGINE:
        raise SystemExit("Pinned Godot 4.7.2 Linux x86_64 required")


def observed_roundtrip(home, client, env):
    """Same roundtrip script, with a pre-test barrier for the existing scene harness."""
    engine_only()
    original = Path(effects.__file__).with_name("replay_roundtrip.gd")
    body = original.read_text()
    before = "\tvar ok: bool = await check(scene)"
    assert body.count(before) == 1
    script = home / "roundtrip.gd"
    barrier = """\tvar go = OS.get_environment("GW2_GO")
\tFileAccess.open(go+".ok", FileAccess.WRITE).close()
\twhile not FileAccess.file_exists(go):
\t\tawait process_frame
"""
    script.write_text(body.replace(before, barrier + before))
    go = home / "go"
    command = [GODOT, "--headless", "--path", client, "--script", script]
    js = source(client / LIBRARY)
    rows, log, rc = trace_selection(
        effects.REPO_ROOT, command, dict(env, GW2_GO=str(go)), go, js, timeout=70
    )
    for msg in rows:
        row = msg["payload"] if msg["type"] == "send" else {"event": "trace-error"}
        if row["event"] == "reject" and row["actual"]:
            row["area"] = [
                effects.signed_area(row["actual"], shift) for shift in (False, True)
            ]
        print("C35", json.dumps(row, separators=(",", ":")), flush=True)
    return subprocess.CompletedProcess(command, rc, log), rows


def verify_roundtrip(rows, log):
    assert all(r["type"] == "send" for r in rows), [r.get("description") for r in rows]
    return check_trace(
        [r["payload"] for r in rows], log.count(effects.ERROR), both=True
    )


def control(client, frame, indices):
    """Reuse the original controlled frame and require exact rejection identities."""
    engine_only()
    with pair(client, snapshot_client=True) as (work, _, player):
        library = work / "client" / LIBRARY
        js = effects.trace_source(LIBRARY, effects.debug_sites(library), False, frame)
        end = "failures:active.failures}"
        assert js.count(end) == 1
        js = "const c35=[];\n" + js.replace(
            end, "failures:active.failures,observed:c35}"
        )
        js += "\n" + source(library, True)
        result = effects.scene(work / "trace", player, js, frame)
    assert result["calls"] == effects.calls(False, frame.calls)
    failed = check_trace(result["observed"], len(frame.failures), both=False)
    assert [x["words"] for x in failed] == frame.failures
    assert [x["particle"] for x in failed] == indices
    assert all(
        (x["group"], x["start"], x["ordinal"]) == (42, 123, x["particle"] + 1)
        for x in failed
    )
    if frame is effects.LEVEL_7:
        [hit] = failed
        assert tuple(doubles(hit["tip"])) == effects.TIP
    print(
        "Controlled failures", [(x["tick"], x["group"], x["particle"]) for x in failed]
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, required=True)
    args = parser.parse_args()
    control(args.client, effects.LEVEL_0, [1, 2])
    control(args.client, effects.LEVEL_7, [1])
