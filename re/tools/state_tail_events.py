#!/usr/bin/env python3
"""Check three Linux GameStateManager callbacks in a synthetic guest.

Intercept setup, module lookup and queue entry only. Collect soldiers, create
the effects, resize the vote vector and retain pending owners in guest code.
Report command read width separately from callback results.
"""

import argparse
from pathlib import Path
from struct import pack, unpack

from linux_oracle import REF_DIR
from linux_oracle import _require as check
from player_machine import CX, DI, DX, IP, SI, Machine
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

HIGH = 1 << 63
MUT = (1 << 64) - 1
REF = {
    "chat": 0x473D00,
    "skin": 0x4741A0,
    "points": 0x4758B0,
    "setup": 0x474490,
    "soldiers": 0x46E580,
    "effects": 0x46DAE0,
    "send": 0x3D3530,
}
MEMBERS = {
    "chat": "handle_chat_message",
    "skin": "handle_graphics_info",
    "points": "handle_function_points",
    "setup": "setup_and_start_game",
}


def addresses(m):
    names = {k: "GraphwarGameStateManager>::" + v for k, v in MEMBERS.items()}
    names["send"] = "GraphwarEventQueue>::add_event"
    for k, module, ty in (
        ("soldiers", "soldier", "Soldier"),
        ("effects", "entity_effect", "EntityEffect"),
    ):
        names[k] = (
            f"::get_module_wk::<gw2_rebuild::graphwar_{module}_manager::Graphwar{ty}Manager>"
        )
    return {k: m.pick(v) for k, v in names.items()}


