#!/usr/bin/env python3
"""Run create_game to the server slot replacement on Linux x86-64.

Retain real server constructors, backend borrows and server destruction. Replace
the OS-facing start with a tagged 128-byte marker. Jump directly into each
caller's LSDA cleanup to test exceptional assignment. No OS thread or unwinder.
"""

import argparse
from pathlib import Path
import struct
import subprocess

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from linux_oracle import REF_DIR, _require as check
from player_machine import AX, CX, DI, DX, IP, SI, SP, Machine, rustc_196
from v3_gap_b6_backend_drop import (
    Elf,
    disasm_x64,
    parse_elf_eh_frame,
    parse_lsda,
    resolve_x64_call,
)

FULL = (1 << 64) - 1
MARKER = 0xCAFEDACE
IMAGE = REF_DIR / "game/libgraphwarrust.so"
RESULT = bytes([1]) + bytes(range(1, 128))


def word(x):
    return struct.pack("<Q", x)


def unwind_plt(elf, path):
    rows = subprocess.check_output(["readelf", "-rW", path], text=True)
    (slot,) = (
        int(c[0], 16)
        for c in map(str.split, rows.splitlines())
        if len(c) >= 5
        and c[2] == "R_X86_64_JUMP_SLOT"
        and c[4].split("@")[0] == "_Unwind_Resume"
    )
    plt = elf.sec(".plt")
    code = disasm_x64(elf.read(plt["addr"], plt["size"]), plt["addr"])
    (entry,) = (
        i.address
        for i in code
        if i.mnemonic == "jmp" and resolve_x64_call(i, {slot: slot}) == (slot, slot)
    )
    return entry


