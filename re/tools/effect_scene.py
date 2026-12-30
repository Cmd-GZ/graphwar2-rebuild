#!/usr/bin/env python3
"""Trace controlled EffectDrawer frames and check polygon diagnostics on Linux.

In the selected draw, replace the first few particles and hide the rest. Hide the
group during subsequent draws to isolate diagnostics. Restore particle data
and length before each return. No installed game or profile is modified.
"""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
from typing import NamedTuple

from godot_pair import AUDIO_CLEANUP, GODOT, REPO_ROOT, isolated_home, pair
from replay_start_scene import REPLAY_READY, trace_selection

ENGINE = "8d106cbe6144c2dc7e881d61d2429c1a8a76e6b22ef48bd5e48dcf934953f71e"
ERROR = "ERROR: Invalid polygon data, triangulation failed."


class Frame(NamedTuple):
    center: tuple[float, float]
    samples: list[tuple[float, float, int]]
    calls: list[str]
    failures: list[list[int]]


# Two different tip positions observed at canvas_item_add_polygon in Level 0.
BASE = [1103547495, 3241380171, 1103700116, 3241667831]
OBSERVED = [[1103623816, 3241523980, *BASE], [1103623817, 3241523977, *BASE]]
# One f64 construction yielding the same narrowed coordinates, not the original random draws.
CENTER = (24.995356559753418, -11.358185768127441)
NORMAL = (0.6858366512260277, 0.7277555137785411)
SAMPLES = [(NORMAL[0] * d, NORMAL[1] * d, 1) for d in (0, 2.8e-5, 3.1e-5, 6.2e-5, .125)]
SAMPLES.extend([(.2, .4, 0), (.25, -.4, 4)])
LEVEL_0 = Frame(CENTER, SAMPLES, ["polygon"] * 5 + ["circle", "line"], OBSERVED)

# Captured at tick 3 of a synthetic replay repeating ten Level 7 explosion centers.
GROUP = (-18.284990381544805, 14.99819236910389)
TIP = (-18.28498094412674, 14.998311517475965)
LEVEL_7 = Frame(
    GROUP,
    [(0.1, 0.1, 1), (TIP[0] - GROUP[0], TIP[1] - GROUP[1], 1), (0.5, 0.2, 1)],
    ["polygon"] * 3,
    [[3247589284, 1097857301, 3247693819, 1097873736, 3247484759, 1097840617]],
)

NATIVE = dict(draw=0x4e1520, runtime=48, backend=0x4e1695, size=0x4e16fe, team=0x4e1721,
              transform=0x4e17c0, lookup=0x4e17f7, clock=0x4e1805, circle=0x4e1a23,
              polygon=0x4e1d8f, line=0x4e2104)

TRIANGLE_QUERY = r'''    var results = []
    for bits in JSON.parse_string(OS.get_environment("GW2_TRIANGLES")):
        var bytes = PackedByteArray()
        bytes.resize(24)
        for j in 6:
            bytes.encode_u32(j*4, int(bits[j]))
        var points = PackedVector2Array()
        for j in 3:
            points.append(Vector2(bytes.decode_float(j*8), bytes.decode_float(j*8+4)))
        var shifted = PackedVector2Array()
        for v in points:
            shifted.append(v-points[0])
        results.append([Geometry2D.triangulate_polygon(points){suffix},
            Geometry2D.triangulate_polygon(shifted){suffix}])
    print("TRIANGLES ", JSON.stringify(results))
'''

TRIANGLES = TRIANGLE_QUERY.format(suffix=".size()")

SCENE = REPLAY_READY + r'''
    button.emit_signal("pressed")
    for i in 16:
        await process_frame
    if not main.find_child("PlayScreen", true, false).is_visible_in_tree():
        quit(3)
        return
    press("play_pause")
    for i in 60:
        await process_frame
''' + TRIANGLES + r'''    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP

JS = r'''
let active, captured = false;
const entry = Process.getModuleByName(library).base;
const instrument = (name, callbacks) => Interceptor.attach(entry.add(sites[name]), callbacks);
function mark(name) {
    if (!active) return;
    const count = field => field ? field.add(16).readS64().toNumber() : null;
    active.calls.push([name, count(active.backend), count(active.clock)]);
}

