#!/usr/bin/env python3
"""Compare Linux humm input reads, generator parameters and f32 bits in two VMs.

Only two synthetic point records are changed. Godot is stubbed, so this
cannot measure engine resampling, device output or shutdown behavior.
"""

from copy import deepcopy
import struct

from unicorn import UC_HOOK_MEM_READ

from audio_humm import SID, executable, frame_run, original
from audio_player import SI, X0, eq, options

# At tick 101 with four free frames, all four samples use points 28 and 29.
# The first pair comes from (x, 3*sin(x/2)) with x = i/5 - 10.
NAN = 0xFFC00000
CASES = (
    ("sine", (-4.4, -2.4254892114587703, -4.2, -2.589628099946621), 0x406CCD02),
    ("vertical", (1.0, 0.0, 1.0, 1.0), 0x409B4E82),
    ("duplicate", (0.0, 0.0, 0.0, 0.0), NAN),
    ("overflow", (28.0, 1e40, 29.0, 1e40), 0x7F800000),
)


def capture(vm, base, pair):
    eq(vm.rd(base + 28 * 16, 32), pair)
    reads = []

    def observe(uc, access, address, size, value, data):
        reads.append((address - base, size))

    hook = vm.uc.hook_add(
        UC_HOOK_MEM_READ, observe, begin=base, end=base + 214 * 16 - 1
    )
    try:
        row = frame_run(vm, 101, avail=4)
    finally:
        vm.uc.hook_del(hook)
    eq(reads, [(29 * 16, 8), (29 * 16 + 8, 8), (28 * 16 + 8, 8), (28 * 16, 8)] * 4)
    return row


def verify(row, phase):
    eq(
        [call[0] for call in row["calls"]],
        ["new", "rate", "seconds", "play", "pump", "buffer"],
    )
    # set_mix_rate(16000 Hz), set_buffer_length(0.1 seconds)
    eq(row["calls"][1:3], [["rate", 0x467A0000], ["seconds", 0x3DCCCCCD]])
    (track,) = row["humm"]
    eq(track[:3], [SID, 1001, phase])
    stereo = row["calls"][-1][1]
    eq(len(stereo), 4)
    for left, right in stereo:
        eq(left, right)
        if phase in (NAN, 0x7F800000):
            eq(left, NAN)
        else:
            eq((left & 0x7F800000) != 0x7F800000, True)
    return [f"{left:08x}" for left, _ in stereo]


def flip_word(m, ptr):
    m.wr(ptr, struct.pack("<I", m.u32(ptr) ^ 1))


def reject(b, base, pair, phase, expected, name):
    """Change one bit in the player VM at a simulated Godot call."""
    m = b.machine
    calls = []
    if name in ("rate", "seconds"):
        func = "set_mix_rate" if name == "rate" else "set_buffer_length"
        pc = m.one_audio("::AudioStreamGenerator>", "::" + func)

        def edit(u):
            u.reg_write(X0, u.reg_read(X0) ^ 1)
    elif name in ("left", "right"):
        pc = m.one_audio("::Vector2 as ", "PackedElement>::op_push_back")

        def edit(u):
            if not calls:
                flip_word(b, u.reg_read(SI) + (4 if name == "left" else 8))
    else:
        pc = b.flush_pc

        def edit(u):
            (track,) = b.buckets(b.scene + 40, 48)
            flip_word(b, track + 16)

    base_hook = m.hooks[pc]

    def wrapper(u):
        edit(u)
        calls.append(pc)
        return base_hook(u)

    m.hooks[pc] = wrapper
    actual = capture(b, base, pair)
    eq(len(calls), 4 if name in ("left", "right") else 1)
    want = deepcopy(expected)
    if name in ("rate", "seconds"):
        want["calls"][1 if name == "rate" else 2][1] ^= 1
    elif name in ("left", "right"):
        want["calls"][-1][1][0][0 if name == "left" else 1] ^= 1
    else:
        want["humm"][0][2] ^= 1
    eq(actual, want)
    for fn in (lambda: verify(actual, phase), lambda: eq(actual, expected)):
        try:
            fn()
        except AssertionError:
            continue
        raise AssertionError("accepted " + name)
    print(name, "single-bit guest mutation rejected")


def main():
    args = options(__doc__)
    if not args.player:
        raise SystemExit("provide --player for the Linux comparison")
    for label, points, phase in CASES:
        run(args.player, label, points, phase)
        if label == "duplicate":
            for name in ("rate", "seconds", "phase", "left", "right"):
                run(args.player, label, points, phase, name)
    print("Matched four Linux snapshots with 16 coordinate reads per case")


def run(player, label, points, phase, change=None):
    a = original()
    (record,) = a.records()
    eq((record["id"], record["active"], record["points"][0]), (SID, 100, 214))
    (slot,) = a.buckets(a.functions + 24, 120)
    base = a.rq(slot + 8 + 80)
    pair = struct.pack("<4d", *points)
    a.wr(base + 28 * 16, pair)
    b = executable(a, player)
    expected = capture(a, base, pair)
    samples = verify(expected, phase)
    if change is not None:
        return reject(b, base, pair, phase, expected, change)
    eq(capture(b, base, pair), expected)
    print(f"{label} 16000 Hz phase={phase:08x} L=R", *samples)


if __name__ == "__main__":
    main()
