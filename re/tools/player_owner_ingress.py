#!/usr/bin/env python3
"""Exercise player ownership through the real client queue and subscribers.

Run the five 2.0.60 originals by default. --previous checks the rebuilt joint
14/71 match arm. --split-only requires separate 14/71 arms and the extra
tag read on returning from 5. --player requires all original read orders.
Only synthetic events are used, without transport, profile or wall clock.
"""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from unittest import TestCase

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from linux_oracle import LinuxOracle
from macos_name_dispatch import Probe as MacTrace
from macos_symbols import Mach, slices
from name_rank_dispatch import Conflict, HIGH, MASK, Room
from player_machine import player_elf_machines, rustc_196
from windows_name_rank import WindowsTrace, B as IMAGE_BASE

K, H, A, B, EDIT = 120, 789, 777, 99, 456
MAX = 0xFFFFFFFF
LOCS = {
    (5, "Q"): (457, 21),
    (13, "P"): (474, 24),
    (13, "Q"): (66, 26),
    (14, "Q"): (479, 21),
    (71, "Q"): (871, 21),
}
INFO = (13, K, A)
MOVE = (13, K, B)
ERASE = (14, K)
CHAT = (71, K)


class Darwin(MacTrace):
    # The inherited constructor checks all 69 subscriptions. Use a fresh
    # process model per conflict so the first subscription ID remains 1.
    def enter(self, u, pc, n, opaque):
        if pc == self.panic:
            p, width, line, col = unpack(
                "<QQII", self.vm.rd(u.reg_read(self.vm.args[0]), 24)
            )
            assert width < 256
            raise Conflict(self.vm.rd(p, width).decode(), line, col)
        super().enter(u, pc, n, opaque)


def check_inbound(tag, role, busy, log, old_arm):
    # A successful RefCell borrow checks the old word, then stores -1.
    # A rejected borrow stops at the check. The input may be read in between.
    release = ["Q.test", "Q.give"]
    if tag == 13:
        sequence = [
            0,
            8,
            12,
            "P.take",
            "P.test",
            "P.lock",
            "Q.test",
            "Q.lock",
            *release,
            "P.test",
            "P.give",
            "P.drop",
        ]
    elif tag == 5 or (tag == 14 and role != "previous"):
        sequence = [0, "Q.test", 8, "Q.lock", *release]
        if tag == 5 and role in ("previous", "split-only"):
            sequence.append(0)
    elif role == "previous":
        # ARM64 rustc 1.96 loads the next block before the initial pair.
        copy = [0, 8]
        if tag == 71:
            copy = [16, 24, 32, 0, 8] if old_arm else [0, 8, 16, 24, 32]
        sequence = [0, "Q.test", "Q.lock", *copy, *release]
    else:
        assert tag == 71
        sequence = [0, 8, 16, "Q.test", "Q.lock", 24, 32, *release]
    if busy:
        sequence = sequence[: sequence.index(busy + ".test") + 1]
    assert sequence == log, ("read or borrow", tag, role, busy, log, sequence)


def check_callback(event, ops):
    tag = event[0]

    def weak(who):
        return [
            who + "." + stage
            for stage in (
                "callback",
                "clone",
                "take",
                "lock",
                "give",
                "drop",
                "release",
            )
        ]

    local = weak("L") if tag in (7, 13, 14) else []
    player = weak("P") if tag == 14 else []
    if tag == 6:
        player = [
            "P." + s
            for s in ("take", "share", "give", "take", "share", "give", "drop", "drop")
        ]
    # Distinct subscribers share a randomized bucket order.
    assert ops in (player + local, local + player), ("subscriber", event, ops)


