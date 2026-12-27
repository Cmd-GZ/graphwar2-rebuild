#!/usr/bin/env python3
"""Compare the replay button, one-shot players and moving trajectories in two Linux clients."""
import argparse
import gzip
import json
import subprocess
from pathlib import Path

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, isolated_home, pair


SCENE = r'''
    var report = []
    var generators = []
    for i in 3:
        await process_frame
    button.emit_signal("pressed")
    var paused := false
    # The setup pop can finish during the six pre-roll frames.
    for i in range(-6, 430):
        if i == 0:
            press("play_pause")
        await process_frame
        var tracks := []
        for n in main.get_children():
            if not n is AudioStreamPlayer or n.is_queued_for_deletion():
                continue
            if n.stream is AudioStreamGenerator:
                tracks.append(["humm", n.playing, n.stream.mix_rate, n.stream.buffer_length])
            if n.stream is AudioStreamMP3 and n.playing:
                tracks.append([n.stream.resource_path.get_file(), n.volume_db])
        if not report or tracks != report[-1]:
            report.append(tracks)
        if not paused and active_generators(main).size() > 0:
            generators = active_generators(main)
            press("play_pause")
            for j in 9:
                await process_frame
            press("play_pause")
            paused = true
        if paused and tracks.is_empty() and i > 320:
            break
    print("RESULT ",JSON.stringify([paused,report,snapshot()]))
    FileAccess.open(go + ".cleanup", FileAccess.WRITE).close()
    await finish_audio(main, generators)
''' + AUDIO_CLEANUP


# (corrected expression, start, end, first non-moving tick) from audio_control_oracle.
PATHS = {"flat": ("0", -1.0, 1.0, 108), "slope": ("sin(x)+x/2", 0.0, 7.0, 132)}


def fixture(home, case):
    expression, start, end, _ = PATHS[case]
    records = []

    def emit(tick, tag, **payload):
        records.append(dict(tick=tick, event={tag: payload}))

    emit(1, "GameStateInfo", game_state="Connecting")
    emit(2, "GameStateInfo", game_state="Setup")
    emit(3, "GameNameInfo", game_name="audio")
    for soldier in range(210, 224):
        emit(4, "SoldierInfo", soldier_id=soldier, player_id=20)
    emit(5, "TeamInfo", entity_id=210, team="Team1")
    emit(8, "GameStateInfo", game_state="WaitingForFunctions")
    emit(15, "FunctionInfo", owner_id=210, function="x", corrected_function=expression)
    emit(16, "FunctionActive", owner_id=210, active_tick=100)
    emit(17, "FunctionPoints", owner_id=210, start_x=start, start_y=0.0, end_x=end)
    emit(20, "GameStateInfo", game_state="ExecutingResults")
    for i, (kind, tick) in enumerate([("Explosion", 101), ("Death", 101), ("Spark", 150)]):
        emit(21, "EffectInfo", effect_id=400 + i, pos_x=2.0, pos_y=-3.0,
             effect_type=kind + "Effect", start_tick=tick)
    emit(175, "EntityRemoved", entity_id=213)
    emit(210, "GameStateInfo", game_state="EndingGame")
    path = home / "synthetic.gz"
    with gzip.open(path, "wt") as stream:
        for r in records:
            stream.write(json.dumps(r, separators=(",", ":")) + "\n")
    return path


def traced_scene(ready):
    """Park the main thread at a frame boundary until trace_selection installs every hook."""
    wait = '    while not FileAccess.file_exists(go):\n        await process_frame\n'
    if ready.count(wait) != 1:
        raise ValueError('missing or ambiguous replay gate')
    return ready.replace(wait, """    var deadline := Time.get_ticks_msec() + 10000
    while not FileAccess.file_exists(go):
        if Time.get_ticks_msec() >= deadline:
            push_error("Timed out installing audio hooks")
            quit(6)
            return
        OS.delay_msec(5)
""") + SCENE


