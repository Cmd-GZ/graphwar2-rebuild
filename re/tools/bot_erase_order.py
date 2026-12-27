#!/usr/bin/env python3
"""Check ID capture relative to retain() on the Linux bot map.

Stop normal destruction at the tuple drop entry and simulate its return. Use
bot_worker_retire.py for a real BotData and the end of the worker's lifetime.
"""

import argparse
from pathlib import Path
from struct import pack

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from manager_callbacks import seed_map
from player_machine import AX, DI, SP, IP, Machine, rustc_196

REMOVE = 0x47A520
DROP = 0x480820
MISS = 0xEFFFFFFF
WIDTH = 120


def layout(m, start, original):
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    values = bytearray()
    drop = None
    patches = []
    end = start + 0x192 if original else min(pc for pc, _ in m.symbols if pc > start)
    check(0 < end - start <= 0x200, "unexpected bot entry size")
    for op in cs.disasm(m.rd(start, end - start), start):
        if op.mnemonic == "int3":
            break
        offset = len(values)
        values.extend(op.bytes)
        if op.mnemonic == "call" and op.operands[0].type == X86_OP_IMM:
            check(drop is None and op.imm_size == 4, "drop call")
            drop = op.operands[0].imm
            patches.append(offset + op.imm_offset)
        elif any(
            x.type == X86_OP_MEM and x.mem.base == X86_REG_RIP for x in op.operands
        ):
            check(
                op.mnemonic in ("lea", "call") and op.disp_size == 4,
                "unexpected relocation",
            )
            patches.append(offset + op.disp_offset)
    if original:
        check(
            drop == DROP
            and len(values) == 0x192
            and patches == [0x8A, 0x17C, 0x183, 0x18E],
            "reference",
        )
    else:
        tail = "::<(u32, gw2_rebuild::graphwar_computer_player_manager::BotData)>"
        check(
            any(
                (drop, "core::ptr::" + method + tail) in m.symbols
                for method in ("drop_glue", "drop_in_place")
            ),
            "tuple drop symbol",
        )
    check(len(patches) == 4, "displacements")
    for p in patches:
        values[p : p + 4] = bytes(4)
    return drop, values


class Trial:
    def __init__(self, linux, m, previous, match):
        self.linux, self.m, self.previous = linux, m, previous
        self.entry = (
            REMOVE
            if m is linux
            else m.pick("GraphwarComputerPlayerManager>::handle_entity_removed_event")
        )
        self.drop, self.code = layout(m, self.entry, m is linux)
        if match is not None and rustc_196(m.binary_file):
            check(
                (match == self.code) != previous,
                ("1.96 body comparison", len(self.code)),
            )
            print("1.96 normalized bytes", len(self.code), "equal", match == self.code)
        self.obj, self.event = m.alloc(72), m.alloc(72)
        self.table = self.obj + 24
        self.pc = {}
        self.active = False
        m.uc.hook_add(UC_HOOK_CODE, self.stub, begin=self.drop, end=self.drop)
        m.uc.hook_add(UC_HOOK_MEM_READ, self.read)
        m.uc.ctl_flush_tb()

    def stub(self, u, pc, size, _):
        check(self.active and pc == self.drop, "unexpected cleanup")
        addr = u.reg_read(DI)
        check(
            self.m.rq(self.table + 24) == len(self.keys) - 1,
            "cleanup before length change",
        )
        check(addr not in LinuxOracle.buckets(self.m, self.table, WIDTH), "live drop")
        self.dropped.append(self.m.u32(addr))
        sp = u.reg_read(SP)
        u.reg_write(AX, 0)
        u.reg_write(SP, sp + 8)
        u.reg_write(IP, self.m.rq(sp))

    def read(self, u, access, p, n, value, _):
        if not self.active:
            return

        def record(k, size):
            check(size == n, (k, size, n))
            self.log.append(k)
            self.pc.setdefault(k, hex(u.reg_read(IP)))

        if p == self.event:
            record("tag", 8)
        elif p == self.event + 8:
            record("id", 4)
        elif p == self.table:
            record("ctrl", 8)
            if self.alter:
                self.m.wr(self.event + 8, pack("<I", MISS))
        elif p == self.table + 24:
            record("len", 8)
        elif p == self.table + 16:
            record("growth", 8)
        elif p in self.addresses:
            check(n == 4, "retained key")
            self.visited.append(p)

    def run(self, n, key, alter):
        self.alter = alter
        self.log, self.dropped, self.visited = [], [], []
        self.keys = list(range(n))
        m = self.m
        seed_map(
            self.linux,
            m,
            self.table,
            WIDTH,
            {k: pack("<I", k) + bytes(WIDTH - 4) for k in self.keys},
        )
        self.addresses = list(LinuxOracle.buckets(m, self.table, WIDTH))
        m.wr(self.event, pack("<QI60x", (1 << 63) + 14, key))
        self.active = True
        try:
            m.invoke(self.entry, self.obj, self.event)
        finally:
            self.active = False
        labels = ["tag", "len"]
        if n:
            labels += (
                ["ctrl", "growth", "id"] if self.previous else ["id", "ctrl", "growth"]
            )
        check(self.log == labels, ("read order", self.log, labels))
        check(self.visited == self.addresses, "retain traversal")
        target = MISS if self.previous and alter else key
        found = target in self.keys
        check(self.dropped == ([target] if found else []), "removed key")
        after = [m.u32(a) for a in LinuxOracle.buckets(m, self.table, WIDTH)]
        check(
            after == [m.u32(a) for a in self.addresses if m.u32(a) != target],
            "survivors",
        )
        check(m.rq(self.table + 24) == n - int(found), "length")
        return m.rd(self.table + 8, 24), m.rd(m.rq(self.table), 48), after

    def series(self):
        snapshots = []
        for n in (0, 1, 2, 6, 17, 28):
            for k in sorted({MISS, 0, max(0, n - 1)}):
                snapshots.append(self.run(n, k, False))
            if n:
                self.run(n, n - 1, True)
        print(
            hex(self.entry),
            hex(self.drop),
            self.pc,
            len(snapshots),
            "samples, 5 interventions",
        )
        return snapshots


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    for flag in ("--previous", "--player"):
        p.add_argument(flag, type=Path, action="append", default=[])
    a = p.parse_args()
    if not __debug__ or set(a.previous) & set(a.player):
        p.error("need assertions and disjoint inputs")
    linux = Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)
    base = Trial(linux, linux, False, None)
    truth = base.series()
    for paths, previous in ((a.previous, True), (a.player, False)):
        for path in paths:
            check(
                Trial(linux, Machine(path), previous, base.code).series() == truth, path
            )
    if a.negative:
        base.previous = True
        try:
            base.run(2, 1, False)
        except AssertionError as exc:
            check(exc.args[0][0] == "read order", "wrong failure")
        else:
            raise AssertionError("accepted old ordering")
        print("PASS reversed order rejected")


if __name__ == "__main__":
    main()
