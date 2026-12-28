#!/usr/bin/env python3
"""Compare chat reads, queue transfers and final drops in Linux guest images.

Use --previous for builds that read the owned request again after taking the
queue. Each image runs both directions.
The final batch has a timing control. It shortens one valid six-byte string
in guest memory as the queue becomes exclusive. No sockets or stored messages.
"""

import gc
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from history_recording_pair import LinuxRoom
from legacy_room import RequestRoom, comparison_images
from linux_oracle import LinuxOracle
from player_machine import DI, IP, SI, SP
from remote_server_lifetime import (
    GUEST,
    HELLO,
    LEADER,
    OriginalRoom,
    Trace,
    frame,
)

HIGH = 1 << 63
MASK = 2 * HIGH - 1
CONTROL = "ABCDEF"
BATCHES = (
    (LEADER, ("Hello", "π")),
    (GUEST, ("same", "same", "")),
    (LEADER, ("🎯", "  a\nb\0c  ")),
    (GUEST, ("", "line", "again")),
    (LEADER, (CONTROL, "untouched")),
)


def packets(sender, values, request=False):
    kind = "ChatMessageRequest" if request else "ChatMessage"
    return b"".join(frame(kind, entity_id=sender, message=v) for v in values)


def fields(ops, up, previous):
    """Compare reads on each side of the queue borrow, not register order."""
    assert ops[0] == 0
    test, lock, append = (ops.index(k) for k in ("test", "lock", "append"))
    assert lock == test + 1 and ops[append:] == ["append", "give"], ops
    before, after = sorted(ops[1:test]), sorted(ops[lock + 1 : append])
    if up:
        assert before == [8, 16, 24, 32] and after == (
            [8, 16, 24] if previous else []
        ), ops
    else:
        assert before == [8, 16] and after == [24, 32], ops


class Messages:
    def __init__(self, m, up, previous=False):
        self.m, self.q = m, m.queue
        self.up, self.previous = up, previous
        self.active = False
        self.current, self.pending = [], {}
        self.calls = []
        self.sites = {}
        self.n = self.released = self.edits = 0
        m.uc.hook_add(UC_HOOK_MEM_READ, self.read)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=self.q + 16, end=self.q + 55)
        rows = sorted(
            (m.u32(s), m.rq(b), m.rq(s + 8), m.rq(m.rq(s + 16) + 32))
            for b in LinuxOracle.buckets(m, m.handler + 8, 56)
            for s in LinuxOracle.buckets(m, b + 8, 24)
        )
        assert [i for i, *_ in rows] == list(range(1, 89 if up else 70))
        subs = [(i, env, pc) for i, k, env, pc in rows if k == 71]
        assert [i for i, *_ in subs] == ([44, 57] if up else [43])
        for i, env, pc in subs:
            m.uc.hook_add(UC_HOOK_CODE, self.receive, (i, env), begin=pc, end=pc)
        if hasattr(m, "hooks"):
            for kind in ("alloc", "dealloc", "realloc"):
                pc = m.one("__rustc::__rust_" + kind)
                f = m.hooks[pc]
                m.hooks[pc] = lambda u, f=f, k=kind: self.memory(u, k) or f(u)
        else:
            for pc, kind in (
                (0x528060, "alloc"),
                (0x528070, "dealloc"),
                (0x528080, "realloc"),
            ):
                m.uc.hook_add(
                    UC_HOOK_CODE,
                    lambda u, pc, n, k: self.memory(u, k),
                    kind,
                    begin=pc,
                    end=pc,
                )
        m.uc.ctl_flush_tb()

    def event(self, p, tag):
        m = self.m
        assert m.rq(p) == HIGH + tag
        cap, ptr, n, sender = unpack("<QQQI", m.rd(p + 8, 28))
        assert n <= cap < 1024
        return sender, cap, ptr, m.rd(ptr, n) if n else b""

    def queued(self):
        m = self.m
        cap, p, head, n = unpack("<4Q", m.rd(self.q + 24, 32))
        assert n <= cap and not m.rq(self.q + 72)
        return [self.event(p + 72 * ((head + i) % cap), 71) for i in range(n)]

    def consumed(self, label, item):
        assert not self.active and not self.m.rq(self.q + 16)
        remaining = self.queued()
        i = len(self.current) - len(remaining) - 1
        assert i >= 0 and item == self.current[i] and remaining == self.current[i + 1 :]
        self.calls.append((i, label))

    def receive(self, u, pc, n, info):
        p = u.reg_read(SI)
        if self.m.rq(p) == HIGH + 71:
            i, env = info
            assert u.reg_read(DI) == env
            self.consumed(i, self.event(p, 71))
            self.sites.setdefault(f"listener {i}", set()).add(pc)

    def memory(self, u, kind):
        ptr, n = u.reg_read(DI), u.reg_read(SI)
        if kind == "alloc":
            # These batches fit in the existing queue.
            assert not self.active
        elif ptr in self.pending:
            assert kind == "dealloc"
            item = self.pending.pop(ptr)
            assert n == item[1] and self.m.rd(ptr, len(item[3])) == item[3]
            self.consumed("drop", item)
            self.sites.setdefault("drop", set()).add(self.m.rq(u.reg_read(SP)))
            self.released += 1

    def note(self, u, key):
        self.ops.append(key)
        self.sites.setdefault(str(key), set()).add(u.reg_read(IP))

    def read(self, u, kind, p, n, v, extra):
        if self.active:
            for d in (0, 8, 16, 24, 32):
                if p <= self.p + d < p + n:
                    self.note(u, d)
            if p == self.q + 16 and self.m.rq(p) == 0:
                self.note(u, "test")

    def store(self, u, kind, p, n, v, extra):
        if not self.active:
            return
        v &= MASK
        assert n == 8
        if p == self.q + 16:
            assert self.m.rq(p) == (0 if v else MASK)
            self.note(u, {0: "give", MASK: "lock"}[v])
            if v and self.raw == CONTROL.encode():
                self.m.wr(self.p + 24, pack("<Q", 3))
                self.edits += 1
            if not v:
                assert self.queued() == self.current
        else:
            assert p == self.q + 48 and v == len(self.current)
            assert self.m.rq(self.q + 16) == MASK
            self.note(u, "append")

    def start(self, p, sender):
        assert not self.active and self.queued() == self.current
        who, cap, ptr, raw = self.event(p, 70 if self.up else 71)
        assert who == sender
        self.inputs.append(raw.decode())
        self.p, self.raw = p, raw
        if raw == CONTROL.encode() and (self.previous or not self.up):
            raw = raw[:3]
        item = who, cap, ptr, raw
        if cap:
            assert ptr not in self.pending
            self.pending[ptr] = item
        self.current.append(item)
        self.ops = []
        self.active = True

    def finish(self):
        assert (
            self.active and self.queued() == self.current and not self.m.rq(self.q + 16)
        )
        self.active = False
        fields(self.ops, self.up, self.previous)
        self.n += 1

    def initial(self):
        self.inputs = []
        assert not self.active and not self.current and not self.queued()

    def check(self, sender, values):
        assert self.inputs == list(values)
        assert not self.active and not self.queued() and not self.pending
        want = []
        for i, (who, cap, _, _) in enumerate(self.current):
            assert who == sender
            want.extend((i, k) for k in ((57, 44) if self.up else (43,)))
            if cap:
                want.append((i, "drop"))
        assert self.calls == want
        self.current.clear()
        self.calls.clear()

    def report(self):
        assert (self.n, self.released, self.edits) == (12, 10, 1)
        print(
            "upstream" if self.up else "downstream",
            self.n,
            "drops",
            self.released,
            "controlled",
            "ABCDEF" if self.up and not self.previous else "ABC",
            "sites",
            {k: sorted(map(hex, pcs)) for k, pcs in self.sites.items()},
        )


