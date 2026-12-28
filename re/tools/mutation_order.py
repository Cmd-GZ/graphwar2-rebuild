#!/usr/bin/env python3
"""Check mutation argument order, vector returns and cut draws in local images.

All five originals are required. --previous and --player both require complete
Linux v0 methods. They differ in the expected input order and return slot.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
from itertools import product
import json
import math
from pathlib import Path
from struct import pack

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm, x86_const as x86

import function_mutation as fm
from guest_random import attach, cursor
from linux_oracle import _require as check
from randomizer_rng import METHODS, SITES
from splice_order import DI, SI, DX, OWNER as PLAYER, SELECT, VM, validate


class Order:
    """Observe the real arguments, including the caller's frame and return buffer."""

    def __init__(self, vm, sites, rng, previous=False, a64=False, base=0):
        self.vm, self.rng, self.previous, self.base = vm, rng, previous, base
        self.ip, self.sp = (
            (arm.UC_ARM64_REG_PC, arm.UC_ARM64_REG_SP) if a64 else (x86.UC_X86_REG_RIP, x86.UC_X86_REG_RSP)
        )
        # AArch64 uses X8 for the outer result and X0 for the three inner ones.
        self.outer = (
            (arm.UC_ARM64_REG_X8, arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1)
            if a64
            else (vm.ARGS[:3] if isinstance(vm, fm.WindowsMachine) else (DI, SI, DX))
        )
        self.inner = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2) if a64 else self.outer
        self.a64 = a64
        self.args = None
        check(all(a < b for a, b in zip(sites[:3], sites[1:4])), "method order")
        self.sites = dict(zip(("adjust", "mutate", "fine", "region"), sites[:4], strict=True))
        self.examples = set()
        # Install before the fine path can cache a shared return block.
        vm.uc.hook_add(UC_HOOK_CODE, self.returned, begin=sites[1] + 1, end=sites[2] - 1)
        for name, pc in self.sites.items():
            vm.uc.hook_add(UC_HOOK_CODE, self.enter, name, begin=pc, end=pc)

    def enter(self, uc, pc, size, name):
        sp = uc.reg_read(self.sp)
        if name == "mutate":
            args = tuple(map(uc.reg_read, self.outer))
            if self.args is None:
                self.args = args
                for kind, p, n in zip(("out", "mode", "parent"), args, (24, 1, 24), strict=True):
                    hook = UC_HOOK_MEM_WRITE if kind == "out" else UC_HOOK_MEM_READ
                    uc.hook_add(hook, self.access, kind, begin=p, end=p + n - 1)
            check(self.args == args, "argument addresses changed")
            self.top, self.header, self.return_pc = sp, None, None
            self.events, self.draws, self.locations = [], [], {}
            self.read_cursors, self.modes = set(), set()
            self.offsets = {"out": [], "mode": [], "parent": []}
            return
        dst, mode, src = map(uc.reg_read, self.inner)
        if name != "fine":
            self.modes.add(mode & 255)
        direct = dst == self.args[0]
        if not direct:
            low = sp if self.a64 else sp + 8
            check(low <= dst and dst + 24 <= self.top, (name, "outside mutation frame"))
        if name == "adjust":
            check(abs(src - dst) >= 24, "adjust input and output overlap")
            self.adjust = dst
            ret = uc.reg_read(arm.UC_ARM64_REG_LR) if self.a64 else self.vm.rq(sp)
            check(self.sites["mutate"] < ret < self.sites["fine"], "adjust return site")
            self.return_pc = ret
        self.events.append(name + ("_out" if direct else "_tmp"))
        self.draws.append(cursor(self.vm, *self.rng))

    def returned(self, uc, pc, *_):
        if pc != self.return_pc:
            return
        self.header = bytes(self.vm.rd(self.adjust, 24))
        self.events.append("returned")

    def access(self, uc, access, address, size, value, kind):
        pc = uc.reg_read(self.ip)
        start = address - self.args[("out", "mode", "parent").index(kind)]
        self.offsets[kind].extend(range(start, start + size))
        self.locations[kind, hex(pc - self.base)] = None
        if kind != "out":
            self.read_cursors.add(cursor(self.vm, *self.rng))
        else:
            owner = next((name for name in ("fine", "mutate", "adjust") if pc >= self.sites[name]), None)
            check(owner and pc < self.sites["region"], ("unexpected writer", hex(pc)))
            kind = owner + "_write"
        if not self.events or self.events[-1] != kind:
            self.events.append(kind)

    def finish(self, row, before):
        replacement = row["branch"] in SELECT
        n = len(row["parent"].split())
        for name, offsets in self.offsets.items():
            width = int(replacement) if name == "mode" else 24
            check(sorted(offsets) == list(range(width)), (before, name, offsets))
        check(self.read_cursors == {before + 1}, ("input draw", before, self.read_cursors))
        check(self.modes == ({row["mode"]} if replacement else set()), ("modes", self.modes))
        expected = ["parent", "fine_out", "fine_write"]
        if replacement:
            expected = ["mode", "parent"] if self.previous else ["parent", "mode"]
            if n < 20:
                expected += ["region_tmp"]
            expected += (
                ["adjust_out", "adjust_write", "returned"]
                if self.previous
                else ["adjust_tmp", "returned", "mutate_write"]
            )
            check(self.header == self.vm.rd(self.args[0], 24), ("adjust result not returned", self.events))
        check(self.events == expected, (before, "order", self.events, expected, list(self.locations)))
        cost = 5 if replacement and n >= 20 else 1
        check(
            self.draws[0] == before + cost and self.draws[0] <= self.draws[-1] <= row["words"],
            (before, "stage cursors", self.draws),
        )
        if replacement not in self.examples:
            print(" ", " ".join(expected), *self.locations)
            self.examples.add(replacement)
        return tuple(self.draws)


