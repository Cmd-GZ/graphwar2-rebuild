#!/usr/bin/env python3
"""Check the lifetime of all five profile queue borrows in Linux add_computer_player.

Run the real client constructor, bot registration, RNG, and queue. Supply test
entropy through the existing machine harness. For fault cases only, redirect
the manager to a queue with one reader already present. The current add_event
keeps its original receiver. Stop at panic entry without unwinding.
"""

import argparse
import gc
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from bot_exit_receiver import Client, pack, rows
from game_client_oracle import HIGH
from linux_oracle import _require as check
from player_machine import DI, IP, SI
from state_callbacks_oracle import Probe

BUSY = (1 << 64) - 1
FILE = b"src/graphwar_computer_player_manager.rs"
EXPECTED = [
    (59, b"Wolfram"),
    (50, b"bot_3"),
    (52, b"no_face"),
    (54, b"no_hat"),
    (66, None),
]


class BorrowConflict(Exception):
    pass


class Watch:
    def __init__(self, path, split):
        m = self.m = Client(path, 77) if path else Probe(77)
        if path:
            self.entry = m.pick("::GraphwarComputerPlayerManager>::add_computer_player")
            self.obj = m.manager("computer_player_manager")
            self.call = m.invoke
            push = m.qadd
            panic = m.one("core::cell::panic_already_borrowed")
            alloc = m.one("__rustc::__rust_alloc")
        else:
            self.entry, self.obj, self.call = 0x478FC0, m.managers[18], m.invoke_sparse
            push, panic, alloc = 0x3D3530, 0x9252F0, 0x528060
            check(m.rq(0x9BAC80) == push and m.rq(0x9BA6D0) == panic)
        self.split = split
        self.log, self.events, self.writes = [], [], []
        self.borrow = m.queue + 16
        self.alt = m.alloc(88)
        m.wr(self.alt, pack(8, 1, 1, 0, 8, 0, 0, 0, 8, 0, 0))
        self.location = None
        check(m.rq(self.borrow) == m.rq(m.queue + 48) == 0)
        check(m.rq(self.obj + 8) == m.queue)
        if split == 0:
            self.swap()
        for pc, kind in ((push, "push"), (panic, "panic"), (alloc, "alloc")):
            m.uc.hook_add(UC_HOOK_CODE, self.visit, kind, begin=pc, end=pc)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.hold, begin=self.borrow, end=self.borrow)
        m.uc.ctl_flush_tb()

    def swap(self):
        self.m.wr(self.obj + 8, pack(self.alt))

    def decode(self, p):
        m = self.m
        tag = m.rq(p) - HIGH
        if tag == 66:
            check(m.u32(p + 8) == 0 and m.u32(p + 16) == 7, "rank None")
            return tag, None
        check(tag in (59, 50, 52, 54) and m.u32(p + 32) == 7, tag)
        length = m.rq(p + 24)
        check(0 < length <= 16, length)
        return tag, m.rd(m.rq(p + 16), length)

    def visit(self, u, pc, size, kind):
        m = self.m
        di, si = u.reg_read(DI), u.reg_read(SI)
        hold = m.rq(self.borrow)
        if kind == "push":
            check(di == m.queue + 24 and hold == BUSY, ("push", di, hold))
            item = self.decode(si)
            self.log.append(("push", item[0]))
            self.events.append(item)
            if len(self.events) == self.split:
                self.swap()
        elif kind == "alloc":
            # Distinguish owned strings and the old temporary Vec from RNG
            # storage, slot allocations and possible queue growth.
            if si == 1 or (di, si) == (120, 8):
                self.log.append(("alloc", di, si, hold))
        else:
            check(kind == "panic" and m.rq(di + 8) == len(FILE))
            check(m.rd(m.rq(di), len(FILE)) == FILE)
            self.location = (m.u32(di + 16), m.u32(di + 20))
            raise BorrowConflict

    def hold(self, u, access, addr, size, value, _):
        check(addr == self.borrow and size == 8)
        before = self.m.rq(addr)
        delta = before, value & BUSY
        check(delta in ((0, BUSY), (BUSY, 0)), delta)
        self.writes.append(hex(u.reg_read(IP)))
        self.log.append("take" if not before else "release")

    def run(self, old):
        m = self.m
        try:
            self.call(self.entry, self.obj, 7, 55, 40, 5, 15)
        except BorrowConflict:
            check(self.location is not None)
        [record] = rows(m, self.obj + 24, 120)
        check(m.u32(record) == 7, "profile before registration")
        check(m.rq(self.borrow) == 0 and m.rq(self.alt + 16) == 1)
        check(m.rq(self.alt + 48) == 0, "unexpected writes to alternate queue")
        check(m.rq(self.obj + 8) == (m.queue if self.split is None else self.alt))
        n = 5 if self.split is None or (old and self.split > 0) else self.split
        check(self.events == EXPECTED[:n], (self.split, self.events))
        check((self.location is not None) == (n < 5), self.location)
        q = m.queue + 24
        cap, base, start, length = (m.rq(q + 8 * i) for i in range(4))
        check(length == n and n <= cap, (cap, length))
        check(
            self.events
            == [self.decode(base + ((start + i) % cap) * 72) for i in range(length)]
        )
        want = [] if old else [("alloc", 7, 1, 0)]
        if old and n:
            want += ["take", ("alloc", 120, 8, BUSY)]
        for index, (tag, payload) in enumerate(self.events):
            if not old:
                want.append("take")
            if payload is not None and (old or index):
                want.append(("alloc", len(payload), 1, BUSY))
            want.append(("push", tag))
            if not old:
                want.append("release")
        if old and n:
            want.append("release")
        check(self.log == want, (self.log, want))
        print(self.split, "queued", n, "panic", self.location, "writes", self.writes)
        return self.location


def audit(path=None, old=False):
    print("previous" if old else "current" if path else "reference", path)
    sites = []
    for split in (None, 0, 1, 2, 3, 4):
        result = Watch(path, split).run(old)
        if result:
            sites.append(result)
        gc.collect()
    check(len({s[0] for s in sites}) == (1 if old else 5), sites)
    if not path:
        check(sites == [(i, 26) for i in (195, 197, 199, 201, 203)], sites)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument("--previous", type=Path, action="append", default=[])
    args = ap.parse_args()
    audit()
    for path in args.previous:
        audit(path, True)
    for path in args.player:
        audit(path)


if __name__ == "__main__":
    main()
