#!/usr/bin/env python3
"""Test ARM64 name loads before and after a borrow and enter the busy landing pad.

The panic is intercepted. These tests cover the cleanup code reached with a
synthetic exception, not the platform unwinder or a live connection.
"""

import argparse

from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, arm64_const as arm
from android_grid import symbols
from v3_gap_b6_backend_drop import (
    parse_elf_eh_frame,
    parse_lsda,
    disasm_arm64,
    resolve_arm64_call,
)
import name_rank_dispatch as d
from player_machine import player_elf_machines

MARK = 0x61BACED


class Watch(d.Room):
    def __init__(self, path, role, *, id_before_len=False):
        assert not id_before_len or role == "early"
        super().__init__(True, path, role)
        self.id_before_len = id_before_len
        self.busy_cleanup = False
        self.timing = None
        g = self.g
        names = {s: p for p, _, s in symbols(g)}
        self.resume = names["_Unwind_Resume"]
        self.dealloc = names["__rustc::__rust_dealloc"]
        sec = g.secmap[".eh_frame"]
        start, end, lsda = parse_elf_eh_frame(
            g.data, sec["off"], sec["size"], sec["va"]
        )[g.remote]
        assert start == g.remote and end > start and lsda > 0
        self.rows = parse_lsda(g.rd(lsda, 16384), start, lsda)
        self.by_call = {
            i.address: resolve_arm64_call(i)
            for i in disasm_arm64(g.rd(start, end - start), start)
            if i.mnemonic == "bl"
        }
        self.panic = names["core::cell::panic_already_borrowed"]
        g.uc.hook_add(
            UC_HOOK_CODE, self.dealloc_args, begin=self.dealloc, end=self.dealloc
        )
        base_import = g._do_import

        def record(name):
            if self.busy_cleanup and name == "free":
                self.frees.append(g.uc.reg_read(arm.UC_ARM64_REG_X0))
            return base_import(name)

        g._do_import = record

    def verify_order(self, tag, missing, busy):
        super().verify_order(tag, missing, busy)
        if tag not in (59, 60):
            return
        self.verify_reads(tag, self.ops)

    def verify_reads(self, tag, ops):
        role = self.role
        first = {
            ("early", 59): [8, 16, 32, 24] if self.id_before_len else [8, 16, 24, 32],
            ("early", 60): [8, 16, 24, 32],
            ("split", 59): [8, 16, 32, 24],
            ("split", 60): [32, 8, 16],
            ("before-lock", 59): [8, 16, 24, 32],
            ("before-lock", 60): [32],
        }[role, tag]
        reread = (role == "before-lock" and tag == 59) or (
            role in ("before-lock", "split") and tag == 60
        )
        later = [8, 16, 24] if reread and ("call", "Name") in ops else []
        assert [v for k, v in ops if k == "input"] == [0, *first, *later], (
            role,
            tag,
            ops,
        )

    def pad(self, pc):
        [pad] = [
            lp for x, y, lp, action in self.rows if x <= pc < y and action == 0 and lp
        ]
        return pad

    def stop(self, u, *_):
        if not self.busy_cleanup:
            return super().stop(u)
        pc = u.reg_read(arm.UC_ARM64_REG_X30) - 4
        assert self.by_call[pc] == self.panic
        p, n, line, col = unpack("<QQII", self.g.rd(u.reg_read(self.args[0]), 24))
        assert n == len(b"src/graphwar_remote_event_handler.rs")
        assert self.g.rd(p, n) == b"src/graphwar_remote_event_handler.rs"
        pad = self.pad(pc)
        if not self.path:
            assert (pc, pad, line, col) == (0x3E8AC8, 0x3E96B0, 845, 22)
            assert self.pad(0x3E7040) == self.pad(0x3E88D8) == 0x3E9828
            assert self.pad(0x3E707C) == 0x3E90DC
            assert tuple(u.reg_read(arm.UC_ARM64_REG_X0 + i) for i in (21, 22, 25)) == (
                self.cap,
                self.ptr,
                1,
            )
        self.landings.append((pc, pad, line, col))
        self.at_panic = len(self.ops)
        u.reg_write(arm.UC_ARM64_REG_X0, MARK)
        u.reg_write(arm.UC_ARM64_REG_X1, 0)
        u.reg_write(arm.UC_ARM64_REG_PC, pad)

    def dealloc_args(self, u, *_):
        if self.busy_cleanup:
            self.releases.append(tuple(u.reg_read(r) for r in self.args[:3]))
            assert self.g.rq(self.rc["Name"]) == 1

    def changed(self, u, op, p, n, v, owner):
        if self.active and self.timing and owner == "Name":
            point = {(0, 2): "take", (16, d.MASK): "lock"}.get(
                (p - self.rc[owner], v & d.MASK)
            )
            if point == self.timing:
                assert not self.rewritten
                assert self.g.rq(self.event + 24) == 6
                self.g.wr(self.event + 24, pack("<Q", 3))
                self.rewritten = True
        super().changed(u, op, p, n, v, owner)

    def probe(self, tag, timing, expected):
        self.open()
        self.step(13, d.A)
        self.timing = timing
        self.rewritten = False
        self.tag = tag
        g = self.g
        ptr = g.alloc(13)
        g.wr(ptr, b"ABCDEF")
        g.wr(self.event, pack("<QQQQI", d.HIGH + tag, 13, ptr, 6, d.K) + bytes(36))
        self.ops, self.sites = [], []
        self.value = (expected, 13, ptr)
        self.expected = (60, d.K, self.value)
        self.changing = self.slot = self.store = self.outline = 0
        self.active = True
        if tag == 59:
            g.invoke(self.up, d.A, self.event, self.stream, g.client, g.modules)
        else:
            g.invoke(g.remote, self.event, g.client, g.modules)
        self.active = False
        assert self.rewritten and self.forwarded == self.value
        assert self.queued() == self.pending + [self.expected]
        d.check_name(self.forwarded, self.value, self.tables()["Name"][d.K])
        self.verify_order(tag, False, None)
        self.timing = None
        return self.forwarded[0]

    def cleanup(self, raw, cap):
        self.open()
        g = self.g
        assert len(raw) <= cap
        self.cap = cap
        self.ptr = ptr = g.alloc(cap) if cap else 1
        if raw:
            g.wr(ptr, raw)
        self.tag = 60
        self.changing = False
        self.store = self.slot = 0
        self.ops, self.sites, self.landings, self.frees, self.releases = (
            [],
            [],
            [],
            [],
            [],
        )
        self.at_panic = None
        g.wr(self.rc["Name"] + 16, pack("<Q", 1))
        g.wr(
            self.event, pack("<QQQQI", d.HIGH + 60, cap, ptr, len(raw), d.K) + bytes(36)
        )
        self.busy_cleanup = self.active = True
        result = g.call(
            g.remote,
            (self.event, g.client, g.modules),
            stop_at=self.resume,
            max_steps=1000000,
        )
        self.busy_cleanup = self.active = False
        assert g.uc.reg_read(arm.UC_ARM64_REG_PC) == self.resume and result == MARK
        assert self.by_call[g.uc.reg_read(arm.UC_ARM64_REG_X30) - 4] == self.resume
        assert self.releases == ([(ptr, cap, 1)] if cap else [])
        assert self.frees == ([ptr] if cap else [])
        assert g.rq(self.rc["Name"]) == g.rq(self.rc["Name"] + 16) == 1
        assert self.tables()["Name"] == {} and self.queued() == []
        [(pc, pad, line, col)] = self.landings
        d.check_order(self.ops[: self.at_panic], 60, self.role, False, "Name")
        remain = self.ops[self.at_panic :]
        assert [op for op in remain if op[0] != "input"] == [("Name", "drop")]
        assert self.ops.count(("input", 24)) == int(self.role == "early")
        after = [v for k, v in remain if k == "input"]
        assert after == (
            ([8, 16] if cap else [8]) if self.role == "before-lock" else []
        ), after
        print(
            "after-panic input PCs",
            *[
                f"+{v}@{pc}"
                for (k, v), pc in zip(remain, self.sites[self.at_panic :], strict=True)
                if k == "input"
            ],
        )
        print(
            f"cleanup {pc:#x}->{pad:#x} {line}:{col} len={len(raw)} cap={cap} dealloc={len(self.releases)} free={len(self.frees)} reads_after_panic={[v for k, v in remain if k == 'input']}"
        )

    def negative(self):
        # O2 ARM shares the 60 trace with the Linux diagnostic. Distinguish via 59.
        super().negative()
        ops59, _ = self.logs[59, False, None]
        ops60, _ = self.logs[60, False, None]
        accepted = []
        for role in ["before-lock", "early", "split", "deferred"]:
            try:
                d.check_order(ops59, 59, role, False, None)
                d.check_order(ops60, 60, role, False, None)
            except AssertionError:
                continue
            accepted.append(role)
        assert accepted == [self.role], accepted
        if self.role == "early":
            # Both early traces read all four fields before borrowing Player.
            bad = ops59.copy()
            i, j = bad.index(("input", 24)), bad.index(("input", 32))
            bad[i], bad[j] = bad[j], bad[i]
            d.check_order(bad, 59, "early", False, None)
            try:
                self.verify_reads(59, bad)
            except AssertionError:
                print("rejected swapped 59 length and ID")
            else:
                raise AssertionError("accepted wrong early order for 59")
        if self.role == "before-lock":
            for i, op in enumerate(ops59):
                bad = ops59[:i] + ops59[i + 1 :]
                try:
                    d.check_order(bad, 59, "before-lock", False, None)
                except AssertionError:
                    continue
                raise AssertionError(("unexpected accepted deletion", i, op))
            print("rejected", len(ops59), "single deletions of 59 operations")
            bad = ops59.copy()
            i = bad.index(("Name", "lock"))
            assert bad[i - 1] == ("input", 24)
            bad[i - 1], bad[i] = bad[i], bad[i - 1]
            try:
                d.check_order(bad, 59, "before-lock", False, None)
            except AssertionError:
                print("rejected 59 length moved across the borrow word")
            else:
                raise AssertionError("accepted late 59 in ARM O2")
        print("rejected 3 wrong paired 59/60 roles")


