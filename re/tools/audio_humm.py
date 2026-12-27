#!/usr/bin/env python3
"""Check the supplied audio code using a synthetic WAV and synthetic trajectory."""

import copy
import struct
from unittest.mock import patch

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RIP as RIP

import audio_control_oracle as ac
from audio_control_oracle import Audio, DI, SI, DX, SID, RUN, frame, path
from audio_player import AudioMachine, eq, options


class Panic(Exception):
    pass


def original(overlap=False):
    a = Audio()
    route = (
        path(SID, 100, "x") + path(SID + 1, 101, "sin(x)") + path(SID + 2, 104, "x/3")
        if overlap
        else path(SID, 100)
    )
    a.send([frame("GameStateInfo", game_state="Setup")] + route)
    eq(a.run_frame(100, failed=True)["queue"], [])
    a.failed = False
    a.node, a.unref, a.valid = [0x4068F0], a.rq(0x9BA8B8), a.rq(0x9BAD68)
    a.new, a.start, a.release = 0x420840, a.rq(0x9BC0F0), a.rq(0x9BAD70)
    a.drop_raw, a.get_playback = 0x4844F0, a.rq(0x9BC0F8)
    a.panic = {a.rq(0x9BA870): "unwrap", a.rq(0x9BAD58): "rem_by_zero"}
    a.flush_pc = a.rq(0x9BC118)
    return a


def executable(a, binary):
    """Copy the synthetic heap only. Both sides run their own process and active query."""
    m = AudioMachine(a, binary)
    # Keep the original's snapshot and Godot stubs, backed exclusively by the new VM.
    b = copy.copy(a)
    b.uc, b.actions, b.frames, b.playing = m.uc, [], [], set()
    lookup, bind = m.one_audio, m.bind

    def noop(_):
        return 0

    bind("construct_engine_object::<", "::AudioStreamPlayer>", b.player)
    bind("::Node>", "::add_child_full", noop)
    bind("::AudioStreamGenerator>", "::set_mix_rate", lambda u: b.actions.append(["rate", ac.bits(u)]))
    bind(
        "::AudioStreamGenerator>",
        "::set_buffer_length",
        lambda u: b.actions.append(["seconds", ac.bits(u)]),
    )
    bind("::AudioStreamPlayer>", "::play_full", b.play)
    bind("::AudioStreamPlayer>", "::get_stream_playback", b.playback)
    cast = "::AudioStreamPlayback>>::cast::<"
    target = "::AudioStreamGeneratorPlayback>"
    if any(cast in name and name.endswith(target) for _, name in m.symbols):
        bind(cast, target, b.cast)
    else:
        # When Gd::cast is inlined, RawGd::owned_cast returns a tagged handle.
        def owned_cast(uc):
            out = uc.reg_read(DI)
            handle = (uc.reg_read(SI), uc.reg_read(DX))
            eq(handle, (405, 495))
            m.wr(out, struct.pack("<3Q", 0, *handle))
            return out

        bind("::AudioStreamPlayback>>::owned_cast::<", target, owned_cast)
    bind("::AudioStreamGeneratorPlayback>", "::get_frames_available", lambda _: b.avail)
    bind("::AudioStreamGeneratorPlayback>", "::push_buffer", b.flush)
    for method in ("ffi_default", "ffi_destroy", "op_push_back"):
        bind("::Vector2 as ", "PackedElement>::" + method, b.push if method == "op_push_back" else noop)
    bind("::RefCounted>", "::unreference", noop)
    bind("::InstanceId>", "::lookup_validity", lambda _: 1)
    bind("::Node>", "::queue_free", b.free)
    b.pc = lookup("::graphwar_audio_control::GraphwarAudioControl", ">::process")
    b.running = m.running_clock(b.pc)
    b.machine = m
    b.node = [pc for pc, name in m.symbols if name.endswith("::Node>>::check_rtti")]
    b.unref = lookup("::RefCounted>", "::unreference")
    b.valid = lookup("::InstanceId>", "::lookup_validity")
    b.drop_raw = lookup(
        "raw::RawTable<(u32, gw2_rebuild::graphwar_audio_control::",
        "::FunctionAudioData)> as core::ops::drop::Drop>::drop",
    )
    b.get_playback = lookup("::AudioStreamPlayer>", "::get_stream_playback")
    b.panic = {
        lookup("core::option::", "::unwrap_failed"): "unwrap",
        lookup("core::panicking::", "::panic_const_rem_by_zero"): "rem_by_zero",
    }
    b.flush_pc = lookup("::AudioStreamGeneratorPlayback>", "::push_buffer")
    b.new = lookup("construct_engine_object::<", "::AudioStreamPlayer>")
    b.release = lookup("::Node>", "::queue_free")
    b.start = lookup("::AudioStreamPlayer>", "::play_full")
    return b


