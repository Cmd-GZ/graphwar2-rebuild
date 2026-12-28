#!/usr/bin/env python3
"""Follow room-name ownership across Linux request and notification handlers.

Two in-memory peers send GameNameRequest through each real server. A separate
22-module replay client also receives names longer than the server limit.
Use --previous for builds that take the mutable borrow before copying.
Check the recorded lifetimes in addition to the bytes each recipient sees.
"""

import gc
from struct import unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from client_subscriptions import ROWS
from history_recording_pair import LinuxRoom
from linux_oracle import LinuxOracle
from player_machine import DI, IP, SI, SP
from legacy_room import RequestRoom, comparison_images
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
NAMES = (
    "éüñαβγ中文字🚀🎯✨XY",
    "same",
    "same",
    "",
    "",
    "a\0c",
    "界" * 12,
    "👩\u200d🔬" * 5,
    "12345678901a\u0308",
    "final",
)


def name_at(m, p):
    capacity, address, n = unpack("<3Q", m.rd(p, 24))
    assert n <= capacity < 512 and address
    return capacity, address, m.rd(address, n).decode() if n else ""


def expected(request, accepted, previous, source, old):
    steps = []
    if accepted:
        steps += ["take", "lock"]
        if source[0] and request:
            steps.insert(2 if previous else 1, ("alloc", len(source[2].encode())))
        if old[0]:
            steps.append("free.old")
        steps.extend(["stored", "queue.lock"])
        if source[0]:
            steps.append(("alloc", len(source[2][: 12 if request else None].encode())))
        steps.extend(["length", "queue.give", "give", "drop"])
    if request and source[0]:
        steps.append("free.input")
    return steps


class Names:
    def __init__(self, m, gsm, queue, previous=False, *, install=True):
        self.g, self.gsm, self.q = m, gsm, queue
        self.previous = previous
        self.active = False
        self.sites = {}
        self.n = self.emitted = self.discriminated = 0
        self.inputs = []
        if not install:
            return
        if hasattr(m, "hooks"):
            # Preserve layout checks performed by the existing allocator hooks.
            for name in ("alloc", "dealloc"):
                pc = m.one("__rustc::__rust_" + name)
                fn = m.hooks[pc]
                m.hooks[pc] = lambda u, fn=fn, name=name: self.alloc(u, name) or fn(u)
        else:
            for pc, name in [(0x528060, "alloc"), (0x528070, "dealloc")]:
                m.uc.hook_add(
                    UC_HOOK_CODE,
                    lambda u, pc, n, name: self.alloc(u, name),
                    name,
                    begin=pc,
                    end=pc,
                )
        for start, end in (
            (gsm - 24, gsm + 23),
            (queue + 16, queue + 23),
            (queue + 48, queue + 55),
        ):
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=start, end=end)
        m.uc.ctl_flush_tb()

    def note(self, pc, op):
        self.steps.append(op)
        self.sites.setdefault(op if isinstance(op, str) else op[0], set()).add(pc)

    def alloc(self, u, name):
        if not self.active:
            return
        ptr, n = (u.reg_read(k) for k in (DI, SI))
        if name == "alloc":
            if n == 1:
                self.note(self.g.rq(u.reg_read(SP)), ("alloc", ptr))
            return
        if ptr == self.old[1] and self.old[0]:
            assert n == self.old[0]
            self.note(self.g.rq(u.reg_read(SP)), "free.old")
        elif ptr == self.source[1] and self.source[0]:
            assert n == self.source[0]
            self.note(self.g.rq(u.reg_read(SP)), "free.input")
        else:
            assert ptr not in [p for cap, p, _ in self.before if cap]

    def queued(self):
        m = self.g
        cap, p, h, n = unpack("<4Q", m.rd(self.q + 24, 32))
        assert n <= cap and not m.rq(self.q + 72)
        items = []
        for i in range(n):
            item = p + 72 * ((h + i) % cap)
            assert m.rq(item) == HIGH + 29
            items.append(name_at(m, item + 8))
        return items

    def store(self, u, kind, p, n, v, _):
        if self.active:
            self.record_write(p, n, v, u.reg_read(IP))

    def record_write(self, p, n, v, pc):
        # Architectures differ in the order of the three String fields.
        assert n == 8
        v &= MASK
        off = p - self.gsm
        if off == -24:
            self.note(pc, {2: "take", 1: "drop"}[v])
        elif off == -8:
            self.note(pc, {MASK: "lock", 0: "give"}[v])
        elif off in (0, 8, 16):
            assert off not in self.fields and self.g.rq(self.gsm - 8) == MASK
            if not self.fields:
                self.note(pc, "stored")
            self.fields[off] = v
        elif p == self.q + 16:
            if v == MASK:
                assert len(self.fields) == 3
                self.check_name()
            else:
                assert v == 0
                self.check_event()
            self.note(pc, {MASK: "queue.lock", 0: "queue.give"}[v])
        else:
            assert p == self.q + 48 and v == len(self.before) + 1
            assert self.g.rq(self.q + 16) == MASK
            self.note(pc, "length")

    def check_name(self):
        current = name_at(self.g, self.gsm)
        if not self.accepted:
            assert current == self.old
            return
        cap, p, s = current
        assert self.fields == {0: cap, 8: p, 16: len(s.encode())}
        assert s == self.output
        if self.request:
            assert cap == len(self.source[2].encode())
            if cap:
                assert p not in (self.source[1], self.old[1])
                # Truncation only changes the logical length of the full copy.
                assert self.g.rd(p, cap) == self.source[2].encode()
        else:
            assert current == self.source

    def check_event(self):
        rows = self.queued()
        if not self.accepted:
            assert rows == self.before
            return
        assert rows[:-1] == self.before
        cap, p, s = rows[-1]
        assert s == self.output and cap == len(s.encode())
        if cap:
            assert p not in [self.g.rq(self.gsm + 8), self.source[1], self.old[1]]
            assert all(ptr != p for _, ptr, _ in self.before)

    def start(self, event, request, accepted):
        assert not self.active and self.g.rq(event) == HIGH + (22 if request else 29)
        self.source = name_at(self.g, event + 8)
        self.inputs.append(self.source[2])
        self.old = name_at(self.g, self.gsm)
        self.request, self.accepted = request, accepted
        self.output = self.source[2][: 12 if request else None]
        self.before = self.queued()
        self.steps = []
        self.fields = {}
        self.active = True

    def finish(self):
        assert self.active
        self.active = False
        self.check_name()
        self.check_event()
        assert (
            self.g.rq(self.gsm - 24) == 1
            and self.g.rq(self.gsm - 8) == self.g.rq(self.q + 16) == 0
        )
        want = expected(
            self.request, self.accepted, self.previous, self.source, self.old
        )
        assert self.steps == want, (self.source, self.steps, want)
        if self.request and self.accepted and self.source[0]:
            assert self.steps != expected(
                True, True, not self.previous, self.source, self.old
            )
            self.discriminated += 1
        self.n += 1
        self.emitted += self.accepted

    def report(self, what):
        print(
            what,
            self.n,
            "sent",
            self.emitted,
            "distinct_order",
            self.discriminated,
            "sites",
            {k: sorted(map(hex, v)) for k, v in self.sites.items()},
        )


