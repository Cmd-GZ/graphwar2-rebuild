#!/usr/bin/env python3
"""Observe worker-to-search inputs and manager reads before each coarse batch.

Runs real Linux code through the call to send, but not send or shutdown. Only
the non-scoring locks on the search snapshot are recorded. --previous asserts
the historical packed ABI and early reads; --player checks the corrected
ordering (use --packed if it still has the old inputs). The single-ns delay
on the unscored position read is synthetic. No wall-clock latency is inferred.
Use --require-direct to check the live generation timer and shutdown lock.
Linux rustc 1.96 legacy symbols require the expanded ABI.
"""

import argparse
from dataclasses import dataclass, field
import gc
import json
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_MEM, X86_OP_REG, X86_REG_RDI
from unicorn import UC_HOOK_MEM_WRITE

from bot_worker_entropy import Case, FOLD, LIMIT, Original, Player, Symbols, X, check
from player_machine import CX, DI, DX, IP, R8, R9, SI, SP, player_elf_machines

CLOCK = "<gw2_rebuild::bot_workers::Registry>::clock::{closure#0}"
REF_CLOCK = f"<&mut {CLOCK} as core::ops::function::FnMut<()>>::call_mut"
POS = ["P1", "P0", "T1", "T0"]
FNS = ["F1", "F0"]
MASK = 0xFFFFFFFF
NOW = "<std::time::Instant>::now"
ELAPSED = "<std::time::Instant>::elapsed"


def closing_name(sym):
    return (
        getattr(sym, "registry_prefix", "<gw2_rebuild::bot_workers::Registry>::")
        + "is_closing"
    )


def direct_timer(sym):
    closing = closing_name(sym)
    return any(name == closing for _, name in sym.symbols)


@dataclass(frozen=True)
class Probe(Case):
    charge: int = 0
    offset: list = field(default_factory=lambda: [0])

    @property
    def schedule(self):
        base = (0, 0, LIMIT, LIMIT + 1) if self.level == 3 else super().schedule
        return tuple(t + self.offset[0] for t in base)


def probes():
    for title, mode, initial in (
        ("plain", 0, None),
        ("none", 1, None),
        ("empty", 1, ()),
        ("fold", 1, FOLD),
    ):
        for suffix, level, charge in (
            ("zero", 0, 0),
            ("expired", 1, 0),
            ("two", 3, 0),
            ("delay", 3, 1),
        ):
            yield Probe(
                f"{title}_{suffix}", mode, level, initial, slots=2, per=3, charge=charge
            )
    # First differing sent vector among constant-byte seeds 00..06.
    for suffix, charge in (("two", 0), ("delay", 1)):
        yield Probe(
            "witness_" + suffix,
            1,
            3,
            None,
            slots=2,
            per=3,
            seed=b"\x06" * 32,
            charge=charge,
        )
    yield Probe("parent", 0, 1, slots=3, per=2, parent=X)


class AtSend(Exception):
    pass


def indirect_clock(raw, pc):
    """Follow the argument to start.nanos and to the worker lock."""
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    depth = {X86_REG_RDI: 0}
    receiver = None
    for ins in cs.disasm(raw, pc):
        if ins.mnemonic == "lock cmpxchg":
            lock = ins.operands[0]
            check(
                receiver in (0, 1)
                and lock.type == X86_OP_MEM
                and lock.size == 4
                and not lock.mem.index
                and not lock.mem.disp
                and depth.get(lock.mem.base) == receiver + 1,
                ("clock lock", hex(ins.address), receiver),
            )
            return bool(receiver)
        check(
            ins.mnemonic in ("push", "sub", "mov", "cmp", "je", "xor"),
            ("clock prefix", hex(ins.address), ins.mnemonic),
        )
        copied = None
        for op in ins.operands:
            if op.type != X86_OP_MEM or op.mem.base not in depth:
                continue
            if op.size == 4 and op.mem.disp == 16:
                check(receiver is None and not op.mem.index, "clock start field")
                receiver = depth[op.mem.base]
        if ins.mnemonic == "mov":
            dst, src = ins.operands
            if dst.type == X86_OP_REG and dst.size == 8:
                if src.type == X86_OP_REG:
                    copied = depth.get(src.reg)
                elif src.type == X86_OP_MEM and src.mem.base in depth:
                    check(not src.mem.index and not src.mem.disp, "clock pointer")
                    copied = depth[src.mem.base] + 1
        for reg in ins.regs_access()[1]:
            depth.pop(reg, None)
        if copied is not None:
            depth[dst.reg] = copied
    raise AssertionError("missing clock lock")


