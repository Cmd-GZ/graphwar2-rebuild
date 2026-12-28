#!/usr/bin/env python3
"""Trace the PlayerInfo ownership check up to return or ComputerPlayers lookup.

Use valid Option<u32> states and reserved Vec storage. No bot lookup, profile,
allocator or queue operation is substituted into the observed prefix.
"""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
import subprocess

import capstone as cs
from unicorn import (
    Uc,
    UC_ARCH_X86,
    UC_ARCH_ARM64,
    UC_MODE_64,
    UC_MODE_ARM,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_READ,
    UC_HOOK_CODE,
)
from unicorn import arm64_const as a, x86_const as x

from crossarch_emu import elf_phdrs
from linux_oracle import REF_DIR, SHA256
from player_machine import player_elf_machines

ARM_SHA = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
ORIGINALS = (
    (REF_DIR / "game/libgraphwarrust.so", SHA256, 0x519F40, 0x46C5A0),
    (REF_DIR / "steam/android-2.0.60/libgraphwarrust.so", ARM_SHA, 0x4115D0, 0x4A4660),
)
LOCAL, EVENT, IDS, STACK, EXIT = (0x11000000 + i * 4096 for i in range(5))
MAX = 0xFFFF_FFFF


def sites(path):
    names = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
    for suffix in (
        "::GraphwarLocalPlayerManager>::handle_player_info",
        "::get_module_wk::<gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager>",
    ):
        [addr] = {
            int(s.split()[0], 16) for s in names.splitlines() if s.endswith(suffix)
        }
        yield addr


def inputs():
    for tag in (None, 0, 71, MAX):
        for connect in (0, 71, MAX):
            for pid, prior in ((0, ()), (MAX, ()), (71, (71,)), (11, (7, 11, 8))):
                yield tag, connect, pid, prior


