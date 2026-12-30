#!/usr/bin/env python3
"""Contrast a target's last valid draw, retry on the same map, and terrain replacement.

Runs actual 2.0.60 Linux terrain, placement, path and acceptance callbacks in
the supplied libraries. The inputs are fixed 64-bit random words and two
singleton rosters, with a third preloaded position as a clearing witness.
Pump the actual server queue, feed one of the two in-memory client streams
to the recorder, then supply a single artificial EndingGame to trigger saving.
Compare the named fields, stream bytes and in-memory gzip, not addresses,
padding or code generation.
"""

import argparse
import gc
import gzip
import json
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from struct import pack, unpack
from hashlib import sha256
from typing import NamedTuple
from unicorn import UC_HOOK_CODE

from campaign_dispatch import callsite
from legacy_room import RequestRoom
from result_authority_player import OriginalRoom
from result_authority import frames
from server_connection_oracle import V4, V6, frame
from turn_missing_team import HELLO
from room_recorder_pair import RecorderPeer, OriginalPeer, install, files
from level_generator_oracle import HALF, Oracle, SID, TID
from linux_oracle import LinuxOracle, _require as check
from player_machine import AX, DI, SI, player_elf_machines

SMALL = 0x2800000000000001
CASES = ((0, 0), (0, 99), (1, 0), (4, 0), (5, 0))


def stream(failed, misses):
    yield from [SMALL] + [SMALL, HALF, HALF] * 5
    for i in range(failed):
        yield from [HALF, (i + 1) << 60] + [0, HALF] * 100
    if failed == 5:
        yield from [SMALL] + [SMALL, HALF, HALF // 2] * 5
    # The last-chance and the one-retry paths differ by just one word
    # within their common prefix. The latter consumes four extra draws.
    yield from [HALF, 1 << 60 if misses else HALF] + [0, HALF] * misses + [HALF, HALF]


class Player(RequestRoom):
    # step_wire constructs a Tick from two arguments. queued reads an event pointer.
    def event(self, ptr, *data):
        if data:
            return super().event(ptr, *data)
        return Oracle.event(self, ptr)

    queued = LinuxOracle.queued
    buckets = LinuxOracle.buckets

    def trace(self, pc, fn):
        self.uc.hook_add(UC_HOOK_CODE, lambda u, p, *_: fn(u, p), begin=pc, end=pc)

    def inject(self, u):
        check(
            self.rq(self.rng) == 1
            and (not self.consumed or self.rq(self.rng + 0x110) == 2),
            "one u64 per handle",
        )
        w = next(self.words)
        self.consumed.append(w)
        self.wr(self.rng, pack("<Q", 2))
        self.wr(self.rng + 16, pack("<Q", w))
        self.wr(self.rng + 0x110, pack("<Q", 0))
        return self.rng

    def set_one(self, ptr, key, owner=None):
        # Mirror LinuxOracle.singleton_ids using the player's own hasher.
        p = self.alloc(4)
        self.wr(p, pack("<I", key))
        h = self.invoke(self.pick("::hash_one::<&u32>"), ptr + 56, p)
        sz = 8 if owner is not None else 4
        idx = h & 15
        ctrl = self.alloc(16 * sz + 32) + sz * 16
        g = bytearray([255] * 16)
        g[idx] = h >> 57
        self.wr(ctrl, bytes(g) * 2)
        self.wr(ctrl - (idx + 1) * sz, pack("<II", key, owner or 0)[:sz])
        self.wr(ptr + 24, pack("<4Q", ctrl, 15, 13, 1))

    def prepare(self):
        self.team = self.manager("team_manager")
        self.positions = self.manager("plane_pos_manager")
        self.set_one(self.manager("soldier_manager"), SID, 12)
        self.set_one(self.manager("target_manager"), TID)
        add = self.pick("::GraphwarTeamManager>::add_to_team")
        self.invoke(add, self.team, SID, 0)
        self.invoke(add, self.team, TID, 1)
        check(
            self.drain({})
            == [
                {"TeamInfo": {"entity_id": x, "team": t}}
                for x, t in ((SID, "Team1"), (TID, "Team2"))
            ],
            "teams",
        )
        self.generator = self.alloc(16)
        self.wr(self.generator, pack("<2Q", self.rq(self.modules), self.queue))
        self.rng = self.alloc(512)
        self.wr(self.rng, pack("<2Q", 1, 1))
        self.consumed = []
        pc = self.pick("::rngs::thread::thread_rng")
        check(pc not in self.hooks, "duplicate RNG adapter")
        self.hooks[pc] = self.inject
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)
        gen = "::GraphwarLevelGenerator>::"
        layout = self.pick(gen + "generate_level::{closure#1}")
        calc = self.pick("::GraphwarPathCalculator>::calculate_paths")
        self.invoke_args = (self.pick(gen + "generate_level"), self.generator)
        return (
            self.pick("::GraphwarPlanePosManager>::set_position"),
            self.pick(gen + "generate_level::{closure#0}"),
            self.pick(gen + "place_entity"),
            layout,
            self.pick("::GraphwarEventQueue>::send_buffer"),
            callsite(self, layout, calc)[1],
            self.pick("::GraphwarObstacleManager>::is_obstacle"),
        )


