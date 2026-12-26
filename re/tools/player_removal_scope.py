"""Observe both player lookups and the published requests during removal.

Retain repeated counter stores and check each live FIFO slot, including
inlined pushes. A split build is a separate negative control.
"""

import argparse
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from player_machine import DI, IP, SP
from remote_server_lifetime import HIGH, SI, OriginalRoom, Room, Trace, duo


MASK = (1 << 64) - 1
EVENT_SIZE = 72


class RemovalWrites:
    """These short runs append to a drained FIFO without growing it."""

    def __init__(self, m, trace, send, seen):
        self.m, self.q, self.trace, self.seen = m, m.queue, trace, seen
        self.lock = self.direct = self.slot = None
        self.sites = []
        self.count = 0
        self.add = self.body(send) if isinstance(m, Room) else range(0x3D3530, 0x3D3630)
        self.cap, self.base, self.head = struct.unpack("<3Q", m.rd(self.q + 24, 24))
        assert self.head < self.cap and m.rq(self.q + 48) == 0
        m.uc.hook_add(UC_HOOK_CODE, self.enter, begin=send, end=send)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=self.q + 16, end=self.q + 80)
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.store, begin=self.base, end=self.base + self.cap * EVENT_SIZE - 1
        )

    def body(self, start):
        return range(start, min(pc for pc, _ in self.m.symbols if pc > start))

    def enter(self, u, pc, *_):
        m, q = self.m, self.q
        assert self.direct is self.slot is None and self.lock == u.reg_read(SP) + 8
        assert u.reg_read(DI) == q + 24 and m.rq(q + 16) == MASK
        event = u.reg_read(SI)
        self.direct = m.rd(event, EVENT_SIZE)
        self.seen.append((m.rq(event) - HIGH, self.trace.state()["Player"]))

    def store(self, u, _, addr, size, val, __):
        m, q = self.m, self.q
        pc, sp = u.reg_read(IP), u.reg_read(SP)
        assert size == 8 and addr % 8 == 0
        val &= MASK
        if addr == q + 16 and val == MASK:
            assert self.lock is self.direct is self.slot is None and m.rq(addr) == 0
            assert m.rq(q + 48) == self.count < self.cap
            assert m.rq(q + 72) == 0 and m.rd(q + 80, 1) == b"\0"
            self.lock = sp
            return
        assert self.lock is not None and m.rq(q + 16) == MASK
        if addr == q + 16:
            assert val == 0 and sp == self.lock and self.slot is not None
            self.commit(pc)
            return
        assert (pc in self.add) == (self.direct is not None), "unexpected add_event path"
        if addr == q + 48:
            assert self.slot is None and val == self.count + 1
            self.slot = self.base + (self.head + self.count) % self.cap * EVENT_SIZE
            self.length_pc, self.writes = pc, {}
        else:
            assert self.slot is not None and self.slot <= addr < self.slot + EVENT_SIZE
            assert addr not in self.writes
            self.writes[addr] = (pc, val)

    def commit(self, release):
        m, slot = self.m, self.slot
        assert m.rq(self.q + 48) == self.count + 1
        # Reused slots can already contain the expected tag.
        assert len(self.writes) == EVENT_SIZE // 8
        assert all(m.rq(p) == value for p, (_, value) in self.writes.items())
        tag = m.rq(slot) - HIGH
        assert tag in (72, 14)
        payload = (m.u32(slot + 8), m.u32(slot + 12)) if tag == 72 else (m.u32(slot + 8),)
        assert payload == ((90, 89) if tag == 72 else (self.pid,)), (tag, payload)
        state = tag, self.trace.state()["Player"]
        if self.direct is not None:
            assert m.rd(slot, EVENT_SIZE) == self.direct and self.seen[-1] == state
            route = "add_event"
        else:
            assert isinstance(m, Room)
            route = "request_remove_player" if tag == 72 else "remove_player"
            body = self.body(m.pick("::GraphwarGameStateManager>::" + route))
            assert release in body and self.length_pc in body
            assert all(pc in body for pc, _ in self.writes.values()), "inline owner"
            self.seen.append(state)
        self.sites.append(
            (route, tag, payload, hex(self.length_pc), hex(self.writes[slot][0]), hex(release))
        )
        self.count += 1
        self.lock = self.direct = self.slot = None


