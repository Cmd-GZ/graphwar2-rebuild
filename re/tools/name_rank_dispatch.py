#!/usr/bin/env python3
"""Watch name/rank dispatch, including an owner change before queue delivery.

Construct 22 actual client modules, pass their table directly to both dispatchers
and drive only tags 13, 59, 60, 66 and 67. No sockets or wire decoder. --player
requires the split tag-60 reads in both originals. --early requires the specific
early read seen in release builds. --deferred tests the differing late reads
seen at opt-level 2. Each role is checked on rejected manager borrows too.
"""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    arm64_const as a,
    x86_const as x,
)

from history_recording_pair import ArmRoom, LinuxRoom, arm_targets
from crossarch_emu import HEAP, HEAP_SZ
from linux_oracle import LinuxOracle
from manager_callbacks import sync_pair
from player_machine import player_elf_machines


HIGH = 1 << 63
MASK = 2 * HIGH - 1
K = 0x02468ACE
A, B = 0x13579BDF, 0xBC737501
TAGS = {13: "Player", 59: "Name", 60: "Name", 66: "Rank", 67: "Rank"}
LOCS = {
    (59, "Player"): (319, 51),
    (66, "Player"): (410, 51),
    (59, "Name"): (324, 30),
    (60, "Name"): (845, 22),
    (66, "Rank"): (415, 30),
    (67, "Rank"): (861, 22),
}
for tag in (59, 60, 66, 67):
    LOCS[tag, "Queue"] = (57 if tag < 66 else 61, 26)


class Conflict(Exception):
    """Stop at entry to panic_already_borrowed. Do not execute unwind."""


def uses_late_name(tag, role):
    """Whether a length change at Name's exclusive borrow takes effect."""
    return (tag in (59, 60) and role == "deferred") or (
        tag == 60 and role in ("split", "before-lock")
    )


def check_order(ops, tag, role, missing, busy):
    # Collapse a load pair into its fields, not a count of instructions.
    owner = TAGS[tag]
    head = (
        [("Player", "take"), ("Player", "lock"), ("Player", "give")]
        if tag in (59, 66)
        else []
    )
    tail = [("Player", "drop")] if head else []
    body = (
        []
        if missing
        else [
            (owner, "take"),
            (owner, "lock"),
            *([("call", owner)] if tag != 13 else []),
            ("Queue", "lock"),
            ("publish", owner),
            ("Queue", "give"),
            (owner, "give"),
            (owner, "drop"),
        ]
    )
    expected = head + body + tail
    if busy:
        expected = expected[: expected.index((busy, "lock"))]
    assert [row for row in ops if row[0] != "input"] == expected, (
        "borrow order",
        tag,
        ops,
        expected,
    )
    if tag == 13:
        return
    before = ops.index(expected[0])
    assert ops[0] == ("input", 0)
    fields = (8, 16, 24, 32) if owner == "Name" else (8, 12, 16)
    first = [offset for label, offset in ops[:before] if label == "input" and offset]
    late = [
        (i, offset)
        for i, (label, offset) in enumerate(ops)
        if label == "input" and i >= before
    ]
    if tag == 60:
        fields = {
            "early": fields,
            "split": (8, 16, 32),
            "deferred": (32,),
            "before-lock": (32,),
        }[role]
    assert tuple(sorted(first)) == fields, ("initial fields", tag, role, ops)
    if tag == 60 and role == "split":
        assert first == [32, 8, 16], ("split order", ops)
    if role == "before-lock" and tag == 59 and ("call", "Name") in expected:
        # ARM64 O2: the second copy occurs after upgrading the weak reference.
        take = ops.index(("Name", "take"))
        locked = ops.index(("Name", "lock"))
        assert locked == take + 4 and late == [
            (take + 1, 8),
            (take + 2, 16),
            (take + 3, 24),
        ], ops
    elif uses_late_name(tag, role) and ("call", "Name") in expected:
        locked = ops.index(("Name", "lock"))
        setter = ops.index(("call", "Name"))
        assert sorted(v for _, v in late) == [8, 16, 24] and all(
            locked < i < setter for i, _ in late
        ), ("late string", ops)
    else:
        assert not late, ("unexpected field reread", ops)


def check_name(raw, original, stored):
    assert raw == original, ("moved name", raw, original)
    data, count, ptr = stored
    assert data == raw[0] and count == len(data) and (not data or ptr != raw[2]), (
        "clone",
        stored,
        raw,
    )


