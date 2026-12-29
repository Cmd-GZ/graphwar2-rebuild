#!/usr/bin/env python3
"""Force the public wrappers to reenter the same root inside the original button call.

A bounded guest counterfactual, not a Godot callback schedule. Keep the single
GdCell, root, Rc and guest stack; restore only CPU state at the guard decision.
"""

import argparse
from functools import partial
from struct import pack

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86
from level_backend_chain import LOADS, run, MASK, eq
from level_frame_loan import Frame, GATES, verify_bindings
from level_key_sites import SITES
from plane_state_oracle import GodotCalls


class SameCell(Frame):
    def __init__(self, m, a, root, rc, command, *, negative):
        self.outer = None
        self.resuming = None
        super().__init__(m, a, root, rc, command, negative=negative)
        self.regs = (*self.arg, arm.UC_ARM64_REG_X3 if a else x86.UC_X86_REG_RCX)
        self.sp = arm.UC_ARM64_REG_SP if a else x86.UC_X86_REG_RSP
        self.extra = m.alloc(64)
        m.wr(self.extra, pack("<QQQQ", self.extra + 16, self.extra + 24, 1, 1))
        self.gates = [(name, *cases[a]) for name, *cases in GATES]
        loads = LOADS[a]
        calls = SITES["android"][2] if a else (0x3B2B5C, 0x3B2B84, 0x3B2BBA)
        released = 0x3AA0FC if a else 0x3B2BC4
        self.points = [item for pair in zip(loads, calls) for item in pair] + [released]

        def tap(pc, fn):
            m.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)

        for pc in self.points:
            tap(pc, self.enter)
        for _, entry, dispatch, ok, denied in self.gates:
            tap(entry, self.record)
            tap(dispatch, self.record)
            for pc in {ok, denied}:
                tap(pc, self.verdict)
        tap(self.sites["get"], self.record)
        self.engine = z = GodotCalls(m)

        def argument():
            eq(z.arg(0), self.extra + 16)
            self.seen.append("GString")
            return 1

        def string():
            eq(z.arg(0 if a else 1), 1)
            m.wr(z.out(), pack("<QQQQ", 2, 0, 1, 0))
            self.seen.append("String")

        def gd():
            eq(z.arg(0 if a else 1), self.inst)
            m.wr(z.out(), bytes(24))
            self.seen.append("Gd")

        z.hook(0x89D710, 0x7C666C, argument)
        z.hook(0x8BC9A0, 0x7CD4A8, string)
        z.hook(0x40CB80, 0x387E30, gd)

    def process(self):
        self.steps = []
        self.results = []
        self.denials = 0
        self.logs = 0
        super().process()
        eq(self.steps, self.points)
        eq((self.outer, self.resuming), (None, None))
        eq((self.denials, self.logs), (49, 7))

        def validate(rows):
            need = [
                (
                    pc,
                    entry,
                    denied,
                    self.cell if name != "log" else None,
                    MASK if index % 2 else 0,
                )
                for index, pc in enumerate(self.points)
                for name, entry, dispatch, ok, denied in self.gates
            ]
            eq(rows, need)

        validate(self.results)
        if self.negative:
            p, entry, ref, cell, borrow = self.results[0]
            # Replay forged records, without touching emulated state.
            for mutated in (
                self.results[1:],
                [(p, entry, self.gates[0][3], cell, borrow), *self.results[1:]],
                [(p, entry, ref, self.cell + 8, borrow), *self.results[1:]],
                [(p, entry, ref, cell, MASK), *self.results[1:]],
            ):
                try:
                    validate(mutated)
                except AssertionError:
                    continue
                raise AssertionError("accepted altered gate observations")
        print(
            "same-cell",
            "Android" if self.arm else "Linux",
            "sites",
            *map(hex, self.steps),
            "blocked",
            self.denials,
            "log-TLS",
            self.logs,
            "rejected",
            4 if self.negative else 0,
        )

    def visit(self, u, pc, size, name):
        if self.outer is None:
            super().visit(u, pc, size, name)

    def enter(self, u, pc, *_):
        if self.resuming is not None:
            eq(self.resuming, pc)
            self.resuming = None
            return
        eq(self.outer, None)
        eq(self.points[len(self.steps)], pc)
        self.where = pc
        self.backend = MASK if len(self.steps) % 2 else 0
        self.steps.append(pc)
        self.state()
        self.outer = u.context_save()
        self.depth = (u.reg_read(self.sp) - 0x1000) & -16
        self.which = 0
        self.launch(u)

    def state(self):
        m = self.m
        eq(m.rq(self.inst), self.cell)
        eq(m.rq(self.cell + 8), self.root)
        eq(m.rd(self.cell + 16, 32), pack("<4Q", 0, 1, 0, 0))
        eq(m.rq(self.root + 0x1668), self.rc)
        eq(m.rq(self.rc + 16), self.backend)
        eq(len(self.writes), 1)

    def launch(self, u):
        name, entry, _, _, _ = self.gates[self.which]
        self.seen = []
        self.actual_cell = None
        method_args = (
            self.extra if name in ("log", "request_permissions_result") else self.argv
        )
        args = (
            (self.inst, self.argv, 0)
            if name in ("process", "ready")
            else (0, self.inst, method_args, 0)
        )
        for reg, val in zip(self.regs, args):
            u.reg_write(reg, val)
        # Stop at the guard outcome before invoking any reentered method body.
        if self.arm:
            u.reg_write(self.sp, self.depth)
            u.reg_write(arm.UC_ARM64_REG_X30, self.where)
        else:
            self.m.wq(self.depth - 8, self.where)
            u.reg_write(self.sp, self.depth - 8)
        u.reg_write(self.pc, entry)

    def record(self, u, pc, *_):
        if self.outer is None:
            return
        name, entry, dispatch, _, _ = self.gates[self.which]
        self.seen.append(pc)
        if pc == dispatch:
            ctx = self.engine.arg(0)
            for off, txt in ((8, "GraphwarRootNode"), (24, name)):
                eq(self.m.rq(ctx + off + 8), len(txt))
                eq(self.m.rd(self.m.rq(ctx + off), len(txt)), txt.encode())
        if pc == self.sites["get"]:
            self.actual_cell = self.engine.arg(0 if self.arm else 1)
            eq(self.actual_cell, self.cell)

    def verdict(self, u, pc, *_):
        if self.outer is None:
            return
        name, entry, dispatch, ok, denied = self.gates[self.which]
        if name == "log":
            eq(self.seen, [entry, dispatch, "GString", "String", "Gd"])
            eq(self.engine.arg(0), 0x855448 if self.arm else 0x955D98)
            self.logs += 1
        else:
            extra = ["GString"] if name == "request_permissions_result" else []
            eq(self.seen, [entry, dispatch, *extra, self.sites["get"]])
            eq(pc != ok, True)
            self.denials += 1
        eq(pc, denied)
        self.state()
        self.results.append(
            (self.where, entry, pc, self.actual_cell, self.m.rq(self.rc + 16))
        )
        u.context_restore(self.outer)
        self.which += 1
        if self.which < len(self.gates):
            self.launch(u)
        else:
            self.outer = None
            self.resuming = self.where
            u.reg_write(self.pc, self.where)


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
                frame_type=partial(SameCell, negative=args.negative),
            )
