#!/usr/bin/env python3
"""Unpack a captured bot job at the real worker boundary in four 2.0.60 images.

The constructor, search, mailbox, allocator and final drops are stubs. Run the
original closure, worker, argument shuffles, send-result checks and vector
cleanup. Players compare only the closure-to-worker edge, not the search ABI.
No host threads, game traffic, snapshots, application files or sockets.
"""

import argparse
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, arm64_const as a, x86_const as x

from crossarch_emu import STACK, STACK_SZ
from linux_oracle import LinuxOracle, _require as check
from macos_machine import MachMachine, STACK as MAC_STACK
from macos_symbols import images
from macos_worker_check import AI, WORKER
from module_container_oracle import AndroidOracle
from player_machine import Machine, bot_thread, worker_entry

SENDER = "std::sync::mpmc::Sender<alloc::vec::Vec<graphwarrust::graphwar_function_evolutionator::FunctionResult>>"
JOB = WORKER.removesuffix("computer_function_thread") + "handle_turn_info_event::{closure#2}"
BACKTRACE = f"std::sys::backtrace::__rust_begin_short_backtrace::<{JOB}, ()>"
METHOD = "::GraphwarComputerPlayerManager>::computer_function_thread"
PREVIOUS = METHOD + "::<gw2_rebuild::graphwar_function_evolutionator::Words>"
PARAMS = (7, 101, 26, 40, 5, 15)
STOP = 0x10000000
MASK32 = 0xFFFFFFFF


@dataclass(frozen=True)
class Edge:
    thread: int
    worker: int
    new: int
    normal: int
    diff: int
    send: int
    free: int
    drop_ai: int
    drop_tx: int


ELF = {
    "linux": Edge(0x438780, 0x47A300, 0x51EB90, 0x51B440, 0x51D080, 0x3F27D0, 0x528070, 0x47D9F0, 0x402C20),
    "android": Edge(0x48E8F0, 0x4AFEF0, 0x415158, 0x412900, 0x413DA0, 0x42A868, 0x4D93F4, 0x4B42B8, 0x435404),
}


def darwin(mach):
    return Edge(
        mach.one(BACKTRACE), mach.one(WORKER), mach.one(AI + "new"),
        mach.one(AI + "calculate_functions"), mach.one(AI + "calculate_functions_old"),
        mach.one(f"<{SENDER}>::send"), 0x1963D0 if mach.arch == "x86_64" else 0x174074,
        mach.one("core::ptr::drop_glue::<graphwarrust::graphwar_function_evolutionator::GraphwarFunctionEvolutionator>"),
        mach.one(f"<{SENDER} as core::ops::drop::Drop>::drop"),
    )


def originals():
    yield "linux", LinuxOracle(), ELF["linux"]
    yield "android", AndroidOracle(), ELF["android"]
    for arch, mach in images().items():
        yield "mac_" + arch, MachMachine(mach, lse=True), darwin(mach)