class Observe:
    direct = None

    def unloading(self, uc, pc):
        if self.in_search:
            check(self.times and self.guarded == 0, "closing check")
            self.guarded = 1

    def registry_write(self, uc, op, addr, size, value, unused):
        if self.in_search:
            check(
                size == 4 and (self.guarded, value) in ((1, 1), (2, 0)),
                ("registry lock", self.guarded, size, value),
            )
            self.guarded += 1

    def observe(self):
        super().observe()
        if not self.sym:
            self.trace(0x8F3A10, self.timer)
            self.trace(0x8F3A20, self.timer)
            self.trace(0x4EBBE0, self.simplify)
        elif direct_timer(self.sym):
            self.direct = (self.sym.one(NOW), self.sym.one(ELAPSED))
            self.trace(self.sym.one(closing_name(self.sym)), self.unloading)
            workers = self.sym.one("gw2_rebuild::bot_workers::WORKERS")
            self.uc.hook_add(
                UC_HOOK_MEM_WRITE, self.registry_write, None, workers, workers
            )
            for site in self.direct:
                self.trace(site, self.timer)
        elif any(name == CLOCK for _, name in self.sym.symbols):
            self.trace(self.sym.one(CLOCK), self.timer)
        else:
            pc = self.sym.one(REF_CLOCK)
            # The borrowed clock shim can forward its receiver directly
            # or dereference it first. Determine the shape before execution.
            self.indirect = indirect_clock(self.rd(pc, 64), pc)
            self.trace(pc, self.timer)

    def search(self, uc, pc):
        super().search(uc, pc)
        self.search_events, self.timers = [], []
        self.guarded = 0
        self.entry = hex(pc)
        ai, sp, c = uc.reg_read(SI), uc.reg_read(SP), self.case
        self.caller = hex(self.rq(sp))
        check(uc.reg_read(CX) & MASK == 101, "owner")
        if self.packed:
            pop, params = uc.reg_read(R8), uc.reg_read(R9)
            arg = struct.unpack("<4I", self.rd(params, 16))
            check(
                arg == (c.level, c.slots * (1 if c.mode else c.per), c.per, 5),
                ("packed Params", arg),
            )
            words = self.rq(sp + 8)
            check(self.u32(words) == 0 and self.rq(words + 8) == 0, "non-live Words")
            self.env, vtable = self.rq(sp + 16), self.rq(sp + 24)
            check(
                self.rq(self.env) == self.sym.one("gw2_rebuild::bot_workers::WORKERS"),
                "worker registry",
            )
            check(self.rq(vtable + 32) == self.sym.one(CLOCK), "clock vtable")
        else:
            # Do not rely on unused player IDs surviving across local LTO.
            if not self.sym:
                check(uc.reg_read(DX) & MASK == 7, "original player ID")
            arg = uc.reg_read(R8) & MASK, uc.reg_read(R9) & MASK
            check(arg == (c.level, c.slots), ("expanded level/slots", arg))
            if not c.mode:
                check(self.u32(sp + 8) == c.per, "per slot")
            pop = self.rq(sp + (8 if c.mode else 16))
        check(self.rd(pop, 24) == self.rd(self.job + 40, 24), "population")
        if self.sym:
            check(
                self.packed == any(name == CLOCK for _, name in self.sym.symbols),
                "clock shape",
            )
        for idx, key in enumerate("FTP"):
            lock = self.rq(ai + idx * 8) + 16
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, key, lock, lock)

    def write(self, uc, op, addr, n, value, key):
        if self.return_ptr is None:
            check(n == 4 and value in (0, 1), ("mutex", key, n, value))
            self.search_events.append((key + str(value), hex(uc.reg_read(IP))))
            if key == "P" and value == 1:
                self.case.offset[0] += self.case.charge

    def timer(self, uc, pc):
        if not self.in_search:
            return
        ret = self.rq(uc.reg_read(SP))
        if self.direct:
            check(
                self.guarded == 3 * bool(self.times), "missing or early shutdown test"
            )
            check(pc == self.direct[bool(self.times)], ("Instant", hex(pc)))
            self.guarded = 0
        elif self.sym and self.packed:
            check(uc.reg_read(DI) == self.env, "called registry clock")
        elif self.sym:
            arg = uc.reg_read(DI)
            worker = self.rq(self.rq(arg) if self.indirect else arg)
            check(
                worker == self.sym.one("gw2_rebuild::bot_workers::WORKERS"),
                "clock receiver",
            )
        else:
            first = not self.times
            check(pc == (0x8F3A10 if first else 0x8F3A20), ("Instant", hex(pc)))
            pair = (0x51D31E, 0x51D398) if self.case.mode else (0x51B724, 0x51B7CF)
            check(ret == pair[not first], ("caller Instant", hex(ret), pair))
        self.timers.append(hex(ret))

    def simplify(self, uc, pc):
        if self.in_search and self.rq(uc.reg_read(SP)) == 0x51D3CA:
            self.search_events.append(("simplify", hex(pc)))

    def rng_enter(self, uc, pc):
        if self.running and self.lookups == 0:
            self.search_events.append(("rng", hex(self.rq(uc.reg_read(SP)))))
        super().rng_enter(uc, pc)

    def score(self, uc, pc):
        if len(self.groups) < len(self.times) - 1:
            self.search_events.append(("score", hex(self.rq(uc.reg_read(SP)))))
        super().score(uc, pc)

    def clock(self, uc):
        if self.in_search:
            self.search_events.append(
                ("check" if self.times else "start", hex(self.rq(uc.reg_read(SP))))
            )
        return super().clock(uc)

    def send_result(self, uc, pc):
        super().send_result(uc, pc)
        raise AtSend


