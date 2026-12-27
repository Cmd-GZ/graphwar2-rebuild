#!/usr/bin/env python3
"""Compare audio startup, button selection and profile updates in isolated Godot processes."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import wave

from gdext_symbols import backend_subscriptions, nm_functions
from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair
from play_endgame_scene import run
from replay_start_scene import ROOT_TYPE, debug_layout


SCENE = r'''
extends SceneTree

func _initialize():
    call_deferred("run")

func icon_name(button):
    if not button or not button.icon: return null
    return button.icon.resource_path.get_file()

func snap(local, extra):
    var muted := AudioServer.is_bus_mute(AudioServer.get_bus_index("Master"))
    var disk = null
    for entry in FileAccess.get_file_as_string("user://player.config").split("\n"):
        if entry.begins_with("muted: "): disk = entry.substr(7)
    return [muted, icon_name(local), icon_name(extra), disk]

func run():
    TranslationServer.set_locale("en")
    var parts = OS.get_environment("GW2_EXTRA").split(",")
    var saved = FileAccess.open("user://player.config", FileAccess.WRITE)
    saved.store_string("name: Probe\nmuted: " + parts[1] + "\n")
    saved.close()
    var main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    var local = main.find_child("MuteButton", true, false)
    var first = null
    var extra = null
    if parts[0] != "normal":
        first = Label.new()
        first.name = "MuteButton"
        if parts[0] == "nested":
            extra = Button.new()
            extra.name = "MuteButton"
            first.add_child(extra)
        if parts[0] == "sibling":
            extra = Button.new()
            extra.name = "MuteButton"
            first.free()
            first = extra
        root.add_child(first)

    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go + ".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go): await create_timer(0.03).timeout
    root.add_child(main)
    for i in 6: await process_frame
    var states = [snap(local, extra)]
    for i in 2:
        local.emit_signal("pressed")
        states.append(snap(local, extra))
        for j in 4: await process_frame
        states.append(snap(local, extra))
    print("RESULT ", JSON.stringify(states))
    if first: first.queue_free()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP


TRACE = r'''
const base = Process.getModuleByName(lib).base;
const orig = lib === "libgraphwarrust.so";
const watch = (site, f) => Interceptor.attach(base.add(site), f);
const keep = p => ptr(p.toString());
let root, tid, building, updating, audio;
const cell = key => root.add(offsets[key]).readPointer();
const count = (p, n=16) => p.add(n).readS64().toNumber();
function note(action) {
    send([action, count(cell("backend")), count(cell("texture_loader")),
          count(cell("player_config")), audio ? count(audio) : null]);
}
function text(p, n) {
    if (!(n > 0 && n < 128)) throw Error("invalid name length " + n);
    return p.readUtf8String(n);
}
watch(sites.ready, {onEnter(args) { root = keep(args[0]); tid = this.threadId; }});
watch(sites.construct, {
    onEnter(args) {
        if (!root || tid !== this.threadId) throw Error("constructor outside ready");
        building = true;
        note("new");
    },
    onLeave(ret) {
        if (!audio.equals(ret) || count(ret, 0) !== 1 || count(ret, 8) !== 6)
            throw Error("unexpected Rc on constructor exit");
        const pcm = ret.add(24 + 0x58).readPointer();
        const n = count(pcm, 32);
        if (n < 1 || n > 1000000) throw Error("unexpected PCM length " + n);
        const bytes = pcm.add(24).readPointer().readByteArray(n * 2);
        note(["pcm", n, Checksum.compute("sha256", bytes)]);
        building = false;
    }
});
for (const key of ["mp3", "wav", "button"]) {
    watch(sites[key], {onEnter(args) {
        if (!building || tid !== this.threadId) return;
        const i = orig ? 3 : 2;
        if (key === "button") note(text(args[i], args[i+1].toInt32()));
        else if (!orig && !sites.player) {
            const s = args[1];
            note([key, text(s.add(8).readPointer(), count(s))]);
        }
        else {
            const k = orig && key === "mp3" ? 0 : 1;
            note([key, text(args[k], args[k+1].toInt32())]);
        }
    }});
}
for (const address of sites.subscriptions) {
    watch(address, {onEnter(args) {
        if (!building || tid !== this.threadId) return;
        const rc = sites.boxed ? args[3].readPointer() : keep(args[3]);
        if (!cell("backend").add(24).equals(args[0]) || !rc.equals(rc.add(0x30).readPointer()))
            throw Error("unexpected owner");
        if (audio && !audio.equals(rc)) throw Error("different weak targets");
        audio = rc;
        note([text(args[1], args[2].toUInt32()), count(rc, 8)]);
    }});
}
watch(sites.mute, {
    onEnter(args) {
        if (!audio || tid !== this.threadId) return;
        if (!cell("audio_control").equals(audio) || !args[0].equals(audio.add(24)))
            throw Error("mute before installation");
        this.started = updating = true;
        note(["mute", args[1].toUInt32() & 1]);
    },
    onLeave() { if (this.started) updating = false; }
});
watch(sites.icon, {onEnter() { if (updating && tid === this.threadId) note("icon"); }});
watch(sites.bus, {onEnter(args) {
    if (updating && tid === this.threadId) note(["bus", args[1].toInt32(), args[2].toUInt32() & 1]);
}});
watch(sites.save, {onEnter(args) {
    if (audio && tid === this.threadId && args[0].equals(cell("player_config").add(24))) note("save");
}});
'''


def hooks(client=None, *, player=False):
    library = 'libgraphwarrust.so'
    offsets = dict(backend=0x1668, texture_loader=0x16a0, player_config=0x16a8, audio_control=0x16f0)
    sites = dict(ready=0x3a2e10, construct=0x4bf550, mp3=0x4b1da0, wav=0x3eaa00, button=0x3ab390,
                 subscriptions=[0x514b40], boxed=True, mute=0x4c11d0, icon=0x3ec6f0, bus=0x89d7a0, save=0x417560)
    if client:
        library = 'libgw2_rebuild.so'
        so = client / library
        audio = 'gw2_rebuild::graphwar_audio_control::GraphwarAudioControl'
        offsets = debug_layout(so, {ROOT_TYPE: tuple(offsets), audio: ('parent', 'mute_button')})
        # The debug Gd return uses a hidden first argument. Release may also inline load().
        if offsets['mute_button'] - offsets['parent'] != 24:
            raise ValueError('Full tracing requires 24-byte debug Gd handles. Use --ui-only for release.')
        table = subprocess.check_output(['nm', '-C', '--defined-only', so], text=True).splitlines()

        def address(key, end=''):
            hits = {int(row.split()[0], 16) for row in table
                    if key in row and row.endswith(end) and '{' not in row}
            assert len(hits) == 1, (key, end, hits)
            return hits.pop()

        owner = f' <{audio}>'
        arg = '&str' if player else '&alloc::string::String'
        subscriptions, boxed = backend_subscriptions(
            nm_functions(table), '::GraphwarAudioControl>::subscribe_to_events::', 4)
        sites = dict(
            ready=address('GraphwarRootNode as ', '::INode>::ready'),
            construct=address(owner, '::new'),
            player=player,
            mp3=address(' godot_core::tools::save_load::load::<', f'::AudioStreamMp3, {arg}>'),
            wav=address('::FileAccess>::get_file_as_bytes::', f'<{arg}>'),
            button=address('::GraphwarNodes>::get_node_by_name::<', '::Button>'),
            subscriptions=subscriptions, boxed=boxed,
            mute=address(owner, '::set_muted'),
            icon=address('::button::re_export::Button>::set_button_icon::<&godot_core::obj::gd::Gd<', '::Texture2D>>'),
            bus=address('::AudioServer>::set_bus_mute'),
            save=address('::GraphwarPlayerConfig>::save::', '::GodotPlayerConfigFile>'))
    info = dict(lib=library, offsets=offsets, sites=sites)
    return 'const {lib, offsets, sites} = ' + json.dumps(info) + ';\n' + TRACE


def expected_ui(case, muted):
    # The stock local button starts with unmute.svg even before the controller mounts.
    external = case in ('sibling', 'nested')
    for value in (muted, muted, not muted, not muted, muted):
        icon = 'mute.svg' if value else 'unmute.svg'
        yield [value, 'unmute.svg' if external else icon, icon if external else None, str(value).lower()]


def expected_files(init, *, assets):
    files = init['files']
    assert len(files) == 6 and all(p.startswith('res://sounds/') for p in files), files
    prefix = 'res://assets/' if assets else 'res://'
    return [['mp3' if i < 5 else 'wav', prefix + path.removeprefix('res://')]
            for i, path in enumerate(files)]


def expected_calls(init, pcm, muted, *, assets):
    # Backend, texture loader, player config and audio RefCell counts.
    for step in ['new', *expected_files(init, assets=assets), 'MuteButton']:
        yield [step, -1, 0, 0, None]
    for n, (name, _, _) in enumerate(init['callbacks'], 3):
        yield [[name, n], -1, 0, 0, -1]
    yield [pcm, -1, 0, 0, 0]
    for i, state in enumerate((int(muted), int(not muted), int(muted))):
        config = int(i == 0)
        yield [['mute', state], 0, 0, config, -1]
        yield ['icon', 0, 1, config, -1]
        yield [['bus', 0, state], 0, 0, config, -1]
        if i:
            yield ['save', 0, 0, -1, 0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    parser.add_argument('--player', action='store_true', help='expect player-build with direct res://sounds/ paths')
    parser.add_argument('--ui-only', action='store_true', help='skip path, PCM and memory checks for optimized builds')
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O to retain the engine and path checks")
    truth = REPO_ROOT / 're/fixtures/audio_control_truth.jsonl'
    init = json.loads(truth.read_text(encoding='utf-8').splitlines()[0])
    assert init['case'] == 'new' and len(init['files']) == 6 and len(init['callbacks']) == 4
    with pair(args.client, snapshot_client=True) as (work, original, rebuild):
        client = Path(rebuild[-1])
        script = work / 'audio.gd'
        script.write_text(SCENE, encoding='utf-8')
        sources = (None, None)
        if not args.ui_only:
            sources = (hooks(), hooks(client, player=args.player))
            wav_path = expected_files(init, assets=not args.player)[-1][1].removeprefix('res://')
            with wave.open(str(client / wav_path), 'rb') as wav:
                assert (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) == (16000, 2, 1)
                n = wav.getnframes()
                pcm = ['pcm', n, sha256(wav.readframes(n)).hexdigest()]
        cases = calls = 0
        for case in ('normal', 'wrong', 'nested', 'sibling'):
            for muted in (False, True):
                arg = f"{case},{str(muted).lower()}"
                want = list(expected_ui(case, muted))
                for label, program, js in (('original', original, sources[0]), ('client', rebuild, sources[1])):
                    assets = label == 'client' and not args.player
                    steps = [] if args.ui_only else list(expected_calls(init, pcm, muted, assets=assets))
                    ui, trace = run(work / f"{label}-{arg}", program, script, [], arg, js)
                    assert ui == want, (label, arg, ui, want)
                    assert trace == steps, (label, arg, trace, steps)
                cases += 1
                calls += len(steps)
                print(f"{arg}: {len(want)} UI snapshots and {len(steps)} traced steps matched", flush=True)
        print(f"{cases} pairs, {calls} steps per side" + (
            ", UI only, paths and PCM unchecked" if args.ui_only else f", PCM {n} samples {pcm[2]}"))


if __name__ == '__main__':
    main()