def run(home, program, script, trace, case):
    from replay_start_scene import trace_selection

    go = home / "go"
    env = dict(isolated_home(home), GW2_GO=str(go), GW2_REPLAY=str(fixture(home, case)))
    cmd = [*program, "--headless", "--disable-crash-handler", "--script", script,
           "--max-fps", "100", "--", "--broker-address=127.0.0.1:9", "--logger-port=0",
           "--crash-report-address=127.0.0.1:9"]
    if trace:
        trace = 'const gate = ' + json.dumps(str(go)) + ';\n' + trace
    rows, log, status = trace_selection(home, cmd, env, go, trace)
    for i, message in enumerate(rows):
        if message["type"] != "send":
            frames = [j for j, row in enumerate(rows)
                      if row["type"] == "send" and isinstance(row["payload"][0], bool)]
            print(home.name, "trace error", i, "completed pumps before/after",
                  sum(j < i for j in frames), sum(j > i for j in frames), message, flush=True)
            break
    if status or "ERROR:" in log or "panicked at" in log or "RESULT " not in log or "DONE" not in log:
        raise RuntimeError(f"{home.name}: {log[-1950:]}")
    data, = [json.loads(line[7:]) for line in log.splitlines() if line.startswith("RESULT ")]
    assert all(m["type"] == "send" for m in rows), [m for m in rows if m["type"] != "send"][:2]
    return data, [m["payload"] for m in rows]


