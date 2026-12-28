#!/usr/bin/env python3
"""Observe tick corrections at every split of one stream from the Linux room.

Drive the actual Linux room and visitor with a scripted host, virtual timers
and ordered socket bytes. The visitor requests a clock sample itself. The
experiment controls which bytes are available on each client poll.
"""

import argparse
import contextlib
import gc
import io
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP

from function_fire_batches import install
from player_machine import player_elf_machines
from ring_join_timing import (
    FD,
    HELLO,
    HOST,
    START,
    START_GAME,
    TICK,
    V4,
    V6,
    VISITOR,
    OriginalRoom,
    OriginalVisitor,
    PlayerVisitor,
    Server,
    before_event,
    frame,
    frames,
    observe_clock,
    state,
    tags,
)

ASK = frame("TickRequest")
WIRE = "48b86cde15662cfe93b832a9d948c51165183a37b67a7adbf35298d9e0108bc4"


class Visitor:
    def __init__(self, path):
        self.steps = 2
        self.path = path
        with contextlib.redirect_stdout(io.StringIO()):
            m = self.m = PlayerVisitor(path) if path else OriginalVisitor()
            observe_clock(m)
            self.rec, _, _ = install(m, path)
        assert m.writes == {FD: HELLO}
        self.writes = []
        self.queue = m.incoming if path else m.remote
        m.uc.hook_add(UC_HOOK_CODE, before_event, user_data=m, begin=m.remote_pc, end=m.remote_pc)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.clock, begin=m.tick + 64, end=m.tick + 67)
        m.uc.ctl_flush_tb()

    def clock(self, uc, access, address, size, value, _):
        assert address == self.m.tick + 64 and size == 4
        self.writes.append((uc.reg_read(UC_X86_REG_RIP), value, len(self.m.seen), self.m.rq(self.rec + 16)))

    def wire(self, raw):
        return json.loads(self.m.serialize(raw)) if self.path else self.m.wire(raw)

    def poll(self, t, packet, pending=b""):
        """Advance virtual time to poll t. Only the given suffix may remain unread."""
        m = self.m
        assert t - 2 > self.steps
        self.steps = t - 2
        m.timer = START + self.steps * TICK + 10_000
        m.seen = []
        m.writes.clear()
        m.delivered.clear()
        self.queue.clear()
        self.writes.clear()
        old = m.rq(self.rec + 16)
        m.bufs[FD] += packet
        available = m.bufs[FD]
        assert available.endswith(pending)
        complete = available[: len(available) - len(pending)]
        m.invoke(m.pc, *m.args)
        assert m.bufs[FD] == pending, (t, len(m.bufs[FD]), len(pending))
        assert m.rq(m.queue + 48) == m.rq(m.queue + 72) == m.u32(m.stream + 16) == 0
        assert m.rq(m.tick + 16) * 10**9 + m.u32(m.tick + 24) == self.steps * TICK
        assert len(m.seen) == len(self.queue)
        received = [self.wire(e) for e in self.queue]
        assert [next(iter(e)) for e in received] == tags(complete)
        return received, self.recorded(old), m.writes.get(FD, b"")

    def recorded(self, old):
        """Read the live recorder suffix, including any changes to earlier rows."""
        m = self.m
        base, end = m.rq(self.rec + 8), m.rq(self.rec + 16)
        assert old <= end <= m.rq(self.rec) < 256
        return [(m.u32(p + 72), self.wire(m.rd(p, 72))) for p in (base + i * 80 for i in range(old, end))]

    def opening(self, setup, play):
        _, recorded, tick_and_join = self.poll(5, setup)
        assert len(recorded) == 24 and tick_and_join == ASK + frame("NewPlayerRequest", connection_id=96)
        _, recorded, out = self.poll(6, play)
        assert not out and len(recorded) == 70 and self.m.u32(self.m.tick + 64) == 6
        assert state(self.m) == (2, [92, 94])
        # Consume the elapsed time through the actual client loop.
        assert self.poll(60, b"") == ([], [], ASK)
        assert [v for _, v, _, _ in self.writes] == list(range(7, 61))
        assert self.poll(79, b"") == ([], [], b"")
        assert [v for _, v, _, _ in self.writes] == list(range(61, 80))