class Capture:
    def __init__(self, name, vm, sites, *, previous=False):
        self.uc = vm.uc
        self.sites = sites
        self.ok = (1 << 64) - 1 if name.startswith("mac_") else 1 << 63
        self.player = name == "player"
        self.previous = previous
        self.packed = name == "mac_arm64"
        self.arm = self.packed or name == "android"
        self.stack = MAC_STACK if name.startswith("mac_") else STACK + STACK_SZ - 0x1000
        if self.player:
            self.stack = vm.STACK_BASE + vm.STACK_SIZE - 0x2000
        if self.arm:
            self.regs = [a.UC_ARM64_REG_X0 + i for i in range(8)]
            self.pc, self.sp = a.UC_ARM64_REG_PC, a.UC_ARM64_REG_SP
        else:
            self.regs = [x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX,
                         x.UC_X86_REG_RCX, x.UC_X86_REG_R8, x.UC_X86_REG_R9]
            self.pc, self.sp = x.UC_X86_REG_RIP, x.UC_X86_REG_RSP
        for label, entry in vars(sites).items():
            if label != "thread":
                self.uc.hook_add(UC_HOOK_CODE, self.site, label, entry, entry)
        self.job = vm.alloc(136)
        self.tx = pack("<QQ", 1, vm.alloc(512))
        self.mask = pack("<QQQ", 18, vm.alloc(18), 17)
        self.population = pack("<QQQ", 3, vm.alloc(144), 2)
        self.handles = [vm.alloc(64) for _ in range(5)]
        # Two allocated formulas around one empty token buffer.
        self.items = vm.alloc(192)
        self.expected = []
        for i, n in enumerate((3, 0, 7)):
            p = vm.alloc(16 * n) if n else 8
            self.uc.mem_write(self.items + 48 * i, pack("<QQQ", n, p, n))
            if n:
                self.expected.append((p, n * 16, 8))
        self.expected.append((self.items, 192, 8))
        self.vec = pack("<QQQ", 4, self.items, 3)

    def rd(self, addr, n=24):
        return bytes(self.uc.mem_read(addr, n))

    def word(self, addr):
        return unpack("<Q", self.rd(addr, 8))[0]

    def args(self, count, sret=False):
        values = [self.uc.reg_read(r) for r in self.regs]
        out = None
        if sret:
            out = self.uc.reg_read(a.UC_ARM64_REG_X8) if self.arm else values.pop(0)
        slot = self.uc.reg_read(self.sp) + (0 if self.arm else 8)
        while len(values) < count:
            values.append(self.word(slot))
            slot += 8
        return out, values[:count]

    def boundary(self):
        _, args = self.args(16 if self.packed else 17)
        if self.previous:
            check(args[0] == self.job and self.rd(args[0], 136) == self.payload, "expected packed job")
            return
        check(pack("<2Q", *args[:2]) == self.tx, "sender split")
        check(tuple(k & MASK32 for k in args[2:8]) == PARAMS, "player, soldier and difficulty")
        check(self.rd(args[8]) == self.mask and args[9:14] == self.handles, "mask or shared handles")
        flag = args[14] >> 8 if self.packed else args[15]
        check((args[14] & 255, flag & 255) == (self.mode, self.through), "mode or obstacles")
        check(self.rd(args[-1]) == self.population, "previous population")

    def site(self, uc, pc, width, label):
        self.events.append(label)
        if label == "worker":
            self.boundary()
            if self.player:
                uc.emu_stop()
            return
        if label == "new":
            self.ai, args = self.args(9, sret=True)
            check(self.rd(args[0]) == self.mask and args[1:6] == self.handles)
            check((args[6] & 255, args[7] & MASK32, args[8] & 255) == (self.mode, PARAMS[5], self.through))
        elif label in ("normal", "diff"):
            check(label == ("diff" if self.mode else "normal"))
            want = PARAMS[:4 if self.mode else 5]
            out, args = self.args(len(want) + 2, sret=True)
            check(args[0] == self.ai and tuple(v & MASK32 for v in args[1:-1]) == want)
            check(self.rd(args[-1]) == self.population)
            uc.mem_write(out, self.vec)
        elif label == "send":
            out, (self.sent, p) = self.args(2, sret=True)
            check(self.rd(self.sent, 16) == self.tx and self.rd(p) == self.vec, "send arguments")
            uc.mem_write(out, self.vec if self.failed else pack("<Q", self.ok))
        elif label == "free":
            self.freed.append(tuple(self.args(3)[1]))
        elif label == "drop_ai":
            check(uc.reg_read(self.regs[0]) == self.ai)
        elif label == "drop_tx":
            check(uc.reg_read(self.regs[0]) == self.sent)
            check(self.rd(self.sent, 16) == self.tx)
        else:
            raise AssertionError(label)
        if self.arm:
            uc.reg_write(self.pc, uc.reg_read(a.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(self.sp)
            uc.reg_write(self.pc, self.word(sp))
            uc.reg_write(self.sp, sp + 8)

    def run(self, mode, through, failed):
        self.mode, self.through, self.failed = mode, through, failed
        self.events, self.freed = [], []
        uc = self.uc
        self.payload = self.tx + self.mask + self.population + pack("<5Q6I2B6x", *self.handles, *PARAMS, mode, through)
        uc.mem_write(self.job, self.payload)
        uc.reg_write(self.regs[0], self.job)
        if self.arm:
            uc.reg_write(self.sp, self.stack)
            uc.reg_write(a.UC_ARM64_REG_LR, STOP)
        else:
            uc.reg_write(self.sp, self.stack - 8)
            uc.mem_write(self.stack - 8, pack("<Q", STOP))
        uc.emu_start(self.sites.thread, STOP, count=1000)
        if self.player:
            check(self.events == ["worker"] and uc.reg_read(self.pc) == self.sites.worker)
            return
        check(uc.reg_read(self.pc) == STOP and uc.reg_read(self.sp) == self.stack)
        check(self.freed == (self.expected if failed else []), ("released vector", self.freed, self.expected))
        sequence = ["worker", "new", "diff" if mode else "normal", "send"]
        check(self.events == sequence + ["free"] * len(self.freed) + ["drop_ai", "drop_tx"], self.events)


def compare(path, previous=False):
    from types import SimpleNamespace
    vm = Machine(path)
    sites = SimpleNamespace(thread=bot_thread(vm), worker=worker_entry(vm, METHOD))
    check(sites.thread != sites.worker, "worker was inlined; inspect the surviving caller separately")
    check(any(p == sites.worker and n.endswith(PREVIOUS if previous else METHOD) for p, n in vm.symbols),
          "unexpected worker instantiation")
    capture = Capture("player", vm, sites, previous=previous)
    for mode, through in product(range(2), repeat=2):
        capture.run(mode, through, False)
    print("packed" if previous else "split", hex(sites.thread), hex(sites.worker), 4)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    for key in ("player", "previous"):
        parser.add_argument("--" + key, type=Path, action="append", default=[])
    args = parser.parse_args()
    for name, vm, sites in originals():
        cap = Capture(name, vm, sites)
        for mode, through, failed in product(range(2), repeat=3):
            cap.run(mode, through, failed)
        print(name, hex(sites.thread), hex(sites.worker), 8)
    for path in args.previous:
        compare(path, True)
    for path in args.player:
        compare(path)


if __name__ == "__main__":
    main()