instrument("draw", {
    onEnter(args) {
        const groups = args[0].add(sites.runtime);
        const n = groups.add(24).readU64().toNumber();
        if (!n) return;
        const mask = groups.add(8).readU64().toNumber();
        if (n !== 1 || mask !== 3) throw Error("expected one group in a small table");
        const ctrl = groups.readPointer();
        let k = 0;
        while (k <= mask && ctrl.add(k).readU8() >= 128) k++;
        if (k > mask) throw Error("empty group table");
        const bucket = ctrl.sub((k+1)*64);
        const particles = bucket.add(16).readPointer();
        const length = bucket.add(24).readU64().toNumber();
        const x = bucket.add(32).readDouble(), y = bucket.add(40).readDouble();
        if (bucket.readU32() !== 42 || length !== 80 ||
            Math.abs(x-center[0]) > 1e-10 || Math.abs(y-center[1]) > 1e-10)
            throw Error("unexpected explosion");
        this.bucket = bucket;
        if (captured) {
            bucket.add(24).writeU64(0);
            return;
        }
        captured = true;
        if (particles.add(40).readU8() !== 1) throw Error("polygon phase expected");
        this.backup = particles.readByteArray(samples.length*48);
        this.particles = particles;
        bucket.add(24).writeU64(samples.length);
        for (const [i, [dx, dy, kind]] of samples.entries()) {
            const p = particles.add(i*48);
            p.writeDouble(x+dx);
            p.add(8).writeDouble(y+dy);
            p.add(40).writeU8(kind);
        }
        active = {calls: [], points: [], failures: [], backend: null, clock: null};
    },
    onLeave() {
        if (!this.bucket) return;
        if (this.backup) {
            this.particles.writeByteArray(this.backup);
            mark("end");
            send({calls:active.calls, points:active.points, failures:active.failures});
            active = null;
        }
        this.bucket.add(24).writeU64(80);
    }
});
if (native) {
    instrument("backend", {onEnter() { if (active) active.backend = this.context.rdx; }});
    instrument("clock", {onEnter() { if (active) active.clock = this.context.rax; }});
} else {
    for (const name of ["backend", "clock"]) {
        instrument(name, {onLeave(value) { if (active) active[name] = ptr(value.toString()); }});
    }
}
for (const name of ["size", "team", "transform", "lookup", "circle", "polygon", "line"]) {
    instrument(name, {onEnter() { mark(name); }});
}
function triangle(array) {
    const data = array.add(8).readPointer();
    if (data.sub(16).readU64().toNumber() !== 3) throw Error("expected triangle");
    return Array.from({length: 6}, (_, i) => data.add(4*i).readU32());
}
Interceptor.attach(ptr(0x3ba2880), {onEnter(args) {
    if (active) active.points.push(triangle(args[2]));
}});
Interceptor.attach(ptr(0x3ba2c28), {onEnter() {
    if (active) active.failures.push(triangle(this.context.rbx));
}});
'''


def debug_sites(path):
    suffixes = {
        "draw": "EffectDrawer as godot_core::gen::classes::control::re_export::IControl>::draw",
        "backend": "GraphwarRootNode>::get_graphwar_backend",
        "size": "::control::re_export::Control>::get_size",
        "team": "GraphwarDrawUtil>::get_team_overview",
        "transform": "CanvasItem>::draw_set_transform_full",
        "clock": "GraphwarGameClient>::get_module::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>",
        "circle": "CanvasItem>::draw_circle_full",
        "polygon": "CanvasItem>::draw_polygon_full",
        "line": "CanvasItem>::draw_line_full",
    }
    symbols = subprocess.check_output(["nm", "-CS", path], text=True).splitlines()
    found = {"runtime": 56}
    for name, suffix in suffixes.items():
        matches = [line.split()[0] for line in symbols if line.endswith(suffix)]
        assert len(matches) == 1, (name, matches)
        found[name] = int(matches[0], 16)
    found["lookup"] = found["clock"]
    return found


def trace_source(library, sites, native, frame):
    settings = dict(library=library, native=native, sites=sites, center=frame.center, samples=frame.samples)
    return 'const {library,native,sites,center,samples}=' + json.dumps(settings) + ';\n' + JS


def recording(home, center):
    path = home / "synthetic.gz"
    records = [
        (100, {"GameNameInfo": {"game_name": "local"}}),
        (101, {"GameStateInfo": {"game_state": "ExecutingResults"}}),
        (123, {"EffectInfo": {"effect_id": 42, "effect_type": "ExplosionEffect",
                              "start_tick": 123, "pos_x": center[0], "pos_y": center[1]}}),
        (360, {"GameStateInfo": {"game_state": "EndingGame"}}),
    ]
    with gzip.open(path, "wt", encoding="utf-8") as out:
        for tick, event in records:
            out.write(json.dumps(dict(tick=tick, event=event), separators=(',', ':')) + '\n')
    return path


def scene(home, program, js, frame):
    go = home / "go"
    env = isolated_home(home)
    env.update(GW2_GO=str(go), GW2_TRIANGLES=json.dumps(frame.failures),
               GW2_REPLAY=str(recording(home, frame.center)))
    script = home / "particles.gd"
    script.write_text(SCENE)
    cmd = [*program, "--headless", "--disable-crash-handler", "--script", script,
           "--max-fps", "60", "--", "--broker-address=127.0.0.1:9", "--logger-port=0",
           "--crash-report-address=127.0.0.1:9"]
    rows, log, status = trace_selection(home, cmd, env, go, js)
    if (status or "DONE" not in log.splitlines() or
            [line for line in log.splitlines() if "ERROR:" in line] != [ERROR] * len(frame.failures)):
        raise RuntimeError(f"{home.name}: {log[-1200:]}")
    assert len(rows) == 1 and rows[0]["type"] == "send", rows[:2]
    result = rows[0]["payload"]
    assert len(result["points"]) == frame.calls.count("polygon"), result
    assert result["points"][1:1 + len(frame.failures)] == frame.failures, result
    assert result["failures"] == frame.failures, result
    test, = [json.loads(line[10:]) for line in log.splitlines() if line.startswith("TRIANGLES ")]
    assert test == [[0, 3]] * len(frame.failures), test
    return result


def signed_area(bits, shift):
    """Single-precision operation order at 0x4423450 in the pinned engine."""
    def single(v):
        return struct.unpack("<f", struct.pack("<f", v))[0]

    points = list(struct.iter_unpack("<ff", struct.pack("<6I", *bits)))
    if shift:
        x, y = points[0]
        points = [(single(a-x), single(b-y)) for a, b in points]
    area = 0.
    for (x, y), (u, v) in zip(points[-1:] + points, points):
        area = single(area + single(single(x*v) - single(y*u)))
    return single(area * .5)


def calls(old, body):
    if old:
        before = [["size", None, None], ["team", 1, None], ["lookup", 1, None], ["transform", 0, 0]]
    else:
        before = [[name, 1, None] for name in ("size", "team", "transform", "lookup")]
    guard = 0 if old else 1
    return [*before, *[[name, guard, guard] for name in body], ["end", 0, 0]]


def compare(client, frame, baseline):
    ours = "libgw2_rebuild.so"
    with pair(client, snapshot_client=True) as (work, original, rebuild):
        sites = debug_sites(work / "client" / ours)
        ref = scene(work / "original", original, trace_source("libgraphwarrust.so", NATIVE, True, frame), frame)
        got = scene(work / "debug", rebuild, trace_source(ours, sites, False, frame), frame)
    assert ref["calls"] == calls(False, frame.calls), ref["calls"]
    assert got["calls"] == calls(baseline, frame.calls), got["calls"]
    assert got["points"] == ref["points"]
    for bits in frame.failures:
        a, b = [signed_area(bits, shift) for shift in (False, True)]
        assert a <= 0 < b, (a, b)
        if frame is LEVEL_7:
            assert (a, b) == (0., 2.382288221269846e-5), (a, b)
        print("signed area", a, "translated", b, "index counts 0 -> 3")
    n = len(ref["points"])
    print(f"{n} polygons, {6*n} coordinate words, {len(frame.failures)} matched diagnostics, "
          f"{len(ref['calls'])} draw observations", "baseline" if baseline else "OK")


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--baseline", action="store_true", help="expect the order in 8f4172ce")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client",
                        help="project with a debug library and debug symbols")
    args = parser.parse_args()
    if sha256(GODOT.read_bytes()).hexdigest() != ENGINE:
        raise SystemExit("Expected the pinned Godot 4.7.2 Linux x86_64 executable")
    compare(args.client, LEVEL_0, args.baseline)
    if args.check:
        assert tuple(a + b for a, b in zip(GROUP, LEVEL_7.samples[1][:2], strict=True)) == TIP
        compare(args.client, LEVEL_7, False)


if __name__ == "__main__":
    main()
