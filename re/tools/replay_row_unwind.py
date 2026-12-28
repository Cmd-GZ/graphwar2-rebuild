#!/usr/bin/env python3
"""Probe replay metadata ownership before and after insertion into the row map.

Let a missing Godot child reach its real unwrap_failed call. Enter that call's
LSDA cleanup with a dummy exception and stop before _Unwind_Resume. This runs
neither an OS unwinder nor a real Godot panic. Reuse the synthetic row, fixed
input and release-build root guards from replay_row_lifetime.py.
"""

import argparse
from pathlib import Path
import subprocess

from player_machine import AX, DI, DX, IP, SI, SP, player_elf_machines
from replay_row_lifetime import Browser, LOCS, NAMES, Row, eq
from replay_storage_pair import REF, check
from unicorn import UC_HOOK_CODE
from v3_gap_b6_backend_drop import (
    Elf,
    disasm_x64,
    parse_elf_eh_frame,
    parse_lsda,
    resolve_x64_call,
)

MARKER = 0xBEEFBABE
STRINGS = ["file", "timestamp", "title"]
BEFORE = ["scene", *STRINGS, "pending"]
AFTER = [*STRINGS, "scene", "pending"]


class BeforeResume(Exception):
    pass


class Original(Row):
    def observe(self, u, pc):
        if pc == 0x88D750 and self.rq(u.reg_read(DI)) == 105 and self.injected:
            self.cleanup.append("scene")
        else:
            super().observe(u, pc)

    def moved(self, u, pc):
        # At insert return, the original object is still at +0x110. By the
        # next clone check the full 88-byte value has moved to +0x90.
        sp = u.reg_read(SP)
        eq(self.rq(self.ctrl + 104), 1)
        if pc == 0x4C7D76:
            self.source = self.rd(sp + 0x110, 88)
            eq(self.rq(sp + 0x118), self.entry_name)
            eq(self.string(sp + 0x128), "1970-01-01 00:02:03")
            eq(self.string(sp + 0x140), "game")
        else:
            eq(self.rd(sp + 0x90, 88), self.source)
            self.copied = True

    def drop_info(self, u, _):
        check(self.injected, "unexpected metadata release before cleanup")
        eq(u.reg_read(DI), self.frame + (0x90 if self.fail else 0x110))
        self.drops += 1


class Player(Browser):
    def unref(self, u):
        if self.rq(u.reg_read(DI)) == 105 and self.injected:
            self.cleanup.append("scene")
        return super().unref(u)


def sites(vm, path):
    elf = Elf(path or REF)
    eh = elf.sec(".eh_frame")
    entry = vm.pick("::GraphwarReplayScreenControl>::process") if path else 0x4C6F40
    start, end, lsda = parse_elf_eh_frame(elf.data, eh["offset"], eh["size"], eh["addr"])[entry]
    check(lsda, "replay controller has no LSDA")
    code = disasm_x64(vm.rd(start, end - start), start)
    rows = parse_lsda(elf.read(lsda, 8192), start, lsda)
    if path:
        unwrap = vm.pick("core::option::unwrap_failed")
        relocs = subprocess.check_output(["readelf", "-rW", path], text=True)
        [slot] = [
            int(cols[0], 16)
            for cols in map(str.split, relocs.splitlines())
            if len(cols) >= 5
            and cols[2] == "R_X86_64_JUMP_SLOT"
            and cols[4].split("@")[0] == "_Unwind_Resume"
        ]
        plt = elf.sec(".plt")
        [resume] = [
            i.address
            for i in disasm_x64(elf.read(plt["addr"], plt["size"]), plt["addr"])
            if i.mnemonic == "jmp" and resolve_x64_call(i, {slot: slot}) == (slot, slot)
        ]
        rel = vm.relative_slots
    else:
        unwrap, resume = 0x925410, 0x94B340
        eq(vm.rq(0x9BAC98), 0x3C2530)
        eq(vm.rq(0x9BA870), unwrap)
        # The original statically links libunwind. Check the resume
        # diagnostic and its RIP-relative name load, not a dynamic symbol.
        name = b"_Unwind_Resume\0"
        ip = 0x94B3A7
        eq(vm.rd(ip, 3), b"\x48\x8d\x15")
        target = ip + 7 + int.from_bytes(vm.rd(ip + 3, 4), "little", signed=True)
        eq(vm.rd(target, len(name)), name)
        rel = {0x9BA870: unwrap}
    pads, stops = {}, []
    boundaries = {i.address for i in code}
    for ins in code:
        if ins.mnemonic != "call":
            continue
        target = resolve_x64_call(ins, rel)
        if target and target[0] == resume:
            stops.append(ins.address)
        if not target or target[0] != unwrap:
            continue
        [(_, hi, pad, action)] = [r for r in rows if r[0] <= ins.address < r[1]]
        check(ins.address + ins.size <= hi and pad in boundaries and not action, "cleanup range")
        pads[ins.address] = pad
    check(pads and stops, ("missing unwrap or resume", pads, stops))
    if not path:
        eq((len(pads), stops), (len(NAMES), [0x4C9186]))
    return pads, stops