class Room:
    def __init__(self, arm, path, role):
        self.arm, self.path, self.role = arm, path, role
        g = self.g = (ArmRoom if arm else LinuxRoom)(path)
        self.args, self.pc = (
            (
                (
                    a.UC_ARM64_REG_X0,
                    a.UC_ARM64_REG_X1,
                    a.UC_ARM64_REG_X2,
                    a.UC_ARM64_REG_X3,
                ),
                a.UC_ARM64_REG_PC,
            )
            if arm
            else (
                (
                    x.UC_X86_REG_RDI,
                    x.UC_X86_REG_RSI,
                    x.UC_X86_REG_RDX,
                    x.UC_X86_REG_RCX,
                ),
                x.UC_X86_REG_RIP,
            )
        )
        self.arch = "android" if arm else "linux"
        if path:
            self.up = g.pick(
                "::GraphwarRemoteEventHandler>::handle_client_remote_event::<std::net::tcp::TcpStream>"
            )
            add = g.pick("::GraphwarEventQueue>::add_event")
            panic = g.pick("core::cell::panic_already_borrowed")
        elif arm:
            self.up, add, panic = 0x3E3AD0, 0x3D7A40, 0x836C70
        else:
            self.up, add, panic = 0x3DEE00, 0x3D3530, 0x9252F0
        self.add = add
        for p, fn in ((add, self.publish), (panic, self.stop)):
            g.uc.hook_add(UC_HOOK_CODE, fn, begin=p, end=p)
        self.inline = set()
        self.rank_extent = ()
        self.callbacks = {}
        for owner in ("Player", "Name", "Rank"):
            kind = f"Graphwar{owner}Manager"
            suffix = f"::{kind}>::subscribe_to_events_event_handler::{{closure#0}}"
            if path:
                # Only the NewConnection vtable distinguishes these legacy closures.
                self.callbacks[owner] = arm_targets(g.names, suffix)
            else:
                self.callbacks[owner] = {
                    g.pick(suffix) if path else sync_pair(kind, self.arch)["send"]
                }
            if owner != "Player":
                p = (
                    g.pick(f"::{kind}>::set_{owner.lower()}")
                    if path
                    else (
                        {"Name": 0x40B190, "Rank": 0x498EB8}
                        if arm
                        else {"Name": 0x519350, "Rank": 0x455090}
                    )[owner]
                )
                if path and owner == "Rank":
                    symbols = g.names
                    self.rank_extent = range(p, min(k for k, _ in symbols if k > p))
                g.uc.hook_add(UC_HOOK_CODE, self.call, owner, begin=p, end=p)
        self.event, self.stream = g.alloc(72), g.alloc(16)
        g.uc.hook_add(
            UC_HOOK_MEM_READ, self.read, begin=self.event, end=self.event + 71
        )
        base, size = (HEAP, HEAP_SZ) if arm else (g.HEAP_BASE, g.HEAP_SIZE)
        g.uc.hook_add(UC_HOOK_MEM_WRITE, self.append, begin=base, end=base + size - 1)
        self.hooks = []
        self.logs = {}
        self.stops = []
        self.active = False
        print(
            self.arch,
            path and sha256(path.read_bytes()).hexdigest() or "original",
            role,
            hex(self.up),
            hex(g.remote),
        )

    def open(self):
        g = self.g
        for h in self.hooks:
            g.uc.hook_del(h)
        self.hooks.clear()
        g.open_client()
        self.rc = {"Queue": g.queue}
        self.pending = []
        for owner, cb in self.callbacks.items():
            [env] = [
                g.rq(v + 8)
                for b in LinuxOracle.buckets(g, g.handler + 8, 56)
                if g.rq(b) == 5
                for v in LinuxOracle.buckets(g, b + 8, 24)
                if g.rq(g.rq(v + 16) + 32) in cb
            ]
            p = self.rc[owner] = g.rq(env)
            assert unpack("<6Q", g.rd(p, 48)) == (1, 4, 0, p, g.queue, g.rq(g.modules))
        assert len(set(self.rc.values())) == 4 and self.queued() == []
        for owner, p in self.rc.items():
            self.hooks.append(
                g.uc.hook_add(
                    UC_HOOK_MEM_WRITE, self.changed, owner, begin=p, end=p + 23
                )
            )
        g.uc.ctl_flush_tb()

    def log(self, u, a, b):
        self.ops.append((a, b))
        self.sites.append(hex(u.reg_read(self.pc)))

    def read(self, u, op, p, n, v, _):
        if self.active:
            for offset in (
                (0, 8, 16, 24, 32) if self.tag in (59, 60) else (0, 8, 12, 16)
            ):
                if p <= self.event + offset < p + n:
                    self.log(u, "input", offset)

    def changed(self, u, op, p, n, v, owner):
        if self.active:
            assert n == 8
            field = {
                (0, 2): "take",
                (0, 1): "drop",
                (16, MASK): "lock",
                (16, 0): "give",
            }[p - self.rc[owner], v & MASK]
            if owner == "Queue" and field == "give":
                assert (
                    self.slot
                    and self.store
                    and self.queued() == self.pending + [self.expected]
                )
                if not self.outline:
                    pcs = (self.length, self.store, u.reg_read(self.pc))
                    assert TAGS[self.tag] == "Rank" and all(
                        p in self.rank_extent for p in pcs
                    )
                    self.inline.add(pcs)
            self.log(u, owner, field)
            if self.changing and owner == TAGS[self.tag] and field == "lock":
                # Test which register values survive the lock. Alter only the
                # synthetic input, preserving string ownership and UTF-8.
                assert not self.injected
                if owner == "Name":
                    self.g.wr(self.event + 24, pack("<QI", 3, K ^ 1))
                else:
                    self.g.wr(self.event + 12, pack("<II", 0, K ^ 1))
                self.injected = True

    def stop(self, u, *_):
        p, n, line, col = unpack("<QQII", self.g.rd(u.reg_read(self.args[0]), 24))
        assert n < 256
        raise Conflict(self.g.rd(p, n).decode(), line, col)

    def string(self, p):
        g = self.g
        cap, ptr, n = unpack("<3Q", g.rd(p, 24))
        assert (
            n <= cap and ptr and (not cap or self.arm or g.blocks.get(ptr) == (cap, 1))
        )
        return (g.rd(ptr, n) if n else b"", cap, ptr)

    def tables(self):
        g = self.g
        out = {}
        for owner in self.callbacks:
            base = self.rc[owner] + 48
            stride = 32 if owner == "Name" else 8
            rows = {
                g.u32(p): self.string(p + 8) if owner == "Name" else g.u32(p + 4)
                for p in LinuxOracle.buckets(g, base, stride)
            }
            assert len(rows) == g.rq(base + 24)
            out[owner] = rows
        return out

    def call(self, u, pc, n, owner):
        assert self.active and TAGS[self.tag] == owner
        p, k, a, b = (u.reg_read(r) for r in self.args)
        assert (
            p == self.rc[owner] + 24
            and k & 0xFFFFFFFF == K
            and self.g.rq(p - 8) == MASK
        )
        if owner == "Rank":
            assert a & 0xFFFFFFFF == int(self.value is not None)
            assert self.value is None or b & 0xFFFFFFFF == self.value
        else:
            self.forwarded = self.string(a)
            assert self.forwarded == self.value
        self.log(u, "call", owner)

    def payload(self, p):
        g = self.g
        tag = g.rq(p) - HIGH
        if tag == 13:
            who, val = unpack("<II", g.rd(p + 8, 8))
        elif tag == 60:
            who, val = g.u32(p + 32), self.string(p + 8)
        else:
            assert tag == 67
            some, rank, who = unpack("<III", g.rd(p + 8, 12))
            assert some <= 1
            val = rank if some else None
        return tag, who, val

    def queued(self):
        g = self.g
        cap, p, h, n = unpack("<4Q", g.rd(g.queue + 24, 32))
        assert n <= cap and not g.rq(g.queue + 72)
        return [self.payload(p + 72 * ((h + i) % cap)) for i in range(n)]

    def publish(self, u, *_):
        if not self.active:
            return
        owner = TAGS[self.tag]
        p, b = (u.reg_read(r) for r in self.args[:2])
        assert p == self.g.queue + 24 and self.g.rq(p - 8) == MASK
        assert (
            self.g.rq(self.rc[owner] + 16) == MASK and self.payload(b) == self.expected
        )
        if self.tag in (59, 66):
            assert unpack("<3Q", self.g.rd(self.rc["Player"], 24)) == (2, 4, 0)
        assert not self.outline
        self.outline = True

    def append(self, u, op, p, n, v, _):
        # The rank setter in a low-CGU build appends in place. Require the
        # real length and tag writes, then the full record before release.
        if not self.active:
            return
        g = self.g
        if p == g.queue + 48:
            cap, base, head, count = unpack("<4Q", g.rd(g.queue + 24, 32))
            assert (
                not self.slot
                and n == 8
                and count == len(self.pending)
                and v == count + 1 <= cap
            )
            assert (
                g.rq(g.queue + 16) == MASK
                and g.rq(self.rc[TAGS[self.tag]] + 16) == MASK
            )
            self.slot = base + 72 * ((head + count) % cap)
            self.length = u.reg_read(self.pc)
        elif p == self.slot:
            assert not self.store and n == 8 and v & MASK == HIGH + self.expected[0]
            assert g.rq(g.queue + 16) == MASK
            self.store = u.reg_read(self.pc)
            self.log(u, "publish", TAGS[self.tag])

    def verify_order(self, tag, missing, busy):
        check_order(self.ops, tag, self.role, missing, busy)

    def step(self, tag, value, cid=A, busy=None, changing=False):
        self.changing = changing
        self.injected = False
        g = self.g
        self.tag = tag
        before = self.tables()
        owner = TAGS[tag]
        missing = tag in (59, 66) and K not in before["Player"]
        if tag in (59, 66) and not missing:
            assert before["Player"][K] == cid
        if owner == "Name":
            s, extra = value
            raw = s.encode()
            cap = len(raw) + extra
            ptr = (g.alloc(cap) if self.arm else g.new(cap, 1)) if cap else 1
            if raw:
                g.wr(ptr, raw)
            data = pack("<QQQI", cap, ptr, len(raw), K)
            value = (
                raw[:3] if changing and uses_late_name(tag, self.role) else raw,
                cap,
                ptr,
            )
        elif owner == "Rank":
            data = pack(
                "<III",
                int(value is not None),
                0xDEADBEEF if value is None else value,
                K,
            )
        else:
            data = pack("<II", K, value)
        self.value = value
        self.expected = ({13: 13, 59: 60, 60: 60, 66: 67, 67: 67}[tag], K, value)
        if busy:
            g.wr(self.rc[busy] + 16, pack("<Q", 1))
        g.wr(self.event, pack("<Q", HIGH + tag) + data + bytes(64 - len(data)))
        self.forwarded = None
        self.outline = False
        self.slot = self.store = 0
        self.ops, self.sites = [], []
        self.active = True
        try:
            if tag in (59, 66):
                g.invoke(self.up, cid, self.event, self.stream, g.client, g.modules)
            else:
                g.invoke(g.remote, self.event, g.client, g.modules)
        except Conflict as exc:
            where = (
                owner.lower() + "_manager"
                if busy == "Queue"
                else "remote_event_handler"
            )
            assert busy and exc.args[0] == f"src/graphwar_{where}.rs", exc.args
            assert self.path or exc.args[1:] == LOCS[tag, busy], exc.args
            assert g.rq(self.rc[busy] + 16) == 1
            self.stops.append((tag, busy, *exc.args[1:]))
        else:
            assert busy is None
        finally:
            self.active = False
        assert self.changing == self.injected
        if busy or missing:
            assert not (self.outline or self.slot or self.store)
        self.verify_order(tag, missing, busy)
        self.logs.setdefault((tag, missing, busy), (self.ops, self.sites))
        after = self.tables()
        old = before[owner].get(K)
        if not missing and busy in (None, "Queue"):
            if owner == "Name":
                check_name(
                    self.queued()[-1][-1] if not busy else self.forwarded,
                    value,
                    after[owner][K],
                )
                if old and old[1] and not self.arm:
                    assert old[2] in g.frees
                before[owner][K] = after[owner][K]
            elif value is None:
                before[owner].pop(K, None)
            else:
                before[owner][K] = value
            if not busy:
                self.pending.append(self.expected)
        elif missing and tag == 59 and not self.arm:
            assert value[2] in g.frees
        assert before == after and self.queued() == self.pending
        if not busy:
            for rc in self.rc.values():
                assert g.rq(rc + 16) == 0
            for key in self.callbacks:
                assert g.rq(self.rc[key]) == 1

    def run(self, negative):
        self.open()
        # Missing player: upstream packets do nothing, broadcasts still apply.
        self.step(59, ("not yet", 9))
        self.step(66, 0)
        self.step(60, ("before", 11))
        self.step(67, 0)
        for cid in (A, B):
            self.step(13, cid)
            for tag in (59, 60):
                for name in (
                    ("a\0条件", 17),
                    ("a\0条件", 17),
                    ("", 0),
                    ("", 12),
                    ("0123456789ABCΔ", 2),
                ):
                    self.step(tag, name, cid)
            for tag in (66, 67):
                for rank in (None, None, 0, 0, 0xFFFFFFFF, 1):
                    self.step(tag, rank, cid)
        assert len(self.pending) == 48
        g = self.g
        final = self.tables()
        g.invoke(g.pump, g.handler)
        assert self.queued() == [] and self.tables() == final
        if not self.arm:
            assert all(
                v[2] in g.frees for tag, k, v in self.pending if tag == 60 and v[1]
            )
        self.open()
        self.step(13, A)
        names = []
        for tag in (59, 60, 66, 67):
            self.step(tag, ("ABCDEF", 7) if tag < 66 else 0xFFFFFFFF, changing=True)
            if tag < 66:
                names.append(self.queued()[-1][-1][0])
        print("synthetic 59,60", *names, "66,67 unchanged")
        for tag, busy in LOCS:
            self.open()
            self.step(13, A)
            self.step(60, ("previous", 8))
            self.step(67, 19)
            self.step(tag, ("next", 4) if tag < 66 else None, busy=busy)
        for checked in (59, 60, 66, 67):
            ops, pcs = self.logs[checked, False, None]
            print(
                "fields",
                checked,
                *(
                    f"+{value}@{addr}"
                    for addr, (src, value) in zip(pcs, ops, strict=True)
                    if src == "input"
                ),
            )
        for key in ((60, False, None), (60, False, "Name")):
            ops, pcs = self.logs[key]
            print(
                "tag 60",
                key[-1],
                *(
                    f"{addr}/{src}:{op}"
                    for addr, (src, op) in zip(pcs, ops, strict=True)
                ),
            )
        assert len(self.stops) == 10
        print("stops", *self.stops)
        for pcs in sorted(self.inline):
            print("rank inline length/tag/release", *map(hex, pcs))
        print(
            "checked 50 dispatches, 48 notifications, 4 changes at lock, 10 borrow stops"
        )
        if negative:
            self.negative()

    def negative(self):
        tests = 0
        for (tag, missing, busy), (ops, sites) in self.logs.items():
            if missing or busy or tag == 13:
                continue
            key = TAGS[tag]
            for target in (
                (key, "lock"),
                ("call", key),
                ("publish", key),
                ("input", 24 if tag < 66 else 12),
            ):
                bad = ops.copy()
                bad.remove(target)
                try:
                    check_order(bad, tag, self.role, missing, busy)
                except AssertionError:
                    tests += 1
                else:
                    raise AssertionError(("accepted", tag, target))
        for busy in (None, "Name"):
            ops, _ = self.logs[60, False, busy]
            for other in ("early", "split", "deferred"):
                if self.role == other or (
                    self.role == "before-lock" and other == "deferred"
                ):
                    continue
                try:
                    check_order(ops, 60, other, False, busy)
                except AssertionError:
                    tests += 1
                else:
                    raise AssertionError("accepted wrong timing")
        for changed in ((b"changed", 12, 0x30), (b"A", 12, 0x31), (b"A", 1, 0x30)):
            try:
                check_name(changed, (b"A", 12, 0x30), (b"A", 1, 0x40))
            except AssertionError as exc:
                assert "moved name" in str(exc)
                tests += 1
            else:
                raise AssertionError("accepted replacement")
        try:
            check_name((b"A", 1, 0x30), (b"A", 1, 0x30), (b"A", 1, 0x30))
        except AssertionError as exc:
            assert "clone" in str(exc)
            tests += 1
        else:
            raise AssertionError("accepted shared string")
        assert tests == 24
        print("rejected", tests, "mutations or opposite role")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--early", type=Path, action="append", default=[])
    parser.add_argument("--deferred", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    platforms = player_elf_machines(args.player, args.early, args.deferred)
    for arm in (False, True):
        Room(arm, None, "split").run(args.negative)
    for group, role in (
        (args.player, "split"),
        (args.early, "early"),
        (args.deferred, "deferred"),
    ):
        for path in group:
            Room(platforms[path] == 183, path, role).run(args.negative)


if __name__ == "__main__":
    main()
