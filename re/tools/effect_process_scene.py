#!/usr/bin/env python3
"""Compare guards in real EffectDrawer::process and tick callbacks."""
import argparse
from collections import Counter
from itertools import zip_longest
import gzip
import json
from pathlib import Path
import subprocess

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, isolated_home, pair
from replay_start_scene import REPLAY_READY, trace_selection

SCENE = REPLAY_READY + r'''
    button.emit_signal("pressed")
    for i in 16:
        await process_frame
    if not main.find_child("PlayScreen", true, false).is_visible_in_tree():
        quit(3)
        return
    press("play_pause")
    for i in 72:
        await process_frame
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP

NATIVE = dict(process=0x4e2f80, redraw=0x4e35ec, rng=0x750180, build=0x4ea690,
              cache=0x4e2b1d, step=0x4e2b63, runtime=48)
SUFFIXES = dict(
    process="EffectDrawer as godot_core::gen::classes::control::re_export::IControl>::process",
    rng="rand::rngs::thread::thread_rng",
    redraw="CanvasItem>::queue_redraw",
    backend="GraphwarRootNode>::get_graphwar_backend",
    tick="EffectDrawer>::on_tick",
    step="EffectDrawer>::step_effect",
)

CLOCK_NAMES = {
    "root": "GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::process",
    "toggle": "GraphwarReplayPlayer>::toggle_pause",
    "instant": "graphwar_tick_handler::read_clock",
}

JS = r'''
const base = Process.getModuleByName(library).base;
const watch = (name, handlers) => Interceptor.attach(base.add(at[name]), handlers);
const guard = p => p.add(16).readS64().toNumber();
let frame, tick, seq = 0, play = null, mainTid = null;
if (schedule) {

watch("root", {onEnter() { mainTid = this.threadId; ++seq; }});
watch("toggle", {onEnter() {
    if (play !== null || this.threadId !== mainTid) throw Error("unexpected toggle");
    play = seq;
}});
// Restrict the Linux Instant hook to the tick handler and replay callers.
const returns = new Set([0x5196df, 0x519465, 0x519545, 0x3d6685, 0x3d66b0,
                         0x3d699a, 0x3d60ea, 0x3d60f6]);
if (shift !== null) watch("instant", {
    onEnter() {
        this.use = this.threadId === mainTid &&
            (!original || returns.has(this.returnAddress.sub(base).toUInt32()));
    },
    onLeave(ret) {
        if (!this.use) return;
        const i = play === null ? 0 : seq - play;
        const ns = (i + (i >= 65 ? shift : 0)) * 16666667;
        ret.replace(ptr(1000 + Math.floor(ns / 1e9)));
        this.context.rdx = ptr(ns % 1e9);
    }
});
}