def run(path, previous):
    cases = []
    for fail, child in enumerate(NAMES):
        if path:
            m = Player(path)
            m.preset = m.limited = False
        else:
            m = Original()
            m.update(["123"])
            m.copied, m.drops = False, 0
            m.trace(0x4C7D76, m.moved)
            m.trace(0x4C7DDE, m.moved)
            m.trace(0x4DB970, m.drop_info)
        if fail == 0:
            pads, stops = sites(m, path)
        m.fail, m.idx, m.injected = fail, 0, False
        m.ordered, m.cleanup = [], []

        def verify_row():
            inserted = int(fail > 0)
            eq(m.rq(m.ctrl + 64), 0)
            eq(m.rq(m.ctrl + 104), inserted)
            eq(m.rq(m.rq(m.ctrl + 8) + 0x180), 1 + inserted)

        def enter(u, pc, *_):
            check(not m.injected, "nested injection")
            m.injected = True
            verify_row()
            site = u.reg_read(DI)
            eq(m.rd(m.rq(site), m.rq(site + 8)), b"src/graphwar_replay_control.rs")
            if not path:
                eq((m.u32(site + 16), m.u32(site + 20)), LOCS[fail])
                eq(m.copied, bool(fail))
                m.frame = u.reg_read(SP)
            m.call = pc
            u.reg_write(AX, MARKER)
            u.reg_write(DX, 0)
            u.reg_write(IP, pads[pc])

        def resume(u, *_):
            eq(u.reg_read(DI), MARKER)
            verify_row()
            raise BeforeResume

        def release(u, *_):
            if not m.injected:
                return
            p, n, a = map(u.reg_read, (DI, SI, DX))
            eq(a, 1)
            raw = m.rd(p, n)
            if p in (m.pending_name, m.entry_name):
                eq(raw, b"123")
                label = "pending" if p == m.pending_name else "file"
            else:
                label = {b"1970-01-01 00:02:03": "timestamp", b"game": "title"}[raw]
            m.cleanup.append(label)

        if path:
            address = m.one("__rustc::__rust_dealloc")
            dealloc = m.hooks[address]

            def free(u):
                release(u)
                return dealloc(u)

            m.hook(address, free)
        else:
            m.trace(m.rq(0x9BA5A0), release)
        for pc in pads:
            m.uc.hook_add(UC_HOOK_CODE, enter, begin=pc, end=pc)
        for pc in stops:
            m.uc.hook_add(UC_HOOK_CODE, resume, begin=pc, end=pc)
        m.uc.ctl_flush_tb()
        try:
            m.pump()
        except BeforeResume:
            check(m.injected, "resume without injection")
            eq(m.idx, fail + 1)
            if not path:
                eq(m.drops, 1)
        else:
            raise AssertionError("expected cleanup to resume unwinding")
        print(f"{fail} {child} call {m.call:#x} pad {pads[m.call]:#x}", *m.cleanup)
        eq(m.cleanup, BEFORE if previous or not fail else AFTER)
        cases.append(m.cleanup)
    return cases


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument("--previous", type=Path, action="append", default=[])
    args = ap.parse_args()
    if not __debug__:
        ap.error("enable assertions")
    if not (args.player or args.previous):
        ap.error("supply at least one --player or --previous")
    check(
        set(player_elf_machines(args.player, args.previous).values()) == {62},
        "expected Linux x86-64 players",
    )
    check(len(NAMES) == len(LOCS) == 8, "expected eight child lookups")
    original = run(None, False)
    for path in args.player + args.previous:
        previous = path in args.previous
        observed = run(path, previous)
        changed = [i for i, (a, b) in enumerate(zip(original, observed, strict=True)) if a != b]
        eq(changed, list(range(1, 8)) if previous else [])
        print(path, "cleanup differences vs original", changed)


if __name__ == "__main__":
    main()