class Reference(Observe, Original):
    pass


class Current(Observe, Player):
    pass


def run(sym, c, packed):
    vm = Current(sym) if sym else Reference()
    vm.packed = packed
    vm.setup(c)
    try:
        vm.execute()
    except AtSend:
        check(vm.sent is not None and vm.return_ptr is None)
    else:
        raise AssertionError("missed sender entry")
    return dict(
        entry=vm.entry,
        caller=vm.caller,
        events=vm.search_events,
        timers=vm.timers,
        times=vm.times,
        groups=vm.groups,
        words=vm.words,
        lookups=vm.lookups,
        sent=vm.sent,
        scores=vm.scores,
    )


def validate(row, c, previous, orig, packed):
    diff = c.mode
    charged = c.charge and diff and not previous
    ngen = (1 if charged else 2) if c.level == 3 else 0
    times = [0] if not c.level else [0, LIMIT + 1]
    if c.level == 3:
        times = (
            [0, 0, LIMIT + 1]
            if charged
            else [c.charge + t for t in (0, 0, LIMIT, LIMIT + 1)]
        )
    check(row["times"] == times, (c.name, "time", row["times"], times))
    check(len(row["timers"]) == len(times), (c.name, "Instant/clock", row["timers"]))
    check(
        row["groups"] == [c.slots * (1 if diff else c.per)] * ngen,
        (c.name, "group", row["groups"]),
    )
    names = [k for k, _ in row["events"]]
    expected = (FNS if diff else []) + (POS if not diff or previous else []) + ["start"]
    for _ in range(ngen):
        expected += ["check"]
        if diff and not previous:
            if orig:
                expected += ["simplify"]
            expected += POS
        expected += ["score"]
    if c.level:
        expected += ["check"]
    check([k for k in names if k != "rng"] == expected, (c.name, names, expected))
    if diff and c.initial is None:
        check(
            "rng" in names and names.index("rng") + 1 == names.index("start"),
            (c.name, "missing equation", names),
        )
    elif ngen:
        check(
            "rng" in names and names.index("check") < names.index("rng"),
            (c.name, "late RNG", names),
        )
    else:
        check("rng" not in names, (c.name, "unexpected RNG", names))


