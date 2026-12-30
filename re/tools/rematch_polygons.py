"""Recheck the rejected triangles from a local bot rematch on both Linux engines.

The unmodified live scenario is optional. A rejection there still fails the check.
Only the explicitly constructed replay is expected to report a drawing error.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import tempfile

from effect_area import polygon
import effect_scene as effects
from godot_pair import GAME, GODOT, REPO_ROOT, isolated_home

DISTRIBUTED = "3154bb4465f616e24b811dd576e9230022872cd80f8d5ab854efed2716b926d4"
# Original group 238, particle 58. The player rows come from two separate runs.
CENTER = (-24.99285606313724, 11.855756745935068)
TIP = (-24.992974482902966, 11.855666356329507)
ORIGINAL = [3251106205, 1094561999, 3251042521, 1094395392, 3251169764, 1094728796]
BASE = [3251126473, 1094356358, 3251085812, 1094767830]
SECOND_BASE = [3251022301, 1094688041, 3251189984, 1094436147]
PLAYER = [
    [3251106157, 1094562100, *BASE],
    [3251106164, 1094562103, *BASE],
    [3251106171, 1094562105, *BASE],
    [3251106179, 1094562108, *BASE],
    [3251106123, 1094562041, *SECOND_BASE],
    [3251106116, 1094562023, *SECOND_BASE],
]
CONFIG = """config_version=5
[application]
config/name="Geometry"
run/main_scene="res://start.tscn"
[rendering]
renderer/rendering_method="gl_compatibility"
"""
SCENE = """[gd_scene load_steps=2 format=3]
[ext_resource type="Script" path="res://coords.gd" id="1"]
[node name="Probe" type="Node"]
script = ExtResource("1")
"""
SCRIPT = (
    """extends Node
func _ready():
    print("VERSION ", Engine.get_version_info().string)
"""
    + effects.TRIANGLE_QUERY
    + """    get_tree().quit(0)
