#!/usr/bin/env python3
"""Enqueue two real button commands while the original guest handles start_level.

Only reach the second and third button dispatches. Do not run the two extra
command bodies. No active engine, actual threads or sockets.
"""

from functools import partial
import argparse

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86
from level_backend_chain import LOADS, run, MASK, eq
from level_frame_loan import Frame, BUTTON, verify_bindings
from level_key_sites import SITES


def verdict(a, trace, writes, success):
    acquire, release = (0x7EA374, 0x7EA1F0) if a else (0x8CABD4, 0x8CAA3B)
    eq(writes, [(acquire, 24, 8, 1), (release, 24, 8, 0)])
    labels = (
        "send0 wrapper dispatch get loan process recv button:0 inject1 send1 server inject2 send2 "
        "local setup resume recv button:1 resume recv button:2 resume recv cut release done"
    ).split()
    if success:
        labels.insert(labels.index("setup") + 1, "level_1")
    expected = []
    for label in labels:
        root = (
            0 if label in ("send0", "wrapper", "dispatch", "get", "loan", "done") else 1
        )
        borrowed = (
            MASK
            if label in {"server", "local", "setup", "inject1", "send1", "level_1"}
            else 0
        )
        expected.append((label, root, borrowed))
    eq(trace, expected)


def controls(a, trace, writes, success):
    records = []

    def ix(name):
        return [v[0] for v in trace].index(name)

    for key in ("send1", "send2", "setup", "button:1", "button:2"):
        k = ix(key)
        records.append(trace[:k] + trace[k + 1 :])
    late = trace.copy()
    i, j = ix("button:1"), ix("button:2")
    late[i], late[j] = late[j], late[i]
    records.append(late)
    for corrupt in records:
        try:
            verdict(a, corrupt, writes, success)
        except AssertionError:
            continue
        raise AssertionError("damaged queue trace accepted")
    return len(records)


class Enqueue(Frame):
    def __init__(self, m, a, root, rc, command, *, negative):
        super().__init__(m, a, root, rc, command, negative=negative)
        self.sp = arm.UC_ARM64_REG_SP if a else x86.UC_X86_REG_RSP
        self.places = (SITES["android"][2][0] if a else 0x3B2B5C, LOADS[a][1])
        self.queued = (BUTTON, b"toggle_mute", BUTTON)
        self.q = m.alloc(32)
        m.wr(self.q, self.queued[1])
        self.nested = None
        for pc in self.places:
            m.uc.hook_add(UC_HOOK_CODE, self.enter, begin=pc, end=pc)

    def event(self, label):
        m = self.m
        eq(
            (m.rq(self.inst), m.rq(self.cell + 8), m.rq(self.root + 0x1668)),
            (self.cell, self.root, self.rc),
        )
        eq([m.rq(self.cell + off) for off in (16, 32, 40)], [0, 0, 0])
        self.log.append((label, m.rq(self.cell + 24), m.rq(self.rc + 16)))

    def sent(self, u, pc, *_):
        if self.active:
            eq(pc, 0x426798 if self.arm else 0x3F3890)
            off = 0 if self.arm else 1
            tx = u.reg_read(self.arg[off])
            arg = u.reg_read(self.arg[off + 1])
            data = self.m.rd(self.m.rq(arg + 8), self.m.rq(arg + 16))
            if tx == self.tx:
                eq(data, self.queued[self.seq])
                eq(self.m.rq(tx + 8), self.data)
                self.event(f"send{self.seq}")
            else:
                eq(data, b"level_1")
                eq(self.m.rq(tx + 8) != self.data, True)
                self.event("level_1")

    def visit(self, u, pc, size, name):
        if not self.active:
            return
        args = [u.reg_read(reg) for reg in self.arg]
        if name == "process":
            eq(args[0], self.root)
        if name == "recv":
            eq(args[0 if self.arm else 1], self.root + 0x90)
        if name == "button":
            eq(
                (args[0], self.m.rd(args[1], args[2])),
                (self.root, self.queued[self.received]),
            )
            self.event(f"button:{self.received}")
            self.received += 1
            if self.received > 1:
                # We have observed the queued payload. Skip this extra button only.
                if self.arm:
                    pc = u.reg_read(arm.UC_ARM64_REG_X30)
                else:
                    sp = u.reg_read(self.sp)
                    pc = self.m.rq(sp)
                    u.reg_write(self.sp, sp + 8)
                eq(pc, self.sites["resume"])
                u.reg_write(self.pc, pc)
            return
        self.event(name)
        if name == "cut":
            u.reg_write(self.pc, 0x39F158 if self.arm else 0x3A8A37)

    def enter(self, u, pc, *_):
        if self.nested is not None:
            eq(pc, self.places[self.seq - 1])
            u.context_restore(self.nested)
            self.nested = None
            return
        eq(pc, self.places[self.seq])
        self.seq += 1
        self.event(f"inject{self.seq}")
        self.nested = u.context_save()
        for reg, val in zip(
            self.arg,
            (
                self.tx,
                self.q if self.seq == 1 else self.command,
                len(self.queued[self.seq]),
            ),
        ):
            u.reg_write(reg, val)
        sp = (u.reg_read(self.sp) - 0x1000) & -16
        if self.arm:
            u.reg_write(self.sp, sp)
            u.reg_write(arm.UC_ARM64_REG_X30, pc)
        else:
            self.m.wq(sp - 8, pc)
            u.reg_write(self.sp, sp - 8)
        u.reg_write(self.pc, self.send)

    def process(self):
        self.seq = 0
        self.received = 0
        self.active = True
        self.log.clear()
        self.writes.clear()
        m = self.m
        args = (self.tx, self.command, len(BUTTON))
        if self.arm:
            m.call(self.send, args, max_steps=2000000)
            m.call(self.sites["wrapper"], (self.inst, self.argv, 0), max_steps=4000000)
        else:
            m.invoke_sparse(self.send, *args, stack=self.stack - 8)
            m.invoke_sparse(
                self.sites["wrapper"], self.inst, self.argv, 0, stack=self.stack - 8
            )
        self.active = False
        eq((self.seq, self.received, self.nested), (2, 3, None))
        success = bool(m.rq(self.rc + 24 + 0x1E0))
        verdict(self.arm, self.log, self.writes, success)
        rejected = (
            controls(self.arm, self.log, self.writes, success) if self.negative else 0
        )
        print(
            "queued",
            "Android" if self.arm else "Linux",
            *(x[0] for x in self.log),
            "rejected",
            rejected,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    verify_bindings()
    for a in (False, True):
        for retry in (False, True):
            run(
                a,
                retry,
                args.negative,
                frame_type=partial(Enqueue, negative=args.negative),
            )
