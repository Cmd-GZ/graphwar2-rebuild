#!/usr/bin/env python3
"""Feed observed turn-one vectors to Linux humm generation, one track at a time.

Isolate the trajectory and buffer schedule. The audio process, active query,
coordinate reads and generator inputs come from the tested libraries. The
simulated scene, clock, per-call space and Godot handles do not represent a
recording, an output mixer or the user's device latency.
"""

import argparse
import gc
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from struct import pack, unpack
import wave

from unicorn import UC_HOOK_MEM_READ

from audio_control_oracle import Audio, frame, path
from audio_humm import executable, frame_run
import function_replay_active as turn
from player_machine import player_elf_machines

WAV = "00be66d398c13d3a86e62fddf914b07384755ceb9bd53041ddd635f6171d2dc4"


def read_pcm(filename):
    data = filename.read_bytes()
    if sha256(data).hexdigest() != WAV:
        raise SystemExit("expected the local 2.0.60 sounds/humm.wav")
    with wave.open(BytesIO(data)) as wav:
        assert (wav.getsampwidth(), wav.getframerate(), wav.getnchannels()) == (
            2,
            16000,
            1,
        )
        count = wav.getnframes()
        buf = wav.readframes(count)
    assert len(buf) == count * 2
    print("PCM source", WAV, "mono samples", count)
    return buf


