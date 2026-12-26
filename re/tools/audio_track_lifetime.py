#!/usr/bin/env python3
"""Compare Linux lifecycle metadata only. No engine, media, waveform or samples."""

import argparse
import hashlib
import struct
from pathlib import Path

from unicorn import UC_HOOK_MEM_READ

from audio_control_oracle import Audio, DI, SI, active, frame, info, points, team
from audio_oneshot import AudioMachine, eq, mirror, monitor, notify, process
from linux_oracle import REF_DIR, SHA256, LinuxOracle


class Shell(Audio):
    def constructor(self):
        # Bypass stream decoding. Supply only the ready-state controller layout.
        self.loader = self.rc(0x200)
        self.pcm = self.alloc(40)
        self.wr(self.pcm, struct.pack("<5Q", 1, 1, 0, 2, 0))
        ctrl = self.alloc(0xF0) + 24
        self.wr(ctrl - 24, struct.pack("<8Q", 1, 6, 0, 0, 8, 0, ctrl - 24, self.loader))
        self.wr(ctrl + 40, self.rd(0x953228, 32) + struct.pack("<2Q", 2634, 2712))
        self.wr(ctrl + 88, struct.pack("<5Q", self.pcm, 222, 333, 941, 942))
        for slot in range(128, 208, 16):
            self.wr(ctrl + slot, struct.pack("<2Q", slot, slot + 1))
        self.wr(ctrl + 208, bytes(8))
        self.next_player = 2000  # Avoid the upstream monitor's tick mutation on ID 1001.
        return ctrl


def state_only(m):
    monitor(m)

    def reject(*_):
        raise AssertionError("Unexpected sample access")

    m.uc.hook_add(UC_HOOK_MEM_READ, reject, begin=m.pcm + 16, end=m.pcm + 39)

    def playback(u):
        m.events.append(("playback", m.rq(u.reg_read(SI))))
        m.wr(u.reg_read(DI), struct.pack("<3Q", 1, 405, 495))

    def empty(_):
        m.events.append(("zero_capacity",))
        return 0

    def submit(_):
        m.events.append(("empty_submit",))
        return 1

    if isinstance(m, AudioMachine):
        m.bind("::AudioStreamPlayer>", "::get_stream_playback", playback)
        m.bind(
            "::AudioStreamPlayback>>::cast::<",
            "::AudioStreamGeneratorPlayback>",
            lambda u: Audio.cast(m, u),
        )
        m.bind("::AudioStreamGeneratorPlayback>", "::get_frames_available", empty)
        m.bind("::AudioStreamGeneratorPlayback>", "::push_buffer", submit)
        for method in ("ffi_default", "ffi_destroy", "op_push_back"):
            m.bind(
                "::Vector2 as ",
                "PackedElement>::" + method,
                reject if method == "op_push_back" else lambda _: 0,
            )
    else:
        for slot, callback in [
            (0x9BC0F8, playback),
            (0x9BC100, empty),
            (0x9BC118, submit),
            (0x9BC0A0, reject),
        ]:
            m.hook_funcs[m.rq(slot)] = callback