def inspect(path, role, negative, *, id_before_len=False):
    w = Watch(path, role, id_before_len=id_before_len)
    w.run(negative)
    ops, sites = w.logs[59, False, None]
    print("tag 59", *(f"{pc}/{k}:{v}" for (k, v), pc in zip(ops, sites, strict=True)))
    result = {}
    for tag in (59, 60):
        for point in ("take", "lock"):
            late = d.uses_late_name(tag, role) or (
                role == "before-lock" and tag == 59 and point == "take"
            )
            result[tag, point] = w.probe(tag, point, b"ABC" if late else b"ABCDEF")
    print("only length at take/lock:", result)
    for s, cap in ((b"ABCDEF", 13), (b"", 13), (b"", 0)):
        w.cleanup(s, cap)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--early", type=Path, action="append", default=[])
    parser.add_argument("--before-lock", type=Path, action="append", default=[])
    parser.add_argument(
        "--early-id-before-len",
        type=Path,
        action="append",
        default=[],
        help="Require early reads with ID before length on 59 only.",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    machines = player_elf_machines(
        args.player, args.early, args.before_lock, args.early_id_before_len
    )
    if any(m != 183 for m in machines.values()):
        parser.error("expected ARM64 inputs")
    inspect(None, "split", args.negative)
    for paths, role in (
        (args.player, "split"),
        (args.early, "early"),
        (args.before_lock, "before-lock"),
    ):
        for path in paths:
            inspect(path, role, args.negative)
    for path in args.early_id_before_len:
        inspect(path, "early", args.negative, id_before_len=True)


if __name__ == "__main__":
    main()