TRACE = r'''
let available, vector, listener, samples = null;
const original = lib === 'libgraphwarrust.so';
const main = Process.mainModule;
const pcm = Memory.alloc(4096*8);
const base = Process.getModuleByName(lib).base;
const watch = (name, handlers) => Interceptor.attach(base.add(sites[name]), handlers);
const borrow = p => p ? p.add(16).readS64().toNumber() : null;
const strong = p => p ? p.readU64().toNumber() : null;
let frame, current;
let entered = 0, left = 0, pumps = 0, frameTid = null, aw = null;

function unexpected(ctx, why) {
    // Only touch the scene's phase markers when the trace is already invalid.
    let phase = 'unknown';
    for (const [suffix, name] of [['.cleanup','cleanup'], ['', 'go'], ['.ok','attaching']]) {
        try {
            new File(gate + suffix, 'rb').close();
            phase = name;
            break;
        } catch (_) {}
    }
    throw Error(why + ' ' + JSON.stringify({phase, entered, left, pumps, pid:Process.id,
        tid:ctx.threadId, frameTid, frame:!!frame, active:current ? current.tid : null,
        depth:ctx.depth, caller:ctx.returnAddress.sub(base).toString(), aw}));
}

let relay = null;
const counts = p => [strong(p), strong(p.add(8)), borrow(p)];
for (const [i, addr] of sites.closures.entries()) {
    Interceptor.attach(base.add(addr), {
        onEnter(args) {
            if (relay) throw Error("nested audio dispatch");
            const owner = args[0].readPointer();
            relay = {i, owner, event: ptr(args[1].toString()), n: [counts(owner)]};
        },
        onLeave() {
            if (!relay || relay.i !== i || relay.n.length !== 3) throw Error("incomplete callback " + i);
            send(["callback", i, relay.n.concat([counts(relay.owner)])]);
            relay = null;
        }
    });
    Interceptor.attach(base.add(sites.callbacks[i]), {onEnter(args) {
        if (!relay || relay.i !== i || !args[0].equals(relay.owner.add(24)) ||
            !args[1].equals(relay.event) || relay.n.length !== 2) throw Error("event mismatch " + i);
        relay.n.push(counts(relay.owner));
    }});
}
watch("weak", {onEnter(args) {
    if (!relay || !args[2].equals(relay.event) || !args[0].equals(relay.owner) ||
        !args[1].equals(base.add(sites.callbacks[relay.i]))) throw Error("bad callback target");
    relay.n.push(counts(relay.owner));
}});

// The original 0x8a4d01 has just resolved PackedVector2Array.push_back.
// Observe the same Godot builtin in both processes, without decoding CowData.
function trackPush(address) {
    if (!Process.getModuleByAddress(address).base.equals(main.base)) throw Error("builtin outside engine");
    send(['method', address.sub(main.base).toUInt32()]);
    listener = Interceptor.attach(address, {onEnter(args) {
        if (!current || current.tid !== this.threadId || samples === null) return;
        if (!vector) vector = ptr(args[0].toString());
        if (!vector.equals(args[0]) || args[3].toInt32() !== 1 || samples >= 4096)
            throw Error('bad push ' + samples);
        const value = args[1].readPointer();
        if (value.readU32() !== value.add(4).readU32()) throw Error('channel');
        pcm.add(samples * 8).writeU64(value.readU64());
        ++samples;
    }});
    Interceptor.flush();
}
if (original) {
    Interceptor.attach(base.add(0x8a4d01), function() {
        if (current && !listener) trackPush(this.context.rax);
    });
} else {
    trackPush(main.base.add(offset));
}
watch("frame", {
    onEnter(args) {
        if (frame) unexpected(this, "nested frame");
        ++entered;
        frameTid = this.threadId;
        frame = ptr(args[0].toString());
    },
    onLeave() {
        if (current || entered !== pumps) unexpected(this, "incomplete audio frame");
        ++left;
        frame = null;
    }
});
if (!original) watch("aw", {
    onEnter() { aw = {tid:this.threadId, caller:this.returnAddress.sub(base).toString()}; },
    onLeave() { aw = null; }
});
watch("audio", {
    onEnter(args) {
        ++pumps;
        if (!frame || current || frameTid !== this.threadId || pumps !== entered)
            unexpected(this, "unexpected pump");
        const a = frame.add(layout.audio_control).readPointer();
        const b = frame.add(layout.backend).readPointer();
        const index = args[0].equals(a.add(24)) ? 0 : 1;
        if (!args[index].equals(a.add(24)) || !args[index+1].equals(b.add(24)))
            throw Error("unexpected owner");
        const ready = !b.add(24+layout.client).readPointer().isNull();
        current = {tid:this.threadId, calls:[], a, b, ready, index};
        this.started = true;
        note("enter");
    },
    onLeave() {
        if (!this.started) return; // Failed entry already threw. Preserve any outer pump.
        note("leave");
        send([current.ready, current.index, current.calls]);
        current = null;
    }
});

function note(name) {
    const c = current, lock = c.fm ? c.fm.add(24+layout.data).readPointer() : null;
    c.calls.push([name, borrow(c.a), borrow(c.b), borrow(c.fm), borrow(c.clock),
                  strong(c.fm), strong(c.clock), strong(lock),lock ? lock.add(16).readU32() : null,
                  c.clock ? c.clock.add(24+layout.current_tick).readU32() : null,
                  c.clock ? c.clock.add(24+layout.frozen_now+8).readU32() : null,
                  c.a.add(40).readU64().toNumber()]);
}

for (const name of ["fm", "clock"]) {
    watch(name, {
        onEnter(args) {
            if (!current || current.tid !== this.threadId) return;
            this.use = true;
        },
        onLeave(ret) {
            if (!this.use) return;
            if (current[name] && !current[name].equals(ret)) throw Error("replaced module");
            current[name] = ptr(ret.toString());
            note(name);
        }
    });
}
for (const name of ["no_fade", "play", "playback", "available", "push", "is_playing", "stream", "volume"]) {
    if (!(name in sites)) continue;
    watch(name, {onEnter(args) {
        if (!current || current.tid !== this.threadId) return;
        this.use = true;
        note(name);
        if (name === "push") {
            if (samples === null || (vector && !args[1].equals(vector))) throw Error('wrong buffer');
            const bits = samples ? Array.from(new Uint32Array(pcm.readByteArray(samples * 8))) : [];
            send(['pcm', available, bits]);
            samples = null;
        }
    }, onLeave(ret) {
        if (name === 'available' && this.use) {
            available = ret.toInt32();
            samples = 0;
            vector = null;
        }
    }});
}
Interceptor.flush();
'''