class Original(OriginalRoom):
    thread_rng = Oracle.thread_rng
    next_word = Oracle.next_word
    event = Oracle.event

    def __init__(self):
        super().__init__(45678, first=77)
        self.container = self.modules
        self.generator = self.alloc(16)
        self.wr(self.generator, pack("<2Q", self.container, self.queue))
        self.rng = self.rc(16)
        self.consumed = []
        self.team = self.managers[10]
        self.positions = self.managers[6]

    def prepare(self):
        self.hook(self.rq(0x9BB290), self.thread_rng)
        self.hook(0x47F700, self.next_word)
        soldiers, targets = self.managers[5], self.managers[9]
        self.singleton_ids(soldiers - 24, SID, 12)
        self.singleton_ids(targets - 24, TID)
        self.invoke(0x3C17D0, self.team, SID, 0)
        self.invoke(0x3C17D0, self.team, TID, 1)
        self.step()
        terrain, accept, captured = [self.alloc(8) for _ in range(3)]
        self.wq(terrain, self.generator)
        self.wq(captured, self.container)
        self.wq(accept, captured)
        self.wq(self.container + 8, self.rq(self.container + 8) + 1)
        check(
            (self.rq(0x957F80 + 32), self.rq(0x957FA8 + 32)) == (0x466C20, 0x4661A0),
            "closures",
        )
        self.invoke_args = (
            0x466D20,
            self.generator,
            terrain,
            0x957F80,
            accept,
            0x957FA8,
        )
        return 0x3C64C0, 0x466C20, 0x465A70, 0x4661A0, 0x3D3410, 0x468639, 0x3F15B0


def run(path, failed, misses):
    with redirect_stdout(StringIO()):
        vm = Player(path, 45678, first=77) if path else Original()
    acc = [(8, V4), (9, V6)]
    h = {8: HELLO, 9: HELLO}
    if path:
        vm.step_wire(1, acc, h)
    else:
        vm.step(1, accept=acc, receive=list(h.items()))
    hello = vm.writes[9]
    assert frames(hello)[0] == {"NewConnection": {"connection_id": 90}}
    assign, terrain, place, layout, send, paths_done, probe = vm.prepare()
    team = vm.writes[9]
    assert team == vm.writes[8]
    assert frames(team) == [
        {"TeamInfo": {"entity_id": k, "team": f"Team{t}"}}
        for k, t in ((SID, 1), (TID, 2))
    ]
    ptr = vm.alloc(24)
    vm.wr(ptr, pack("<3d", -12.5, 0.0, 0.5))
    vm.invoke(assign, vm.positions, 99, ptr)
    observations = []
    paths = []
    samples = []

    def record(key):
        tbl = vm.rq(vm.positions + 16) + 24
        positions = sorted(
            [vm.u32(b), *unpack("<3Q", vm.rd(b + 8, 24))] for b in vm.buckets(tbl, 32)
        )
        check(len(positions) == vm.rq(tbl + 24), "position storage")
        observations.append(
            (
                key,
                len(vm.consumed),
                positions,
                vm.queued(True),
                vm.queued(),
                vm.rd(vm.queue + 80, 1)[0],
            )
        )

    def capture(u, _):
        paths.append([])
        for p in vm.buckets(u.reg_read(AX), 32):
            dst, n = vm.rq(p + 16), vm.rq(p + 24)
            check(n <= vm.rq(p + 8) and n <= 2, "path length")
            paths[-1].append([vm.u32(p), [vm.u32(dst + j * 4) for j in range(n)]])
        paths[-1].sort()

    def sample(u, _):
        if observations and type(observations[-1][0]) is int:
            samples.append((len(vm.consumed), vm.rd(u.reg_read(SI), 16)))

    vm.trace(terrain, lambda *_: record("terrain"))
    vm.trace(place, lambda u, _: record(u.reg_read(SI) & 0xFFFFFFFF))
    vm.trace(layout, lambda *_: record("accept"))
    vm.trace(send, lambda *_: record("send"))
    vm.trace(paths_done, capture)
    vm.trace(probe, sample)
    vm.words = stream(failed, misses)
    vm.uc.ctl_flush_tb()
    (vm.invoke if path else vm.invoke_sparse)(*vm.invoke_args)
    record("done")
    check(vm.consumed == list(stream(failed, misses)), "random words")
    if path:
        check(vm.rq(vm.rng) == 1 and vm.rq(vm.rng + 0x110) == 2, "final RNG draw")
    if path:
        events = vm.drain({})
    else:
        events = vm.step()["stream"]
    assert vm.writes[8] == vm.writes[9]
    assert events == frames(vm.writes[9])
    assert [project(e) for e in events] == observations[-1][4]
    return (observations, paths, samples), (hello, team, vm.writes[9])