class Install(Machine):
    def __init__(self, path):
        self.original = path is None
        super().__init__(path or IMAGE, reference=self.original)
        self.elf = Elf(self.binary_file)
        section = self.elf.sec(".eh_frame")
        self.fdes = parse_elf_eh_frame(
            self.elf.data, section["offset"], section["size"], section["addr"]
        )
        if self.original:
            check(
                (self.rq(0x9BAC98), self.rq(0x9BAA88)) == (0x3C2530, 0x5148A0),
                "control",
            )
            self.button, self.ctor, self.start, self.drop = (
                0x3B0830,
                0x44F560,
                0x44F990,
                0x521700,
            )
            resume = 0x94B340
            video = True
            self.standalone = {0x5148A0}
        else:
            self.button = self.pick("::GraphwarRootNode>::process_button_pressed")
            self.ctor = self.pick("::GraphwarGameServer>::new")
            self.start = self.pick("::GraphwarGameServer>::start")
            (self.drop,) = {
                a
                for a, n in self.symbols
                if n.startswith("core::ptr::drop_")
                and n.endswith(
                    "::<gw2_rebuild::graphwar_game_server::GraphwarGameServer>"
                )
            }
            video = any(
                n.endswith("::GraphwarVideoWriter>::new") for _, n in self.symbols
            )
            self.standalone = {
                a
                for a, n in self.symbols
                if n.endswith("::GraphwarBackend>::start_server")
            }
            resume = unwind_plt(self.elf, path)
        legacy = self.original or rustc_196(path)
        self.none = 4 if legacy else FULL - 1
        self.empty_channel = 3 if legacy else FULL
        self.root, self.be, self.cmd = (
            self.alloc(0x1800),
            self.alloc(640),
            self.alloc(11),
        )
        self.slot = self.be + 24 + 0x60
        self.hi = self.root + (0x1500 if video else 0)
        self.wr(self.cmd, b"create_game")
        self.wr(self.hi + 0x168, word(self.be))
        self.pads = {}
        self.live = False
        for pc in (self.ctor, self.start, self.drop, resume):
            self.uc.hook_add(UC_HOOK_CODE, self.call, begin=pc, end=pc)
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ,
            self.memory,
            begin=self.be,
            end=self.be + 639,
        )

    def pad(self, pc):
        if pc not in self.pads:
            ret = self.rq(self.uc.reg_read(SP))
            (fde,) = (val for val in self.fdes.values() if val[0] < ret <= val[1])
            first, end, lsda = fde
            ins = disasm_x64(self.rd(first, end - first), first)
            (call,) = (i for i in ins if i.address + i.size == ret)
            check(
                call.mnemonic == "call"
                and resolve_x64_call(call, self.relative_slots)[0] == pc,
                "call site",
            )
            rows = parse_lsda(self.elf.read(lsda, 4096), first, lsda)
            ((_, _, pad, action),) = (r for r in rows if r[0] <= call.address < r[1])
            check(
                action == 0 and pad in {i.address for i in ins}, "cleanup landing pad"
            )
            self.pads[pc] = (ret, pad, first)
            print(f"  {first:#x} call={call.address:#x} to={pc:#x} pad={pad:#x}")
        ret, pad, _ = self.pads[pc]
        check(ret == self.rq(self.uc.reg_read(SP)), "changed call site")
        return pad

    def memory(self, u, op, addr, size, value, _):
        if not self.live:
            return
        if self.slot <= addr < self.slot + 128:
            check(self.rq(self.be + 16) == FULL, "server slot without exclusive borrow")
            if op == UC_MEM_READ:
                if "inspect" not in self.trace:
                    check((addr, size) == (self.slot, 4), "server niche")
                    self.trace.append("inspect")
            else:
                check(addr + size <= self.slot + 128, "server overwrite")
                if not self.covered:
                    self.trace.append("install")
                self.covered.extend(range(addr - self.slot, addr - self.slot + size))
        elif op != UC_MEM_READ:
            check((addr, size) == (self.be + 16, 8), "unrelated backend write")
            if value & FULL == FULL:
                self.trace.append("take")
            else:
                check(value == 0, "borrow state")
                self.trace.append("release")
                if self.fail is None:
                    u.reg_write(IP, self.RET_SENTINEL)

    def call(self, u, pc, *unused):
        if not self.live:
            return
        arg, sp = u.reg_read(DI), u.reg_read(SP)
        if pc == self.ctor:
            check(self.STACK_BASE < arg < sp + 4096 and sp < arg, "temporary server")
            check(u.reg_read(CX) & 255 == 0, "single connection")
            check(u.reg_read(SI) & 65535 == int(self.port is not None), "port tag")
            if self.port is not None:
                check(u.reg_read(DX) & 65535 == self.port, "port value")
            self.tmp = arg
            self.trace.append("construct")
            return
        if pc == self.start:
            self.trace.append("start")
            check(arg == self.tmp, "started a different server")
            check(self.rd(self.slot, 128) == self.old, "old value changed before start")
            check(
                all(self.rq(arg + i) == self.empty_channel for i in (0, 16, 32)),
                "channels",
            )
            check(
                [self.rq(arg + i) for i in (48, 56, 64, 88)] == [0, 1, 0, 0],
                "name/thread",
            )
            self.refs = {self.rq(arg + i) for i in (72, 80)}
            check(
                len(self.refs) == 2 and self.refs <= self.blocks.keys(),
                "shared handles",
            )
            check(
                self.rd(arg + 112, 2) == struct.pack("<H", int(self.port is not None)),
                "requested tag",
            )
            if self.port is not None:
                check(
                    self.rd(arg + 114, 2) == struct.pack("<H", self.port),
                    "requested port",
                )
            check(
                self.rd(arg + 116, 2) == bytes(2) and self.rd(arg + 120, 1) == b"\0",
                "cached/flag",
            )
            if pc != self.fail:
                self.wr(arg, RESULT)
                u.reg_write(SP, sp + 8)
                u.reg_write(IP, self.rq(sp))
                return
        elif pc == self.drop:
            if self.fail == self.start:
                check(arg == self.tmp, "start error must drop the new temporary")
                self.trace.append("drop-temp")
                return
            check(
                arg == self.slot and self.rd(arg, 128) == self.old,
                "drop old value in place",
            )
            self.trace.append("drop-old")
            if pc != self.fail:
                return
        else:
            check(arg == MARKER and self.fail, "unexpected unwind")
            self.trace.append("resume")
            u.reg_write(IP, self.RET_SENTINEL)
            return
        pad = self.pad(pc)
        u.reg_write(SP, sp + 8)
        u.reg_write(AX, MARKER)
        u.reg_write(IP, pad)

    def test(self, port, occupied, failure):
        self.trace, self.covered, self.tmp, self.refs = [], [], None, set()
        self.port, self.fail = port, failure
        self.wr(self.be, struct.pack("<QQQ", 3, 1, 0) + b"\xcc" * 616)
        self.wr(self.hi + 0x1F8, struct.pack("<HH", int(port is not None), port or 0))
        self.wr(self.slot, struct.pack("<I", self.none & 0xFFFFFFFF))
        if occupied:
            self.invoke(self.ctor, self.slot, 1, 42, 1)
        self.old = self.rd(self.slot, 128)
        before = set(self.blocks)
        self.live = True
        try:
            self.invoke(self.button, self.root, self.cmd, 11)
        finally:
            self.live = False
        expected = ["take", "construct", "start"]
        if failure == self.start:
            expected.append("drop-temp")
            check(
                self.rd(self.slot, 128) == self.old and not self.covered,
                "failed start modified server",
            )
            check(self.blocks.keys() == before, "temporary allocations leaked")
        else:
            expected.append("inspect")
            if occupied:
                expected.append("drop-old")
            expected.append("install")
            check(
                sorted(self.covered) == list(range(128))
                and self.rd(self.slot, 128) == RESULT,
                "slot payload",
            )
            if occupied and failure is None:
                check(
                    before - self.blocks.keys()
                    == {struct.unpack_from("<Q", self.old, i)[0] for i in (72, 80)},
                    "old handles not released",
                )
        # On a non-inlined failure the guard still belongs to the outer frame.
        outstanding = failure and self.pads[failure][2] in self.standalone
        if not outstanding:
            expected.append("release")
        if failure:
            expected.append("resume")
        check(self.trace == expected, (self.trace, expected))
        check(self.rq(self.be + 16) == (FULL if outstanding else 0), "borrow at stop")
        return expected


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--player", type=Path, action="append", default=[])
    a = p.parse_args()
    for file in [None] + a.player:
        m = Install(file)
        count = 0
        for port in (None, 0, 65535):
            for occupied in (False, True):
                for fault in (None, m.start, m.drop) if occupied else (None, m.start):
                    try:
                        m.test(port, occupied, fault)
                    except AssertionError as exc:
                        exc.add_note(
                            f"port={port} old={occupied} fault={fault} stop={m.uc.reg_read(IP):#x} trace={m.trace}"
                        )
                        raise
                    count += 1
        print("PASS", count, "server replacement paths")
        # The comparator must reject immediate publication, an incorrect niche
        # and a one-byte difference in the server's payload.
        for name, edit, error in (
            ("early", lambda: m.wr(m.slot, RESULT), "old value changed before start"),
            (
                "wrong niche",
                lambda: m.wr(m.slot, word(m.empty_channel)),
                "drop old value in place",
            ),
            ("payload", lambda: m.wr(m.slot + 127, b"\x42"), "slot payload"),
        ):
            fired = []

            def apply(u, op, addr, size, value, data):
                if not m.live or fired:
                    return
                early = name == "early" and addr == m.be + 16 and (value & FULL) == FULL
                inspect = name == "wrong niche" and addr == m.slot and op == UC_MEM_READ
                late = (
                    op != UC_MEM_READ
                    and name == "payload"
                    and addr == m.be + 16
                    and value == 0
                )
                if early or inspect or late:
                    fired.append(True)
                    edit()

            # Use the real predicates on independent snapshots instead of
            # mutating the ELF or guest code.
            hook = m.uc.hook_add(
                UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ, apply, begin=m.be, end=m.be + 639
            )
            try:
                try:
                    m.test(0, False, None)
                except AssertionError as exc:
                    check(fired and error in str(exc), (name, error, str(exc)))
                else:
                    raise RuntimeError(f"missed negative control {name}")
            finally:
                m.uc.hook_del(hook)
        print("PASS 3 rejected controls")


if __name__ == "__main__":
    main()