class Client:
    def __init__(self, guest, role):
        self.guest = guest
        self.role = role
        self.apple = isinstance(guest, Darwin)
        self.base = 0
        self.old_arm = False
        if self.apple:
            self.m = guest.vm
            self.remote, self.pump, self.pc, self.args = (
                guest.down,
                guest.pump,
                self.m.pc,
                self.m.args,
            )
            self.none = MASK
        else:
            self.m = guest.g
            self.pc, self.args = guest.pc, guest.args
            self.remote, self.pump = self.m.remote, self.m.pump
            if guest.arch == "windows":
                self.base = IMAGE_BASE
            self.none = HIGH if not guest.path or rustc_196(guest.path) else MASK
            self.old_arm = (
                guest.arch == "android" and self.none == HIGH and role == "previous"
            )
        self.event = guest.event
        self.hooks = []
        self.active = False
        self.reads = {}
        self.count = Counter()
        self.samples = {}
        self.stops = {}
        self.add_calls = Counter()

    def u32(self, p):
        return unpack("<I", self.m.rd(p, 4))[0]

    def open(self):
        g = self.m
        for h in self.hooks:
            g.uc.hook_del(h)
        self.hooks.clear()
        self.guest.open()
        if self.apple:
            self.client = self.guest.client
        else:
            self.client = g.client
        self.q, self.p = self.guest.rc["Queue"], self.guest.rc["Player"]
        subs = {}
        for b in LinuxOracle.buckets(g, self.client + 16, 56):
            for v in LinuxOracle.buckets(g, b + 8, 24):
                env = g.rq(v + 8)
                subs.setdefault(g.rq(env), {})[g.rq(b)] = (env, g.rq(g.rq(v + 16) + 32))
        [self.l] = [rc for rc, d in subs.items() if d.keys() == {7, 13, 14}]
        self.rc = {"P": self.p, "L": self.l, "Q": self.q}
        assert subs[self.p].keys() == {5, 14}
        assert self.table() == {} and self.ids() == [] and not self.u32(self.l + 48)

        def hook(kind, f, p, w, *args):
            self.hooks.append(g.uc.hook_add(kind, f, args, begin=p, end=p + w - 1))

        hook(UC_HOOK_CODE, self.append, self.guest.add, 1)
        hook(UC_HOOK_MEM_READ, self.load, self.event, 72)
        for label, rc in self.rc.items():
            hook(UC_HOOK_MEM_WRITE, self.change, rc, 24, label)
            hook(UC_HOOK_MEM_READ, self.borrow_read, rc + 16, 8, label)
            if label != "Q":
                for tag, (env, pc) in subs[rc].items():
                    if tag != 5:
                        hook(UC_HOOK_CODE, self.callback, pc, 1, label, tag, env)
        g.uc.ctl_flush_tb()
        self.assert_released()

    def header(self, label):
        return unpack("<3Q", self.m.rd(self.rc[label], 24))

    def assert_released(self):
        assert self.header("P") == (1, 4, 0) and self.header("L") == (1, 5, 0)
        assert self.m.rq(self.q) == 24 and self.m.rq(self.q + 16) == 0
        registry = self.m.rq(self.client + 64)
        current = [
            self.m.rq(h + 16) for h in LinuxOracle.buckets(self.m, registry + 24, 32)
        ]
        assert (
            len(set(current)) == len(current) == 22
            and self.p in current
            and self.l in current
        )
        assert self.m.rq(self.client) == self.m.rq(self.client + 8) == self.q
        assert unpack("<4Q", self.m.rd(self.l + 56, 32)) == (
            self.l,
            self.q,
            registry,
            0,
        )
        assert self.m.rq(self.p + 24) == self.p and self.m.rq(self.p + 32) == self.q
        assert self.m.rq(self.p + 40) == registry

    def table(self):
        rows = {
            self.u32(p): self.u32(p + 4)
            for p in LinuxOracle.buckets(self.m, self.p + 48, 8)
        }
        assert len(rows) == self.m.rq(self.p + 72)
        return rows

    def ids(self):
        cap, p, n = unpack("<3Q", self.m.rd(self.l + 24, 24))
        assert n <= cap and n < 100
        return [self.u32(p + 4 * i) for i in range(n)]

    def payload(self, p):
        g = self.m
        t = g.rq(p) - HIGH
        if t == 1:
            return (t,)
        if t == 6:
            assert g.rq(p + 8) == self.none
            return t, self.u32(p + 32)
        if t == 13:
            return t, self.u32(p + 8), self.u32(p + 12)
        if t == 71:
            cap, a, n = unpack("<QQQ", g.rd(p + 8, 24))
            assert cap == 11 and n <= cap
            return t, self.u32(p + 32), cap, a, g.rd(a, n)
        assert t in (7, 8, 14), t
        return t, self.u32(p + 8)

    def queued(self):
        cap, p, h, n = unpack("<4Q", self.m.rd(self.q + 24, 32))
        assert n <= cap and not self.m.rq(self.q + 72)
        return [self.payload(p + 72 * ((h + i) % cap)) for i in range(n)]

    def record(self, u, op):
        self.log.append(op)
        self.pcs.append(hex(u.reg_read(self.pc) - self.base))

    def load(self, u, op, p, n, v, _):
        if self.active and self.inbound:
            fields = {5: [0, 8], 13: [0, 8, 12], 14: [0, 8], 71: [0, 8, 16, 24, 32]}
            for off in fields[self.tag]:
                if p <= self.event + off < p + n:
                    self.record(u, off)

    def append(self, u, *_):
        """Count only real add_event entries, separately from queue writes."""
        if not self.active:
            return
        q, arg = (u.reg_read(r) for r in self.args[:2])
        assert q == self.q + 24 and self.m.rq(q - 8) == MASK
        source = self.tag if self.inbound else self.current[0]
        self.add_calls[source, self.payload(arg)[0]] += 1

    def callback(self, u, pc, n, info):
        if not self.active:
            return
        label, tag, env = info
        assert (
            not self.inbound and self.current[0] == tag and self.m.rq(self.q + 16) == 0
        )
        assert u.reg_read(self.args[0]) == env
        assert self.payload(u.reg_read(self.args[1])) == self.current
        self.record(u, label + ".callback")

    def borrow_read(self, u, op, p, n, v, info):
        if self.active and self.inbound:
            self.record(u, info[0] + ".test")

    def change(self, u, op, p, n, v, info):
        if not self.active:
            return
        (owner,) = info
        off = p - self.rc[owner]
        v &= MASK
        assert n == 8
        # The disconnect callback takes two player references, not one.
        if off == 16:
            action = {MASK: "lock", 0: "give", 1: "share"}[v]
        elif off == 8:
            base = 4 if owner == "P" else 5
            action = {base + 1: "clone", base: "release"}[v]
        else:
            assert off == 0 and v in (1, 2, 3)
            action = "take" if v == self.m.rq(p) + 1 else "drop"
            assert abs(v - self.m.rq(p)) == 1
        if self.inbound or owner != "Q":
            self.record(u, owner + "." + action)
        if (
            self.inbound
            and self.edit
            and action == "lock"
            and owner == ("P" if self.tag == 13 else "Q")
        ):
            assert not self.injected
            self.injected = True
            if self.tag == 13:
                self.m.wr(self.event + 8, pack("<II", EDIT, B))
            elif self.tag == 14:
                self.m.wr(self.event + 8, pack("<I", EDIT))
            else:
                assert self.tag == 71
                self.m.wr(self.event + 24, pack("<QI", 3, EDIT))
        if owner == "Q":
            assert action in ("lock", "give")
            if self.inbound:
                assert self.table() == self.expected_table
                if action == "give":
                    assert self.queued() == self.expected_queue
            elif action == "lock":
                self.before = self.queued()
            else:
                self.transition()

    def transition(self):
        before, after = self.before, self.queued()
        if len(after) > len(before):
            assert after[:-1] == before
            item = after[-1]
            assert self.current
            if item[0] == 6:
                assert self.current[0] == 14 and self.header("P") == (2, 5, MASK)
                assert (
                    self.current[1] not in self.table()
                    and item[1] not in self.table().values()
                )
            elif item[0] == 8:
                assert self.current[0] == 7 and self.header("L") == (2, 6, MASK)
            else:
                assert item == (1,) and self.current[0] == 7
            self.emitted.append(item)
            return
        if self.current:
            check_callback(self.current, self.log)
            self.samples.setdefault(self.current[0], (self.current, self.log))
        else:
            assert not self.log
        self.log, self.pcs = [], []
        assert after == before[1:]
        self.current = before[0] if before else None
        if self.current:
            self.popped.append(self.current)
        else:
            self.finished += 1

    def drain(self, owners, local, cascades, connect=False):
        self.popped, self.emitted = [], []
        before = self.queued()
        assert before
        self.current, self.finished = None, 0
        self.active = True
        self.inbound = False
        self.log, self.pcs = [], []
        try:
            self.m.invoke(self.pump, self.client + 8)
        finally:
            self.active = False
        assert self.finished == 1 and self.current is None
        assert self.queued() == [] and self.popped == before + self.emitted
        if connect:
            assert self.u32(self.l + 48) == 1 and self.u32(self.l + 52) == A
            assert sorted(self.emitted) == [(1,), (8, A)]
        else:
            assert self.emitted == [(6, cid) for cid in cascades], self.emitted
        assert self.table() == owners and self.ids() == local, (
            self.table(),
            self.ids(),
            self.popped,
        )
        self.assert_released()
        self.count.update(pump=1, pop=len(self.popped), six=len(cascades))

    def dispatch(self, event, busy=None, edit=False):
        g = self.m
        self.tag = tag = event[0]
        before = self.table()
        local = self.ids()
        self.expected_table = before.copy()
        queued = self.queued()
        row = event
        if tag == 5:
            row = (7, event[1])
        if tag == 13 and busy != "P":
            self.expected_table[event[1]] = event[2]
        if tag == 14 and edit and self.role == "previous":
            row = (14, EDIT)
        if tag == 71:
            s = b"ABCDEF"
            ptr = g.alloc(11)
            g.wr(ptr, s)
            data = pack("<QQQI", 11, ptr, len(s), event[1])
            row = (71, EDIT if edit else event[1], 11, ptr, s[:3] if edit else s)
        else:
            data = pack("<" + "I" * (len(event) - 1), *event[1:])
        self.expected_queue = queued + ([] if busy else [row])
        g.wr(self.event, (pack("<Q", HIGH + tag) + data).ljust(72, b"\0"))
        if busy:
            g.wr(self.rc[busy] + 16, pack("<Q", 1))
        self.log, self.pcs = [], []
        self.edit, self.injected = edit, False
        self.active = self.inbound = True
        try:
            g.invoke(self.remote, self.event, self.client, self.client + 64)
        except Conflict as exc:
            assert busy and self.header(busy)[2] == 1
            source = (
                "player_manager"
                if tag == 13 and busy == "Q"
                else "remote_event_handler"
            )
            assert exc.args[0] == f"src/graphwar_{source}.rs", exc.args
            loc = exc.args[1:]
            assert all(v > 0 for v in loc)
            if self.role == "original":
                assert loc == LOCS[tag, busy], (tag, busy, loc)
            if tag == 13:
                expected = (2, 4, 1 if busy == "P" else MASK)
                assert self.header("P") == expected
            self.stops[tag, busy] = loc
        else:
            assert not busy
            self.assert_released()
        finally:
            self.active = False
        assert edit == self.injected
        assert self.table() == self.expected_table and self.ids() == local
        assert self.queued() == self.expected_queue, (
            self.queued(),
            self.expected_queue,
        )
        check_inbound(tag, self.role, busy, self.log, self.old_arm)
        if not busy and tag == 5 and self.role in ("previous", "split-only"):
            pc = int(self.pcs[-1], 16)
            nearest = max(p for p, _ in g.names if p <= pc)
            names = {name for p, name in g.names if p == nearest}
            assert any(
                name
                in (
                    "core::ptr::drop_glue::<gw2_rebuild::graphwar_event::GraphwarEvent>",
                    "core::ptr::drop_in_place::<gw2_rebuild::graphwar_event::GraphwarEvent>",
                    "core::ptr::drop_in_place<gw2_rebuild::graphwar_event::GraphwarEvent>",
                )
                for name in names
            ), names
        self.reads.setdefault((tag, busy), (self.log, self.pcs))
        self.count.update(["stop" if busy else "dispatch"])

    def mainline(self):
        self.open()
        self.dispatch((5, A))
        self.drain({}, [], [], True)

        def batch(events, owners, local, cascades=()):
            for e in events:
                self.dispatch(e)
            self.drain(owners, local, cascades)

        batch([INFO, INFO, MOVE], {K: B}, [K, K])
        batch([ERASE], {}, [], [B])
        batch([INFO], {K: A}, [K])
        batch([ERASE], {}, [], [A])
        batch([INFO], {K: A}, [K])
        # Same remove/re-add input as above but both are queued before the pump.
        batch([ERASE, INFO], {}, [K], [A])
        batch([ERASE], {}, [])
        batch([INFO, ERASE, MOVE], {}, [], [B])
        batch([INFO, (13, H, A), ERASE], {H: A}, [H])
        batch([(14, H), (14, H)], {}, [], [A])
        batch([(13, 0, MAX), (13, MAX, 0)], {0: MAX, MAX: 0}, [])
        batch([(14, 0), (14, MAX)], {}, [], [MAX, 0])
        # Edit valid scalar fields exactly when a RefCell becomes exclusive.
        # Leave pending synthetic strings in guest memory. No release is simulated.
        for e in [INFO, ERASE, CHAT]:
            self.dispatch(e, edit=True)
        assert self.table() == {K: A} and self.ids() == []
        self.dispatch(CHAT)
        print(
            "controlled", self.queued()[:2], [(e[1], e[-1]) for e in self.queued()[2:]]
        )
        for tag in (5, 13, 14, 71):
            ops, pcs = self.reads[tag, None]
            print(
                "inbound", tag, *[f"{op}@{pc}" for op, pc in zip(ops, pcs, strict=True)]
            )

    def check_entries(self, counts):
        # These calls are positive controls on every platform.
        expected = {(7, 1): 1, (7, 8): 1, (13, 13): 13, (14, 6): 7}
        if self.apple or self.role != "original":
            expected.update({(5, 7): 1, (14, 14): 11, (71, 71): 2})
        assert counts == expected, ("add_event", counts, expected)

    def exercise(self, negative):
        self.mainline()
        self.check_entries(self.add_calls)
        print("add_event", hex(self.guest.add - self.base), dict(self.add_calls))
        for tag, owner in LOCS:
            if self.apple:
                another = Client(Darwin(self.guest.image), self.role)
            else:
                another = self
            another.open()
            # A rejected queue borrow must leave the new owner installed.
            if tag == 13:
                another.dispatch(MOVE)
            another.dispatch(
                {5: (5, A), 13: INFO, 14: ERASE, 71: CHAT}[tag], busy=owner
            )
            if another is not self:
                self.reads[tag, owner] = another.reads[tag, owner]
                self.stops.update(another.stops)
                self.count.update(another.count)
        assert set(self.stops) == set(LOCS)
        assert (self.stops[14, "Q"] == self.stops[71, "Q"]) == (self.role == "previous")
        print("stops", self.stops)
        assert self.count == Counter(dispatch=29, pump=13, pop=32, six=7, stop=5)
        print("checked", dict(self.count))
        if negative:
            self.negative()

    def negative(self):
        tc = TestCase()
        n = 0
        for (tag, busy), (ops, _) in self.reads.items():
            for i in range(len(ops)):
                with tc.assertRaisesRegex(AssertionError, "read or borrow"):
                    check_inbound(
                        tag, self.role, busy, ops[:i] + ops[i + 1 :], self.old_arm
                    )
                n += 1
            if tag in (5, 14, 71) and busy is None:
                if tag == 5:
                    role = (
                        "original"
                        if self.role in ("previous", "split-only")
                        else "split-only"
                    )
                else:
                    role = "original" if self.role == "previous" else "previous"
                with tc.assertRaisesRegex(AssertionError, "read or borrow"):
                    check_inbound(tag, role, busy, ops, self.old_arm)
                n += 1
        for event, ops in self.samples.values():
            for i in range(len(ops)):
                with tc.assertRaisesRegex(AssertionError, "subscriber"):
                    check_callback(event, ops[:i] + ops[i + 1 :])
                n += 1
        for key in ((13, 13), (5, 7), (14, 14), (71, 71)):
            bad = self.add_calls.copy()
            bad[key] ^= 1
            with tc.assertRaisesRegex(AssertionError, "add_event"):
                self.check_entries(bad)
            n += 1
        assert n == (98 if self.role in ("previous", "split-only") else 97)
        print("rejected", n, "changed observations or opposite role")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--split-only", type=Path, action="append", default=[])
    parser.add_argument("--player", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    machines = player_elf_machines(args.player, args.previous, args.split_only)
    for arm in (False, True):
        Client(Room(arm, None, "original"), "original").exercise(args.negative)
    Client(WindowsTrace(), "original").exercise(args.negative)
    images = slices()
    assert set(images) == {"x86_64", "arm64"}
    for arch, buf in images.items():
        print(arch, sha256(buf).hexdigest())
        image = Mach(arch, buf, extra_crates=[b"panic_already"])
        Client(Darwin(image), "original").exercise(args.negative)
    for role, paths in (
        ("previous", args.previous),
        ("split-only", args.split_only),
        ("player", args.player),
    ):
        for path in paths:
            Client(Room(machines[path] == 183, path, role), role).exercise(
                args.negative
            )


if __name__ == "__main__":
    main()
