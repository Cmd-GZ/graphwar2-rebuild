#!/usr/bin/env python3
"""Trace the two Linux server handler construction borrows in guest memory.

Enter at the return from new_cyclic_in, before the first borrow. Replace
set_nonblocking and subscribe_to_event at their entries. Stop before unwinding
or immediately after the second guard drops. The synthetic borrow conflicts
exercise the guards; they make no claim about natural reachability.
"""

import argparse
import csv
from pathlib import Path
import struct

from capstone.x86_const import X86_OP_MEM, X86_OP_REG, X86_REG_RSP, X86_REG_RDI, X86_REG_RSI
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RBX as BX
from listener_paths import linux_legacy_paths
from player_transport_names import legacy_listener_constructor
from player_machine import AX, CX, DI, DX, IP, R8, SI, SP, Machine
from linux_oracle import REF_DIR, REPO_ROOT, _require as check
from v3_gap_b6_backend_drop import disasm_x64, resolve_x64_call

MODULE = "graphwar_server_connection_handler"
SOURCE = f"src/{MODULE}.rs"
MASK = (1 << 64) - 1
MESSAGE = b"Cannot set server tcp stream non-blocking"


def q(*values):
    return struct.pack("<" + "Q" * len(values), *(v & MASK for v in values))


def signed(value):
    return (value + (1 << 63)) % (1 << 64) - (1 << 63)


def expected_subscriptions():
    path = REPO_ROOT / "re/fixtures" / "subscriber_slots.tsv"
    with path.open(encoding="utf8") as f:
        rows = [r for r in csv.DictReader(f, delimiter="\t") if r["module"] == MODULE]
    expected = [
        (name, int(r["linux_vt"], 16), int(r["linux_body"], 16))
        for r in rows
        for name in r["consumer"].split(",")
    ]
    check(len(rows) == 7 and len(expected) == 43, "subscriber slots")
    return expected


def constructor(name):
    prefix = f"gw2_rebuild::{MODULE}::GraphwarServerConnectionHandler"
    return (
        legacy_listener_constructor(name)
        or name == f"<{prefix}>::new"
        or name.startswith(f"<{prefix}>::new::<")
    )


def player_entry(m, nonblock):
    """Find the return from cyclic allocation and the saved event-handler pointer."""
    [(pc, name)] = {(a, n) for a, n in m.symbols if constructor(n)}
    end = min(a for a, _ in m.symbols if a > pc)
    code = disasm_x64(m.rd(pc, end - pc), pc)
    calls = [
        (i, resolve_x64_call(i, m.relative_slots)) for i in code if i.mnemonic == "call"
    ]
    [k] = [j for j, (_, dst) in enumerate(calls) if dst and dst[0] == nonblock]
    check(k > 0, "missing cyclic allocation")
    alloc, dest = calls[k - 1]
    check(
        dest and any(p == dest[0] and "::new_cyclic_in" in n for p, n in m.symbols),
        hex(alloc.address),
    )
    # The old tuple result used a hidden return slot. The shorter
    # io::Result uses both return registers, freeing RDI for the handler.
    if legacy_listener_constructor(name):
        compact = linux_legacy_paths(m, pc)[1] is not None
    else:
        compact = name.endswith(">::new")
    register = X86_REG_RDI if compact else X86_REG_RSI
    saved = []
    for i in code:
        if i.mnemonic == "call" or i.mnemonic.startswith("j"):
            break
        if i.mnemonic == "mov":
            dst, src = i.operands
            if (
                dst.type == X86_OP_MEM
                and dst.mem.base == X86_REG_RSP
                and not dst.mem.index
                and src.type == X86_OP_REG
                and src.reg == register
            ):
                saved.append(dst.mem.disp)
    [disp] = saved
    return alloc.address + alloc.size, disp


class Done(Exception):
    pass