def room(path):
    """Obtain the stream from a host and a visitor in a real server event loop."""
    game = Server(path, 78901, first=4) if path else OriginalRoom(78901, first=4)
    client = Visitor(path)
    add = frame("NewPlayerRequest", connection_id=89)
    host = {
        1: HELLO,
        2: add,
        3: add,
        4: frame("TurnModeChangeRequest"),
        6: START_GAME,
        60: frame("FunctionUpdateRequest", player_id=90, function="x"),
        62: frame("FunctionUpdateRequest", player_id=90, function="2*x"),
    }
    up = {5: client.m.writes[FD]}
    batches = {}
    for t in range(1, 63):
        incoming = {k: v for k, v in ((HOST, host.get(t)), (VISITOR, up.get(t))) if v}
        accept = [(HOST, V4)] if t == 1 else [(VISITOR, V6)] if t == 5 else []
        if path:
            game.step_wire(t, accept, incoming)
        else:
            game.step(t, accept=accept, receive=list(incoming.items()))
        if data := game.writes.get(VISITOR):
            batches[t] = data
        if t in (5, 6, 60):
            _, saved, packet = client.poll(t, batches[t] if t < 60 else b"")
            if t == 5:
                assert len(saved) == 24 and packet == ASK + frame("NewPlayerRequest", connection_id=96)
            elif t == 6:
                assert len(saved) == 70 and not packet
            else:
                assert not saved and packet == ASK
            up[t + 1] = packet
    assert list(batches) == [5, 6, 60, 61, 62]
    assert state(game) == (2, [92, 94])
    assert [len(batches[t]) for t in (60, 61, 62)] == [75, 35, 77]
    assert batches[61] == frame("TickReply", current_tick=61)
    data = stream(batches)
    assert len(data) == 187 and sha256(data).hexdigest() == WIRE
    return batches


def stream(batches):
    return b"".join(batches[i] for i in (60, 61, 62))


def parts(data, cut):
    if cut is None:
        return [data]
    if cut == "byte":
        return [bytes([b]) for b in data]
    return [data[:cut], data[cut:]]


def deliver(batches, path, cut):
    guest = Visitor(path)
    guest.opening(batches[5], batches[6])
    m = guest.m
    data = stream(batches)
    # Offsets in the three two-byte length-prefixed messages.
    ends = [0, 75, 110, 187]
    records = []
    writes = []
    start = 0
    tick = 79
    for t, packet in enumerate(parts(data, cut), 80):
        stop = start + len(packet)
        complete = max(x for x in ends if x <= stop)
        first = max(x for x in ends if x <= start)
        done = frames(data[first:complete])
        events, added, out = guest.poll(t, packet, data[complete:stop])
        assert events == done
        tick += 1
        assert out == (ASK if tick % 60 == 0 else b"")
        sequence = [(tick, 0)]
        if first < 110 <= complete:
            tick = 61
            sequence.append((tick, 2 if first == 0 else 1))
        assert [(v, n) for _, v, n, _ in guest.writes] == sequence
        # The correction runs while earlier events from this poll are still queued.
        assert all(length == 94 + len(records) for _, _, _, length in guest.writes)
        if not path:
            assert [pc for pc, *_ in guest.writes] == [0x51987D, 0x3E28E3][: len(sequence)]
        writes.extend((t, v, n) for _, v, n, _ in guest.writes)
        assert m.u32(m.tick + 64) == tick
        assert added == [(tick, event) for event in done if "FunctionInfo" in event]
        records.extend(added)
        start = stop
    assert start == len(data) and not m.bufs[FD] and state(m) == (2, [92, 94])
    assert [v for _, v in records] == [frames(batches[t])[0] for t in (60, 62)]
    assert guest.recorded(94) == records
    return tuple(t for t, _ in records), writes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--all", action="store_true", help="Visit every byte boundary, including both ends.")
    parser.add_argument("--player", type=Path, required=True, action="append")
    args = parser.parse_args()
    if not __debug__ or set(player_elf_machines(args.player).values()) != {62}:
        parser.error("use assertions and distinct x86-64 Linux players")
    variants = list(range(188)) if args.all else [0, 1, 74, 75, 76, 109, 110, 111, 186, 187]
    observed = {}
    for path in [None, *args.player]:
        batches = room(path)
        if path is None:
            expected = batches
        else:
            assert batches == expected
        print(path.name if path else "original", "room", WIRE, flush=True)
        counts = Counter()
        for i, cut in enumerate([None, "byte", *variants]):
            item = deliver(batches, path, cut)
            if path is None:
                observed[cut] = item
            else:
                assert item == observed[cut], cut
            ticks = item[0]
            if cut == "byte":
                assert ticks == (154, 138)
            elif cut is None:
                assert ticks == (61, 61)
            else:
                counts[ticks] += 1
                if 75 <= cut < 110:
                    assert ticks == (80, 61)
                elif 110 <= cut < 187:
                    assert ticks == (61, 62)
                else:
                    assert ticks == (61, 61)
            gc.collect()
            if i % 20 == 0:
                print(i, cut, ticks, flush=True)
        print("two polls", counts, flush=True)
        if args.all:
            assert counts == {(61, 61): 76, (80, 61): 35, (61, 62): 77}
    print("PASS", len(args.player), "players", len(variants), "splits plus joined and single-byte arrivals")


if __name__ == "__main__":
    main()