def hooks(client, offset):
    from replay_start_scene import LINUX, debug_layout

    lib = LINUX['library']
    layout = dict(LINUX['layout'], data=24, current_tick=64, frozen_now=32)
    sites = dict(frame=LINUX['symbols']['frame'], audio=LINUX['symbols']['audio'], fm=0x46bb90,
                 clock=0x46aa50, no_fade=0x456f80, play=0x8ae4c0, is_playing=0x8adc70,
                 playback=0x8ae1e0, available=0x8ba840, push=0x8ba630,
                 weak=0x3d1df0, closures=[0x4bf400, 0x4bf420, 0x4bf460, 0x4bf440],
                 callbacks=[0x4bf090, 0x4bf340, 0x4bf480, 0x4bef20])
    if client:
        lib = 'libgw2_rebuild.so'
        so = client / lib
        layout = debug_layout(so, {
            'gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager': ('data',),
            'gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler': ('current_tick', 'frozen_now')})
        names = subprocess.check_output(['nm', '-C', '--defined-only', so], text=True).splitlines()

        def address(suffix, owner=''):
            hits = [int(line.split()[0], 16) for line in names if ' t <' in line and '{' not in line
                    and line.endswith(suffix) and owner in line]
            assert len(hits) == 1, (suffix, owner, hits)
            return hits[0]

        module = 'GraphwarModuleContainer>::get_module::<gw2_rebuild::'
        sites = dict(frame=address('::INode>::process', 'GraphwarRootNode as '),
                     aw=address('::GraphwarRootNode>::pump_audio_frame'),
                     audio=address('::GraphwarAudioControl>::process'),
                     fm=address(module + 'graphwar_function_manager::GraphwarFunctionManager>'),
                     clock=address(module + 'graphwar_tick_handler::GraphwarTickHandler>'),
                     no_fade=address('GraphwarFunctionManager>::get_active_functions_on_tick_no_fade'),
                     play=address('AudioStreamPlayer>::play'),
                     is_playing=address('AudioStreamPlayer>::is_playing'),
                     playback=address('AudioStreamPlayer>::get_stream_playback'),
                     available=address('AudioStreamGeneratorPlayback>::get_frames_available'),
                     push=address('AudioStreamGeneratorPlayback>::push_buffer'))
        # The four closure numbers follow registration order on the pinned toolchain.
        handlers = ('effect_info_event', 'soldier_info_event', 'entity_removed_event', 'game_state_event')
        sites['callbacks'] = [address('::GraphwarAudioControl>::' + name)
                              for name in handlers]
        sites['weak'] = address('::GraphwarAudioControl, &gw2_rebuild::graphwar_event::GraphwarEvent>',
                                'WeakCaller>::call::<gw2_rebuild::graphwar_audio_control::GraphwarAudioControl,')
        sites['closures'] = []
        for i in range(4):
            suffix = '::subscribe_to_events::{closure#%d}' % i
            entry, = [int(row.split()[0], 16) for row in names
                      if ' t <gw2_rebuild::graphwar_audio_control::GraphwarAudioControl>' in row
                      and row.endswith(suffix)]
            sites['closures'].append(entry)
        for key, method in (('stream', 'get_stream'), ('volume', 'get_volume_db')):
            if any(row.endswith('AudioStreamPlayer>::' + method) for row in names):
                sites[key] = address('AudioStreamPlayer>::' + method)
    config = dict(layout=layout, sites=sites, lib=lib, offset=offset)
    return 'const {layout,sites,lib,offset} = ' + json.dumps(config) + ';\n' + TRACE


RUN = 1_000_000_000
SOUNDS = {"pop.mp3": 0, "explosion.mp3": -15, "spark.mp3": -15, "unpop.mp3": -5}