def bits(*v):
    return unpack("<3Q", pack("<3d", *v))


def project(event):
    [(kind, body)] = event.items()
    if kind == "ClearObstacles":
        assert body == {}
        return [39]
    xyz = bits(body["pos_x"], body["pos_y"], body["radius"])
    if kind == "PosInfo":
        return [26, body["entity_id"], *xyz]
    assert kind == "AddObstacle"
    return [40, *xyz]


def expected(failed, misses):
    mark = [99, *bits(-12.5, 0.0, 0.5)]
    main = [[26, *mark]]
    old = [mark]
    steps = []
    samples = {}
    draws = 0
    for i in range(failed + 1):
        if i % 5 == 0:
            steps.append(("terrain", draws, old, [], main, 1))
            obstacles = [[39]] + [[40, *bits(0.0, -8.3 if i else 0.0, 0.8)]] * 5
            staged = obstacles
            draws += 16
        steps.append((SID, draws, [], staged, main, 1))
        y = -14.0 + (i + 1) * 1.75 if i < failed or misses else 0.0
        soldier = [SID, *bits(-12.5, y, 0.5)]
        staged = staged + [[26, *soldier]]
        old = [soldier]
        draws += 2
        samples[draws] = 48
        steps.append((TID, draws, old, staged, main, 1))
        for _ in range(100 if i < failed else misses):
            draws += 2
            samples[draws] = 19
    target = [TID, *bits(12.5, 0.0, 0.5)]
    staged = staged + [[26, *target]]
    draws += 2
    samples[draws] = 48
    positions = [soldier, target]
    for stage in ("accept", "send"):
        steps.append((stage, draws, positions, staged, main, 1))
    steps.append(("done", draws, positions, [], main + staged, 0))
    return steps, samples


def verify(case, row):
    observations, paths, samples = row
    steps, counts = expected(*case)
    check(len(observations) == len(steps), "boundary count")
    for i, (observed, expected_step) in enumerate(zip(observations, steps)):
        check(observed == expected_step, (case, i, observed, expected_step))
    check(paths == [[[7, [7, 19]], [19, [19, 7]]]], (case, paths))
    check(Counter(n for n, _ in samples) == counts, ("probe counts", case))
    print(
        f"failed={case[0]} final_misses={case[1]} words={steps[-1][1]} probes={len(samples)} snapshots={len(steps)} staged_at_commit={len(steps[-2][3])} final_events={len(steps[-1][4])}"
    )


class Capture(NamedTuple):
    steps: list
    archive: bytes

    @property
    def final_positions(self):
        return self.steps[-1][0]


class Trial(NamedTuple):
    boundaries: list
    paths: list
    samples: list
    wire: tuple
    captures: list