def divisions(vm, end):
    """Record both unsigned division operands and the stream cursor at each DIV."""
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    seen, widths = [], Counter()

    def observe(uc, pc, size, operand):
        bits, reg = operand
        low = x86.UC_X86_REG_RAX if bits == 64 else x86.UC_X86_REG_EAX
        high = x86.UC_X86_REG_RDX if bits == 64 else x86.UC_X86_REG_EDX
        check(uc.reg_read(high) == 0, "nonzero upper dividend")
        seen.append((bits, uc.reg_read(low), uc.reg_read(reg), cursor(vm, vm.rng, vm.core)))

    for ins in decoder.disasm(vm.rd(vm.entry, end - vm.entry), vm.entry):
        if ins.mnemonic == "div":
            bits = ins.operands[0].size * 8
            reg = getattr(x86, "UC_X86_REG_" + ins.op_str.upper())
            widths[bits] += 1
            vm.uc.hook_add(UC_HOOK_CODE, observe, (bits, reg), begin=ins.address, end=ins.address)
    check(widths == {32: 2, 64: 2}, ("division sites", widths))
    return seen


def cuts(vm, order, seen):
    # Nineteen EXPs and a final X. No repair or region draws, even at the last cut.
    n = 20
    tags = [12] * (n - 1) + [0]
    limits = (18, 19, 20, 2**32 - 1, 2**32, 2**64 - 1)
    counts, pairs, traces = Counter(), set(), []
    for step, (a, b) in enumerate(product((0, 1, 4, *limits), (0, 1, 2, *limits))):
        start, mode = (0, 1, 58, 59)[step % 4], step % 2
        # Fill five u32s in one block, including both nonnegative sign boundaries.
        vm.wq(vm.rng + 0x110, start)
        vm.wq(vm.core + 32, 4)
        vm.wq(vm.core + 56, 65536 - 256)
        vm.wr(vm.rng + 16 + 4 * start, pack("<IQQ", (0, 0x7FFFFFFF)[mode], a, b))
        i = a % n
        j = i + b % (n - i)
        row = dict(
            mode=mode,
            capacity=n,
            parent=" ".join(map(str, tags)),
            cut=[i, j],
            branch="delete" if i != j else "empty_range",
            result_cap=n,
            removed_cap=max(4, j - i) if i != j else 0,
            words=start + 5,
            tokens=" ".join(map(str, tags[:i] + tags[j:])),
        )
        seen.clear()
        # VM.run treats zero as a fresh stream and skips the pre-draw cursor check.
        events = vm.run(start, (mode, tags, n), row)
        validate(row, events)
        order.finish(row, start)
        expected = [(64 if x >> 32 else 32, x, divisor, start + 5) for x, divisor in ((a, n), (b, n - i))]
        check(seen == expected, ("cut draws", seen, expected))
        counts[tuple(item[0] for item in seen)] += 1
        pairs.add((i, j))
        traces.append(events)
    empty = sum(("collected", 0) in events for events in traces)
    check((len(traces), len(pairs), empty) == (81, 32, 33), "cut coverage")
    check(counts == {(32, 32): 49, (32, 64): 14, (64, 32): 14, (64, 64): 4}, "width coverage")
    print(" 81 cuts, 32 distinct, 33 empty, 48 delete, widths", dict(counts))
    return traces


