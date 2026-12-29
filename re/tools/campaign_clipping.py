"""Linux receiver probes for the overlapping level_2 shots in campaign_crater."""

import json
from math import inf, nextafter
from struct import pack, unpack

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_EFLAGS as FLAGS,
    UC_X86_REG_RAX as AX,
    UC_X86_REG_RBX as BX,
    UC_X86_REG_RCX as CX,
    UC_X86_REG_XMM0 as XMM0,
    UC_X86_REG_XMM1 as XMM1,
    UC_X86_REG_XMM2 as XMM2,
)

from campaign_dispatch import callsite
from player_machine import DI, SI, DX, SP


def uncut(m, path):
    """Collect full binary64 point vectors, independent of the stack slot."""
    if path:
        receiver = m.pick("::GraphwarRemoteEventHandler>::handle_server_remote_event")
        sampler = m.pick("::GraphwarShotCalculator>::calculate_function")
        before, after = callsite(m, receiver, sampler)
    else:
        before, after = 0x3E2D35, 0x3E2D3B
        assert m.rq(0x9BAC98) == 0x3C2530

    pending, out = [], []

    def enter(u, *_):
        assert not pending
        pending.append((u.reg_read(SP), u.reg_read(DI)))

    def returned(u, *_):
        sp, slot = pending.pop()
        assert sp == u.reg_read(SP)
        cap, data, size = unpack("<QQQ", m.rd(slot, 24))
        assert 0 < size <= cap < 1 << 20 and data and not data % 8
        out.append(m.rd(data, 16 * size))

    for pc, observe in ((before, enter), (after, returned)):
        m.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    return out


TX = 0xC00FF420C99B103C
RX = 0xC00FF420C99B103D
TARGET = 347
FP = (1 << 63) + 37


def d64(q):
    return unpack("<d", pack("<Q", q))[0]


def shift(q, moves):
    value = d64(q)
    for _ in range(abs(moves)):
        value = nextafter(value, inf if moves > 0 else -inf)
    return unpack("<Q", pack("<d", value))[0]


def low(u, reg):
    return u.reg_read(reg) & ((1 << 64) - 1)


class Watch:
    """Observe the input, both comparisons at the disputed point and the outgoing event."""

    def __init__(self, c, moves):
        self.m = c
        self.moves = moves
        self.bound = shift(RX, moves)
        self.start = self.vec = None
        self.t = 0
        self.trace = []
        self.stored = {}
        assert c.rq(0x9BAC80) == 0x3D3530 and c.rq(0x9BAC98) == 0x3C2530
        for pc, f in [
            (0x3E2BBC, self.decode),
            (0x3E2BC1, self.loaded),
            (0x3CAE50, self.retain),
            (0x3CAE89, self.check_high),
            (0x3CAE91, self.check_low),
            (0x3CAEEF, self.count),
            (0x4569B8, self.last),
            (0x4569E1, self.emit),
            (0x3D3530, self.add),
        ]:
            c.uc.hook_add(UC_HOOK_CODE, f, begin=pc, end=pc)
        c.uc.ctl_flush_tb()

    def decode(self, u, *_):
        if self.t != TARGET:
            return
        m, p = self.m, u.reg_read(BX)
        original = m.rd(p, 72)
        assert m.rq(p) == FP and m.u32(p + 32) == 92
        assert m.remote[-1] == original and m.rq(p + 24) == RX
        self.start = m.rq(p + 8)
        if self.moves:
            m.wr(p + 24, pack("<Q", self.bound))
        assert m.rd(p, 72) == original[:24] + pack("<Q", self.bound) + original[32:]
        self.trace.append("decode")

    def loaded(self, u, *_):
        if self.t == TARGET:
            assert low(u, XMM0) == self.bound
            self.trace.append("load")

    def retain(self, u, *_):
        if self.t != TARGET:
            return
        m = self.m
        assert m.rq(u.reg_read(SP)) == 0x3E44AF
        assert m.rq(u.reg_read(SI)) == self.start
        assert m.rq(u.reg_read(DX)) == self.bound
        self.vec = u.reg_read(DI)
        assert m.rq(self.vec + 16) == 4905
        self.trace.append("retain")

    def check_high(self, u, *_):
        if self.t == TARGET and u.reg_read(AX) == 1591:
            assert (low(u, XMM1), low(u, XMM2)) == (self.bound, TX)
            assert (u.reg_read(FLAGS) & 0x45) == (
                1 if self.moves <= 0 else 64 if self.moves == 1 else 0
            )
            self.trace.append("high")

    def check_low(self, u, *_):
        if self.t == TARGET and u.reg_read(AX) == 1591:
            assert (low(u, XMM0), low(u, XMM2)) == (self.start, TX)
            assert not (u.reg_read(FLAGS) & 0x45)
            self.trace.append("low")

    def count(self, u, *_):
        if self.t == TARGET:
            self.kept = self.m.rq(self.vec + 16)
            self.trace.append("count")

    def last(self, u, *_):
        if self.t == TARGET:
            assert u.reg_read(AX) == self.kept * 16
            self.last_xy = self.m.rd(u.reg_read(CX) + u.reg_read(AX) - 16, 16)
            self.trace.append("last")

    def add(self, u, *_):
        if self.t == TARGET and self.m.rq(u.reg_read(SP)) == 0x4569E7:
            assert self.m.rd(u.reg_read(SI) + 8, 24) == self.stored[TARGET]
            self.trace.append("add")

    def emit(self, u, *_):
        m, p = self.m, u.reg_read(SI)
        assert self.t not in self.stored and m.rq(p) == FP and m.u32(p + 32) == 92
        self.stored[self.t] = m.rd(p + 8, 24)
        if self.t == TARGET:
            self.trace.append("emit")

    def check(self, raw, clipped):
        assert self.trace == [
            "decode",
            "load",
            "retain",
            "high",
            "low",
            "count",
            "last",
            "emit",
            "add",
        ]
        assert self.last_xy == clipped[-16:]
        assert self.kept == len(clipped) // 16 == (1592 if self.moves > 0 else 1591)
        assert self.stored[TARGET] == clipped[:16] + clipped[-16:-8]
        assert len(raw) == 4905 * 16


def compare(natural, current, moves):
    for name in (
        "wire",
        "full",
        "room",
        "masks",
        "grids",
        "circles",
        "holes",
        "deaths",
    ):
        assert getattr(natural, name) == getattr(current, name), (name, moves)
    changed = moves > 0
    assert [
        i + 1
        for i, (a, b) in enumerate(zip(natural.vectors, current.vectors, strict=True))
        if a != b
    ] == ([3] if changed else [])
    delta = [
        (i, a, b)
        for i, (a, b) in enumerate(zip(natural.lines, current.lines, strict=True), 1)
        if a != b
    ]
    assert len(delta) == int(changed) and (natural.blob != current.blob) == changed
    if changed:
        [(idx, a, b)] = delta
        assert idx == 91 and json.loads(a)["tick"] == 347
        assert (
            a.replace(b'"end_x":-4.002953162235889', b'"end_x":-3.9942031622358893')
            == b
            and a != b
        )
        print("diff", moves, "row", idx, "only end_x")
