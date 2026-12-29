"""Check three 2.0.60 root media prefixes and permission callbacks offline.

All copies have no screen, panel or live client. Stop before the directory
call, event processing or release of the permission string. Model both clocks,
time addition and text conversion/formatting. Keep the logger count, borrows,
deadline, writer tests and simultaneous screenshot/clip arbitration live.
"""

import argparse
from collections import Counter
from itertools import product
from struct import pack
from typing import NamedTuple

import unicorn as u
from unicorn import arm64_const as arm, x86_const as x86

from android_entity_sites import REF, Static, eq
from macos_symbols import Mach, slices
from root_media_sites import instructions

ROOT, LOG, VEC, BACKEND, STACK = 0x1010000, 0x1020000, 0x1021000, 0x1030000, 0x1050000
U64 = 2**64 - 1
DELAY = (None, 0, 1, 2, 2**32 - 1)
REQUEST = ("idle", "pending", "denied", "granted")


class Layout(NamedTuple):
    end: int
    callback_end: int
    now_calls: tuple
    duration: int
    png: int
    directory: tuple  # PNG, summary, clip
    empty: int
    reset: tuple  # from instruction after each Option drop to after the store


LAYOUT = {
    "android": Layout(
        0x39D818,
        0x3AB024,
        (0x39D008, 0x39D09C),
        0x39D014,
        0x39CAC0,
        (0x39CADC, 0x39E650, 0x39DC8C),
        1 << 63,
        ((0x39E3EC, 0x39E3F8), (0x39F004, 0x39F010)),
    ),
    "arm64": Layout(
        0x16FA14,
        0x164EDC,
        (0x16F0C4, 0x16F124),
        0x16F0D8,
        0x16EB68,
        (0x16EB84, 0x16F560, 0x16F984),
        U64,
        ((0x170548, 0x170550), (0x171144, 0x17114C)),
    ),
    "x86_64": Layout(
        0x12E80E,
        0x120D6E,
        (0x12DE57, 0x12DED0),
        0x12DE6F,
        0x12D798,
        (0x12D7B9, 0x12F06D, 0x12EC90),
        U64,
        ((0x12F5E5, 0x12F5F0), (0x1306AC, 0x1306B7)),
    ),
}


def sources():
    so = Static(REF, True)
    lengths = {a: n for a, n, _ in so.text}
    yield "android", so.names, lambda p: so.rd(p, lengths[p]), so.rd
    for tag, data in slices().items():
        im = Mach(tag, data, extra_crates=(b"godot_core", b"godot_cell", b"core"))
        yield (
            tag,
            {a: n for n, aa in im.names.items() for a in aa},
            im.span,
            lambda p, n: data[p : p + n],
        )


def one(names, suffix):
    (address,) = [a for a, n in names.items() if "GraphwarRootNode" in n and n.endswith("::" + suffix)]
    return address


def semantic(delay, summary, writer, pending, ending):
    seq = []
    # A missing PlayScreen still consumes the request and sets a deadline.
    if not summary and delay is not None:
        if delay:
            delay -= 1
        else:
            seq.append("wait")
            if not pending:
                seq.append("png")
                delay = None
    if delay is not None:
        seq.append("writer")
        if writer:
            if delay:
                delay -= 1
            else:
                seq.append("wait")
                if not pending:
                    seq.append("summary")
                    if ending:
                        return delay, seq, "summary"
                    delay = 1
    if not summary:
        seq.append("writer")
        if writer:
            seq.append("clip")
            if ending:
                return delay, seq, "clip"
    return delay, seq, "end"