class Loans(Machine):
    def __init__(self, path, previous):
        self.original = path is None
        super().__init__(
            path or REF_DIR / "game/libgraphwarrust.so", reference=self.original
        )
        self.loan = 1 if previous else -1
        self.rc = self.alloc(160)
        self.sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        if self.original:
            check(self.rq(0x9BAC98) == 0x3C2530, "relocation control")
            self.start = 0x4507B5
            self.handler = self.sp + 0x58
            nonblock = self.rq(0x9BBCE0)
            subscribe = self.rq(0x9BAC88)
        else:
            nonblock = self.one("<std::net::tcp::TcpListener>::set_nonblocking")
            names = {
                a
                for a, n in self.symbols
                if n.endswith(
                    (
                        "::GraphwarEventHandler>::subscribe_to_event",
                        "::GraphwarEventHandler::subscribe_to_event",
                    )
                )
            }
            [subscribe] = names
            self.start, self.spill = player_entry(self, nonblock)
            self.handler = self.alloc(128)
        self.expected = expected_subscriptions()
        self.saved = self.uc.context_save()

        def install(pc, fn):
            check(pc not in self.hooks, hex(pc))
            self.hooks[pc] = fn
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

        install(nonblock, self.nonblock)
        install(subscribe, self.subscribe)
        for kind, slot, name in (
            ("exclusive", 0x9BA6D0, "core::cell::panic_already_borrowed"),
            ("shared", 0x9BA878, "core::cell::panic_already_mutably_borrowed"),
            ("expect", 0x9BA678, "core::result::unwrap_failed"),
        ):
            install(
                self.rq(slot) if self.original else self.one(name),
                lambda u, k=kind: self.panic(u, k),
            )
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.write, begin=self.rc + 16, end=self.rc + 23
        )
        self.uc.hook_add(
            UC_HOOK_CODE, self.stop, begin=self.start, end=self.start + 4096
        )
        print(
            f"  start={self.start:#x} nonblock={nonblock:#x} subscribe={subscribe:#x}"
        )

    def write(self, u, _kind, addr, size, value, _):
        check((addr, size) == (self.rc + 16, 8), "guard width")
        self.writes.append((u.reg_read(IP), signed(value)))

    def stop(self, u, pc, _size, _):
        if len(self.writes) == 4 and len(self.subs) == 43:
            self.outcome = "returned"
            raise Done

    def nonblock(self, u):
        check((u.reg_read(DI), u.reg_read(SI) & 255) == (self.rc + 144, 1), "listener")
        check(not self.subs and len(self.writes) == 1, "set_nonblocking order")
        check(self.nb is None, "repeated set_nonblocking")
        self.nb = signed(self.rq(self.rc + 16))
        if self.between:
            # Synthesize an additional reader or writer, leaving the guest
            # to drop the first guard and evaluate the next guard itself.
            self.wr(self.rc + 16, q(self.nb + self.between))
        # A nonzero marker only. Stop at unwrap_failed, before displaying the error.
        return 2 if self.error else 0

    def subscribe(self, u):
        h, name, n, capture, vt = (u.reg_read(r) for r in (DI, SI, DX, CX, R8))
        check(
            h == self.handler and self.nb is not None and len(self.writes) == 3,
            "subscribe order",
        )
        check(
            self.blocks.get(capture) == (8, 8) and self.rq(capture) == self.rc,
            "weak capture",
        )
        check(self.rq(self.rc + 8) == len(self.subs) + 3, "weak count")
        check((self.rq(vt + 8), self.rq(vt + 16)) == (8, 8), "closure layout")
        check(
            signed(self.rq(self.rc + 16)) == self.loan + self.before + self.between,
            "subscriber borrow",
        )
        self.subs.append((self.rd(name, n).decode(), vt, self.rq(vt + 32)))
        return 0

    def panic(self, u, kind):
        if kind == "expect":
            check(self.rd(u.reg_read(DI), u.reg_read(SI)) == MESSAGE, "failure message")
            check(self.rq(u.reg_read(DX)) == 2, "synthetic failure")
        loc = u.reg_read(R8 if kind == "expect" else DI)
        ptr, n, line, col = struct.unpack("<QQII", self.rd(loc, 24))
        check(self.rd(ptr, n).decode() == SOURCE, "panic source")
        self.site = line, col
        self.outcome = kind
        raise Done

    def case(self, before=0, between=0, error=False):
        self.before, self.between, self.error = before, between, error
        self.nb = self.site = self.outcome = None
        self.subs, self.writes = [], []
        self.uc.context_restore(self.saved)
        self.wr(self.rc, q(1, 2, before, self.rc))
        self.wr(self.sp, bytes(4096))
        if not self.original:
            self.wr(self.sp + self.spill, q(self.handler))
        else:
            # Original 0x450267 retains the length slot of the first (ptr, len) pair.
            self.uc.reg_write(BX, self.sp + 0x150)
        self.uc.reg_write(SP, self.sp)
        self.uc.reg_write(AX, self.rc)
        try:
            self.uc.emu_start(self.start, self.RET_SENTINEL, count=100000)
        except Done:
            pass
        check(self.outcome, ("guest did not stop", hex(self.uc.reg_read(IP))))
        entry_fail = before != 0 and (self.loan < 0 or before < 0)
        second_fail = between != 0 and (self.loan < 0 or between < 0)
        panic = "shared" if self.loan == 1 else "exclusive"
        count = before + between
        expected_nb = None if entry_fail else before + self.loan
        if entry_fail:
            outcome, writes, final = panic, [], before
        elif error:
            outcome, writes, final = "expect", [self.loan], self.loan
        elif second_fail:
            outcome, writes, final = panic, [self.loan, between], between
        else:
            outcome, writes, final = (
                "returned",
                [before + self.loan, count, count + self.loan, count],
                count,
            )
        check(
            (self.outcome, self.nb) == (outcome, expected_nb), (self.outcome, self.nb)
        )
        check(
            [v for _, v in self.writes] == writes
            and signed(self.rq(self.rc + 16)) == final,
            self.writes,
        )
        n = 43 if outcome == "returned" else 0
        check(
            len(self.subs) == n
            and self.rq(self.rc) == 1
            and self.rq(self.rc + 8) == n + 2,
            "captures",
        )
        if n:
            if self.original:
                check(self.subs == self.expected, "reference subscription drift")
            else:
                check(
                    [s[0] for s in self.subs] == [s[0] for s in self.expected],
                    "subscriber order",
                )
                for i in (1, 2):
                    check(
                        shape(self.subs, i) == shape(self.expected, i),
                        ("subscriber grouping", i),
                    )
        print(
            f"  before={before:+d} between={between:+d} error={error} "
            f"nonblock={self.nb} n={n} {outcome} {self.site} "
            f"guards={[(hex(pc), v) for pc, v in self.writes]}"
        )
        return self.site

    def check_all(self):
        self.case()
        a, b = self.case(-1), self.case(between=-1)
        check(self.case(1) == (a if self.loan == -1 else None), "first conflict")
        check(
            self.case(between=1) == (b if self.loan == -1 else None), "second conflict"
        )
        failure = self.case(error=True)
        check(a < failure < b, "panic location order")
        if self.original:
            check(
                (a, failure, b) == ((68, 28), (68, 76), (70, 28)), "reference locations"
            )
        return a, failure, b


def shape(rows, column):
    data = [s[column] for s in rows]
    return [data.index(x) for x in data]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", default=[])
    ap.add_argument("--previous", type=Path, action="append", default=[])
    args = ap.parse_args()
    Loans(None, False).check_all()
    for previous, paths in ((True, args.previous), (False, args.player)):
        for path in paths:
            Loans(path, previous).check_all()
    print(
        f"PASS 6 cases/image: 1 original, {len(args.previous)} previous, {len(args.player)} current"
    )


if __name__ == "__main__":
    main()