def mac_sites():
    """Match direct call sites, not an execution trace."""
    from capstone import (
        Cs,
        CS_ARCH_X86,
        CS_MODE_64,
        CS_ARCH_ARM64,
        CS_MODE_LITTLE_ENDIAN,
    )
    from macos_symbols import Mach, slices
    from macos_worker_check import AI

    targets = {
        "<std::sys::pal::unix::sync::mutex::Mutex>::lock": "L",
        "<std::sys::pal::unix::sync::mutex::Mutex>::unlock": "U",
        "<std::time::Instant>::now": "N",
        "<std::time::Instant>::elapsed": "E",
        "<graphwarrust::math_function::FunctionRandomizer>::create_random_region": "R",
        "<graphwarrust::math_function::MathFunction>::simplify_recursive": "S",
    }
    sites = {}
    for arch, blob in slices().items():
        m = Mach(arch, blob, extra_crates=(b"std",))
        addresses = {m.one(name): key for name, key in targets.items()}
        cs = (
            Cs(CS_ARCH_X86, CS_MODE_64)
            if arch == "x86_64"
            else Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
        )
        for title, pattern in (
            ("calculate_functions", "LULUNER"),
            ("calculate_functions_old", "LURNESLULU"),
        ):
            addr = m.one(AI + title)
            calls = []
            for pc, _, ins, op in cs.disasm_lite(m.span(addr), addr):
                operand = op.lstrip("#")
                if ins in ("call", "bl") and operand.startswith("0x"):
                    key = addresses.get(int(operand, 16))
                    if key:
                        calls.append((key, hex(pc)))
            check(
                "".join(k for k, _ in calls).startswith(pattern), (arch, title, calls)
            )
            sites[arch + "/" + title] = calls
    return sites


def suite(sym=None, previous=False, packed=False):
    rows = {}
    for case in probes():
        r = run(sym, case, packed)
        validate(r, case, previous, not sym, packed)
        rows[case.name] = r
        gc.collect()
    witness = rows["witness_delay"]
    check(
        (witness["sent"] == rows["witness_two"]["sent"]) == previous,
        "sent counterexample",
    )
    check(
        witness["words"] == (99 if previous else 71), "sent counterexample draw count"
    )
    return rows


def compare(rows, reference, previous):
    different = []
    check(rows.keys() == reference.keys() == {c.name for c in probes()}, "case keys")
    for c in probes():
        r, expected = rows[c.name], reference[c.name]
        if previous and c.charge and c.mode:
            # Without the early load, the second check must now expire.
            check(
                r["words"] != expected["words"]
                and len(r["groups"]) != len(expected["groups"]),
                c.name,
            )
            different.append(
                [c.name, expected["words"], r["words"], expected["sent"] != r["sent"]]
            )
            expected = reference[c.name.replace("_delay", "_two")]
        if not previous:
            check(r["times"] == expected["times"], (c.name, "times"))
        for key in ("words", "lookups", "scores", "sent", "groups"):
            check(r[key] == expected[key], (c.name, key))
    return different


def main():
    from legacy_bot_sites import resolve_bot

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", type=Path, action="append", default=[])
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument(
        "--packed", action="store_true", help="expect packed params for --player"
    )
    ap.add_argument(
        "--mac",
        action="store_true",
        help="also check Mach-O call order, both architectures",
    )
    ap.add_argument(
        "--require-direct",
        action="store_true",
        help="require Instant::now/elapsed and the shutdown test on --player",
    )
    ap.add_argument("--json", type=Path)
    args = ap.parse_args()
    if args.require_direct and (not args.player or args.packed):
        ap.error("--require-direct needs expanded --player")
    if args.packed and not args.player:
        ap.error("--packed requires --player")
    images = player_elf_machines(args.previous, args.player)
    if images and set(images.values()) != {62}:
        ap.error("requires Linux x86-64 players")
    report = {}
    if args.mac:
        report["mach"] = mac_sites()
        print(
            "Mach-O static order:",
            len(report["mach"]),
            "methods across both architectures",
        )
    original = suite()
    report["linux"] = original
    print("Linux original:", len(original), "worker-to-sender observations")
    report["players"] = []
    for previous, paths in ((True, args.previous), (False, args.player)):
        for path in paths:
            sym = Symbols(path)
            sym = resolve_bot(sym, REF_CLOCK, previous or args.packed)
            if not previous and args.require_direct:
                check(direct_timer(sym), "missing direct timer")
            rows = suite(sym, previous, previous or args.packed)
            different = compare(rows, original, previous)
            report["players"].append(
                dict(path=str(path), sha256=sym.sha, previous=previous, rows=rows)
            )
            print(
                path,
                len(rows),
                "observed. Legacy divergences [name,original words,old words,sent differs]:",
                different,
            )
    if args.json:
        args.json.write_text(
            json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
        )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    main()