def run(b, tick, avail=1, frozen=RUN):
    b.actions.clear()
    b.avail = avail
    b.wr(b.tick + 64, struct.pack("<I", tick))
    b.wr(b.tick + 40, struct.pack("<I", b.running if frozen == RUN else frozen))
    try:
        b.machine.invoke(b.pc, b.scene, b.owner)
    except Panic:
        raise
    except Exception as exc:
        raise RuntimeError(f"player stopped at {b.uc.reg_read(RIP):#x}") from exc
    return b.snapshot()


def monitor(a):
    hooks = a.machine.hooks if hasattr(a, "machine") else a.hook_funcs
    a.events, a.valid_id, a.missing = [], True, False

    def observe(pc, fn):
        old = hooks[pc]

        def hooked(uc):
            kind = fn(uc)
            if kind:
                a.events.append((kind, a.rq(a.pcm), a.rq(a.scene + 64)))
            return old(uc)

        hooks[pc] = hooked

    def panic(uc, kind):
        loc = uc.reg_read(DI)
        eq(a.rd(a.rq(loc), a.rq(loc + 8)), b"src/graphwar_audio_control.rs")
        raise Panic(kind, a.u32(loc + 16), a.u32(loc + 20))

    def locks(held):
        eq(
            (
                a.rq(a.functions),
                a.u32(a.functions + 16),
                a.rq(a.fm - 24),
                a.rq(a.fm - 8),
                a.rq(a.tick - 24),
                a.rq(a.tick - 8),
            ),
            (1 + held, held, 2, 1, 2, 0),
        )

    def playback(uc):
        locks(0)
        if a.missing:
            (slot,) = a.buckets(a.functions + 24, 120)
            a.wr(slot + 112, b"\0")

    def node(uc):
        if a.rd(uc.reg_read(SI), uc.reg_read(DX)) == b"clone":
            eq(a.rq(uc.reg_read(DI)), 222)
            return "clone"

    for pc in a.node:
        observe(pc, node)
    for pc, kind in a.panic.items():

        def stop(u, k=kind):
            panic(u, k)

        if hasattr(a, "machine"):
            a.machine.hook(pc, stop)
        else:
            hooks[pc] = stop
    observe(a.flush_pc, lambda _: locks(1))
    hooks[a.valid] = lambda _: int(a.valid_id)
    observe(a.new, lambda _: "new")
    observe(a.start, lambda _: "play")
    observe(a.release, lambda _: "queue_free")
    observe(a.unref, lambda u: "unref_gen" if a.rq(u.reg_read(DI)) == 44 else None)
    observe(a.get_playback, playback)


def frame_run(a, tick, avail=4, frozen=RUN, connected=True):
    if hasattr(a, "machine"):
        a.wq(a.client, a.queue if connected else 0)
        return run(a, tick, avail, frozen)
    a.run_frame(tick, avail=avail, frozen=frozen, connected=connected)
    return a.snapshot()


def lifetime(a):
    monitor(a)
    rows = [frame_run(a, 101, frozen=0)]
    creation = a.events.copy()
    a.events.clear()
    rows += [
        frame_run(a, 102),
        frame_run(a, 103, avail=0),
        frame_run(a, 104, connected=False),
        frame_run(a, 105, avail=9),
        frame_run(a, 108, frozen=0),
    ]
    eq(rows[-1]["humm"], [])
    eq(a.events, [("queue_free", 2, 0)])
    rows.append(frame_run(a, 101, frozen=0))
    a.events.clear()
    a.valid_id = False
    rows.append(frame_run(a, 108))
    eq((a.events, a.rq(a.pcm)), ([], 1))
    a.valid_id = True
    rows.append(frame_run(a, 101, frozen=0))
    a.events.clear()
    if hasattr(a, "machine"):
        a.machine.invoke(a.drop_raw, a.scene + 40)
        eq(a.machine.blocks, {})
    else:
        a.invoke(a.drop_raw, a.scene + 40)
    eq((a.events, a.rq(a.pcm)), ([("queue_free", 2, 1)], 1))
    return creation, rows


def boundary(a, case):
    monitor(a)
    frame_run(a, 101, frozen=0)
    if case == "negative":
        (slot,) = a.buckets(a.scene + 40, 48)
        a.wr(slot + 16, struct.pack("<f", -1.25))
    elif case == "missing":
        a.missing = True
    else:
        eq(a.rq(a.pcm + 32), 0)
        eq(frame_run(a, 101, avail=0)["calls"][-1], ["buffer", []])
    try:
        row = frame_run(a, 102, avail=1)
    except Panic as e:
        return ("panic", *e.args)
    eq(row["calls"][0], ["pump", 1001])
    return row["calls"][1]