"""
)


def verify(words):
    assert len(words) == 6 and all(type(n) is int and 0 <= n < 2**32 for n in words)
    raw, shifted = [effects.signed_area(words, move) for move in (False, True)]
    assert raw == 0.0 and shifted > 0.0, (raw, shifted)
    return shifted


def engine_indices(path, digest, version, home, batch, *, ordered=False):
    """Use an empty project, including an empty global class list on the export template."""
    env = isolated_home(home)
    exe = home / "engine"
    shutil.copy(path, exe)
    assert sha256(exe.read_bytes()).hexdigest() == digest
    (home / ".godot").mkdir()
    (home / ".godot/global_script_class_cache.cfg").write_text("list=[]\n")
    for name, body in [
        ("project.godot", CONFIG),
        ("start.tscn", SCENE),
        ("coords.gd", SCRIPT.format(suffix="" if ordered else ".size()")),
    ]:
        (home / name).write_text(body)
    env["GW2_TRIANGLES"] = json.dumps(batch)
    result = subprocess.run(
        [exe, "--headless", "--quit-after", "120"],
        env=env,
        cwd=home,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=30,
        check=True,
    )
    lines = result.stdout.splitlines()
    assert not any("ERROR:" in line for line in lines)
    assert [s for s in lines if s.startswith("VERSION ")] == [
        f"VERSION {version}-stable (official)"
    ]
    [indices] = [json.loads(s[10:]) for s in lines if s.startswith("TRIANGLES ")]
    return indices


def check_engine(path, digest, version, home):
    # Reversing the winding preserves zero raw area on these inputs.
    rows = [ORIGINAL, *PLAYER]
    reversed_rows = [row[:2] + row[4:] + row[2:4] for row in rows]
    for forward, back in zip(rows, reversed_rows, strict=True):
        assert effects.signed_area(back, False) == 0
        assert effects.signed_area(back, True) == -verify(forward)
    normal = list(struct.unpack("<6I", struct.pack("<6f", 0, 0, 1, 0, 0, 1)))
    # At (12, 8) use a height of one binary32 step. The translated
    # determinant spans the second-pass cutoff while the raw area stays zero.
    cutoff = struct.unpack("<f", struct.pack("<I", 0x3727C5AC))[0]
    edge = list(struct.unpack("<6I", struct.pack("<6f", 12, 8, 12 + cutoff * 2**20, 8, 12, 8 + 2**-20)))
    boundary = [edge[:2] + [edge[2] + i] + edge[3:] for i in (-1, 0, 1)]
    assert all(effects.signed_area(w, False) == 0 for w in boundary)
    low, equal, high = [2 * effects.signed_area(w, True) for w in boundary]
    assert low < equal == cutoff < high < min(2 * verify(w) for w in rows)
    batch = [*rows, *reversed_rows, normal, [0] * 6, *boundary]
    indices = engine_indices(path, digest, version, home, batch)
    assert indices == [[0, 3]] * 7 + [[3, 3]] * 9 + [[3, 3], [3, 3], [0, 3]], indices
    print(version, "below, at and above", equal, indices[-3:])
    print(version, "7 rejections, 7 translated, 7 reversed, 2 controls")


# Passive variant of the controlled substitutions in effect_scene. In the
# rebuilt library we do not assume an offset for the effect table.
DRAW_TRACE = r"""
(() => {
    const drawers = new Map(), draws = {entity:0, effect:0};
    for (const [kind, entry] of Object.entries(CFG.drawers)) {
        Interceptor.attach(modBase.add(entry), {
            onEnter(args) {
                if (drawers.has(this.threadId)) throw Error("nested drawer");
                drawers.set(this.threadId, {kind, draw:++draws[kind], owner:args[0]});
                if (draws[kind] === 1) send({kind:"drawer", source:kind});
            },
            onLeave() { drawers.delete(this.threadId); }
        });
    }
    function points(array) {
        const data = array.add(8).readPointer();
        if (data.isNull() || data.sub(16).readU64().toNumber() !== 3) return null;
        return Array.from({length:6}, (_, i) => data.add(4*i).readU32());
    }
    function matches(d, words) {
        if (!IS_ORIG || d.kind !== "effect" || !words) return [];
        const buf = new ArrayBuffer(4), f32 = new Float32Array(buf), u32 = new Uint32Array(buf);
        function at(p) { f32[0] = p.readDouble(); return u32[0]; }
        function pair(p) { return [0,8].map(i => p.add(i).readU64().toString(16)); }
        const t = d.owner.add(CFG.effectTable);
        const ctrl = t.readPointer(), mask = t.add(8).readU64().toNumber();
        const size = t.add(24).readU64().toNumber(), found = [];
        if (size < 1 || size > 1024 || mask > 4095) throw Error("invalid group count");
        let visited = 0;
        for (let k=0; k<=mask; k++) {
            if (ctrl.add(k).readU8() >= 128) continue;
            ++visited;
            const b = ctrl.sub(64 * (1+k)), p = b.add(16).readPointer();
            const len = b.add(24).readU64().toNumber();
            if (len > 2048) throw Error("invalid particle count");
            for (let i=0; i<len; i++) {
                const q = p.add(48*i);
                if (q.add(40).readU8() !== 1 || at(q) !== words[0] || at(q.add(8)) !== words[1]) continue;
                found.push({group:b.readU32(), start:b.add(48).readU32(), center:pair(b.add(32)),
                            i, tip:pair(q), delta:pair(q.add(16)), birth:q.add(32).readU32(),
                            span:q.add(36).readU32()});
            }
        }
        if (visited !== size) throw Error("group count mismatch");
        return found;
    }
    let submissions = 0;
    Interceptor.attach(ptr(0x3ba2880), {
        onEnter(args) {
            const d = drawers.get(this.threadId);
            if (!d) return;
            if (d.submission) throw Error("nested polygon");
            d.submission = ++submissions;
            d.words = points(args[2]);
            if (submissions === 1) send({kind:"drawer", source:"submission"});
            this.draw = d;
        },
        onLeave() { if (this.draw) this.draw.submission = 0; }
    });
    Interceptor.attach(ptr(0x3ba2c28), {onEnter() {
        const d = drawers.get(this.threadId);
        if (!d || !d.submission) throw Error("unattributed polygon");
        const w = points(this.context.rbx);
        if (!w || !d.words || w.some((v,i) => v !== d.words[i])) throw Error("polygon changed");
        send({kind:"rejection", source:d.kind, draw:d.draw, submission:d.submission,
              words:w, candidates:matches(d,w)});
    }});
})();
"""


def probe_entries(target, client_dir):
    from entity_ring_scene import NATIVE, SUFFIXES, symbols
    from id_lifetime_evidence import GODOT_SHA

    assert GODOT_SHA == effects.ENGINE
    if target == "original":
        sites = dict(entity=NATIVE["draw"], effect=effects.NATIVE["draw"])
    else:
        assert target == "rebuilt"
        suffixes = dict(
            entity=SUFFIXES["draw"],
            effect="EffectDrawer as godot_core::gen::classes::control::re_export::IControl>::draw",
        )
        sites, _ = symbols(client_dir / "libgw2_rebuild.so", suffixes, ())
    assert len(set(sites.values())) == 2
    return dict(drawers=sites, effectTable=effects.NATIVE["runtime"])


def report(target, events):
    """A missing observation or even one matched rejection must fail the live run."""
    from replay_polygons import doubles

    reached = set()
    rejected = 0
    for event in events:
        source = event["source"]
        if event["kind"] == "drawer":
            assert source not in reached
            reached.add(source)
            continue
        assert event["kind"] == "rejection" and source in reached and "submission" in reached
        assert source in ("entity", "effect") and event["draw"] > 0 and event["submission"] > 0
        words = event["words"]
        assert len(words) == 6 and all(type(n) is int and 0 <= n < 2**32 for n in words)
        candidates = event["candidates"]
        assert not candidates or (target == "original" and source == "effect")
        exact = [c for c in candidates if list(polygon(doubles(c["tip"]), doubles(c["center"]))) == words]
        areas = [effects.signed_area(words, move) for move in (False, True)]
        print("rejected polygon", target, source, event["draw"], event["submission"], words,
              "areas", areas, flush=True)
        if target == "original" and source == "effect":
            print("tip candidates", len(candidates), "exact", exact, flush=True)
        rejected += 1
    print("live polygons", target, sorted(reached), "rejected", rejected, flush=True)
    return reached == {"entity", "effect", "submission"} and rejected == 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--client", required=True, type=Path, help="Linux debug project")
    args = ap.parse_args()
    if not __debug__ or {name for _, name in socket.if_nameindex()} != {"lo"}:
        ap.error("use an isolated loopback network and enable assertions")
    assert list(polygon(TIP, CENTER)) == ORIGINAL
    print("translated areas", [verify(w) for w in [ORIGINAL, *PLAYER]])
    staging = REPO_ROOT / ".agent-work"
    staging.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging) as d:
        check_engine(GAME / "Graphwar.x86_64", DISTRIBUTED, "4.7", Path(d) / "stock")
        check_engine(GODOT, effects.ENGINE, "4.7.2", Path(d) / "editor")
    dx, dy = (t - c for t, c in zip(TIP, CENTER, strict=True))
    assert (CENTER[0] + dx, CENTER[1] + dy) == TIP
    frame = effects.Frame(
        CENTER, [(0.1, 0.1, 1), (dx, dy, 1), (0.5, 0.2, 1)], ["polygon"] * 3, [ORIGINAL]
    )
    effects.compare(args.client, frame, False)


if __name__ == "__main__":
    main()
