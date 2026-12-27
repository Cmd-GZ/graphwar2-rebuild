#!/usr/bin/env python3
"""Compare the Linux life-removal key, critical section and pending death buckets.

Invoke the original and unstripped x86-64 player handlers directly with synthetic
HashMaps. --previous selects builds which still use the borrowed event field.
"""

import argparse
from pathlib import Path
from struct import pack

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from manager_callbacks import seed_map
from player_machine import Machine, AX, CX, DI, DX, IP, SI, SP

OWNER = "<gw2_rebuild::graphwar_life_manager::GraphwarLifeManager>::handle_entity_removed_event"
HASH = "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&u32>"
KEY = 0x13579BDF
KEYS = [KEY, 0, 0x80000000, 0xFFFFFFFF]
TAG = (1 << 63) + 14


def calls(vm, ref):
    """Check direct hash calls and any out-of-line RawTable::remove_entry."""
    pc, h = (0x454420, 0x47DEC0) if ref else (vm.one(OWNER), vm.one(HASH))
    end = 0x45472A if ref else min(a for a, _ in vm.symbols if a > pc)
    body = Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(vm.rd(pc, end - pc), pc)
    edges = []
    for site, size, op, args in body:
        if op == "xchg" and "[" in args:
            break
        if op == "call" and args.startswith("0x"):
            edges.append((site, int(args, 16)))
    else:
        raise AssertionError("missing unlock")
    if ref:
        check(
            edges
            == [
                (0x4544A0, h),
                (0x4544AE, 0x486890),
                (0x4544C3, h),
                (0x4544D6, 0x486BC0),
            ],
            edges,
        )
    result = {}
    i = -1
    for site, target in edges:
        if h == target:
            i += 1
            result[site] = ("hash", i)
            result[site + 5] = ("return", i)
        else:
            check(i in (0, 1), edges)
            prefix = (
                "<hashbrown::raw::RawTable<(u32, "
                + ("bool", "u32")[i]
                + ")>>::remove_entry::<"
            )
            check(
                ref or any(a == target and s.startswith(prefix) for a, s in vm.symbols),
                ("unexpected remove target", hex(target)),
            )
            result[site] = ("remove", i)
    check(i == 1, "expected two hash calls")
    print(hex(pc), "calls", " ".join(f"{a:#x}->{b:#x}" for a, b in edges))
    return pc, result


def ids(values):
    return pack(f"<{len(values)}I", *values)


