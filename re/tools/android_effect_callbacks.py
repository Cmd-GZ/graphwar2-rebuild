#!/usr/bin/env python3
"""Replay Android EffectDrawer callback registration tails and two invocations each.

Supply the unboxed handle, RTTI and Godot instance lookup. Execute real
closure, bind_mut and cell borrow paths. Use a pending vector with room for
two IDs and a drawer without a cached tick manager. No device or assets.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as arm

from android_grid import REF, ORIGINAL, eq, pack, symbols
from crossarch_emu import A64, STACK, STACK_SZ, TRAP
from gdext_layout import player_layout

SP = STACK + STACK_SZ - 0x1000
OBJECT = (0xC001, 0xC002)
LIB = 0x713
EVENTS = (b"effect_info_event", b"tick_event")
LR = arm.UC_ARM64_REG_X30


class Probe(A64):
    def __init__(self, path=None, previous=False):
        super().__init__(path or REF)
        self.previous = previous
        self.reference = path is None
        digest = sha256(self.data).hexdigest()
        if path is None:
            eq(digest, ORIGINAL)
            binding, live, got = 0x8B4D20, 0x14F0, 0x8AED10
        else:
            layout = player_layout(self.data, arch="aarch64")
            binding, live, got = layout.binding, layout.live, layout.got
        eq(self.rq(got), binding)
        eq(".note.android.ident" in self.secmap, True)
        text = symbols(self)
        names = {a: s for a, _, s in text}
        eq(names[binding].endswith("::storage::BINDING"), True)

        def site(token, end, ref):
            if path is None:
                eq(token in names[ref] and names[ref].endswith(end), True)
                return ref
            (pc,) = {p for p, _, s in text if token in s and s.endswith(end)}
            return pc

        self.names = names
        self.bind = site("EffectDrawer" if path else "RawGd", "::bind_mut", 0x386818)
        self.rtti = site("EffectDrawer" if path else "RawGd", "::check_rtti", 0x382BA4)
        self.thread = site("BindingStorage", "::ensure_main_thread", 0x7F0EBC)
        self.wr(binding + live, b"\x01")
        self.wr(binding + 0x1260, pack(LIB))
        self.wr(binding + 0x428, pack(TRAP))
        self.backend = self.alloc(64)
        self.cell, self.scene, self.ids = self.alloc(48), self.alloc(120), self.alloc(8)
        self.storage = self.alloc(8)
        self.wr(self.storage, pack(self.cell))
        self.uc.hook_add(UC_HOOK_CODE, self.step)
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.store)
        self.active = False
        ((ready, size),) = [
            (a, n) for a, n, s in text if "::EffectDrawer as " in s and s.endswith("IControl>::ready")
        ]
        ops = Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(self.rd(ready, size), ready)
        calls = {p: int(arg[1:], 0) for p, _, op, arg in ops if op == "bl"}
        alloc = site("__rustc::", "::__rust_alloc", 0x4D93F0)
        subscribe = site("GraphwarBackend", "::subscribe_to_event", 0x406E80)
        first, second = (p for p, dest in calls.items() if dest == subscribe)
        if path is None:
            eq((ready, first, second), (0x43D294, 0x43D528, 0x43D5B8))
        self.entries = []
        print(digest, f"ready={ready:#x} rtti={self.rtti:#x} bind={self.bind:#x}")
        for i, end in enumerate((first, second)):
            start = end - 0x34
            eq(calls[start], alloc)
            self.setup()
            handle = self.alloc(24)
            # The backend Rc lives in x21 or x23, independent of the capture location.
            backend = int.from_bytes(self.rd(end - 8, 4), "little")
            reg = (backend >> 5) & 31
            eq(backend & ~(31 << 5), 0x91006000)
            eq(reg in (21, 23), True)
            self.put(reg, self.backend)
            self.uc.reg_write(arm.UC_ARM64_REG_X29, SP + 0xA0)
            self.wr(SP + (0x30, 0x80)[i], pack(*OBJECT, 0))
            self.execute(start - 8, start)
            eq((self.get(0), self.get(1)), (24, 8))
            self.put(0, handle)
            self.execute(start + 4, end)
            eq((self.get(0), self.get(2), self.get(3)), (self.backend + 24, len(EVENTS[i]), handle))
            eq(self.rd(self.get(1), self.get(2)), EVENTS[i])
            eq(self.rd(handle, 24), pack(*OBJECT, 0))
            vt = self.get(4)
            eq(self.rd(vt + 8, 16), pack(24, 8))
            fn = self.rq(vt + 32)
            eq(names[fn].startswith(names[ready] + "::{"), True)
            if path is None:
                eq((vt, fn), ((0x853D68, 0x43D748), (0x853D90, 0x43D930))[i])
            self.entries.append((fn, handle))
            print(f"{EVENTS[i].decode()} {end:#x} vtable={vt:#x} closure={fn:#x}")
        eq(len(set(f for f, _ in self.entries)), 2)

    def setup(self):
        self.wr(SP - 0x800, bytes(0x1000))
        for i in range(29):
            self.put(i, 0)
        self.uc.reg_write(arm.UC_ARM64_REG_SP, SP)
        self.uc.reg_write(LR, TRAP + 16)

    def execute(self, start, end):
        self.uc.emu_start(start, end, count=700)
        eq(self.uc.reg_read(arm.UC_ARM64_REG_PC), end)
        eq(self.uc.reg_read(arm.UC_ARM64_REG_SP), SP)

    def put(self, i, value):
        self.uc.reg_write(arm.UC_ARM64_REG_X0 + i, value)

    def get(self, i):
        return self.uc.reg_read(arm.UC_ARM64_REG_X0 + i)

    def step(self, uc, pc, *_):
        if not self.active:
            return
        if pc == self.bind:
            self.borrowed = self.get(0)
            if self.reference:
                eq(uc.reg_read(LR) - 4, (0x43D7A8, 0x43D998)[self.index])
            eq(self.borrowed == self.handle, self.previous)
            if not self.previous:
                sp = uc.reg_read(arm.UC_ARM64_REG_SP)
                eq(sp <= self.borrowed <= SP - 24, True)
            eq(self.rd(self.borrowed, 24), self.before)
            self.trace.append("bind")
            return
        if pc == self.rtti:
            name = b"bind_mut" if self.borrowed else b"clone"
            if self.reference:
                eq(uc.reg_read(LR) - 4, 0x386840 if self.borrowed else (0x43D780, 0x43D970)[self.index])
            eq(self.get(0), self.borrowed or self.handle)
            eq(self.get(2), len(name))
            eq(self.rd(self.get(1), self.get(2)), name)
            self.trace.append(name.decode())
        elif pc == self.thread:
            self.trace.append("thread")
        elif pc == TRAP:
            eq((self.get(0), self.get(1)), (OBJECT[0], LIB))
            for i, name in enumerate(("create", "free", "reference")):
                cb = self.rq(self.get(2) + i * 8)
                eq(self.names[cb], "godot_core::storage::instance_storage::" + name + "_callback")
            self.put(0, self.storage)
            self.trace.append("lookup")
        else:
            return
        uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(LR))

    def store(self, uc, access, p, n, v, _):
        if self.active and self.borrowed and p == self.borrowed + 16:
            eq((n, v), (8, self.storage))
            self.trace.append("cache")
            self.writer = uc.reg_read(arm.UC_ARM64_REG_PC)

    def check(self):
        self.wr(self.scene, pack(2, self.ids, 0) + bytes(96))
        idle = pack(0, self.scene, 0, 0, 0, 0)
        self.wr(self.cell, idle)
        for i, (fn, handle) in enumerate(self.entries):
            self.index = i
            self.handle = handle
            event = self.alloc(72)
            for j in range(2):
                self.setup()
                self.trace = []
                self.borrowed = self.writer = None
                self.before = pack(*OBJECT, self.storage if self.previous and j else 0)
                eq(self.rd(handle, 24), self.before)
                self.wr(event, pack((1 << 63) + (0 if i else 44), 0, 0, 31 + j) + bytes(40))
                self.put(0, handle)
                self.put(1, event)
                self.active = True
                self.execute(fn, TRAP + 16)
                self.active = False
                trace = [] if self.previous else ["clone"]
                trace.extend(["bind", "bind_mut"])
                if not self.previous or not j:
                    trace.extend(["thread", "thread", "lookup", "cache"])
                eq(self.trace, trace)
                if self.reference:
                    eq(self.writer, 0x3868C8)
                eq(self.rd(handle, 24), pack(*OBJECT, self.storage if self.previous else 0))
                eq(self.rd(self.cell, 48), idle)
                count = 2 if i else j + 1
                eq(self.rq(self.scene + 16), count)
                eq(self.rd(self.ids, count * 4), struct.pack("<II", 31, 32)[: count * 4])
                location = "capture" if self.previous else "stack"
                print(i, j, location, hex(self.writer or 0), *trace)


def negatives():
    # Mutate only mapped bytes. A failure at an unrelated check does not count.
    trace = ["clone", "bind", "bind_mut", "thread", "thread", "lookup", "cache"]
    nop = 0xD503201F
    for pc, old, new, mismatch in (
        (0x43D778, 0x528000A2, 0x52800082, (4, 5)),
        (0x43D788, 0xA900DBF5, 0xA900D7F5, (pack(OBJECT[0], OBJECT[0], 0), pack(*OBJECT, 0))),
        (0x43D990, 0x910003E0, 0xAA1303E0, (True, False)),
        (0x43D970, 0x97FD148D, nop, (trace[1:], trace)),
        (0x3868C8, 0xF9000A80, nop, (trace[:-1], trace)),
    ):
        vm = Probe()
        eq(vm.rd(pc, 4), struct.pack("<I", old))
        vm.wr(pc, struct.pack("<I", new))
        try:
            vm.check()
        except AssertionError as error:
            eq(error.args, (mismatch,))
            print(f"rejected {pc:#x}")
        else:
            raise AssertionError(f"accepted {pc:#x}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    Probe().check()
    for f in args.player:
        Probe(f).check()
    for f in args.previous:
        Probe(f, True).check()
    if args.negative:
        negatives()


if __name__ == "__main__":
    main()