def linux(rows, path=None, previous=False):
    vm = VM(path)
    check(not vm.split and not vm.extra, "full mutate_function without an injected RNG required")
    sites = [vm.one(PLAYER + m) for m in METHODS] if path else SITES["linux"]
    check(sites[1] == vm.entry, "mutation entry")
    print("previous" if previous else "player" if path else "original", hex(vm.entry))
    order = Order(vm, sites, (vm.rng, vm.core), previous)
    # The 128 seeded cases can cache DIV blocks before the synthetic cuts.
    seen = divisions(vm, sites[2])
    draws, traces = [], []
    for i, (inputs, row) in enumerate(zip(fm.cases(), rows, strict=True)):
        seen.clear()
        events = vm.run(i, inputs, row)
        if row["branch"] in SELECT:
            validate(row, events)
        stages = order.finish(row, rows[i - 1]["words"] if i else 0)
        draws.append(stages)
        if "cut" in row:
            n = len(inputs[1])
            i_cut, end = row["cut"]
            (_, a, d1, w1), (_, b, d2, w2) = seen
            check((d1, d2, w1, w2) == (n, n - i_cut, stages[-1], stages[-1]), ("cut order", i))
            check((a % d1, b % d2) == (i_cut, end - i_cut), ("remainders", i))
        else:
            check(not seen, ("unexpected cut", i))
        traces.append((vm.state, events, tuple(seen)))
    return draws, traces, cuts(vm, order, seen)


def other(rows, draws, label, vm, sites, heap=None, a64=False, base=0):
    rng = attach(vm, sites[-1], a64, fm.SEEDS[0])
    order = Order(vm, sites, rng, a64=a64, base=base)
    print(label, hex(sites[1] - base))

    def observed():
        for i, row in enumerate(fm.exercise(vm, sites[1], *rng, heap)):
            check(
                order.finish(rows[i], rows[i - 1]["words"] if i else 0) == draws[i],
                (label, i, "stage cursor mismatch"),
            )
            yield row

    fm.compare(label, observed(), rows)


def main():
    if not __debug__:
        raise SystemExit("run without -O: guest_random and function_mutation use assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--references-only", action="store_true", help="explicitly omit Linux players")
    parser.add_argument(
        "--previous", type=Path, action="append", default=[], help="expect mode first and direct adjustment"
    )
    parser.add_argument(
        "--player", type=Path, action="append", default=[], help="require original order and temporary slot"
    )
    args = parser.parse_args()
    players = args.previous + args.player
    if bool(players) == args.references_only:
        parser.error("supply --previous and/or --player, or use --references-only alone")
    for path in players:
        if not path.is_file():
            parser.error(f"missing Linux player: {path}")
    check(len({sha256(p.read_bytes()).digest() for p in players}) == len(players), "duplicate libraries")
    rows = [json.loads(line) for line in fm.OUT.read_text().splitlines()]
    sizes = [len(r["parent"].split()) for r in rows if r["branch"] in SELECT]
    check(
        (len(rows), rows[-1]["words"], len(sizes), sizes.count(0), sum(n >= 20 for n in sizes))
        == (128, 1565, 56, 5, 7),
        "fixture coverage",
    )
    reference = linux(rows)
    for path in players:
        gc.collect()
        check(
            linux(rows, path, path in args.previous) == reference,
            (path, "draws, states or allocation traces"),
        )
    gc.collect()
    other(rows, reference[0], "Android", fm.AndroidOracle(), SITES["android"], a64=True)
    gc.collect()
    win = fm.WindowsMachine()
    base = win.pe.image_base
    sites = [
        win.method(fm.OWNER, m, p) for m, p in zip(METHODS, (0x2F580, 0x2F820, 0x2FBA0, 0x30490), strict=True)
    ]
    other(rows, reference[0], "Windows", win, sites + [base + 0x4AFC20], win.memory_imports(), base=base)
    del win
    mac = fm.images()
    check(set(mac) == {"arm64", "x86_64"}, "missing macOS image")
    for arch, image in mac.items():
        gc.collect()
        vm = fm.MachMachine(image)
        heap = fm.mac_imports(vm, unary_math={"_exp": math.exp, "_log": math.log})
        other(rows, reference[0], "macOS " + arch, vm, SITES[arch], heap, arch == "arm64")
        del vm
    print(
        "5 originals,",
        len(args.previous),
        "previous,",
        len(args.player),
        "current: each ran 128 calls, 1565 words, 72 fine, 56 replacements (5 empty, 44 short, 7 long)",
    )


if __name__ == "__main__":
    main()