class Registration:
    def __init__(self, path, entry, lookup):
        self.entry, self.lookup = entry, lookup
        raw = path.read_bytes()
        [machine] = unpack("<H", raw[18:20])
        assert machine in (62, 183)
        self.arm = machine == 183
        [code] = [
            p
            for p in elf_phdrs(raw)
            if p["type"] == 1
            and p["flags"] & 1
            and p["va"] <= entry < p["va"] + p["filesz"]
        ]
        if self.arm:
            self.arg, self.evt, self.pc = (
                a.UC_ARM64_REG_X0,
                a.UC_ARM64_REG_X1,
                a.UC_ARM64_REG_PC,
            )
            self.cs = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
            u = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        else:
            self.arg, self.evt, self.pc = (
                x.UC_X86_REG_RDI,
                x.UC_X86_REG_RSI,
                x.UC_X86_REG_RIP,
            )
            self.cs = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
            u = Uc(UC_ARCH_X86, UC_MODE_64)
        self.u = u
        offset = entry - code["va"] + code["off"]
        u.mem_map(entry & ~4095, 8192)
        u.mem_write(entry, raw[offset : offset + 2048])
        u.mem_map(lookup & ~4095, 4096)
        u.mem_write(lookup, pack("<I", 0xD65F03C0) if self.arm else b"\xc3")
        u.mem_map(LOCAL, 5 * 4096)
        u.hook_add(UC_HOOK_CODE, self.stop, begin=lookup, end=lookup)
        u.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
            self.memory,
            begin=LOCAL,
            end=STACK - 1,
        )
        self.reads = {}

    def memory(self, u, kind, address, width, value, _):
        prefix, base = (
            ("local", LOCAL)
            if address < EVENT
            else (("event", EVENT) if address < IDS else ("ids", IDS))
        )
        pc = u.reg_read(self.pc)
        offset = address - base
        if kind == UC_MEM_READ:
            if prefix == "event" or (prefix == "local" and offset in (24, 28)):
                assert self.reads.setdefault((prefix, offset), pc) == pc
                self.order.append((prefix, offset, width))
        else:
            self.writes.append(
                (prefix, offset, width, value & ((1 << (8 * width)) - 1))
            )

    def stop(self, u, *_):
        assert u.reg_read(self.arg) == LOCAL + 48
        u.emu_stop()

    def run(self, tag, connect, pid, prior):
        u = self.u
        u.mem_write(
            LOCAL,
            pack(
                "<QQQII",
                8,
                IDS,
                len(prior),
                int(tag is not None),
                tag if tag is not None else 0xA5A5A5A5,
            )
            + bytes(32),
        )
        u.mem_write(EVENT, pack("<QII", (1 << 63) | 13, pid, connect) + bytes(56))
        u.mem_write(IDS, pack(f"<{len(prior)}I", *prior) + bytes(32 - 4 * len(prior)))
        u.reg_write(self.arg, LOCAL)
        u.reg_write(self.evt, EVENT)
        sp = STACK + 4096
        if self.arm:
            u.reg_write(a.UC_ARM64_REG_SP, sp)
            u.reg_write(a.UC_ARM64_REG_LR, EXIT)
        else:
            u.mem_write(sp - 8, pack("<Q", EXIT))
            u.reg_write(x.UC_X86_REG_RSP, sp - 8)
        self.order, self.writes = [], []
        u.emu_start(self.entry, EXIT, count=120)
        hit = tag == connect
        assert u.reg_read(self.pc) == (self.lookup if hit and not prior else EXIT)
        expected = prior + ((pid,) if hit else ())
        assert bytes(u.mem_read(LOCAL, 24)) == pack("<QQQ", 8, IDS, len(expected))
        assert bytes(u.mem_read(IDS, 4 * len(expected))) == pack(
            f"<{len(expected)}I", *expected
        )
        assert self.writes == (
            [("ids", 4 * len(prior), 4, pid), ("local", 16, 8, len(expected))]
            if hit
            else []
        )
        return (tag is not None, hit, tuple(self.order))

    def gate(self):
        pc = self.reads["local", 24]
        end = min(self.reads["local", 28], self.reads["event", 12])
        ops = list(self.cs.disasm(bytes(self.u.mem_read(pc, end - pc)), pc))
        print(f"  {pc:#x}", *(f"{i.mnemonic} {i.op_str}" for i in ops))
        return ops

    def shape(self, traces, previous, gate, *, reference=False):
        thin = previous and not self.arm
        for present, hit, actual in traces:
            expected = [("event", 0, 8), ("local", 24, 1 if thin else 4)]
            if present:
                ids = [("event", 12, 4), ("local", 28, 4)]
                expected.extend(ids[::-1] if thin else ids)
            if hit:
                expected.append(("event", 8, 4))
            if tuple(expected) != actual:
                return False
        ops = [i.mnemonic for i in gate]
        if self.arm:
            if previous:
                return ops[-1] in ("tbz", "tbnz") and "#0," in gate[-1].op_str
            if not reference and ops[-1] in ("cbz", "cbnz"):
                return gate[-1].op_str.startswith("w")
            return ops[-2:] == ["cmp", "b.ne"] and gate[-2].op_str.endswith(", #1")
        return ops == ["cmp", "je" if previous else "jne"] and gate[0].op_str.endswith(
            ", 0" if previous else ", 1"
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--previous", action="append", default=[], type=Path)
    p.add_argument("--player", action="append", default=[], type=Path)
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    player_elf_machines(args.previous, args.player)
    work = []
    for path, digest, entry, lookup in ORIGINALS:
        assert sha256(path.read_bytes()).hexdigest() == digest
        work.append((path, entry, lookup, False))
    for group, old in [(args.previous, True), (args.player, False)]:
        for path in group:
            work.append((path, *sites(path), old))
    for path, entry, lookup, old in work:
        probe = Registration(path, entry, lookup)
        traces = [probe.run(*row) for row in inputs()]
        print(
            path.parent.name,
            hex(entry),
            hex(lookup),
            len(traces),
            {k: hex(v) for k, v in probe.reads.items()},
        )
        gate = probe.gate()
        reference = path in {item[0] for item in ORIGINALS}
        assert probe.shape(traces, old, gate, reference=reference), set(traces)
        if args.negative and probe.arm and gate[-1].mnemonic in ("cbz", "cbnz"):
            assert not probe.shape(traces, old, gate, reference=True), (
                "nonzero test accepted for original compare-to-one"
            )
        if args.negative:
            assert not probe.shape(traces, not old, gate), (
                "opposite discriminant path accepted"
            )
    if args.negative:
        print("Rejected opposite predicates:", len(work))
    if not args.player:
        print("SKIP new players")


if __name__ == "__main__":
    main()