def macs():
    from macos_closures import direct_calls
    from macos_machine import MachMachine, arm
    from macos_symbols import images

    key = "graphwarrust::graphwar_audio_control::FunctionAudioData"
    for arch, image in images().items():
        m = MachMachine(image, lse=True)
        entries = {name: image.one(name) for name in image.names if key in name}
        eq(len(entries), 6)

        def one(part):
            (pc,) = (pc for n, pc in entries.items() if part in n)
            return pc

        def calls(pc):
            return [target for _, target in direct_calls(image, pc)]

        process = image.one("<graphwarrust::graphwar_audio_control::GraphwarAudioControl>::process")
        insert, retain = one(">::insert"), one(">::retain::")
        eq([pc for pc in calls(process) if pc in entries.values()], [insert, retain])
        raw, pair, value = one("::Drop>::drop"), one("drop_glue::<(u32"), one("drop_glue::<graphwarrust")
        for pc in (raw, retain):
            eq(calls(pc).count(pair), 1)
        valid, check, release = calls(pair)[:3]
        eq(calls(value)[:3], [valid, check, release])

        def engine(uc, target, *_):
            arg = uc.reg_read(m.args[0])
            eq(arg, instance if target == valid else p + 16)
            eq(m.rq(pcm), 2)
            events.append(target)
            uc.reg_write(m.result, int(alive))
            if m.arm:
                ret = uc.reg_read(arm.UC_ARM64_REG_LR)
            else:
                sp = uc.reg_read(m.sp)
                ret = m.rq(sp)
                uc.reg_write(m.sp, sp + 8)
            uc.reg_write(m.pc, ret)

        for pc in (valid, check, release):
            m.uc.hook_add(UC_HOOK_CODE, engine, begin=pc, end=pc)
        for pc in (pair, value):
            for instance, alive in [(0, False), (1101, False), (1101, True)]:
                start, pcm, events = m.alloc(48), m.alloc(40), []
                p = start + (8 if pc == pair else 0)
                m.wq(pcm, 2)
                m.wr(p, struct.pack("<Qf4xQQff", pcm, 1.0, 1001, instance, 101.0, 0.0))
                m.invoke(pc, start)
                eq(events, ([valid] if instance else []) + ([check, release] if alive else []))
                eq(m.rq(pcm), 1)
        print(
            f"Mac {arch} process {process:#x} insert {insert:#x} retain {retain:#x} "
            f"raw {raw:#x} pair {pair:#x} value {value:#x} 6/6 drop cases"
        )


def main():
    args = options(__doc__)
    library = args.player or args.previous
    macs()
    mismatches = []
    a = original()
    b = executable(a, library) if library else None
    if b:
        types = [
            "graphwar_audio_control::" + prefix + "FunctionAudioData" for prefix in ("", "godot_host::")
        ]
        origins = [key for key in types if any(key in name for _, name in b.machine.symbols)]
        print("Player type", origins)
        if origins != [types[int(bool(args.previous))]]:
            mismatches.append("type")
    events, rows = lifetime(a)
    print("Linux (event, Rc, len)", events)
    eq(events, [("clone", 1, 0), ("clone", 2, 0), ("new", 2, 0), ("play", 2, 0), ("unref_gen", 2, 0)])
    if b:
        other, observed = lifetime(b)
        print("Player (event, Rc, len)", other)
        legacy = [("new", 1, 0), ("play", 1, 0), ("unref_gen", 2, 1)]
        if other != (legacy if args.previous else events):
            mismatches.append("creation")
        eq(observed, rows)
        print(f"Player vs Linux {len(rows)}/{len(rows)} snapshots + raw teardown matched")
    a = original(overlap=True)
    b = executable(a, library) if library else None
    ticks = (101, 102, 104, 105, 106, 109)
    rows = [frame_run(a, t, avail=8) for t in ticks]
    eq([op[0] for op in rows[3]["calls"][:5]], ["new", "rate", "seconds", "play", "free"])
    if b:
        eq([frame_run(b, t, avail=8) for t in ticks], rows)
        print(f"Player vs Linux {len(ticks)}/{len(ticks)} overlap snapshots matched")
    for case, expected, old in [
        ("negative", ["buffer", [[0xBFC00140] * 2]], ["buffer", [[0xBF000180] * 2]]),
        ("missing", ("panic", "unwrap", 440, 104), ["buffer", []]),
        ("empty", ("panic", "rem_by_zero", 170, 19), ["buffer", [[0, 0]]]),
    ]:
        with patch.object(ac, "PCM", [] if case == "empty" else ac.PCM):
            a = original()
            b = executable(a, library) if library else None
            result = boundary(a, case)
            eq(result, expected)
            print(case, "Linux", result, end=" ")
            if b:
                actual = boundary(b, case)
                print("player", actual, end="")
                wanted = old if args.previous else expected
                # The file and panic kind match even when player line numbers differ.
                if wanted[0] == "panic":
                    eq(actual[:2], wanted[:2])
                else:
                    eq(actual, wanted)
            print()
    if mismatches:
        raise SystemExit("unexpected differences in " + ", ".join(mismatches))


if __name__ == "__main__":
    main()
