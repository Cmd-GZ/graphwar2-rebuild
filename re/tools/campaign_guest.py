"""Allocator, lifetime and engine hooks shared by the two Linux campaign probes."""

import struct

from linux_oracle import LinuxOracle
from linux_oracle import _require as check
from player_machine import CX, DI, DX, SI, Machine
from unicorn import UC_HOOK_CODE

BEFORE = "ae2dea60a796a2bec949a75ddbba39c4a1701f501b49efe9e72c3153b1df05f3"


def words(*values):
    return struct.pack(f"<{len(values)}Q", *values)


def values(u, *regs):
    return [u.reg_read(r) for r in regs]


class CampaignGuest:
    def __init__(self, path=None, *, previous=False):
        self.orig = path is None
        self.old = previous
        m = self.vm = LinuxOracle() if self.orig else Machine(path)
        self.blocks = {}
        self.gstrings = {}
        self.events = []
        self.text_ptr = 0
        self.tokens = 0
        self.missing = None
        if self.orig:
            for pc, fn in (
                (0x528060, self.alloc),
                (0x528070, self.dealloc),
                (0x528080, self.realloc),
                (0x5280A0, self.noop),
            ):
                m.hook(pc, fn)
        else:
            for name, fn in (
                ("alloc", self.alloc),
                ("realloc", self.realloc),
                ("dealloc", self.dealloc),
            ):
                self.hook(m.one("__rustc::__rust_" + name), fn)

    def engine_stub(self, offset, fn):
        m = self.vm
        ptr = m.alloc(16)
        m.wr(ptr, b"\xc3")
        m.wr(self.binding + offset, words(ptr))
        self.hook(ptr, fn)

    def hook(self, pc, fn):
        m = self.vm
        if self.orig:
            m.hook(pc, fn)
        else:
            if pc not in m.hooks:
                m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)
            m.hooks[pc] = fn

    def observe(self, pc, fn):
        if self.orig:
            self.vm.trace(pc, lambda u, _: fn(u))
        else:
            self.vm.uc.hook_add(UC_HOOK_CODE, lambda u, *_: fn(u), begin=pc, end=pc)

    def noop(self, _):
        return 0

    def event(self, tag, *args):
        self.events.append((tag, *args))

    def make(self, n, align):
        check(0 < n < 0x20000 and align in (1, 2, 4, 8, 16), (n, align))
        p = self.vm.alloc(n, align)
        self.blocks[p] = (n, align)
        return p

    def alloc(self, u):
        n, a = values(u, DI, SI)
        self.event("alloc", n, a)
        return self.make(n, a)

    def release(self, p, n, a):
        check(self.blocks.pop(p) == (n, a), (p, n, a))

    def dealloc(self, u):
        p, n, a = values(u, DI, SI, DX)
        self.release(p, n, a)
        if p == self.text_ptr:
            self.event("drop_text")
            self.text_ptr = 0
        else:
            self.event("free", n, a)

    def realloc(self, u):
        p, n, a, k = values(u, DI, SI, DX, CX)
        self.event("realloc", n, a, k)
        q = self.make(k, a)
        self.vm.wr(q, self.vm.rd(p, min(n, k)))
        self.release(p, n, a)
        return q

    def token(self, name, value):
        self.tokens += 1
        self.gstrings[self.tokens] = (name, value)
        return self.tokens

    def plain(self, u, p=DI, n=SI):
        check(u.reg_read(n) < 0x20000, ("invalid str ABI", u.reg_read(n)))
        return self.vm.rd(u.reg_read(p), u.reg_read(n)).decode()

    def new_gstring(self, u):
        text = self.plain(u)
        return self.token("arg", text)

    def drop_string(self, u):
        name, _ = self.gstrings.pop(self.vm.rq(u.reg_read(DI)))
        if name == "read":
            self.event("drop_gstring")