class Trial:
    def __init__(self, linux, vm, old=False):
        self.vm = vm
        self.linux = linux
        self.old = old
        self.pc, self.calls = calls(vm, linux is vm)

    def seed(self, key, hits, count):
        vm = self.vm
        self.key = key
        self.m, self.arc, self.ev = (vm.alloc(n) for n in (72, 120, 72))
        self.lock = self.arc + 16
        vm.wr(self.arc, pack("<QQ", 1, 1))
        vm.wr(self.m + 16, pack("<Q", self.arc))
        self.event = pack("<QI60x", TAG, key)
        vm.wr(self.ev, self.event)
        self.tables = [self.arc + 24, self.arc + 72, self.m + 24]
        self.buffers = {}
        self.expected = []
        a, b = key ^ 1, key ^ 2
        for i, table in enumerate(self.tables[:2]):
            entries = {
                x: pack("<II", x, j % 2 if i == 0 else x ^ 0x80000001)
                for j, x in enumerate([a, b, key] if hits & (1 << i) else [b, a])
            }
            if not count and not hits:
                entries.clear()
            seed_map(self.linux, vm, table, 8, entries)
            self.expected.append({x: v for x, v in entries.items() if x != key})
        pending = {}
        patterns = [
            [],
            [key],
            [a, b],
            [key, key],
            [a, key, b, key, a],
            [key, b, a, a, key, b, key, a, b],
        ]
        for tick in range(count):
            seq = patterns[tick % len(patterns)]
            buf = vm.alloc(4 * (len(seq) + 2))
            vm.wr(buf, ids(seq) + b"\xee" * 8)
            pending[tick] = pack("<I4xQQQ", tick, len(seq) + 2, buf, len(seq))
            self.buffers[tick] = (buf, seq)
        seed_map(self.linux, vm, self.tables[2], 32, pending)
        self.ctrl = [vm.rq(t) for t in self.tables]
        self.scan = [p + 24 for p in LinuxOracle.buckets(vm, self.tables[2], 32)]
        self.sites, self.order, self.inputs, self.saves, self.reads = [], [], [], {}, []
        self.scanned, self.probed, self.locals, self.hashes = [], [], [], []
        self.borrow_phases = []

    def at_call(self, u, pc, size, _):
        vm = self.vm
        what, i = self.calls[pc]
        reg = u.reg_read
        if self.fault == "unlock" and what == "hash":
            vm.wr(self.lock, bytes(4))
        check(vm.u32(self.lock) == 1, "call outside lock")
        if what == "return":
            self.hashes.append(reg(AX))
            return
        if what == "hash":
            check(reg(DI) == self.tables[i] + 32, "hash seed")
            self.order.append(f"hash{i}")
            arg = SI
        else:
            table, digest, arg = (SI, DX, CX) if i else (DI, SI, DX)
            check(
                reg(table) == self.tables[i] and reg(digest) == self.hashes[i],
                "remove args",
            )
            self.order.append(f"remove{i}")
        if self.fault == (what, i):
            u.reg_write(arg, self.ev + 8)
        p = reg(arg)
        if self.old:
            check(p == self.ev + 8, "expected borrowed key")
        else:
            check(
                reg(SP) <= p < reg(SP) + 256
                and p in self.saves
                and vm.u32(p) == self.key,
                f"{what} key not saved on stack",
            )
            self.locals.append(p)

    def watch(self, u, access, addr, n, value, _):
        vm = self.vm
        read, pc = access == UC_MEM_READ, u.reg_read(IP)
        if addr < self.ev + 12 and self.ev + 8 < addr + n:
            check(read and addr == self.ev + 8 and n == 4, "unexpected event access")
            self.inputs.append(pc)
            if self.old:
                self.borrow_phases.append(
                    (self.order[-1] if self.order else None, vm.u32(self.lock))
                )
            else:
                self.order.append("input")
        if vm.STACK_BASE <= addr < vm.STACK_BASE + vm.STACK_SIZE and n == 4:
            if not read and value & 0xFFFFFFFF == self.key:
                self.saves[addr] = (pc, vm.u32(self.lock))
            elif read and addr in self.saves:
                self.reads.append((addr, pc))
        if addr == self.lock and not read:
            check(n == 4 and value in (0, 1), "lock write")
            self.order.append("lock" if value else "unlock")
            self.sites.append(pc)
        for i, (table, ctrl) in enumerate(zip(self.tables, self.ctrl)):
            if (
                table <= addr < table + 48
                or ctrl - 32 * (32 if i == 2 else 8) <= addr < ctrl + 48
            ):
                check(vm.u32(self.lock) == int(i < 2), "table lock scope")
                if i == 2:
                    if "pending" not in self.order:
                        self.order.append("pending")
                        self.sites.append(pc)
                    if addr in self.scan and read:
                        self.scanned.append(addr)
                elif ctrl <= addr < ctrl + 32 and read and i not in self.probed:
                    self.probed.append(i)
                    self.order.append(f"probe{i}")
                elif addr == table + 24 and not read:
                    self.order.append(f"erase{i}")
                break
        for buf, seq in self.buffers.values():
            if buf <= addr < buf + 4 * (len(seq) + 2):
                check(
                    vm.u32(self.lock) == 0 and self.order[-1] == "pending",
                    "vector lock scope",
                )
                break

    def snapshot(self):
        vm = self.vm
        out = []
        for i, t in enumerate(self.tables[:2]):
            table = {vm.u32(p): vm.rd(p, 8) for p in LinuxOracle.buckets(vm, t, 8)}
            check(
                table == self.expected[i] and vm.rq(t + 24) == len(table),
                "shared table contents",
            )
            out.append((table, vm.rd(self.ctrl[i], 48), vm.rd(t + 8, 40)))
        pending = []
        for p in LinuxOracle.buckets(vm, self.tables[2], 32):
            tick = vm.u32(p)
            ptr, seq = self.buffers[tick]
            remaining = [x for x in seq if x != self.key]
            if self.fault == "retain" and self.key in seq:
                vm.wr(p + 24, pack("<Q", len(seq)))
            check(
                vm.rd(p + 8, 24) == pack("<QQQ", len(seq) + 2, ptr, len(remaining)),
                "pending shape",
            )
            check(vm.rd(ptr, 4 * len(remaining)) == ids(remaining), "pending order")
            pending.append((tick, remaining))
        check(
            len(pending) == len(self.buffers) == vm.rq(self.tables[2] + 24),
            "lost bucket",
        )
        return out, pending, self.hashes

    def run(self, key, hits, count, fault=None):
        vm = self.vm
        self.fault = fault
        self.seed(key, hits, count)
        hooks = [vm.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.watch)]
        hooks += [
            vm.uc.hook_add(UC_HOOK_CODE, self.at_call, begin=p, end=p)
            for p in self.calls
        ]
        try:
            vm.invoke(self.pc, self.m, self.ev)
        finally:
            for h in hooks:
                vm.uc.hook_del(h)
        check(
            vm.rd(self.ev, 72) == self.event and vm.u32(self.lock) == 0,
            "event or mutex",
        )
        expected = ["lock"] if self.old else ["input", "lock"]
        for i in range(2):
            expected.append(f"hash{i}")
            if ("remove", i) in self.calls.values():
                expected.append(f"remove{i}")
            expected.append(f"probe{i}")
            if hits & (1 << i):
                expected.append(f"erase{i}")
        expected.extend(["unlock", "pending"])
        check(self.order == expected, ("execution order", self.order, expected))
        check(self.scanned == self.scan, "bucket order")
        if self.old:
            if ("remove", 0) in self.calls.values():
                phases = [("hash0", 1), ("remove0", 1), ("hash1", 1), ("remove1", 1)]
                if count:
                    phases.append(("pending", 0))
            else:
                # The older compiler reuses its first inlined equality operand.
                phases = [("hash0", 1), ("hash0", 1), ("hash1", 1)]
            check(self.borrow_phases == phases, ("borrow phases", self.borrow_phases))
        else:
            check(len(set(self.locals)) == 1, "different stack keys")
            check(self.saves[self.locals[0]][1] == 1, "stack key outside lock")
            check(
                sum(a == self.locals[0] for a, p in self.reads) >= len(self.locals),
                "missing local reads",
            )
            if vm is self.linux:
                check(
                    self.inputs == [0x454445]
                    and self.sites == [0x454458, 0x4544FE, 0x45450F],
                    "original PCs",
                )
                check(self.saves[self.locals[0]][0] == 0x45448F, "original copy")
                check(
                    [pc for a, pc in self.reads if a == self.locals[0]]
                    == [0x47DF07, 0x4868B1, 0x47DF07, 0x486BE7],
                    "original local reads",
                )
        return self.snapshot()

    def suite(self):
        results = []
        for k in KEYS:
            for hit in range(4):
                for count in [0, 6, 23]:
                    results.append(self.run(k, hit, count))
                    if k == KEY and hit == 3 and count in (0, 23):
                        print(
                            "pending",
                            count,
                            "event+8",
                            list(map(hex, self.inputs)),
                            "lock/unlock/pending",
                            list(map(hex, self.sites)),
                            "copy",
                            hex(self.saves[self.locals[0]][0]) if self.locals else "-",
                        )
        print("previous" if self.old else "snapshot", len(results), "cases")
        return results


def controls(linux):
    trial = Trial(linux, linux)
    for fault, reason in [
        ("unlock", "call outside lock"),
        ("retain", "pending shape"),
        *(
            ((op, i), f"{op} key not saved")
            for op in ("hash", "remove")
            for i in (0, 1)
        ),
    ]:
        try:
            trial.run(KEY, 3, 6, fault)
        except AssertionError as exc:
            if reason not in str(exc):
                raise
        else:
            raise AssertionError(("accepted", fault))
    print("rejected 6 injected faults")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    for mode in ("player", "previous"):
        p.add_argument("--" + mode, action="append", type=Path, default=[])
    args = p.parse_args()
    if not __debug__ or set(args.player) & set(args.previous):
        p.error("use assertions and disjoint player groups")
    linux = Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)
    baseline = Trial(linux, linux).suite()
    if args.negative:
        controls(linux)
    for old, paths in [(True, args.previous), (False, args.player)]:
        for path in paths:
            check(
                Trial(linux, Machine(path), old).suite() == baseline,
                ("digest or state mismatch", path),
            )


if __name__ == "__main__":
    main()