def check_ui(result):
    """Compare starts and gains. MP3 completion frames depend on the mixer thread."""
    paused, snapshots, screens = result
    assert paused and screens['PlayScreen'] and not screens['master_mute'], result
    active, starts = set(), []
    for tracks in snapshots:
        current = set()
        for name, *params in tracks:
            if name == 'humm':
                assert params[:2] == [True, 16000] and abs(params[2] - 0.1) < 1e-7, tracks
            else:
                assert name in SOUNDS and params == [SOUNDS[name]], tracks
            assert name not in current, tracks
            current.add(name)
            if name not in active:
                starts.append(name)
        active = current
    assert starts == ['pop.mp3', 'explosion.mp3', 'humm', 'spark.mp3', 'unpop.mp3'], starts
    assert 'humm' not in active
    return starts, screens


def check_frame(frame, previous, *, end, diagnostics=False, original=False):
    """Validate one call without requiring either client to render at a fixed tick rate."""
    ready, index, calls = frame
    assert isinstance(ready, bool) and calls, frame
    assert index == 0, 'audio receiver shifted by a hidden result parameter'
    assert all(len(c) == 12 and c[1:3] == [-1, 1] for c in calls), calls
    names = [c[0] for c in calls]
    if not ready:
        assert previous is None and names == ['enter', 'leave'] and calls[0][1:] == calls[1][1:]
        return None

    tick, nanos = calls[-1][9:11]
    assert tick >= (previous if previous is not None else 20), (tick, previous)
    assert 0 <= nanos <= RUN or (not original and nanos == 0xffffffff), nanos
    moving = 100 < tick < end
    frozen = nanos < RUN
    spawn = moving and previous is not None and previous <= 100
    pump = moving and not frozen
    first = previous is None
    due = first or any(previous < t <= tick for t in (101, 150, 176))
    count = calls[-1][6]  # Clock Rc base count varies independently of pause.
    assert count in (1, 2), count
    cursor = 0

    def expect(name, fm, clock, f_refs, t_refs, data=1, locked=0):
        nonlocal cursor
        assert cursor < len(calls), (tick, name, names)
        c = calls[cursor]
        cursor += 1
        assert c[0] == name, (tick, name, names)
        assert c[3:9] == [fm, clock, f_refs, t_refs, data, locked], (tick, c)
        if clock is not None:
            assert c[9:11] == [tick, nanos], c
        else:
            assert c[9:11] == [None, None], c

    expect('enter', None, None, None, None, None, None)
    expect('fm', 0, None, 2, None)
    expect('clock', 1, 0, 2, count + 1)
    expect('no_fade', 1, 1, 2, count + 1)
    if spawn:
        expect('play', 1, 1, 2, count + 1)
    expect('fm', 0, 0, 2, count)
    expect('clock', 1, 0, 2, count + 1)
    if pump:
        expect('playback', 1, 0, 2, count + 1)
        expect('available', 1, 0, 2, count + 1, 2, 1)
        expect('push', 1, 0, 2, count + 1, 2, 1)
    expect('clock', 0, 0, 1, count + 1)

    effects = names[cursor:-1]
    expected = ['play', 'stream', 'volume'] if diagnostics else ['play']
    assert [n for n in effects if n != 'is_playing'] == (expected if due else []), (tick, effects)
    if due:
        assert effects[0] == effects[-1] == 'is_playing', (tick, effects)
    if first:
        assert (tick, calls[0][-1], calls[-1][-1]) == (20, 14, 1)
        assert effects == ['is_playing', *expected] + ['is_playing'] * 14
    for name in effects:
        expect(name, 0, 1, 1, count + 1)
    expect('leave', 0, 0, 1, count)
    return tick, nanos, spawn, pump, due