def prepare(sid, points, pcm):
    a = Audio()
    a.send([frame("GameStateInfo", game_state="Setup")] + path(sid, 71))
    assert not a.run_frame(71, failed=True)["queue"]
    a.failed = False
    (slot,) = a.buckets(a.functions + 24, 120)
    assert a.u32(slot) == sid and (a.u32(slot + 112), a.u32(slot + 116)) == (1, 71)
    cap, base, n = unpack("<3Q", a.rd(slot + 80, 24))
    assert n == 214 and len(points) <= cap * 16
    a.wr(base, points)
    a.wq(slot + 96, len(points) // 16)
    assert a.rd(base, len(points)) == points
    if pcm:
        # Inject only the checked mono samples. WAV decoding has its own probe.
        p = a.alloc(len(pcm))
        a.wr(p, pcm)
        a.wr(a.pcm + 16, pack("<3Q", len(pcm) // 2, p, len(pcm) // 2))
    return a, base, cap


def capture(machine, sid, base, capacity, n, initial):
    reads = []

    def observe(u, access, p, size, value, data):
        assert size == 8 and base <= p <= base + n * 16 - 8
        reads.append((p - base) // 8)

    hook = machine.uc.hook_add(
        UC_HOOK_MEM_READ, observe, begin=base, end=base + capacity * 16 - 1
    )
    stop = {536: 89, 535: 89, 534: 89, 3983: 204, 510: 88, 511: 89}[n]
    assert stop == 71 + (n + 29) // 30
    history = []
    ends = []
    stereo = bytearray()
    try:
        for tick in range(71, stop + 2):
            reads.clear()
            delta = tick - 72
            # 16,000 frames / 60 ticks. A prefill of 1,600 postpones that
            # cadence by one tick. The first inactive tick still gets space.
            k = delta - int(initial == 1600)
            avail = initial if delta == 0 else ((k + 1) * 800) // 3 - (k * 800) // 3
            row = frame_run(machine, tick, avail=avail)
            assert row["queue"] == []
            calls = row["calls"]
            if not 72 <= tick < stop:
                assert not reads and not row["humm"]
                assert calls == ([["free", 1001]] if tick == stop else [])
                continue
            assert len(reads) == 4 * avail
            for i in range(0, len(reads), 4):
                x = reads[i]
                assert not x % 2 and reads[i : i + 4] == [x, x + 1, x - 1, x - 2]
                ends.append(x // 2 + 1)
            assert [item[0] for item in calls] == (
                ["new", "rate", "seconds", "play"] if tick == 72 else []
            ) + ["pump", "buffer"]
            if tick == 72:
                assert calls[1:3] == [["rate", 0x467A0000], ["seconds", 0x3DCCCCCD]]
            (track,) = row["humm"]
            assert track[:2] == [sid, 1001] and track[3] == 0x42900000
            history.append((tick, *track[2:]))
            assert len(calls[-1][1]) == avail
            for left, right in calls[-1][1]:
                assert left == right and (left & 0x7F800000) != 0x7F800000
                stereo.extend(pack("<II", left, right))
    finally:
        machine.uc.hook_del(hook)
    assert len(ends) == initial + ((stop - 72 - int(initial == 1600)) * 800) // 3 - (
        0 if initial == 1600 else 266
    )
    assert ends[0] == 30 and ends[-1] == n and set(ends) == set(range(30, n + 1))
    assert all(x <= y for x, y in zip(ends, ends[1:]))
    return ends, history, bytes(stereo)


def pair(sid, points, initial, pcm, players):
    gc.collect()
    a, base, cap = prepare(sid, points, pcm)
    other = [executable(a, binary) for binary in players]
    a.invoke = a.invoke_sparse
    args = (sid, base, cap, len(points) // 16, initial)
    want = capture(a, *args)
    for m in other:
        assert capture(m, *args) == want
    ends, history, stereo = want
    print(
        "humm",
        sid,
        len(points) // 16,
        "initial",
        initial,
        "frames",
        len(ends),
        "stop",
        history[-1][0] + 1,
        "tail",
        ends[-1] - 2,
        ends[-1] - 1,
        "first tail frame",
        ends.index(ends[-1]) + 1,
        "last phase",
        hex(history[-1][1]),
        "PCM",
        sha256(stereo).hexdigest(),
    )
    return want


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", required=True)
    p.add_argument(
        "--wav",
        type=Path,
        help="optional local original WAV, otherwise use the seven-sample test signal",
    )
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    images = player_elf_machines(args.player)
    if set(images.values()) != {62}:
        p.error("expected Linux x86-64 players")
    pcm = read_pcm(args.wav) if args.wav else None
    if pcm is None:
        print("PCM source: synthetic seven-sample test signal")
    _, server, live, loaded = turn.observed_vectors()
    for initial in (266, 1600):
        a, b, c = [
            pair(94, src[94], initial, pcm, images) for src in (server, live, loaded)
        ]
        assert a[1:] == b[1:] == c[1:]
        assert all(
            x == min(y, 535) and z == min(y, 534)
            for y, x, z in zip(a[0], b[0], c[0], strict=True)
        )
        d = pair(92, server[92], initial, pcm, images)
        assert d == pair(92, loaded[92], initial, pcm, images)
        assert [z[0].index(z[0][-1]) + 1 for z in (a, b, c, d)] == [
            4498,
            4490,
            4481,
            35121,
        ]
        assert (len(a[0]), len(d[0])) == (
            (4533, 35200) if initial == 266 else (5866, 36533)
        )
        # Alter the last y only. Expect identical reads but changed phase
        # and generator samples once the selected pair includes that point.
        if initial == 266:
            print("control: last y + 1")
            edited = live[94][:-8] + pack("<d", 14.264)
            test = pair(94, edited, initial, pcm, images)
            assert (
                test[0] == b[0]
                and test[1][:-1] == b[1][:-1]
                and test[1][-1] != b[1][-1]
            )
            at = test[0].index(535)
            assert (
                test[2][: 8 * at] == b[2][: 8 * at]
                and test[2][8 * at :] != b[2][8 * at :]
            )
            print(
                "first changed frame",
                1
                + next(
                    i
                    for i in range(at, len(b[0]))
                    if b[2][8 * i : 8 * i + 8] != test[2][8 * i : 8 * i + 8]
                ),
            )
    print("control: one point across the strict 30-per-tick boundary")
    short = pair(94, live[94][: 510 * 16], 1600, pcm, images)
    long = pair(94, live[94][: 511 * 16], 1600, pcm, images)
    assert short[1] == long[1][:-1] and long[2].startswith(short[2])
    print("matched audio generation at the stubbed Godot boundary")


if __name__ == "__main__":
    main()