watch("process", {
    onEnter(args) {
        if (frame !== undefined) throw Error("recursive process");
        frame = {tid:this.threadId, rng:0, builds:[], runtime: args[0].add(at.runtime)};
    },
    onLeave() {
        if (frame.redraw === undefined) throw Error("missing queue_redraw");
        send(["process",frame.groups,frame.redraw,guard(frame.backend),frame.rng,frame.builds]);
        frame = undefined;
    }
});
watch("build", {
    onEnter() { if (frame) this.before = frame.rng; },
    onLeave() { if (this.before !== undefined) frame.builds.push(frame.rng - this.before); }
});
watch("rng", {onEnter() {
    if (frame && frame.tid === this.threadId) frame.rng++;
}});
watch("redraw", {onEnter() {
    if (!frame) return;
    if (frame.redraw !== undefined) throw Error("duplicate queue_redraw");
    if (original) frame.backend = this.context.r14;
    if (schedule) {
        const rc = frame.runtime.add(56).readPointer();
        if (!rc.isNull()) {
            // Option<Instant>::None uses different nanosecond niches in the two toolchains.
            const paused = rc.add(64).readU32() !== (original ? 1000000000 : 0xffffffff);
            send(["clock", seq, play, rc.add(88).readU32(), paused]);
        }
    }
    frame.redraw = guard(frame.backend);
    frame.groups = frame.runtime.add(24).readU64().toNumber();
}});
if (original) {
    watch("cache", {onEnter() {
        tick = this.context.rax.add(48);
    }});
} else {
    watch("backend", {onLeave(ret) {
        if (frame && !frame.backend) frame.backend = ptr(ret.toString());
    }});
    watch("tick", {
        onEnter(args) { tick = args[0].add(at.runtime); },
        onLeave() { tick = undefined; }
    });
}
watch("step", {onEnter() {
    if (!schedule && !tick) return;
    const start = schedule ? this.context.rdi.add(40).readU32() : null;
    if (schedule && frame) {
        send(["catchup", this.context.rdx.toUInt32(), start]);
        return;
    }
    if (!tick) throw Error("tick cache unavailable");
    const table = tick.add(48).readPointer();
    const clock = tick.add(56).readPointer();
    if (!table.add(24).equals(this.context.rsi)) throw Error("uncached obstacles");
    const now = this.context.rdx.toUInt32();
    send(["step",now,guard(table),guard(clock),clock.add(88).readU32(), start]);
}});
'''


def recording(home):
    path = home / "effects.gz"
    records = [
        (100, {"GameNameInfo": {"game_name": "local"}}),
        (101, {"GameStateInfo": {"game_state": "ExecutingResults"}}),
    ]
    names = ("ExplosionEffect", "DeathEffect", "SparkEffect", "AshEffect")
    for i, kind in enumerate(names):
        start = 123 + i * 4
        records.append((start, {"EffectInfo": {"effect_id": 42+i, "effect_type": kind,
                                               "start_tick": start, "pos_x": 0., "pos_y": 0.}}))
    records.append((360, {"GameStateInfo": {"game_state": "EndingGame"}}))
    with gzip.open(path, "wt", encoding="utf-8") as out:
        for tick, event in records:
            out.write(json.dumps(dict(tick=tick, event=event), separators=(',', ':')) + '\n')
    return path


def constructor(lines):
    # The offline instantiation by value is not the one called by the drawer.
    endings = tuple(
        f" <gw2_rebuild::effect_drawer::{scope}EffectData>::new{param}"
        for scope in ("", "particles::")
        for param in ("", "::<&mut rand::random<f64>>")
    )
    hits = [row.split()[0] for row in lines if row.endswith(endings)]
    if len(hits) != 1:
        raise ValueError(f"expected one drawer constructor, found {hits}")
    return int(hits[0], 16)


def trace(home, exe, project=None, clock=None):
    go = home / "go"
    env = isolated_home(home)
    env.update(GW2_GO=str(go), GW2_REPLAY=str(recording(home)))
    src = home / 'particles.gd'
    src.write_text(SCENE)
    cmd = [*exe, "--headless", "--disable-crash-handler", "--script", src,
           "--max-fps", "60", "--", "--broker-address=127.0.0.1:9", "--logger-port=0",
           "--crash-report-address=127.0.0.1:9"]
    if project:
        library = "libgw2_rebuild.so"
        at = {"runtime": 56}
        syms = subprocess.check_output(["nm", "-CS", project / library], text=True).splitlines()
        at["build"] = constructor(syms)
        names = SUFFIXES if clock is None else {**SUFFIXES, **CLOCK_NAMES}
        for name, suffix in names.items():
            found = [row.split()[0] for row in syms if row.endswith(suffix)]
            assert len(found) == 1, (name, found)
            at[name] = int(found[0], 16)
    else:
        library, at = "libgraphwarrust.so", NATIVE
        if clock is not None:
            # Hook the shared entry to include catch-up during construction.
            at = dict(at, root=0x3a5760, toggle=0x3d6080, instant=0x8f3a10, step=0x4eb450)
    shift = int(clock) if clock not in (None, "wall") else None
    args = json.dumps(dict(at=at, library=library, original=not project,
                           schedule=clock is not None, shift=shift))
    js = "const {at, library, original, schedule, shift} = " + args + ";\n" + JS
    rows, log, status = trace_selection(home, cmd, env, go, js)
    if status or "DONE" not in log.splitlines() or "ERROR:" in log or "panicked at" in log:
        raise RuntimeError(log[-900:])
    assert rows and all(m["type"] == "send" for m in rows), [m for m in rows if m["type"] != "send"][:2]
    return [m["payload"] for m in rows]


def check(rows, label, old=False):
    redraws, steps, groups, builds = 0, 0, set(), []
    expected = int(not old)
    for name, *args in rows:
        if name == "process":
            count, backend, end, calls, made = args
            assert (backend, end) == (expected, 0), (label, args)
            assert calls == (1 if old else sum(made)), (label, args)
            builds.extend(made)
            groups.add(count)
            redraws += 1
        else:
            assert name == "step", name
            now, obstacles, clock, value, _ = args
            assert (obstacles, clock, value) == (1, expected, now), (label, args)
            steps += 1
    assert 0 in groups and 4 in groups and steps, (label, groups, steps)
    assert builds == ([0] * 4 if old else [160, 192, 384, 192]), (label, builds)
    print(f"{label}: {redraws} redraws, {steps} steps, thread_rng per constructor {builds}")


def frames_by_tick(rows, label, shift):
    # Keep the original borrow/address/tick and constructor checks intact.
    check([r for r in rows if r[0] in ('process', 'step')], label)
    frames, steps, births = [], [], []
    clock, first, toggle = None, None, None
    counts = Counter()
    for row in rows:
        kind, *v = row
        if kind == "clock":
            assert clock is None
            clock = v
        elif kind == "step":
            steps.append((v[0], v[-1]))
            counts[v[-1]] += 1
        elif kind == "catchup":
            births.append(tuple(v))
        elif kind == "process":
            if clock is None:
                assert not frames and not steps and not births and not v[0] and not v[-1]
                continue  # The Frida readiness barrier can leave pre-client redraws.
            seq, play, now, paused = clock
            if first is None:
                first = seq
            assert seq == first + len(frames), (label, seq, first, len(frames))
            assert paused == (play is None), (label, clock)
            if play is not None:
                if toggle is None:
                    toggle = seq
                assert play == toggle, (label, clock)
                i = seq - play
                if shift != "wall":
                    expect = 101 + i + (int(shift) if i >= 65 else 0)
                    assert now == expect, (label, "frame", i, "clock", now, "expected", expect)
            assert len(births) == len(v[-1]) and all(t == now for t, _ in births)
            assert all(a[0] <= b[0] for a, b in zip(steps, steps[1:])), (label, steps)
            # Keep tick order and multiplicity. Only hash bucket order inside one tick is immaterial.
            frames.append((now, paused, v[0], v[-1], births, sorted(steps)))
            clock, steps, births = None, [], []
        else:
            raise AssertionError(row)
    assert clock is None and not steps and not births and toggle is not None
    assert [s for f in frames for _, s in f[4]] == [123, 127, 131, 135]
    print(label, "client frames", len(frames), "paused", toggle-first, "last tick", frames[-1][0],
          "catchup (now,start)", [b for f in frames for b in f[4]], "steps by start", sorted(counts.items()))
    if shift != "wall":
        delta = int(shift)
        assert (len(frames), toggle - first, frames[-1][0]) == (89, 16, 173 + delta)
        assert counts == {123: 24, 127: 45 + delta, 131: 41 + delta, 135: 37 + delta}
        assert all(now == start + 1 for f in frames for now, start in f[4])
    return frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--baseline', action='store_true', help='expect 945e5a45 on the rebuilt side')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client',
                        help='project with a debug library and symbols (research or player-build)')
    parser.add_argument('--clock', choices=['-1', '0', '1', 'wall'],
                        help="Hold, keep or add a tick at replay frame 65. Wall time is diagnostic only.")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O to retain assertions")
    if args.clock is not None and args.baseline:
        parser.error("--clock requires --check")
    with pair(args.client) as (work, original, debug):
        a = trace(work / 'original', original, clock=args.clock)
        b = trace(work / 'debug', debug, args.client, clock=args.clock)
    if args.clock is None:
        check(a, 'Linux')
        check(b, 'debug', args.baseline)
        return
    left = frames_by_tick(a, "Linux", args.clock)
    right = frames_by_tick(b, "debug", args.clock)
    for i, (x, y) in enumerate(zip_longest(left, right)):
        if x != y:
            print("first differing client frame", i, "Linux", x, "debug", y)
            if args.clock != "wall":
                raise SystemExit(1)
            return
    print("paired frames agree", len(left))


if __name__ == '__main__':
    main()