def check_trace(frames, *, end, **opts):
    previous, empty, pushes, spawns, paused, plays = None, 0, [], [], [], []
    for frame in frames:
        record = check_frame(frame, previous, end=end, **opts)
        if record is None:
            empty += 1
            continue
        tick, nanos, spawn, pump, due = record
        if spawn:
            spawns.append(tick)
        if due:
            plays.append(tick)
        if pump:
            pushes.append(tick)
        if 100 < tick < end and nanos < RUN:
            paused.append((tick, nanos))
        previous = tick
    assert empty >= 3 and previous and previous >= 210, (empty, previous)
    assert pushes and len(plays) == 4 and spawns == [plays[1]] and pushes[0] == spawns[0], (spawns, plays, pushes)
    assert len(paused) == 9 and len(set(paused)) == 1, paused
    return spawns[0], (f'{len(frames)} frames, {empty} without client, one-shots at {plays}, '
                       f'{len(pushes)} buffers at {min(pushes)}..{max(pushes)}, 9 paused frames')


def check_callbacks(callbacks):
    """Validate subscription order, direct method pointers and the observed Rc/RefCell transitions."""
    order = [3] * 3 + [1] * 14 + [3, 3, 0, 0, 0, 2, 3]
    assert [i for i, _ in callbacks] == order, callbacks
    # Closure, WeakCaller, handler, return. Include the implicit weak reference.
    for i, counts in callbacks:
        assert counts == [[1, 6, 0], [1, 7, 0], [2, 7, -1], [1, 6, 0]], (i, counts)


def unpack(rows):
    """Keep sample words in memory only. Every audio buffer belongs to the next pump record."""
    frames, words = [], []
    method = pending = None
    for row in rows:
        if row[0] == 'method':
            assert method is None
            method = row[1]
        elif row[0] == 'pcm':
            _, available, bits = row
            assert pending is None and 0 <= available <= 4096 and len(bits) == available * 2
            assert bits[::2] == bits[1::2], 'stereo channels differ'
            pending = bits
        else:
            pumps = sum(c[0] == 'push' for c in row[2])
            assert pumps == int(pending is not None), 'missing or extra packed buffer'
            if pending is not None:
                words.extend(pending)
                pending = None
            frames.append(row)
    assert method is not None and pending is None
    return method, frames, words


def compare_pcm(original, rebuilt):
    """Mixer timings vary. Compare the entire overlapping prefix, without padding."""
    common = min(len(original), len(rebuilt))
    assert common >= 2 * 2047 and common % 2 == 0 and any(original[:common]), common
    for i in range(common):
        assert original[i] == rebuilt[i], f'stereo frame {i // 2}, channel {i % 2}'
    return common // 2


def main():
    from replay_start_scene import REPLAY_READY

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--player', action='store_true', help='Unstripped debug player, no diagnostics')
    mode.add_argument('--ui-only', action='store_true', help='No hooks, also works on optimized players')
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O or -OO to retain assertions")
    with pair(args.client, snapshot_client=True) as (work, orig, ours):
        script = work / 'audio_frame.gd'
        script.write_text(REPLAY_READY + SCENE if args.ui_only else traced_scene(REPLAY_READY))
        for case, (_, _, _, end) in PATHS.items():
            states, starts, pcm, offset = [], [], [], None
            for program, name, target in ((orig, 'original', None), (ours, 'rebuilt', ours[-1])):
                source = None if args.ui_only else hooks(target, offset)
                data, calls = run(work / f'{case}-{name}', program, script, source, case)
                states.append(check_ui(data))
                print(case, name, states[-1][0])
                if source:
                    callbacks = [c[1:] for c in calls if c[0] == 'callback']
                    check_callbacks(callbacks)
                    print(case, name, len(callbacks), 'direct weak callbacks with unchanged event pointers')
                    method, frames, samples = unpack([c for c in calls if c[0] != 'callback'])
                    assert offset is None or offset == method
                    offset = method
                    start, report = check_trace(frames, diagnostics=bool(target and not args.player),
                                                original=not target, end=end)
                    pcm.append(samples)
                    starts.append(start)
                    print(case, name, report, len(samples) // 2, 'stereo frames')
            assert states[0] == states[1], states
            if pcm:
                assert starts[0] == starts[1], f'different generator start ticks: {starts}'
                print(case, compare_pcm(*pcm), 'common stereo frames matched bit for bit')


if __name__ == '__main__':
    main()
