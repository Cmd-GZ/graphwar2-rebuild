#!/usr/bin/env python3
"""Trace decoded room-name and chat requests on five shipped targets and Android players.

Feed the upstream handler a replay client's 22 real modules, with two players
for the room-name test. No sockets. See game_name_pair.py and chat_delivery_pair.py
for the full Linux room and its downstream paths. The chat test changes one
synthetic length during the queue borrow to isolate read timing.
"""

import argparse
import gc
from pathlib import Path
from struct import pack, unpack

from chat_delivery_pair import BATCHES, CONTROL, packets
from connection_removed_ingress import B, Dispatch, HIGH, MASK
from game_name_pair import NAMES, Names, frame
from macos_symbols import Mach, slices
from player_machine import player_elf_machines


class Request(Dispatch):
    def __init__(self, arch, role="original", path=None, image=None):
        super().__init__(arch, bytes(12), role, path, image)
        self.base = B if self.windows else 0
        if self.mac:
            self.decode = image.one(
                "<graphwarrust::graphwar_event::GraphwarEvent>::deserialize"
            )
        elif self.windows:
            self.decode = self.vm.method(
                ("graphwar_event", "GraphwarEvent"), "deserialize", 0x1A78C0
            )
        else:
            self.decode = self.vm.decoder


class RoomName(Request):
    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.prepare()

    def prepare(self):
        m = self.vm
        self.title = Names(
            m, self.g + 24, self.q, self.role == "previous", install=False
        )
        raw = m.alloc

        def record(n, *a, **kw):
            p = raw(n, *a, **kw)
            if self.active:
                self.allocated.append((p, n))
                self.title.steps.append(("alloc", n))
            return p

        m.alloc = record
        m.uc.ctl_flush_tb()
        for who, cid in [(101, 10), (102, 20)]:
            m.wr(self.event, pack("<QII56x", HIGH + 13, who, cid))
            m.invoke(self.down, self.event, self.client, self.client + 64)
        m.invoke(self.pump, self.client + 8)
        assert self.queues() == ([], [])

    def dealloc(self, u, *_):
        if self.active:
            p, cap, align = (u.reg_read(k) for k in self.args[:3])
            t = self.title
            for k, f in (("old", t.old), ("input", t.source)):
                if f[0] and f[1] == p:
                    assert align == 1 and f[0] == cap
                    t.steps.append("free." + k)
                    return
            raise AssertionError((p, cap, align))

    def changed(self, u, op, p, n, v, watch):
        if not self.active:
            return
        _, name = watch
        pc = u.reg_read(self.pc) - self.base
        # Sample actual storage before the borrow test and exclusive write.
        if name in ("G?", "G") and p == self.g + 16 and self.vm.rq(p) == 0:
            self.seen.append(
                (
                    name,
                    pc,
                    [(ptr, self.vm.rd(ptr, size)) for ptr, size in self.allocated],
                )
            )
        if name in ("G", "Q"):
            self.title.record_write(p, n, v, pc)

    def step(self, cid, name):
        m, t = self.vm, self.title
        wire = frame("GameNameRequest", game_name=name)[2:]
        p = m.alloc(len(wire))
        m.wr(p, wire)
        self.aggregate(self.decode, self.event, p, len(wire))
        t.start(self.event, True, cid == 10)
        assert t.source[2] == name
        self.allocated, self.seen = [], []
        self.active = True
        try:
            m.invoke(
                self.up, cid, self.event, self.stream, self.client, self.client + 64
            )
        finally:
            self.active = False
        t.finish()
        if cid != 10:
            assert not self.seen and not self.allocated
            return
        allocs = (
            [
                (m.rq(t.gsm + 8), len(name.encode())),
                (t.queued()[-1][1], len(name[:12].encode())),
            ]
            if name
            else []
        )
        assert self.allocated == allocs, (self.allocated, allocs)
        assert [s[0] for s in self.seen] == ["G?", "G"]
        for stage, pc, copied in self.seen:
            if name and not t.previous:
                ptr = m.rq(t.gsm + 8)
                assert copied == [(ptr, name.encode())], (stage, copied, name)
            else:
                assert not copied
        t.sites.setdefault("tested", set()).add(self.seen[0][1])
        if name == NAMES[0]:
            assert allocs[0][1] == 34 and allocs[1][1] == 32
            print("first", *t.steps)

    def run(self):
        for cid, batch in (
            (20, NAMES[:1] + ("",)),
            (10, NAMES[:4]),
            (10, NAMES[4:7]),
            (10, NAMES[7:]),
            (20, ("ignored",)),
        ):
            for name in batch:
                self.step(cid, name)
            self.drain()
        t = self.title
        assert (t.n, t.emitted, t.discriminated) == (13, 10, 8)
        print(
            "room names",
            t.n,
            t.emitted,
            t.discriminated,
            {k: sorted(map(hex, p)) for k, p in t.sites.items()},
        )