class Incoming(Trace):
    def gate(self, u, pc, size, enter):
        if enter:
            self.track = self.m.rq(u.reg_read(SI)) == HIGH + 70
            if self.track:
                self.chat.start(u.reg_read(SI), u.reg_read(DI))
        elif self.track:
            self.chat.finish()
        super().gate(u, pc, size, enter)


def upstream(path, previous):
    ref = OriginalRoom(78901)
    names = [ref.types[a][0] for _, a, _, _ in ref.registry]
    m = RequestRoom(path, 78901) if path else ref
    w = Incoming(m, names)
    w.step(
        1, [(LEADER, "127.0.0.1"), (GUEST, "127.0.0.2")], {LEADER: HELLO, GUEST: HELLO}
    )
    w.step(
        2,
        [],
        {
            fd: frame("NewPlayerRequest", connection_id=fd + 81)
            for fd in (LEADER, GUEST)
        },
    )
    t = w.chat = Messages(m, True, previous)
    copies = []
    for tick, (fd, values) in enumerate(BATCHES, 3):
        t.initial()
        sender = fd + 81
        ev, data, _, rows = w.step(tick, [], {fd: packets(sender, values, True)})
        assert len(rows) == len(values)
        for row in rows:
            assert (row["tag"], row["cid"]) == (70, sender)
            assert [op[1:] for op in row["ops"]] == [
                ["Queue", "borrow", -1],
                ["Queue", "borrow", 1],
            ]
        t.check(sender, values)
        texts = tuple(v[:3] if previous and v == CONTROL else v for v in values)
        assert ev == [{"Tick": {"current_tick": tick}}] + [
            {"ChatMessage": {"entity_id": sender, "message": v}} for v in texts
        ]
        wire = packets(sender, texts)
        assert data == {LEADER: wire, GUEST: wire}
        if CONTROL not in values:
            copies.append(data[GUEST])
    t.report()
    return copies


def downstream(path, copies):
    m = LinuxRoom(path)
    m.open_client()
    t = Messages(m, False)
    streams = [*copies, packets(89, BATCHES[-1][1])]
    assert len(streams) == len(BATCHES)
    for (fd, values), stream in zip(BATCHES, streams):
        sender = fd + 81
        t.initial()
        for value in values:
            n = int.from_bytes(stream[:2], "big")
            body, stream = stream[2 : 2 + n], stream[2 + n :]
            assert packets(sender, (value,))[2:] == body
            wire, msg = m.alloc(n), m.alloc(72)
            m.wr(wire, body)
            m.invoke(m.decoder, msg, wire, n)
            t.start(msg, sender)
            m.invoke(m.remote, msg, m.client, m.modules)
            t.finish()
        assert not stream
        m.invoke(m.pump, m.handler)
        t.check(sender, values)
    t.report()


def main():
    images = comparison_images(__doc__)
    copies = upstream(None, False)
    gc.collect()
    print("normal batch bytes per recipient", [len(b) for b in copies])
    downstream(None, copies)
    gc.collect()
    for path, previous in images.items():
        print("checking", path, "previous" if previous else "player")
        sent = upstream(path, previous)
        assert sent == copies
        gc.collect()
        downstream(path, copies)
        gc.collect()


if __name__ == "__main__":
    main()