class Guest:
    def __init__(self, tag, names, read):
        self.tag = tag
        self.m = LAYOUT[tag]
        self.arm = tag != "x86_64"
        if self.arm:
            self.vm = u.Uc(u.UC_ARCH_ARM64, u.UC_MODE_ARM)
            if tag == "arm64":
                self.vm.ctl_set_cpu_model(arm.UC_CPU_ARM64_MAX)
            self.pc, self.sp, self.base = arm.UC_ARM64_REG_PC, arm.UC_ARM64_REG_SP, arm.UC_ARM64_REG_X19
            self.argument = (
                arm.UC_ARM64_REG_X0,
                arm.UC_ARM64_REG_X1,
                arm.UC_ARM64_REG_X2,
                arm.UC_ARM64_REG_X3,
            )
            self.result = self.argument[:2]
            self.sret = arm.UC_ARM64_REG_X8
        else:
            self.vm = u.Uc(u.UC_ARCH_X86, u.UC_MODE_64)
            self.pc, self.sp, self.base = x86.UC_X86_REG_RIP, x86.UC_X86_REG_RSP, x86.UC_X86_REG_RBX
            self.argument = (
                x86.UC_X86_REG_RDI,
                x86.UC_X86_REG_RSI,
                x86.UC_X86_REG_RDX,
                x86.UC_X86_REG_RCX,
            )
            self.result = (x86.UC_X86_REG_RAX, x86.UC_X86_REG_RDX)
            self.sret = x86.UC_X86_REG_RDI
        self.vm.mem_map(0x1000, 0x900000)
        self.vm.mem_map(0x1000000, 0x60000)
        self.frame = one(names, "process")
        self.callback = one(names, "request_permissions_result")
        self.calls = {}
        for entry in (self.frame, self.callback):
            body = read(entry)
            self.vm.mem_write(entry, body)
            code = instructions(self.arm, body, entry)
            self.calls.update({i.address: i for i in code if i.mnemonic in ("call", "bl", "blr")})
            if entry == self.callback:
                self.fmt = [
                    i.address
                    for i in code
                    if i.mnemonic in ("call", "bl") and i.address < self.m.callback_end
                ][:4]
        for p in self.m.directory:
            eq(self.calls[p].operands[0].imm, one(names, "get_media_storage_path"), "directory")
        for start, _ in self.m.reset:
            (prev,) = [i for i in self.calls.values() if i.address + i.size == start]
            eq(
                "Option<graphwarrust::graphwar_video_writer::GraphwarVideoWriter>"
                in names[prev.operands[0].imm],
                True,
                "writer drop",
            )
        self.vm.hook_add(u.UC_HOOK_CODE, self.visit)
        self.vm.hook_add(
            u.UC_HOOK_MEM_READ | u.UC_HOOK_MEM_WRITE, self.memory, begin=ROOT, end=VEC + 0x100
        )
        self.off = 10**9 if tag == "android" else 2**32 - 1
        self.snapshot = self.vm.context_save()

    def read(self, p, n=8):
        return int.from_bytes(self.vm.mem_read(p, n), "little")

    def word(self, p, v, n=8):
        self.vm.mem_write(p, v.to_bytes(n, "little"))

    def initialize(self, delay=0, summary=False, writer=True, pending=False, ending=False):
        self.vm.mem_write(ROOT, bytes(0x23000))
        self.word(ROOT + 0xC8, 0 if writer else self.m.empty)
        self.word(ROOT + 0x15C8, 0 if delay is None else 1 + (delay << 32))
        self.word(ROOT + 0x15D8, self.off, 4)
        self.word(ROOT + 0x16B0, LOG)
        self.word(ROOT + 0x1668, BACKEND)
        self.word(ROOT + 0x16FC, 0 if ending else 3, 4)
        self.word(ROOT + 0x1702, int(summary), 1)
        self.word(ROOT + 0x1703, int(pending), 1)
        self.vm.mem_write(LOG, pack("<6Q", 5, 3, 0, 8, VEC, 0))

    def visit(self, vm, p, size, _):
        if p in self.stops:
            vm.emu_stop()
            return
        if p not in self.calls:
            return
        if p in self.m.now_calls:
            vm.reg_write(self.result[0], 11)
            vm.reg_write(self.result[1], 7)
        elif p == self.m.duration:
            eq(tuple(vm.reg_read(z) for z in self.argument), (11, 7, 3, 0), "deadline")
            vm.reg_write(self.result[0], 14)
            vm.reg_write(self.result[1], 7)
        elif p in self.fmt:
            pos = self.fmt.index(p)
            self.stages.append(pos)
            if pos in (1, 3):
                if pos == 3:
                    ptr = vm.reg_read(self.argument[1 if self.arm else 2])
                    eq(self.read(self.read(ptr + 16), 1), int(self.granted), "granted passed to fmt")
                vm.mem_write(vm.reg_read(self.sret), pack("<3Q", 0, 1, 0))
            if pos == 2:
                vm.reg_write(self.result[0], 0)
        else:
            raise ValueError(f"{self.tag}: unexpected call {p:#x}")
        vm.reg_write(self.pc, p + size)

    def memory(self, vm, access, p, size, v, _):
        if access == u.UC_MEM_READ:
            if p in (ROOT + 0xC8, ROOT + 0x1703, ROOT + 0x16B0):
                token, n = {0xC8: ("writer", 8), 0x1703: ("wait", 1), 0x16B0: ("logger", 8)}[p - ROOT]
                eq(size, n, "length " + token)
                self.seq.append(token)
            if p == ROOT + 0x1650:
                self.seq.append(
                    "png"
                    if vm.reg_read(self.pc) < self.m.now_calls[0]
                    else "clip"
                    if vm.reg_read(self.pc) >= self.clip
                    else "summary"
                )
        elif p in (LOG, LOG + 16, LOG + 40, ROOT + 0x1703, ROOT + 0xC8):
            self.seq.append(
                (
                    {
                        LOG: "strong",
                        LOG + 16: "borrow",
                        LOG + 40: "log",
                        ROOT + 0x1703: "waiting",
                        ROOT + 0xC8: "reset",
                    }[p],
                    size,
                    v & U64,
                )
            )

    def run(self, entry, stops, granted=False):
        vm = self.vm
        vm.context_restore(self.snapshot)
        self.stops, self.granted, self.seq, self.stages = stops, granted, [], []
        self.clip = {"android": 0x39D48C, "arm64": 0x16F5E0, "x86_64": 0x12E39D}[self.tag]
        vm.mem_write(STACK - 0x2000, bytes(0x2000))
        vm.reg_write(self.sp, STACK - 0x1000)
        vm.reg_write(self.argument[0], ROOT)
        vm.reg_write(self.argument[1], 0xABBA)
        vm.reg_write(self.argument[2], int(granted))
        if entry != self.frame and entry != self.callback:
            vm.reg_write(self.base, ROOT)
            if not self.arm:
                vm.reg_write(x86.UC_X86_REG_RBP, STACK - 0x800)
        try:
            vm.emu_start(entry, 0, count=750)
        except u.UcError as ex:
            raise RuntimeError(f"{self.tag} stopped at {vm.reg_read(self.pc):#x}") from ex
        stop = vm.reg_read(self.pc)
        eq(stop in stops, True, f"{self.tag} stop {stop:#x}")
        return stop

    def check(self):
        clone = ["logger", ("strong", 8, 6), "logger"]
        for begin, stop in self.m.reset:
            self.initialize()
            self.run(begin, [stop])
            eq(self.seq, [("reset", 8, self.m.empty)], "drop resets writer")
        self.initialize()
        self.run(self.m.png, [self.m.directory[0]])
        eq(self.seq, clone, "PNG logger")
        eq(self.vm.reg_read(self.argument[1]), LOG, "PNG arg")
        tally = Counter()
        for d, s, w, r, e in product(DELAY, (False, True), (False, True), REQUEST, (False, True)):
            key = (self.tag, d, s, w, r, e)
            self.initialize(d, s, w, r != "idle", e)
            if r in ("granted", "denied"):
                self.run(self.callback, [self.m.callback_end], r == "granted")
                eq(self.stages, [0, 1, 2, 3], "fmt")
                eq(
                    self.seq,
                    ["logger", ("borrow", 8, U64), ("log", 8, 1), ("borrow", 8, 0), ("waiting", 1, 0)],
                    key,
                )
                eq(self.read(LOG + 16), 0, "returned logger")
                eq(self.read(LOG + 40), 1, "Vec length")
                tally[r] += 1
            expect, seq, stop = semantic(d, s, w, r == "pending", e)
            choices = dict(zip((self.m.end, *self.m.directory[1:]), ("end", "summary", "clip")))
            got = choices[self.run(self.frame, choices)]
            eq(got, stop, key)
            eq(self.seq, seq + ([] if stop == "end" else clone), key)
            if stop != "end":
                eq(self.vm.reg_read(self.argument[1]), LOG, "video arg")
                eq(self.read(LOG), 6, "strong count")
            eq(self.read(BACKEND + 16), 0, "returned backend")
            eq(self.read(ROOT + 0x1703, 1), int(r == "pending"), "waiting")
            eq(self.read(ROOT + 0x15D8, 4), 7 if "png" in seq else self.off, "deadline flag")
            eq(self.read(ROOT + 0x15C8, 4), int(expect is not None), "countdown active")
            if expect is not None:
                eq(self.read(ROOT + 0x15CC, 4), expect, "countdown")
            tally.update(
                {
                    "frames": 1,
                    "writer": seq.count("writer"),
                    "wait": seq.count("wait"),
                    "png": seq.count("png"),
                    "dual": int("summary" in seq and "clip" in seq),
                    "stop-" + stop: 1,
                }
            )
        eq(
            tally,
            Counter(
                {
                    "frames": 160,
                    "writer": 193,
                    "wait": 34,
                    "png": 12,
                    "dual": 3,
                    "stop-end": 137,
                    "stop-summary": 6,
                    "stop-clip": 17,
                    "granted": 40,
                    "denied": 40,
                }
            ),
            "complete matrix",
        )
        return tally