class Chat(Request):
    def __init__(self, *args, **kw):
        self.pending = {}
        self.releases = 0
        super().__init__(*args, **kw)

    def dealloc(self, u, *_):
        ptr, cap, align = (u.reg_read(reg) for reg in self.args[:3])
        if ptr in self.pending:
            assert not self.active
            size, raw = self.pending.pop(ptr)
            assert cap == size and align == 1 and self.vm.rd(ptr, len(raw)) == raw
            self.releases += 1

    def queue(self):
        m = self.vm
        cap, base, head, n, _, _, staged = unpack("<7Q", m.rd(self.q + 24, 56))
        assert n <= cap and n <= 3 and not staged
        rows = []
        for i in range(n):
            p = base + 72 * ((head + i) % cap)
            assert m.rq(p) == HIGH + 71
            rows.append((unpack("<I", m.rd(p + 32, 4))[0], *self.text(p + 8)))
        return rows

    def changed(self, u, op, p, n, v, watch):
        if not self.active:
            return
        m = self.vm
        base, name = watch
        off = p - base
        pc = u.reg_read(self.pc) - self.base
        if name == "e":
            for field in (0, 8, 16, 24, 32):
                if off <= field < off + n:
                    self.seen.append((field, pc))
        elif name == "Q?" and m.rq(p) == 0:
            self.seen.append(("test", pc))
            if self.control == "test":
                m.wr(self.event + 24, pack("<Q", 3))
        elif name == "Q" and off == 16:
            assert n == 8 and (m.rq(p), v & MASK) in ((0, MASK), (MASK, 0))
            self.seen.append(("lock" if v else "give", pc))
            if v and self.control == "lock":
                m.wr(self.event + 24, pack("<Q", 3))
            if not v:
                assert self.queue() == self.expected
        elif name == "Q" and off in (48, 72):
            assert off == 48 and m.rq(self.q + 16) == MASK and v == len(self.expected)
            self.seen.append(("append", pc))

    def sample(self, cid, value, change):
        m = self.vm
        data = packets(cid, (value,), request=True)[2:]
        buf = m.alloc(len(data))
        m.wr(buf, data)
        self.aggregate(self.decode, self.event, buf, len(data))
        assert m.rq(self.event) == HIGH + 70
        assert unpack("<I", m.rd(self.event + 32, 4)) == (cid,)
        cap, ptr, raw = self.text(self.event + 8)
        assert raw == value.encode()
        if cap:
            assert ptr not in self.pending
            self.pending[ptr] = cap, raw
        self.seen = []
        self.control = change if value == CONTROL else None
        short = self.control and (
            self.windows or (self.role == "previous" and change == "test")
        )
        self.expected.append((cid, cap, ptr, raw[:3] if short else raw))
        self.active = True
        try:
            m.invoke(
                self.up, cid, self.event, self.stream, self.client, self.client + 64
            )
        finally:
            self.active = False
        if self.control:
            assert self.text(self.event + 8) == (cap, ptr, raw[:3])
        assert self.queue() == self.expected and m.rq(self.q + 16) == 0
        order = [k for k, _ in self.seen]
        test, lock = (order.index(label) for label in ("test", "lock"))
        before, between = sorted(order[1:test]), sorted(order[test + 1 : lock])
        assert order[0] == 0 and order[-2:] == ["append", "give"]
        after = sorted(order[lock + 1 : -2])
        if self.windows:
            assert before == [8, 16, 32] and between == [] and after == [8, 16, 24], (
                order
            )
        elif self.role == "previous":
            assert before == [8, 16, 24, 32] and between == [8, 16, 24] and not after, (
                order
            )
        else:
            reads = [[8, 16, 24, 32]]
            if self.path:
                reads.append([8, 8, 16, 24, 32])
            assert before in reads and not between and not after, order
        return self.queue()[-1][-1]

    def run(self):
        trace, controls = None, {}
        count = 0
        for (fd, values), change in [
            *((batch, None) for batch in BATCHES),
            (BATCHES[-1], "test"),
            (BATCHES[-1], "lock"),
        ]:
            self.expected = []
            for value in values:
                raw = self.sample(fd + 81, value, change)
                if trace is None:
                    trace = self.seen
                assert self.seen == trace
                if value == CONTROL:
                    controls[change or "plain"] = raw
                count += 1
            self.vm.invoke(self.pump, self.client + 8)
            assert not self.queue() and not self.pending
        assert (count, self.releases, len(controls)) == (16, 14, 3)
        assert not self.outputs and self.clocks == 0
        print("sites", *(f"{name}={pc:#x}" for name, pc in trace))
        print("checked", count, "released", self.releases, controls)


def check_image(*args, **kw):
    for probe in (Chat, RoomName):
        probe(*args, **kw).run()
        gc.collect()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    machines = player_elf_machines(args.previous, args.player)
    if not machines or any(t != 183 for t in machines.values()):
        parser.error("supply Android ARM64 ELF files with --player or --previous")
    for arch in ("android", "linux", "windows"):
        check_image(arch)
    images = slices()
    assert set(images) == {"x86_64", "arm64"}
    for arch, data in images.items():
        image = Mach(
            arch,
            data,
            extra_crates=[
                b"__rust_dealloc",
                b"3Utc3now",
                b"5stdio6__print",
                b"5alloc3fmt6format12format_inner",
                b"panic_already",
            ],
        )
        check_image(arch, image=image)
    for path in machines:
        check_image("android", "previous" if path in args.previous else "player", path)


if __name__ == "__main__":
    main()
