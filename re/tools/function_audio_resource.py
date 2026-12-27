#!/usr/bin/env python3
"""Trace the application handles at the Linux generator and player boundaries.

Reuses the synthetic control/owner of audio_humm. All Godot calls are stubs.
The PCM Rc belongs to the game and is distinct from the engine-side generator.
"""

import argparse
import hashlib
import struct
from pathlib import Path

from audio_control_oracle import DI, SI, bits
from audio_humm import executable, frame_run, original
from audio_player import ORIGINAL, REF_DIR, eq
from unicorn.x86_const import UC_X86_REG_RSP as SP
from v3_gap_b6_backend_drop import disasm_x64, resolve_x64_call

GEN = (44, 55)
OUTPUT = (405, 495)


def temporary(a, setter):
    """Check the extra argument clone inside the set_stream wrapper, outside the stub trace."""
    machine = getattr(a, "machine", None)
    if machine:
        slots = machine.relative_slots
        convert = machine.one_audio(
            "::AudioStreamGenerator> as godot_core::meta::args::as_arg::AsArg<", ">::into_arg"
        )
        clone = machine.one_audio("::AudioStreamGenerator> as core::clone::Clone", ">::clone")
        init = machine.one_audio("::RefCounted>", ">::init_ref")
        dispatch = machine.one_audio("godot_core::meta::signature", "::dispatch_class_ptrcall")
    else:
        slots = {p: a.rq(p) for p in (0x9BB2F8, 0x9BA8B8, 0x9BB448)}
        convert, clone, init, dispatch = 0x45D150, 0x41D150, 0x88DCC0, 0x887F30
        for pc, name in ((init, b"init_ref"), (a.unref, b"unreference")):
            for off, label in ((0x4F, b"RefCounted"), (0x64, name)):
                site = pc + off
                eq(a.rd(site, 3)[:2], b"\x48\x8d")
                ptr = site + 7 + struct.unpack("<i", a.rd(site + 3, 4))[0]
                eq(a.rd(ptr, len(label)), label)

    def calls(pc):
        found = []
        for i in disasm_x64(a.rd(pc, 0x300), pc):
            if i.mnemonic == "ret":
                return found
            if i.mnemonic == "call":
                resolved = resolve_x64_call(i, slots)
                if resolved:
                    found.append(resolved[0])
        raise AssertionError(hex(pc))

    setup = calls(setter)
    eq(setup[0], convert)
    eq(calls(convert)[0], clone)
    eq(calls(clone).count(init), 1)
    if machine:
        names = dict(machine.symbols)
        [out] = [pc for pc in setup if "::out_class_ptrcall" in names.get(pc, "")]
    else:
        out = 0x40AB10
        eq(setup[-1], out)
    eq([c for c in calls(out) if c in (dispatch, a.unref)], [dispatch, a.unref])
    print(
        "set_stream, convert, clone, init_ref, argument, unreference",
        *map(hex, (setter, convert, clone, init, out, a.unref)),
    )


def instrument(a, events):
    player = hasattr(a, "machine")
    hooks = a.machine.hooks if player else a.hook_funcs

    def tap(pc, fn):
        inner = hooks[pc]

        def hook(u):
            row = fn(u)
            events.append((a.rq(u.reg_read(SP)), row, a.rq(a.pcm), a.rq(a.scene + 64)))
            return inner(u)

        hooks[pc] = hook

    def handle(u, reg=DI, offset=0):
        return struct.unpack("<2Q", a.rd(u.reg_read(reg) + offset, 16))

    if player:
        lookup = a.machine.one_audio
        child = lookup("::Node>", "::add_child_full")
        init = lookup("::AudioStreamGenerator as ", "::__godot_default")
        rate = lookup("::AudioStreamGenerator>", "::set_mix_rate")
        length = lookup("::AudioStreamGenerator>", "::set_buffer_length")
        setter = lookup("::AudioStreamPlayer>::set_stream::<", "::AudioStreamGenerator>>")
    else:
        eq(a.rq(0x9BAC98), 0x3C2530)
        child, init, rate, length = [a.rq(v) for v in (0x9BB260, 0x9BC0D8, 0x9BC0E0, 0x9BC0E8)]
        setter = 0x3EBB80
        # The wrapper consumes these two RIP-relative strings and the method signature.
        for pc, expected in ((0x3EBBE7, b"AudioStreamPlayer"), (0x3EBBFC, b"set_stream")):
            eq(a.rd(pc, 3), bytes.fromhex("488d05"))
            ptr = pc + 7 + struct.unpack("<i", a.rd(pc + 3, 4))[0]
            eq(a.rd(ptr, len(expected)), expected)
        eq(a.rd(0x3EBC11, 5), bytes.fromhex("b87da3c583"))
    temporary(a, setter)
    tap(a.new, lambda u: ("player",))
    # The rebuilt add_child wrapper receives a tagged argument.
    tap(child, lambda u: ("child", handle(u), handle(u, SI, 8 if player else 0)))
    tap(init, lambda u: ("generator",))
    tap(rate, lambda u: ("rate", handle(u), bits(u)))
    tap(length, lambda u: ("length", handle(u), bits(u)))
    tap(setter, lambda u: ("set_stream", handle(u), handle(u, SI)))
    tap(a.start, lambda u: ("play", handle(u), bits(u)))
    tap(a.unref, lambda u: ("unref", handle(u)))
    tap(a.get_playback, lambda u: ("get_playback", handle(u, SI)))
    tap(a.release, lambda u: ("queue_free", handle(u)))
    hooks[a.valid] = lambda u: int(a.valid_id)
    tap(a.valid, lambda u: ("valid", u.reg_read(DI)))


def verify(a):
    events = []
    instrument(a, events)
    for i, end in enumerate(("expire", "invalid", "drop_table")):
        a.valid_id = end != "invalid"
        n = 1001 + i
        player = (n, n + 100)
        frame_run(a, 101, avail=0)
        frame_run(a, 102, avail=0)
        eq(a.rq(a.pcm), 2)
        (row,) = a.buckets(a.scene + 40, 48)
        eq(a.rq(row + 8), a.pcm)
        eq(struct.unpack("<2Q", a.rd(row + 24, 16)), player)
        if end == "drop_table":
            getattr(a, "machine", a).invoke(a.drop_raw, a.scene + 40)
        else:
            frame_run(a, 108)
            eq(a.rq(a.scene + 64), 0)
        eq(a.rq(a.pcm), 1)
        construction = [
            ("player",),
            ("child", (222, 333), player),
            ("generator",),
            ("rate", GEN, 0x467A0000),
            ("length", GEN, 0x3DCCCCCD),
            ("set_stream", player, GEN),
            ("play", player, 0),
            ("unref", GEN),
        ]
        pumping = [("get_playback", player), ("unref", OUTPUT)] * 2
        removal = [("valid", n + 100)]
        if a.valid_id:
            removal.append(("queue_free", player))
        expected = [
            (r, 2, count)
            for group, count in (
                (construction, 0),
                (pumping, 1),
                (removal, int(end == "drop_table")),
            )
            for r in group
        ]
        eq([e[1:] for e in events], expected)
        print(end, len(events), "returns", " ".join(hex(e[0]) for e in events))
        events.clear()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", action="append", type=Path, default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("inherited checks require assertions")
    eq(hashlib.sha256((REF_DIR / "game/libgraphwarrust.so").read_bytes()).hexdigest(), ORIGINAL)
    src = original()
    verify(src)
    for image in args.player:
        verify(executable(original(), image))
    print("PASS: 3 cases, 41 stub calls per image, images", len(args.player) + 1)