def peer(path, wire):
    if path:
        m = RecorderPeer(path, 77)
        m.pc, m.remote_pc = m.next_tick, m.remote

        def observe(u, *_):
            m.incoming.append(m.rd(u.reg_read(DI), 72))

        m.uc.hook_add(UC_HOOK_CODE, observe, begin=m.remote, end=m.remote)
    else:
        m = OriginalPeer(77)
        m.pc, m.remote_pc = 0x518240, 0x3E2830
        m.invoke = m.invoke_sparse

    pos = m.manager("plane_pos_manager") if path else m.registry[5][3] + 24
    rec, callback, _ = install(m, path)
    if not path:
        assert callback == 0x3D4FA0
    output, counts = files(m, path, rec)
    m.uc.ctl_flush_tb()
    snapshots = []
    expected = []
    latest = {}
    end = frame("GameStateInfo", game_state="EndingGame")
    for tick, buf in enumerate((*wire, end), 3):
        row = m.step_wire(buf, None) if path else m.step(data=buf)
        assert row["connected"] and row["id"] == 90 and row["tick"] == tick
        events = frames(buf)
        assert row["remote"] == events
        recorded = events[1:] if tick == 3 else events
        if tick >= 5:
            assert row["events"][1:] == events
        for e in recorded:
            expected.append({"tick": tick, "event": e})
            if "PosInfo" in e:
                _, k, *xyz = project(e)
                latest[k] = xyz
        tbl = m.rq(pos + 16) + 24
        snapshot = sorted(
            [m.u32(b), *unpack("<3Q", m.rd(b + 8, 24))]
            for b in LinuxOracle.buckets(m, tbl, 32)
        )
        assert len(snapshot) == m.rq(tbl + 24)
        assert snapshot == sorted([k, *xyz] for k, xyz in latest.items())
        assert m.rq(rec + 16) == (len(expected) if tick < 3 + len(wire) else 0)
        snapshots.append((snapshot, row["events"], row["writes"]))
    assert len(output) == 1 and counts == [len(expected)]
    replay = [json.loads(b) for b in gzip.decompress(output[0]).splitlines()]
    assert replay == expected
    print("stored", counts[0], len(output[0]), sha256(output[0]).hexdigest())
    return Capture(snapshots, output[0])


def delivery(path, wire, retry):
    hello, team, layout = wire
    assert list(map(len, (hello, team))) == [606, 91]
    print("layout bytes per connection", len(layout))
    saved = [peer(path, wire)]
    if retry:
        # Only these controls change layout delivery. Reuse the actual frames.
        packets = []
        while layout:
            end = int.from_bytes(layout[:2], "big") + 2
            assert 2 < end <= len(layout)
            packets.append(layout[:end])
            layout = layout[end:]
        assert len(packets) == 10
        for packet, y in zip(packets[-3:-1], (-12.25, 0.0), strict=True):
            assert project(frames(packet)[0]) == [26, SID, *bits(-12.5, y, 0.5)]
        saved.append(
            peer(path, (hello, team, b"".join(packets[:-2]), b"".join(packets[-2:])))
        )
        packets[-3], packets[-2] = packets[-2], packets[-3]
        saved.append(peer(path, (hello, team, b"".join(packets))))
        normal, split, swapped = saved
        assert (
            normal.final_positions == split.final_positions != swapped.final_positions
        )
        assert len({row.archive for row in saved}) == 3
        # The split exposes the old soldier position for one tick.
        assert split.steps[2][0] == [
            [SID, *bits(-12.5, -12.25, 0.5)],
            [99, *bits(-12.5, 0.0, 0.5)],
        ]
        assert swapped.final_positions[0] == [SID, *bits(-12.5, -12.25, 0.5)]
    return saved


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--player", action="append", required=True, type=Path)
    if not __debug__:
        p.error("do not disable assertions")
    args = p.parse_args()
    if set(player_elf_machines(args.player).values()) != {62}:
        p.error("expected Linux x86-64 player libraries")
    a, b = [list(stream(*case)) for case in ((0, 99), (1, 0))]
    check(
        (len(a), len(b)) == (218, 222)
        and [i + 1 for i, (x, y) in enumerate(zip(a, b)) if x != y] == [217],
        "one different draw",
    )
    refs = {}
    for path in [None, *args.player]:
        print(
            "Linux 2.0.60"
            if not path
            else "player " + sha256(path.read_bytes()).hexdigest()
        )
        for case in CASES:
            row, wire = run(path, *case)
            verify(case, row)
            captures = delivery(path, wire, case == (1, 0))
            gc.collect()
            row = Trial(*row, wire, captures)
            if path:
                check(row == refs[case], (path, case))
            else:
                refs[case] = row
    immediate, retried = refs[0, 0], refs[1, 0]
    a, b = immediate.boundaries[-1], retried.boundaries[-1]
    check(a[2] == b[2], "same final positions")
    check(a[4] != b[4], "different position history")
    first, second = immediate.captures[0], retried.captures[0]
    assert first.final_positions == second.final_positions
    assert first.archive != second.archive
    print("verified", len(CASES), "cases in", len(args.player) + 1, "ELF images")


if __name__ == "__main__":
    main()
