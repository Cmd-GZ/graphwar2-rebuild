#!/usr/bin/env python3
"""Run the Linux mutation fixture and compare the actual vector lifetimes.

Players with mutate_function run the same 128 consecutive calls from the
initial seed. For earlier players exposing only replace_region, inject the
reference state after the branch draw and compare just the 56 replacements.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from function_mutation import OUT, cases, SEEDS, vector
from guest_random import attach, cursor
from linux_oracle import _require as check, emu
from mutation_sites import COLLECT, DROP, names
from player_machine import DI, SI, DX, CX, SP, Machine, linux_math_symbol, rustc_196

OWNER = "<gw2_rebuild::math_function::FunctionRandomizer>::"
WORDS = "::<gw2_rebuild::graphwar_function_evolutionator::Words>"
SELECT = {"delete", "empty_range", "empty_parent"}


class VM(Machine):
    def __init__(self, path=None):
        super().__init__(path or Path(emu.SO), reference=not path)
        self.rounding.update(
            {x: linux_math_symbol(self.libm, x) for x in ("exp", "log")}
        )
        thread, collect, drop, adjust = 0x750180, COLLECT, DROP, 0x4EE0E0
        self.entry = 0x4EE3A0
        self.split = False
        fine = 0x4EE720
        self.extra = ()
        if path:
            collect, drop = names("gw2_rebuild")
            # The collector can enter Drop directly or through drop glue.
            # The drain cursor and splice contents are checked at entry.
            if rustc_196(path):
                drop = drop.replace("drop_glue", "drop_in_place")
            else:
                direct = (
                    "<"
                    + drop.removeprefix("core::ptr::drop_glue::<")[:-1]
                    + " as core::ops::drop::Drop>::drop"
                )
                if any(n == direct for _, n in self.symbols):
                    drop = direct
            collect, drop = self.one(collect), self.one(drop)
            thread = self.one("rand::rngs::thread::thread_rng")
            suffix = (
                WORDS
                if any(n == OWNER + "adjust_tokens" + WORDS for _, n in self.symbols)
                else ""
            )
            self.split = not any(
                n == OWNER + "mutate_function" + suffix for _, n in self.symbols
            )
            self.entry = self.one(
                OWNER + ("replace_region" if self.split else "mutate_function") + suffix
            )
            fine = self.one(OWNER + "mutate_fine_tune" + suffix)
            if suffix:
                words = self.alloc(32)
                self.wr(words, bytes(32))
                self.extra = (words,)
            adjust = self.one(OWNER + "adjust_tokens" + suffix)
        if not self.split:
            self.trace(fine, self.fine)
        self.after_collect = None
        self.trace(collect, self.collect)
        self.trace(drop, self.drop)
        self.trace(adjust, self.adjust)
        self.rng, self.core = attach(self, thread, False, SEEDS[0])
        self.dst, self.src, self.mode = (self.alloc(32) for _ in range(3))
        # The full method consumes the sign draw before reading &self for
        # replacement or passing the owned vector to mutate_fine_tune.
        if not self.split:
            self.uc.hook_add(
                UC_HOOK_MEM_READ, self.read_mode, begin=self.mode, end=self.mode + 7
            )
        for op in ("alloc", "realloc", "dealloc"):
            pc = self.one("__rustc::__rust_" + op)
            self.hooks[pc] = self.memory(op, self.hooks[pc])

    def trace(self, pc, fn):
        self.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)

    def wq(self, p, n):
        self.wr(p, pack("<Q", n))

    def read_mode(self, u, access, addr, size, value, *_):
        check(addr == self.mode and size == 1, "mode byte")
        self.after_draw(True)

    def fine(self, u, *_):
        vec = u.reg_read(SI)
        check(
            u.reg_read(DI) == self.dst and self.rq(vec) == self.row["capacity"],
            "fine vector",
        )
        check(
            self.rq(vec + 8) == self.payload
            and vector(self, vec) == self.row["parent"],
            "fine parent",
        )
        self.after_draw(False)

    def after_draw(self, replacement):
        check(
            self.state is None and replacement == (self.row["branch"] in SELECT),
            "branch",
        )
        check(cursor(self, self.rng, self.core) == self.draw_index, "branch cost")
        used = self.rq(self.rng + 0x110)
        word = self.u32(self.rng + 16 + 4 * (used - 1))
        check((word < 1 << 31) == replacement, "branch sign")
        self.state = self.rd(self.rng, 0x168)

    def memory(self, op, inner):
        def handle(u):
            a, b, c, d = (u.reg_read(r) for r in (DI, SI, DX, CX))
            if op == "alloc":
                p = inner(u)
                self.labels[p] = len(self.labels)
                self.events.append((op, self.labels[p], a, b))
                return p
            if op == "dealloc":
                if self.removed and self.rq(self.removed + 8) == a:
                    check(
                        self.rq(self.removed) == self.row["removed_cap"],
                        "removed capacity",
                    )
                    check(
                        vector(self, self.removed).split() == self.deleted,
                        "removed bytes",
                    )
                    self.events.append(("removed", self.labels[a]))
                self.events.append((op, self.labels[a], b, c))
                return inner(u)
            p = inner(u)
            self.labels[p] = len(self.labels)
            self.events.append((op, self.labels[a], self.labels[p], b, c, d))
            return p

        return handle

    def addr(self, p):
        for base, (size, _) in self.blocks.items():
            if base <= p < base + size:
                return self.labels[base], p - base
        raise AssertionError(("outside active vectors", hex(p)))

    def host(self, u, name):
        if name in ("memcpy", "memmove") and u.reg_read(DX):
            self.events.append(
                (
                    name,
                    self.addr(u.reg_read(DI)),
                    self.addr(u.reg_read(SI)),
                    u.reg_read(DX),
                )
            )
        return super().host(u, name)

    def collect(self, u, *_):
        ret = self.rq(u.reg_read(SP))
        if self.after_collect is None:
            self.trace(ret, self.collected)
            self.after_collect = ret
        check(ret == self.after_collect, "collector call site")
        self.removed = u.reg_read(DI)
        a, b, owner, end, tail, new, first, cap, stop = unpack(
            "<9Q", self.rd(u.reg_read(SI), 72)
        )
        parent = self.row["parent"].split()
        i, j = self.row["cut"]
        check((a, b) == (self.payload + i * 16, self.payload + j * 16), "removed range")
        check(
            (self.rq(owner + 8), self.rq(owner + 16), end, tail)
            == (self.payload, i, j, len(parent) - j),
            "cut",
        )
        check(new == first and cap == self.row.get("region_cap", 0), "region layout")
        check(
            stop == first + 16 * len(self.row.get("region", "").split()),
            "replacement length",
        )
        self.deleted = parent[i:j]
        self.region = new
        self.region_n = (stop - first) // 16
        self.events.append(("collect", i, j))
        self.end = b

    def collected(self, *_):
        # The result slot may be recycled as the input to adjust_tokens.
        check(self.rq(self.removed) == self.row["removed_cap"], "collector capacity")
        check(vector(self, self.removed).split() == self.deleted, "collector contents")
        self.events.append(("collected", self.rq(self.removed)))

    def drop(self, u, *_):
        p = u.reg_read(DI)
        check(self.rq(p) == self.rq(p + 8) == self.end, "drain cursor")
        v = self.alloc(24)
        self.wr(
            v, pack("<3Q", self.row.get("region_cap", 0), self.region, self.region_n)
        )
        check(vector(self, v) == self.row.get("region", ""), "replacement bytes")
        self.events.append(("drop",))

    def adjust(self, u, *_):
        check((u.reg_read(SI) & 0xFF) == self.row["mode"], "adjust mode")
        p = u.reg_read(DX)
        tokens = self.row.get("region", "").split()
        if "cut" in self.row:
            i, j = self.row["cut"]
            parent = self.row["parent"].split()
            tokens = parent[:i] + tokens + parent[j:]
        check(vector(self, p).split() == tokens, "parent at adjustment")
        buf = self.rq(p + 8)
        self.removed = 0
        self.events.append(("adjust", self.labels.get(buf), self.rq(p)))
        check(
            len(self.blocks) == bool(self.rq(p))
            and (not self.rq(p) or buf in self.blocks),
            "live before adjust",
        )

    def run(self, i, inputs, row, state=None):
        mode, tags, cap = inputs
        self.row, self.state, self.removed = row, None, 0
        self.payload = self.new(cap * 16, 8) if cap else 8
        self.labels, self.events = {self.payload: 0}, []
        self.wr(
            self.payload, b"".join(pack("<Qd", t, k + 1.25) for k, t in enumerate(tags))
        )
        self.wr(self.src, pack("<3Q", cap, self.payload, len(tags)))
        self.wq(self.mode, mode)
        check(
            (mode, cap, vector(self, self.src))
            == (row["mode"], row["capacity"], row["parent"]),
            "fixture input",
        )
        if self.split:
            check(state and row["branch"] in SELECT, "replacement state")
            self.wr(self.rng, state)
            self.invoke(self.entry, self.dst, mode, self.src, *self.extra)
        else:
            self.draw_index = 1 if not i else cursor(self, self.rng, self.core) + 1
            self.invoke(self.entry, self.dst, self.mode, self.src, *self.extra)
            check(self.state is not None, ("missing branch", i))
            check(state is None or self.state == state, ("branch state", i))
        check(vector(self, self.dst) == row["tokens"], ("tokens", i))
        check(self.rq(self.dst) == row["result_cap"], ("capacity", i))
        check(
            cursor(self, self.rng, self.core) == row["words"]
            and self.rq(self.rng) == 2,
            ("words", i),
        )
        if self.rq(self.dst):
            p = self.rq(self.dst + 8)
            self.events.append(("result", self.labels[p]))
            self.discard(p, self.rq(self.dst) * 16, 8)
        check(not self.blocks, "leak")
        return self.events


def validate(row, events):
    branch = row["branch"]
    structural = [
        ev[0]
        for ev in events
        if ev[0] in ("collect", "drop", "collected", "removed", "adjust")
    ]
    wanted = [] if branch == "empty_parent" else ["collect", "drop", "collected"]
    if branch == "delete":
        wanted.append("removed")
    check(structural == wanted + ["adjust"], "lifetime")
    frees = [x[1] for x in events if x[0] == "dealloc"]
    if branch == "delete":
        event = next(i for i, x in enumerate(events) if x[0] == "removed")
        check(
            events[event + 1]
            == ("dealloc", events[event][1], row["removed_cap"] * 16, 8),
            "removed free",
        )
    if branch == "empty_parent":
        check(frees == ([0] if row["capacity"] else []), "parent free")


def test_controls(selected):
    empty_row, empty = next(
        (row, events)
        for _, _, row, _, events in selected
        if row["branch"] == "empty_parent" and row["capacity"]
    )
    deleted_row, deleted = next(
        (row, events) for _, _, row, _, events in selected if row["branch"] == "delete"
    )

    def verify(row, events, reason):
        try:
            validate(row, events)
        except AssertionError as err:
            check(err.args == (reason,), err)
        else:
            raise AssertionError(("false pass", reason))

    verify(empty_row, [e for e in empty if e[0] != "dealloc"], "parent free")
    verify(deleted_row, [e for e in deleted if e[0] != "drop"], "lifetime")
    verify(deleted_row, [e for e in deleted if e[0] != "dealloc"], "removed free")
    late = [e for e in deleted if e[0] != "removed"] + [
        next(e for e in deleted if e[0] == "removed")
    ]
    verify(deleted_row, late, "lifetime")
    print("4 malformed lifetime traces rejected")


def perturb(path, decoded):
    class WrongSign(VM):
        def after_draw(self, replacement):
            off = self.rng + 16 + 4 * self.rq(self.rng + 0x110) - 1
            self.wr(off, bytes([self.rd(off, 1)[0] ^ 128]))
            super().after_draw(replacement)

    class ExtraDraw(VM):
        def after_draw(self, replacement):
            self.wq(self.rng + 0x110, self.rq(self.rng + 0x110) + 1)
            super().after_draw(replacement)

    class WrongWidth(VM):
        def read_mode(self, u, access, addr, size, value, *_):
            super().read_mode(u, access, addr, size + 1, value)

    class StaleByte(VM):
        def after_draw(self, replacement):
            super().after_draw(replacement)
            self.state = self.state[:16] + bytes([self.state[16] ^ 1]) + self.state[17:]

    for ctor, index, reason in [
        (WrongSign, 0, "branch sign"),
        (ExtraDraw, 0, "branch cost"),
        (WrongWidth, 1, "mode byte"),
        (StaleByte, 0, ("branch state", 0)),
    ]:
        m = ctor(path)
        check(not m.split, "must use full method")
        for args in decoded[:index]:
            m.run(*args)
        try:
            m.run(*decoded[index])
        except AssertionError as exc:
            check(exc.args == (reason,), exc)
            print("rejected", ctor.__name__, exc)
        else:
            raise AssertionError(ctor.__name__)


def main():
    if not __debug__:
        raise SystemExit(
            "run without -O: guest_random and function_creation use assertions"
        )
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player", type=Path, action="append", required=True)
    ap.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="Require a separate replace_region in these libraries and the full method in each --player",
    )
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--trace", action="store_true")
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    reference = VM()
    selected, all_cases = [], []
    rows = [json.loads(s) for s in OUT.read_text().splitlines()]
    check(len(rows) == 128 and rows[-1]["words"] == 1565, "fixture coverage")
    for i, (inputs, row) in enumerate(zip(cases(), rows, strict=True)):
        events = reference.run(i, inputs, row)
        all_cases.append((i, inputs, row, reference.state, events))
        if row["branch"] in SELECT:
            selected.append(all_cases[-1])
            validate(row, events)
            if args.trace:
                print(i, row["branch"], events)
    check(
        Counter(r["branch"] for _, _, r, _, _ in selected)
        == dict(empty_parent=5, empty_range=29, delete=22),
        "branch coverage",
    )
    count = Counter(event[0] for *_, trace in selected for event in trace)
    check(
        count
        == dict(
            alloc=71,
            realloc=131,
            collect=51,
            collected=51,
            drop=51,
            memmove=49,
            dealloc=70,
            adjust=56,
            result=56,
            removed=22,
        ),
        "reference allocation events",
    )
    print("Linux reference 128 mutations, 56 replacement branches:", dict(count))
    fine_events = Counter(
        e[0]
        for _, _, r, _, trace in all_cases
        if r["branch"] not in SELECT
        for e in trace
    )
    check(
        fine_events == dict(result=69, realloc=31, memmove=100),
        "fine-tune allocation events",
    )
    print("72 fine-tune branches:", dict(fine_events))
    test_controls(selected)
    check(not set(args.previous).intersection(args.player), "overlapping player sets")
    for path in args.previous + args.player:
        vm = VM(path)
        check(vm.split == (path in args.previous), "wrong mutation entry")
        if args.negative and not vm.split:
            perturb(path, [row[:4] for row in all_cases[:2]])
        records = selected if vm.split else all_cases
        print(
            "replace_region" if vm.split else "mutate_function",
            hex(vm.entry),
            "extra arguments",
            len(vm.extra),
        )
        for i, inputs, row, state, events in records:
            trace = vm.run(i, inputs, row, state)
            if row["branch"] in SELECT:
                validate(row, trace)
            check(events == trace, ("branch", i, events, trace))
        print(
            "matched",
            len(records),
            "allocation traces including",
            len(selected),
            "replacement branches",
        )


if __name__ == "__main__":
    main()