def exercise(m):
    state_only(m)
    summary = []

    def state(step):
        hum = []
        for slot in LinuxOracle.buckets(m, m.scene + 40, 48):
            eq(m.rq(slot + 8), m.pcm)
            eq(m.rq(slot + 32), m.rq(slot + 24) + 100)
            hum.append((m.u32(slot), m.rq(slot + 24), m.u32(slot + 16), m.u32(slot + 40), m.u32(slot + 44)))
        eq(m.rq(m.pcm), len(hum) + 1)
        eq(m.rq(m.scene + 64), len(hum))
        summary.append((step, sorted(hum), m.rq(m.pcm), m.rows[-1]))
        return {sid: (player, base) for sid, player, phase, base, offset in hum}

    def callback(tag, kind=0, at=0):
        notify(m, tag, kind, at)
        return state((tag, kind, at))

    def step(t, paused=True, offline=False):
        process(m, t, paused=paused, offline=offline)
        eq(m.u32(m.tick + 64), t)
        out = state((t, paused, offline))
        events = m.rows[-1][2]

        def find(kind):
            return [e[1] for e in events if e[0] == kind]

        if offline:
            eq(events, [])
        pumped = [] if paused or offline else sorted(p for p, b in out.values())
        eq(sorted(find("playback")), pumped)
        for kind in ("zero_capacity", "empty_submit"):
            eq(sum(e[0] == kind for e in events), len(pumped))
        return out, find("play"), find("free")

    def enqueue():
        for _ in range(4):
            callback(15)
        callback(44, 0, 101)
        callback(44, 1, 101)
        callback(44, 2, 112)

    def base(tick):
        return struct.unpack("<I", struct.pack("<f", tick))[0]

    enqueue()
    first, starts, frees = step(101)
    eq(set(first), {210, 211, 212, 213})
    eq({v[1] for v in first.values()}, {base(101)})
    eq(starts, [2007, 2008, 2009, 2010, 2000])
    eq(frees, [2001, 2002, 2003, 2004, 2005])
    eq(step(101), (first, [], []))
    eq(step(102, paused=False), (first, [], []))
    held = {k: v for k, v in first.items() if k != 210}
    eq(step(108), (held, [], [first[210][0]]))
    m.playing.discard(2000)
    for _ in range(2):
        eq(step(108, offline=True), (held, [], []))
        eq(m.rows[-1][1], [(2000, 2100, 0, 1), (2006, 2106, 112, 0)])
    # Keep identical function data at the controller boundary. Setup clears
    # the old queue before the next process call, without flushing the hum map.
    eq(callback(30, 1), held)
    eq(m.rows[-1][1], [])
    eq([e[1] for e in m.rows[-1][2] if e[0] == "free"], [2000, 2006])
    enqueue()
    resumed = {**held, 210: (2018, base(105))}
    eq(step(105), (resumed, [2018, 2011], [2012, 2013, 2014, 2015, 2016]))
    eq(step(107), (resumed, [], []))
    eq(step(103), (resumed, [], []))
    eq(step(104, paused=False), (resumed, [], []))
    remaining, starts, frees = step(111)
    eq(remaining, {k: first[k] for k in (212, 213)})
    eq((starts, sorted(frees)), ([], sorted([2018, first[211][0]])))
    eq(step(112), (remaining, [2017], []))
    m.playing.difference_update({2011, 2017})
    inactive, starts, frees = step(118)
    eq((inactive, starts), ({}, []))
    eq(sorted(frees), sorted([2011, 2017, first[212][0], first[213][0]]))
    eq(step(100), ({}, [], []))
    fresh, starts, frees = step(107)
    eq((set(fresh), starts, frees), (set(first), [2019, 2020, 2021, 2022], []))
    eq({v[1] for v in fresh.values()}, {base(107)})
    eq(step(118)[0], {})
    return summary


def main():
    eq(hashlib.sha256((REF_DIR / "game/libgraphwarrust.so").read_bytes()).hexdigest(), SHA256)
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, required=True)
    args = ap.parse_args()
    print("Linux original", SHA256)
    a = Shell()
    packets = [frame("GameStateInfo", game_state="Setup")]
    for i in range(4):
        sid = 210 + i
        d = 1 if i < 2 else -1
        packets += [
            frame("SoldierInfo", soldier_id=sid, player_id=20 + i),
            team(1 if i < 2 else 2, sid),
            info("0", sid=sid),
            active(100, sid),
            points(x=-1.0 * d, end=(i + 1.0) * d, sid=sid),
        ]
    a.send(packets)
    print("tracks", a.stores)
    eq(a.stores, [[210, 214], [211, 321], [212, 427], [213, 534]])
    b = mirror(a, args.player)
    print("process", hex(0x4BFE10), hex(b.audio["process"]))
    expected = exercise(a)
    got = exercise(b)
    eq(len(expected), 31)
    eq(sum(len(row[3][2]) for row in expected), 285)
    eq(len(got), len(expected))
    for i, (row, ref) in enumerate(zip(got, expected)):
        eq((i, row), (i, ref))
    print("matched", len(got), "steps", sum(len(row[3][2]) for row in got), "observations")
    for step, hum, rc, (_, queue, ops) in got:
        if type(step[1]) == bool:
            live = [
                (sid, player, int(struct.unpack("<f", struct.pack("<I", base))[0]))
                for sid, player, _, base, _ in hum
            ]
            print(
                step,
                "hum",
                live,
                "queue",
                [r[0] for r in queue],
                "operations",
                [e[:2] for e in ops if e[0] in ("play", "free")],
            )


if __name__ == "__main__":
    main()