class Incoming(Trace):
    names = None

    def gate(self, u, pc, size, enter):
        if enter:
            self.track = self.m.rq(u.reg_read(SI)) == HIGH + 22
            if self.track:
                assert u.reg_read(DI) in (89, 90)
                self.names.start(u.reg_read(SI), True, u.reg_read(DI) == 89)
        elif self.track:
            self.names.finish()
        super().gate(u, pc, size, enter)


def upstream(path, previous):
    ref = OriginalRoom(78901)
    names = [ref.types[a][0] for _, a, _, _ in ref.registry]
    m = RequestRoom(path, 78901) if path else ref
    w = Incoming(m, names)
    t = w.names = Names(m, w.addr["GameState"] + 24, m.queue, previous)
    w.step(
        1, [(LEADER, "127.0.0.1"), (GUEST, "127.0.0.2")], {LEADER: HELLO, GUEST: HELLO}
    )
    w.step(
        2,
        [],
        {
            LEADER: frame("NewPlayerRequest", connection_id=89),
            GUEST: frame("NewPlayerRequest", connection_id=90),
        },
    )
    for tick, (fd, values) in enumerate(
        (
            (GUEST, NAMES[:1] + ("",)),
            (LEADER, NAMES[:4]),
            (LEADER, NAMES[4:]),
            (GUEST, ("ignored",)),
        ),
        3,
    ):
        raw = b"".join(frame("GameNameRequest", game_name=v) for v in values)
        ev, data, _, rows = w.step(tick, [], {fd: raw})
        assert len(rows) == len(values)
        assert t.inputs[-len(values) :] == list(values)
        sent = [v[:12] for v in values] if fd == LEADER else []
        assert ev == [{"Tick": {"current_tick": tick}}] + [
            {"GameNameInfo": {"game_name": v}} for v in sent
        ]
        wire = b"".join(frame("GameNameInfo", game_name=v) for v in sent)
        assert data == ({LEADER: wire, GUEST: wire} if wire else {})
        assert not t.queued()
    assert (t.n, t.emitted) == (len(NAMES) + 3, len(NAMES))
    assert t.discriminated == 8
    t.report("upstream")


def downstream(path):
    m = LinuxRoom(path)
    m.open_client()
    subs = sorted(
        (m.u32(v), m.rq(b), m.rq(m.rq(v + 8)))
        for b in LinuxOracle.buckets(m, m.handler + 8, 56)
        for v in LinuxOracle.buckets(m, b + 8, 24)
    )
    order = [(r["name"], tag) for r in ROWS for tag, _ in r["subscriptions"]]
    assert [i for i, _, _ in subs] == list(range(1, 70))
    assert [k for _, k, _ in subs] == [t for _, t in order]
    (gsm,) = {
        ptr + 24
        for (name, tag), (i, k, ptr) in zip(order, subs)
        if name == "GraphwarGameStateManager"
    }
    t = Names(m, gsm, m.queue)
    for i, value in enumerate(NAMES, 1):
        data = frame("GameNameInfo", game_name=value)[2:]
        wire = m.alloc(len(data))
        msg = m.alloc(72)
        m.wr(wire, data)
        m.invoke(m.decoder, msg, wire, len(data))
        t.start(msg, False, True)
        assert t.source[2] == value
        m.invoke(m.remote, msg, m.client, m.modules)
        t.finish()
        if i % 3 == 0 or i == len(NAMES):
            m.invoke(m.pump, m.handler)
            assert not t.queued()
    assert (t.n, t.emitted) == (len(NAMES), len(NAMES))
    t.report("downstream")


def main():
    images = comparison_images(__doc__)
    for path, previous in [(None, False), *images.items()]:
        print("checking", path or "Linux reference")
        upstream(path, previous)
        gc.collect()
        downstream(path)
        gc.collect()


if __name__ == "__main__":
    main()
