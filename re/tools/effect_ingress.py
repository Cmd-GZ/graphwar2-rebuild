#!/usr/bin/env python3
"""Route synthetic and captured effect events through the shipped and rebuilt clients.

Run --check for the five 2.0.60 originals. --player adds a Linux or Android
player and checks its own load order separately from the shared phase order.
No transport, player logs, simulated conflicts or module lookup replacements.
Only bytes covered by defined fields participate in payload comparisons.
"""

import argparse
import json
from collections import Counter
from functools import cache
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from unittest import TestCase

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, arm64_const

from client_subscriptions import ROWS
from crossarch_emu import MAGIC
from event_codec_oracle import Codec
from linux_oracle import LinuxOracle, ROOT
from macos_symbols import Mach, slices
from name_rank_dispatch import HIGH, MASK, Room
from player_machine import player_elf_machines
from player_owner_ingress import Client, Darwin
from windows_name_rank import WindowsTrace

KIND = ["ExplosionEffect", "DeathEffect", "SparkEffect", "AshEffect"]
OWNERS = {44: "GraphwarEffectManager", 56: "GraphwarEntityEffectManager"}
WIDTH = {13: 16, 44: 33, 56: 13}
FIELDS = {44: [0, 8, 16, 24, 28, 32], 56: [0, 8, 12]}


@cache
def captured_effects():
    """Obtain the five decoded records from the Linux codec, including the x change at 238."""
    frames = [
        row for row in (ROOT / "fixtures/protocol_death.jsonl").read_bytes().splitlines()
        if row.startswith(b'{"EffectInfo":')
    ]
    digest = sha256(b"\n".join(frames)).hexdigest()
    assert digest == "e9b10c50023b329e966f2df646927dca224699894642b748f9583703e53539a8"
    oracle = Codec()
    result = []
    for effect_id, frame in zip(range(236, 241), frames, strict=True):
        encoded = oracle.decode_encode(frame)
        expected = frame
        if effect_id == 238:
            expected = frame.replace(b"24.998092519177654", b"24.998092519177657", 1)
            assert expected != frame
        assert encoded == expected
        fields = json.loads(encoded)["EffectInfo"]
        assert fields["effect_id"] == effect_id
        raw = oracle.rd(oracle.event_ptr, WIDTH[44])
        assert raw == pack(
            "<QddIIB", HIGH + 44, fields["pos_x"], fields["pos_y"],
            effect_id, fields["start_tick"], KIND.index(fields["effect_type"]),
        )
        # Feed the wire bytes as received, before the Linux re-encoding.
        result.append((frame, raw))
    return tuple(result)


def inputs():
    # These are previously checked synthetic layout markers. Do not use a capture.
    rows = (ROOT / "fixtures/event_layout_truth.jsonl").read_text().splitlines()

    def sample(tag, raw, offsets):
        row = json.loads(rows[tag])
        assert row["tag"] == tag and row["head"] == HIGH + tag
        assert row["offsets"] == offsets
        return row["event"].encode(), raw

    k = 3568538225
    control = sample(
        13, pack("<QII", HIGH + 13, k, k + 1), dict(player_id=8, connection_id=12)
    )
    shot = sample(
        44,
        pack("<QddIIB", HIGH + 44, 14.125, 15.125, k, k + 4, 3),
        dict(effect_id=24, pos_x=8, pos_y=16, start_tick=28, effect_type=32),
    )
    entity = sample(
        56, pack("<QIB", HIGH + 56, k, 3), dict(entity_id=8, effect_type=12)
    )

    def effect(i, x, y, tick, f):
        body = dict(effect_id=i, pos_x=x, pos_y=y, effect_type=KIND[f], start_tick=tick)
        return json.dumps({"EffectInfo": body}).encode(), pack(
            "<QddIIB", HIGH + 44, x, y, i, tick, f
        )

    def assign(i, f):
        body = dict(entity_id=i, effect_type=KIND[f])
        return json.dumps({"EntityEffectInfo": body}).encode(), pack(
            "<QIB", HIGH + 56, i, f
        )

    signed = effect(420, -0.0, 0.0, 300, 0)
    spark = assign(420, 2)
    return control, [
        [shot, entity, signed, spark],
        [spark, signed, assign(420, 1), effect(420, 5.25, -6.75, 301, 2)],
        [
            effect(k, -3.5, 1.125, 340, 1), assign(k, 0),
            effect(519, 1.0000000000000002, -0.125, 354, 3), assign(519, 2),
        ],
    ]