def negative(guest):
    # Negative control 1: the other platform's representation must take
    # the opposite branch from the real absent writer. No payload is read.
    guest.initialize(delay=0, summary=True, writer=False)
    guest.word(ROOT + 0xC8, U64 if guest.tag == "android" else (1 << 63))
    guest.run(guest.frame, [guest.m.end])
    eq(guest.seq, ["writer", "wait", "summary"], "foreign sentinel is not None")
    # Controls 2..4 deliberately corrupt observations. This exercises the
    # comparator, without modifying a byte of any supplied image.
    normal = guest.run
    for event in ("writer", "logger", ("waiting", 1, 0)):

        def corrupted(*args, event=event):
            stop = normal(*args)
            if event in guest.seq:
                guest.seq.remove(event)
            return stop

        guest.run = corrupted
        try:
            guest.check()
        except ValueError as ex:
            prefix = {
                "logger": "PNG logger",
                "writer": str((guest.tag, None, False, False, "idle", False)),
                ("waiting", 1, 0): str((guest.tag, None, False, False, "denied", False)),
            }[event]
            if not str(ex).startswith(prefix + ": got "):
                raise
        else:
            raise ValueError(f"accepted missing {event}")
        finally:
            guest.run = normal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Disable optimization")
    rows = {}
    for tag, names, read, _ in sources():
        guest = Guest(tag, names, read)
        rows[tag] = guest.check()
        print(tag, dict(rows[tag]))
        if args.negative:
            negative(guest)
            print(tag, "foreign sentinel followed writer-present branch, 3 corrupt traces rejected")
    eq(set(rows), set(LAYOUT), "three originals")
    eq(rows["android"], rows["arm64"], "ARM")
    eq(rows["x86_64"], rows["arm64"], "macOS")


if __name__ == "__main__":
    main()