def compare(path, names, populated, separated, verbose):
    original = path is None
    m = OriginalRoom(78901) if original else Room(path, 78901)
    if original:
        names = [m.types[a][0] for _, a, _, _ in m.registry]
    trace = Trace(m, names)
    addr = trace.addr["Player"]
    entry = (
        0x475590
        if original
        else m.pick("::GraphwarGameStateManager>::request_remove_player")
    )
    send = 0x3D3530 if original else m.qadd
    hash_pc = 0x47DEC0 if original else m.pick("::hash::BuildHasher>::hash_one::<&u32>")
    seen = []

    def observe(u, pc, *_):
        seen.append(("hash", trace.state()["Player"]))

    if populated:
        for i, (accept, up) in zip((1, 2), duo(), strict=False):
            trace.step(i, accept, up)
    fifo = RemovalWrites(m, trace, send, seen)
    m.uc.hook_add(UC_HOOK_CODE, observe, begin=hash_pc, end=hash_pc)
    m.uc.ctl_flush_tb()
    base = 7 if populated else 0
    cases = (91, 94, 999) if populated else (999,)
    for pid in cases:
        assert m.rq(addr + 0x48) == (2 if populated else 0)
        assert trace.state()["Player"] == (1, 4, 0)
        m.wr(addr + 16, struct.pack("<q", base))
        trace.active = True
        trace.ops = []
        seen.clear()
        fifo.pid = pid
        fifo.sites.clear()
        (m.invoke_sparse if original else m.invoke)(entry, m.gsm, pid)
        trace.active = False
        assert fifo.lock is fifo.direct is fifo.slot is None and m.rq(m.queue + 16) == 0
        assert m.rq(m.queue + 48) == fifo.count
        assert trace.state()["Player"] == (1, 4, base)
        m.wr(addr + 16, bytes(8))
        expected = [("hash", (2, 4, base + 1))] if populated else []
        tags = [72, 14] if pid == 91 else [14]
        for tag in tags:
            expected.append((tag, (2, 4, base)))
        assert seen == expected, (pid, seen)
        assert [s[1] for s in fifo.sites] == tags
        ops = [
            (pc, delta)
            for pc, k, f, delta in trace.ops
            if k == "Player" and f == "borrow"
        ]
        want = [1, -1, 1, -1] if separated else ([1, 0, -1] if populated else [1, -1])
        assert [d for _, d in ops] == want, (pid, ops, want)
        assert [(k, f, d) for _, k, f, d in trace.ops if k in ("Player", "Queue")] == (
            [("Player", "rc", 1)]
            + [("Player", "borrow", d) for d in want]
            + [("Queue", "borrow", -1), ("Queue", "borrow", 1)] * len(fifo.sites)
            + [("Player", "rc", -1)]
        )
        if original:
            assert [int(pc, 16) for pc, _ in ops] == (
                [0x4755E8, 0x4756AD, 0x47575A] if populated else [0x4755E8, 0x47569E]
            )
        if verbose:
            print("base", base, "player", pid, "writes", ops, "events", seen, "FIFO", fifo.sites)
    return names


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--player", type=Path, help="Expect the original counter writes.")
    p.add_argument(
        "--split", type=Path, help="Require separate owner and leader borrows."
    )
    p.add_argument("--trace", action="store_true")
    p.add_argument("--check", action="store_true", required=True)
    args = p.parse_args()
    if not __debug__ or not (args.player or args.split):
        p.error("supply a player ELF and run with assertions enabled")
    for populated in (True, False):
        names = compare(None, None, populated, False, args.trace)
        for path, split in [(args.player, False), (args.split, True)]:
            if path:
                compare(path, names, populated, split, args.trace)
    print(
        "4 removal paths checked per build, including a shared reader and an empty table"
    )


if __name__ == "__main__":
    main()