def check_trace(log, tag, arch, player):
    fields = FIELDS[tag]
    if tag == 44:
        if player:
            fields = [0, 8, 16, 32, 24, 28] if arch == "android" else [0, 24, 8, 16, 32, 28]
        elif arch == "android":
            fields = [0, 24, 28, 8, 16, 32]
    entry = player or (arch != "windows" and (arch != "android" or tag == 44))
    manager = "E" if tag == 44 else "F"
    expected = [
        *fields, "registry", "R.take", "R.test", "R.share", manager + ".take",
        "R.test", "R.give", "R.drop", manager + ".test", manager + ".lock",
        "Q.test", "Q.lock", *(["add_event"] if entry else []),
        "length", "slot", "Q.test", "Q.give",
        manager + ".test", manager + ".give", manager + ".drop",
    ]
    assert log == expected, ("ingress", tag, arch, player, log, expected)


def check_bytes(expected, seen):
    assert seen == expected, ("payload", expected, seen)


class Trace(Client):
    def start(self):
        guest, g = self.guest, self.m
        guest.open()
        self.client = guest.client if self.apple else g.client
        if self.apple:
            self.arch = guest.image.arch
            self.decoder = guest.image.one(
                "<graphwarrust::graphwar_event::GraphwarEvent>::deserialize"
            )
            guest.show()
        elif self.base:
            self.arch = "windows"
            self.decoder = g.method(("graphwar_event", "GraphwarEvent"), "deserialize", 0x1A78C0)
        else:
            self.arch = guest.arch
            self.decoder = g.decoder
        print(self.arch, "decode/down/add", *(
            hex(pc - self.base) for pc in (self.decoder, self.remote, guest.add)
        ))

        # Identify both live owners before any effect arrives. Subscription IDs
        # order the events; neither HashMap iteration nor effect outputs do.
        subs = sorted(
            (self.u32(v), g.rq(b), g.rq(g.rq(v + 8)))
            for b in LinuxOracle.buckets(g, self.client + 16, 56)
            for v in LinuxOracle.buckets(g, b + 8, 24)
        )
        order = [(r["name"], t) for r in ROWS for t, _ in r["subscriptions"]]
        assert len(subs) == len(order) == 69
        assert [i for i, _, _ in subs] == list(range(1, 70))
        assert [t for _, t, _ in subs] == [t for _, t in order]
        assert not set(OWNERS).intersection(t for _, t in order)
        registry = g.rq(self.client + 64)
        self.modules = {
            g.rq(b + 16) for b in LinuxOracle.buckets(g, registry + 24, 32)
        }
        assert len(self.modules) == 22
        self.q = g.rq(self.client)
        self.rc = {"R": registry, "Q": self.q}
        for tag, name in OWNERS.items():
            refs = {
                p for (_, _, p), (owner, _) in zip(subs, order, strict=True)
                if name == owner
            }
            [p] = refs
            assert p in self.modules
            self.rc["E" if tag == 44 else "F"] = p
        assert len(set(self.rc.values())) == 4
        self.tables = {44: {}, 56: {}}
        self.pending = []
        self.assert_released()
        self.check_state(self.tables, self.pending)
        self.examples = {}
        self.calls = Counter()
        self.seen = Counter()
        self.cap, self.buf, _, n = self.ring()
        assert n == 0 and self.cap == 4

        def hook(kind, f, p, width, info=None):
            g.uc.hook_add(kind, f, info, begin=p, end=p + width - 1)

        hook(UC_HOOK_CODE, self.append, guest.add, 1)
        hook(UC_HOOK_MEM_READ, self.load, self.event, 72)
        hook(UC_HOOK_MEM_READ, self.lookup, self.client + 64, 8)
        for label, p in self.rc.items():
            hook(UC_HOOK_MEM_WRITE, self.change, p, 24, label)
            hook(UC_HOOK_MEM_READ, self.borrow, p + 16, 8, label)
        hook(UC_HOOK_MEM_WRITE, self.length, self.q + 48, 8)
        hook(UC_HOOK_MEM_WRITE, self.store, self.buf, self.cap * 72)
        g.uc.ctl_flush_tb()

    def assert_released(self):
        g = self.m
        assert self.header("Q") == (24, 1, 0)
        assert self.header("R") == (1, 20, 0)
        assert self.q == g.rq(self.client + 8) == g.rq(self.client)
        assert self.rc["R"] == g.rq(self.client + 64)
        assert self.modules == {
            g.rq(b + 16) for b in LinuxOracle.buckets(g, self.rc["R"] + 24, 32)
        }
        for label, weak in [("E", 3), ("F", 4)]:
            assert self.header(label) == (1, weak, 0)
            p = self.rc[label]
            assert unpack("<3Q", g.rd(p + 24, 24)) == (p, self.q, self.rc["R"])

    def ring(self):
        return unpack("<4Q", self.m.rd(self.q + 24, 32))

    def payload(self, p):
        return self.m.rd(p, WIDTH[self.m.rq(p) - HIGH])

    def check_state(self, want, pending):
        g = self.m
        for label, tag, stride, off, n in [("E", 44, 32, 8, 21), ("F", 56, 8, 4, 1)]:
            base = self.rc[label] + 48
            table = {
                self.u32(b): g.rd(b + off, n)
                for b in LinuxOracle.buckets(g, base, stride)
            }
            assert len(table) == g.rq(base + 24)
            check_bytes(want[tag], table)
        check_bytes(pending, self.queued())

    def decode(self, data):
        g = self.m
        addr = g.alloc(len(data))
        g.wr(addr, data)
        if self.arch == "android":
            g.call(self.decoder, (addr, len(data)), sret=self.event, max_steps=1_000_000)
            assert g.uc.reg_read(self.pc) == MAGIC
        elif self.arch == "arm64":
            g.uc.reg_write(arm64_const.UC_ARM64_REG_X8, self.event)
            g.invoke(self.decoder, addr, len(data))
        else:
            g.invoke(self.decoder, self.event, addr, len(data))

    def load(self, u, op, p, n, v, _):
        if self.active:
            assert (p - self.event, n) in (
                {(0, 8), (8, 8), (16, 8), (24, 4), (28, 4), (32, 1)}
                if self.tag == 44 else {(0, 8), (8, 4), (12, 1)}
            )
            self.record(u, p - self.event)

    def lookup(self, u, op, p, n, v, _):
        if self.active:
            assert (p, n) == (self.client + 64, 8)
            self.record(u, "registry")

    def borrow(self, u, op, p, n, v, label):
        if self.active:
            assert n == 8 and p == self.rc[label] + 16
            self.record(u, label + ".test")

    def change(self, u, op, p, n, v, label):
        if not self.active:
            return
        assert n == 8
        action = {
            (0, 2): "take", (0, 1): "drop", (16, 1): "share",
            (16, MASK): "lock", (16, 0): "give",
        }[p - self.rc[label], v & MASK]
        self.record(u, label + "." + action)
        if label == "Q":
            self.check_state(
                self.after if self.tag == 44 else self.tables,
                self.pending + ([self.raw] if action == "give" else []),
            )
        elif label in ("E", "F"):
            if action == "lock":
                self.check_state(self.tables, self.pending)
            if action == "give":
                self.check_state(self.after, self.pending + [self.raw])

    def append(self, u, *_):
        # A real tag 13 call verifies the entry hook on every image even
        # where 44 or 56 writes a slot without going through that entry.
        q, src = (u.reg_read(r) for r in self.args[:2])
        assert q == self.q + 24 and self.m.rq(q - 8) == MASK
        check_bytes(self.raw, self.payload(src))
        self.calls[self.tag] += 1
        if self.active:
            self.record(u, "add_event")

    def length(self, u, op, p, n, v, _):
        if self.active:
            assert self.m.rq(self.q + 16) == MASK
            assert p == self.q + 48 and n == 8 and v == len(self.pending) + 1
            self.record(u, "length")

    def store(self, u, op, p, n, v, _):
        if self.active:
            assert self.m.rq(self.q + 16) == MASK
            assert self.m.rq(self.q + 48) == len(self.pending) + 1
            assert self.slot <= p and p + n <= self.slot + 72
            if not self.writes:
                self.record(u, "slot")
            self.writes.extend(range(p - self.slot, p - self.slot + n))

    def step(self, data, raw):
        g = self.m
        self.decode(data)
        check_bytes(raw, self.payload(self.event))
        self.tag = tag = g.rq(self.event) - HIGH
        self.raw = raw
        self.log, self.pcs, self.writes = [], [], []
        cap, buf, head, n = self.ring()
        assert (cap, buf) == (self.cap, self.buf) and n == len(self.pending) < cap
        self.slot = buf + ((head + n) % cap) * 72
        self.after = {k: t.copy() for k, t in self.tables.items()}
        if tag == 44:
            self.after[tag][self.u32(self.event + 24)] = raw[8:24] + raw[28:33]
        elif tag == 56:
            self.after[tag][self.u32(self.event + 8)] = raw[12:13]
        self.active = tag in OWNERS
        try:
            g.invoke(self.remote, self.event, self.client, self.client + 64)
        finally:
            self.active = False
        self.assert_released()
        self.pending.append(raw)
        self.tables = self.after
        self.check_state(self.tables, self.pending)
        if tag == 13:
            assert self.calls == {13: 1}
            return
        assert sorted(self.writes) == list(range(72))
        check_trace(self.log, tag, self.arch, self.role == "player")
        self.examples.setdefault(tag, (self.log, self.pcs, self.raw))
        self.seen[tag] += 1

    def drain_batch(self):
        self.m.invoke(self.pump, self.client + 8)
        self.pending = []
        self.assert_released()
        self.check_state(self.tables, self.pending)

    def run(self, negative):
        self.start()
        control, batches = inputs()
        self.step(*control)
        self.drain_batch()
        for batch in batches:
            for pair in batch:
                self.step(*pair)
            self.drain_batch()
        assert self.seen == {44: 6, 56: 6}
        assert all(len(t) == 3 for t in self.tables.values())
        frames = captured_effects()
        for batch in (frames[:4], frames[4:]):
            for pair in batch:
                self.step(*pair)
            self.drain_batch()
        assert self.seen == {44: 11, 56: 6}
        assert {k: len(v) for k, v in self.tables.items()} == {44: 8, 56: 3}
        expected = {13: 1}
        for tag, (ops, _, _) in self.examples.items():
            if "add_event" in ops:
                expected[tag] = self.seen[tag]
        assert self.calls == expected
        for tag, (ops, sites, _) in self.examples.items():
            print(tag, *[f"{k}@{pc}" for k, pc in zip(ops, sites, strict=True)])
        print("published", dict(self.seen), "add_event", dict(self.calls))
        if negative:
            self.reject()

    def reject(self):
        # Mutate only saved host observations, never the running game.
        test = TestCase()
        count = 0
        for tag, (ops, _, raw) in self.examples.items():
            cases = [ops[:i] + ops[i + 1:] for i in range(len(ops))]
            i = ops.index("registry")
            cases.append(ops[:i - 1] + ["registry", ops[i - 1]] + ops[i + 1:])
            cases.append([ops[0], ops[2], ops[1], *ops[3:]])
            j = ops.index("length")
            cases.append(ops[:j] + ["slot", "length"] + ops[j + 2:])
            for changed in cases:
                with test.assertRaisesRegex(AssertionError, "ingress"):
                    check_trace(changed, tag, self.arch, self.role == "player")
                count += 1
            for offset in FIELDS[tag]:
                copy = bytearray(raw)
                copy[offset] ^= 1
                with test.assertRaisesRegex(AssertionError, "payload"):
                    check_bytes(raw, bytes(copy))
                count += 1
        print("rejected", count, "changed host observations")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--player", type=Path, action="append", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    machines = player_elf_machines(args.player)
    if not machines:
        print("Reference-only check. Player comparison not run.")
    for arm in (False, True):
        Trace(Room(arm, None, "original"), "original").run(args.negative)
    Trace(WindowsTrace(), "original").run(args.negative)
    images = slices()
    assert set(images) == {"x86_64", "arm64"}
    for arch, data in images.items():
        image = Mach(arch, data, extra_crates=[b"panic_already"])
        Trace(Darwin(image), "original").run(args.negative)
    for path in args.player:
        Trace(Room(machines[path] == 183, path, "player"), "player").run(args.negative)


if __name__ == "__main__":
    main()