class Probe:
    def __init__(self, path):
        m = self.m = Machine(path or REF_DIR / "game/libgraphwarrust.so", reference=not path)
        self.sites = addresses(m) if path else REF
        self.gsm = m.alloc(296)
        self.event = m.alloc(72)
        self.string = m.alloc(64)
        self.queue, self.soldiers, self.effects = [m.alloc(128) for _ in range(3)]
        self.sc, self.ec = (m.alloc(160) + 128 for _ in range(2))
        self.log = []
        self.owner_reads = []
        self.scans = []
        for name in ("setup", "soldiers", "effects", "send"):
            pc = self.sites[name]
            m.hooks[pc] = lambda u, name=name: self.call(u, name)
            m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)
        for key in ("queue", "soldiers", "effects"):
            p = getattr(self, key)
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.loan, key, p, p + 23)
        m.uc.hook_add(UC_HOOK_MEM_READ, self.read_id, None, self.event, self.event + 71)
        self.allocs = []
        for rust in ("alloc", "realloc", "alloc_zeroed", "dealloc"):
            pc = m.one("__rustc::__rust_" + rust)
            base = m.hooks[pc]

            def record(u, rust=rust, base=base):
                regs = {"dealloc": (SI, DX), "realloc": (SI, DX, CX)}.get(rust, (DI, SI))
                self.allocs.append(
                    (
                        rust,
                        *(u.reg_read(r) for r in regs),
                        m.rq(self.soldiers + 16),
                        m.rq(self.effects + 16),
                        m.rq(self.queue + 16),
                    )
                )
                if rust == "dealloc":
                    self.log.append(("free", m.rq(self.soldiers + 16), m.rq(self.effects + 16)))
                return base(u)

            m.hooks[pc] = record
        self.reset()

    def reset(self):
        m = self.m
        self.log.clear()
        self.allocs.clear()
        self.owner_reads.clear()
        self.scans.clear()
        m.wr(self.gsm, bytes(296))
        for p in (self.queue, self.soldiers, self.effects):
            m.wr(p, pack("<3Q", 2, 1, 0))
        m.wr(self.gsm + 216, pack("<Q", self.queue))
        m.wr(self.effects + 32, pack("<Q", self.queue))

    def read_id(self, u, access, p, n, value, _):
        check(p >= self.event and p + n <= self.event + 72)
        if p + n > self.event + 32:
            check(p == self.event + 32 and n == 4, (hex(u.reg_read(IP)), p - self.event, n))
            self.owner_reads.append(self.m.rq(self.soldiers + 16))

    def loan(self, u, access, p, n, value, key):
        check(n == 8 and p in (getattr(self, key), getattr(self, key) + 16))
        self.log.append(
            (key, "borrow" if p == getattr(self, key) + 16 else "strong", value & MUT)
        )

    def call(self, u, kind):
        m = self.m
        a, b = u.reg_read(DI), u.reg_read(SI)
        if kind == "setup":
            check(a == self.gsm)
            self.log.append(("setup",))
        elif kind == "send":
            check(a == self.queue + 24 and m.rq(self.queue + 16) == MUT)
            tag = m.rq(b) - HIGH
            if tag == 56:
                check(m.rq(self.soldiers + 16) == 1 and m.rq(self.effects + 16) == MUT)
                self.log.append(
                    (kind, tag, m.u32(b + 8), m.rd(b + 12, 1)[0], m.rq(self.effects + 72))
                )
            else:
                check(tag == 38 and m.rq(self.gsm + 88) == 0)
                self.log.append((kind, tag))
        else:
            check(a == self.gsm + 224)
            self.log.append((kind,))
            return getattr(self, kind)
        return 0

    def event_call(self, kind, tag, owner, state=2, server=True, text=b""):
        m = self.m
        m.wr(self.string, text)
        m.wr(self.gsm + 284, bytes((server, 0, 0, 3, state)))
        raw = pack("<4QI", HIGH + tag, len(text), self.string, len(text), owner).ljust(
            72, b"\x00"
        )
        m.wr(self.event, raw)
        m.invoke(self.sites[kind], self.gsm, self.event)
        check(m.rd(self.event, 72) == raw)
        check(m.rq(self.queue + 16) == 0 and m.rq(self.queue) == 2)

    def vec(self, offset, ids, extra=0):
        cap = len(ids) + extra
        ptr = self.m.new(cap * 4, 4) if cap else 4
        self.m.wr(self.gsm + offset, pack("<3Q", cap, ptr, len(ids)))
        self.m.wr(ptr, pack(f"<{len(ids)}I", *ids))
        return ptr

    def ids(self, offset):
        cap, ptr, n = unpack("<3Q", self.m.rd(self.gsm + offset, 24))
        check(n <= cap <= 128)
        return list(unpack(f"<{n}I", self.m.rd(ptr, 4 * n)))

    def points(self):
        for state in range(8):
            for pending in ([], [7], [7, 7], [1, 7, 8, 7, 9, 7], [1, 8, 8]):
                self.reset()
                self.vec(72, pending)
                blocks = self.m.blocks.copy()
                self.event_call("points", 37, 7, state)
                active = state in (3, 4)
                want = [x for x in pending if not active or x != 7]
                check(self.ids(72) == want and self.m.blocks == blocks and not self.allocs)
                guard = [("queue", "borrow", MUT), ("send", 38), ("queue", "borrow", 0)]
                check(self.log == (guard if active and not want else []), self.log)
                check(
                    self.owner_reads == ([0] if active and pending else []),
                    (state, pending, self.owner_reads),
                )

    def skins(self):
        m = self.m
        for text, owner in (
            (b"bot", 7),
            (b"human", 7),
            (b"bot_", 7),
            (b"bot_9", 8),
            (b"bot_x", 9),
            (b"bot_5", 12),
        ):
            self.reset()
            rows = [(42, 7), (0xFFFFFFFE, 8), (43, 7), (0, 7)]
            if owner == 12:
                rows = [(i + 100, 12) for i in range(13)]
            for p, ctrl, n in ((self.soldiers, self.sc, len(rows)), (self.effects, self.ec, 0)):
                m.wr(p + 48, pack("<6Q", ctrl, 15, 14 - n, n, 123, 234))
                m.wr(ctrl - 128, bytes(128) + (bytes(n) + b"\xff" * (16 - n)) * 2)
            for i, row in enumerate(rows):
                m.wr(self.sc - 8 * (i + 1), pack("<II", *row))
            blocks = m.blocks.copy()
            self.event_call("skin", 51, owner, text=text)
            if not text.startswith(b"bot_") or owner == 9:
                expected_allocs = []
            else:
                expected_allocs = [("alloc", 16, 4, 1, 0, 0)]
                if owner == 12:
                    expected_allocs += [
                        ("realloc", 16, 4, 32, 1, 0, 0),
                        ("realloc", 32, 4, 64, 1, 0, 0),
                    ]
                expected_allocs.append(("dealloc", 64 if owner == 12 else 16, 4, 1, 0, 0))
            check(self.allocs == expected_allocs, (text, owner, self.allocs))
            check(m.blocks == blocks)
            if not text.startswith(b"bot_"):
                check(self.log == [] and not self.owner_reads)
                continue
            ids = [sid for sid, o in rows if o == owner]
            expected = [("soldiers",), ("effects",), ("soldiers", "borrow", 1)]
            for i, sid in enumerate(ids):
                expected.extend(
                    [
                        ("effects", "borrow", MUT),
                        ("queue", "borrow", MUT),
                        ("send", 56, sid, 3, i),
                        ("queue", "borrow", 0),
                        ("effects", "borrow", 0),
                    ]
                )
            if ids:
                expected.append(("free", 1, 0))
            expected.extend(
                [("soldiers", "borrow", 0), ("effects", "strong", 1), ("soldiers", "strong", 1)]
            )
            check(self.log == expected and self.owner_reads == [1], (self.log, self.owner_reads))
            check(m.rq(self.effects + 72) == len(ids))
            got = [
                unpack("<IB", m.rd(self.ec - 8 * (i + 1), 5))
                for i, b in enumerate(m.rd(self.ec, 16))
                if b < 128
            ]
            check(sorted(got) == sorted((sid, 3) for sid in ids), got)

    def vote(self, text, votes, players, owner=7, server=True, state=2, game=b"room"):
        m = self.m
        self.reset()
        m.wr(self.gsm, pack("<3Q", len(game), self.string + 16, len(game)))
        m.wr(self.string + 16, game)
        self.vec(24, players)
        pointer = self.vec(120, votes)

        def read(u, access, p, n, value, _):
            check(pointer <= p and p + n <= pointer + len(votes) * 4)
            self.scans.append(((p - pointer) // 4, n // 4))

        if votes:
            hook = m.uc.hook_add(
                UC_HOOK_MEM_READ, read, begin=pointer, end=pointer + len(votes) * 4 - 1
            )
        before = m.blocks.copy()
        self.event_call("chat", 71, owner, state, server, text)
        if votes:
            m.uc.hook_del(hook)
        valid = text == b"-skip" and server
        added = valid and owner not in votes
        after = votes + ([owner] if added else [])
        check(self.ids(24) == players and self.ids(120) == after)
        check(self.owner_reads == ([0] if valid else []), (text, votes, self.owner_reads))
        if added:
            capacity, ptr = unpack("<QQ", m.rd(self.gsm + 120, 16))
            check(capacity == max(4, 2 * len(votes)), capacity)
            if votes:
                del before[pointer]
            before[ptr] = (4 * capacity, 4)
        if not added:
            expected_allocs = []
        elif votes:
            expected_allocs = [("realloc", 4 * len(votes), 4, 4 * capacity, 0, 0, 0)]
        else:
            expected_allocs = [("alloc", 16, 4, 0, 0, 0)]
        check(self.allocs == expected_allocs, (text, votes, self.allocs))
        check(m.blocks == before, (votes, after, m.blocks, before))
        call = (
            valid
            and all(p in after for p in players)
            and state == 2
            and not game.startswith(b"Level")
        )
        check(self.log == ([("setup",)] if call else []), (text, votes, self.log))
        return self.scans.copy()

    def chat(self):
        for text, options in (
            (b"-ski", {}),
            (b"-Skip", {}),
            (b"-skip", {"server": False}),
            (b"-skip", {"state": 3}),
            (b"-skip", {"game": b"Leve"}),
            (b"-skip", {"game": b"Level 1"}),
            (b"-skip", {}),
            (b"-skip", {"owner": 8}),
        ):
            self.vote(text, [8], [7, 8], **options)
        self.vote(b"-skip", [], [])
        self.vote(b"-skip", [], [7])
        self.vote(b"-skip", [8, 8], [7, 7, 8, 9])
        self.vote(b"-skip", list(range(16)), [16], owner=16)
        reads = []
        for n in (1, 10, 15, 16, 17, 32):
            selfvote = self.vote(b"-skip", list(range(n)), [], owner=0)
            both = self.vote(b"-skip", list(range(n)), [0], owner=0)
            reads.append((n, selfvote, both))
        return reads


def run(path, previous):
    p = Probe(path)
    p.points()
    p.skins()
    rows = p.chat()
    for n, first, both in rows:
        want = 16 if previous and n >= 16 else 1
        indices = [i + j for i, count in first for j in range(count)]
        check(first + first == both and indices == list(range(want)), (n, first, both, want))
    print(
        "40 points, 6 skins, 24 votes. First-match u32 loads for 1/10/15/16/17/32 entries:",
        [(sum(c for _, c in a), sum(c for _, c in b)) for _, a, b in rows],
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--player", action="append", default=[], type=Path)
    cli.add_argument("--previous", action="append", default=[], type=Path)
    args = cli.parse_args()
    run(None, False)
    for path in args.previous:
        run(path, True)
    for path in args.player:
        run(path, False)


if __name__ == "__main__":
    main()
