#!/usr/bin/env python3
"""Exercise UpdateFunction in a two-player Linux guest, down to every loan.

The live turn, ownership, function and event methods run on both sides.
After the normal cases the ownership table is edited in guest memory to
separate two consecutive matches from a run with just one match. Direct
calls to the state manager do not cover connection-level dispatch.
"""

import argparse
import gc
from collections import Counter
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ

from game_client_oracle import HIGH
from linux_oracle import REF_DIR, _require as check, emu, LinuxOracle
from match_late_input import SITES, Match, pending
from player_machine import DI, SI, DX, CX, IP, R8, player_elf_machines

REQUESTS = (
    # state, player, assigned owners of soldiers 93 and 95
    (1, 91, (91, 94)),
    (2, 91, (91, 94)),
    (2, 94, (91, 94)),
    (2, 456, (91, 94)),
    (3, 94, (91, 94)),
    (2, 91, (91, 91)),
    (2, 94, (91, 91)),
)
MANAGERS = {
    "t": (13, "turn_manager"),
    "s": (5, "soldier_manager"),
    "f": (8, "function_manager"),
}
CALLS = {
    "edit": SITES["edit"],
    "write": SITES["write"],
    "current": (0x463460, "::GraphwarTurnManager>::get_current_turn_soldiers"),
    "event": (0x3D3530, "::GraphwarEventQueue>::add_event"),
    "free": (0x528070, "__rustc::__rust_dealloc"),
}


def expectation(state, who, owners):
    if state != 2:
        return ["edit"]
    want = ["edit", "T2", "S2", "t1", "list"]
    for sid, owner in zip((95, 93), reversed(owners)):
        want += [f"read{sid}", "s1"]
        if owner == who:
            want += ["F2", "f-1", f"write{sid}", f"event{sid}", "f0", "F1"]
        want += ["s0"]
    return want + ["free", "t0", "S1", "T1"]


def return_after_list(m, sites):
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    pc = sites["edit"]
    for ins in cs.disasm(m.rd(pc, 0x200), pc):
        if ins.mnemonic != "call":
            continue
        arg = ins.operands[0]
        end = ins.address + ins.size
        if arg.type == X86_OP_IMM:
            target = arg.imm
        else:
            check(
                arg.type == X86_OP_MEM
                and arg.mem.base == X86_REG_RIP
                and not arg.mem.index
            )
            target = m.rq(end + arg.mem.disp)
        if target == sites["current"]:
            return end
    raise RuntimeError("no call to turn list in update")


class Audit:
    def __init__(self, m, ref, verbose):
        self.m, self.ref, self.verbose = m, ref, verbose
        self.ptrs = {}
        for key, (slot, slug) in MANAGERS.items():
            p = self.ptrs[key] = m.managers[slot] if ref else m.manager(slug)
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.change, key, begin=p - 24, end=p - 1)
        self.owners = {
            m.u32(p): p + 4 for p in LinuxOracle.buckets(m, self.ptrs["s"] + 24, 8)
        }
        check({sid: m.u32(p) for sid, p in self.owners.items()} == {93: 91, 95: 94})
        self.sites = {
            k: (pc if ref else m.pick(suffix)) for k, (pc, suffix) in CALLS.items()
        }
        self.sites["returned"] = return_after_list(m, self.sites)
        self.base = 0
        self.events = []
        self.serial = 0
        for key, pc in self.sites.items():
            m.uc.hook_add(UC_HOOK_CODE, self.hit, key, begin=pc, end=pc)
        m.uc.hook_add(UC_HOOK_MEM_READ, self.load)
        m.uc.ctl_flush_tb()

    def note(self, event, pc):
        if self.verbose:
            print("ref" if self.ref else "player", self.serial, hex(pc), event)
        self.events.append(event)

    def change(self, u, access, p, width, value, key):
        off = p - self.ptrs[key]
        check(width == 8 and off in (-24, -8), (key, off, width))
        self.note((key.upper() if off == -24 else key) + str(value), u.reg_read(IP))

    def load(self, u, access, p, width, val, data):
        if self.base and self.base <= p < self.base + 8:
            check(width == 4 and (p - self.base) % 4 == 0)
            self.note(f"read{self.m.u32(p)}", u.reg_read(IP))

    def hit(self, u, pc, size, key):
        m = self.m
        a, b = u.reg_read(DI), u.reg_read(SI)
        if key == "edit":
            check((a, b) == (m.gsm, self.who))
            self.note("edit", pc)
        elif key == "current":
            check(b == self.ptrs["t"])
            self.slot = a
        elif key == "returned":
            self.cap, self.base, n = struct.unpack("<3Q", m.rd(self.slot, 24))
            check(
                self.cap >= n == 2
                and self.base
                and m.rd(self.base, 8) == struct.pack("<2I", 95, 93)
            )
            self.note("list", pc)
        elif key == "write":
            check(
                a == self.ptrs["f"]
                and (u.reg_read(DX), u.reg_read(CX), u.reg_read(R8)) == (self.raw, 3, 0)
            )
            self.note(f"write{b}", pc)
        elif key == "event":
            check(a == m.queue + 24 and m.rq(b) == HIGH + 35)
            check(m.rq(b + 24) == 3 and m.rd(m.rq(b + 16), 3) == self.text)
            self.note(f"event{m.u32(b + 56)}", pc)
        elif key == "free" and self.base and a == self.base:
            check(b == 4 * self.cap and u.reg_read(DX) == 4)
            self.base = 0
            self.note("free", pc)

    def check_idle(self):
        for p in self.ptrs.values():
            check(self.m.rq(p - 24) == 1 and self.m.rq(p - 8) == 0)
        check(not self.base)

    def run(self, state, who, owners):
        m = self.m
        self.check_idle()
        m.wr(m.gsm + 288, bytes([state]))
        for sid, owner in zip((93, 95), owners):
            m.wr(self.owners[sid], struct.pack("<I", owner))
        self.events = []
        self.raw = m.alloc(3)
        self.serial += 1
        self.text = f"x+{self.serial % 10}".encode()
        m.wr(self.raw, self.text)
        self.who = who
        before, length = pending(m), m.rq(m.queue + 48)
        invoke = m.invoke_sparse if self.ref else m.invoke
        invoke(self.sites["edit"], m.gsm, who, self.raw, 3)
        self.check_idle()
        check(before == pending(m) and sorted(before) == [93, 95])
        check(m.rd(m.gsm + 288, 1) == bytes([state]))
        want = expectation(state, who, owners)
        check(self.events == want, (state, who, owners, self.events, want))
        check(m.rq(m.queue + 48) == length + want.count("F2"))
        return self.events


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--trace", action="store_true")
    p.add_argument("--player", action="append", type=Path, required=True)
    args = p.parse_args()
    if not __debug__:
        p.error("upstream checks require assertions")
    check(
        set(player_elf_machines(args.player).values()) == {62},
        "need Linux x86-64 players",
    )
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    for path in args.player:
        pair = Match(path)
        pair.open()
        left, right = Audit(pair.r, True, args.trace), Audit(pair.b, False, args.trace)
        counts = Counter()
        for case in REQUESTS:
            observed = left.run(*case)
            check(observed == right.run(*case))
            counts.update(observed)
        print(path, len(REQUESTS), dict(counts), flush=True)
        del pair, left, right
        gc.collect()


if __name__ == "__main__":
    main()
