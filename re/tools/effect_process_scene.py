#!/usr/bin/env python3
"""Compare guards in real EffectDrawer::process and tick callbacks."""
import argparse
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
    backend="EffectDrawer>::live_backend",
    tick="EffectDrawer>::on_tick",
    step="EffectDrawer>::step_effect",
)

JS = r'''
const base = Process.getModuleByName(library).base;
const watch = (name, handlers) => Interceptor.attach(base.add(at[name]), handlers);
const guard = p => p.add(16).readS64().toNumber();
let frame, tick;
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
    if (!tick) return;
    const table = tick.add(48).readPointer();
    const clock = tick.add(56).readPointer();
    if (!table.add(24).equals(this.context.rsi)) throw Error("uncached obstacles");
    const now = this.context.rdx.toUInt32();
    send(["step",now,guard(table),guard(clock),clock.add(88).readU32()]);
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


def trace(home, exe, project=None):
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
        builds = [line.split()[0] for line in syms if any(
            f" <gw2_rebuild::effect_drawer::{scope}EffectData>::new::<&mut " in line
            for scope in ("", "particles::"))]
        assert len(builds) == 1, builds
        at["build"] = int(builds[0], 16)
        for name, suffix in SUFFIXES.items():
            found = [row.split()[0] for row in syms if row.endswith(suffix)]
            assert len(found) == 1, (name, found)
            at[name] = int(found[0], 16)
    else:
        library, at = "libgraphwarrust.so", NATIVE
    args = json.dumps(dict(at=at, library=library, original=not project))
    js = "const {at, library, original} = " + args + ";\n" + JS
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
            now, obstacles, clock, value = args
            assert (obstacles, clock, value) == (1, expected, now), (label, args)
            steps += 1
    assert 0 in groups and 4 in groups and steps, (label, groups, steps)
    assert builds == ([0] * 4 if old else [160, 192, 384, 192]), (label, builds)
    print(f"{label}: {redraws} redraws, {steps} steps, thread_rng per constructor {builds}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--baseline', action='store_true', help='expect 945e5a45 on the rebuilt side')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client',
                        help='project with a debug library and debug symbols')
    args = parser.parse_args()
    with pair(args.client) as (work, original, debug):
        check(trace(work / 'original', original), 'Linux')
        check(trace(work / 'debug', debug, args.client), 'debug', args.baseline)


if __name__ == '__main__':
    main()
