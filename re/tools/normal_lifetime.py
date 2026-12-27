#!/usr/bin/env python3
"""Check which token stores happen before dropping a temporary ThreadRng.

Invoke three Linux FunctionRandomizer methods directly. Keep an external
handle from warm-up so the stable TLS + observer count is 2. Follow reads
of the normal sampler's X table independently of function inlining.
"""

import argparse
import gc
import hashlib
from pathlib import Path
import struct
from unittest.mock import patch

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP as IP

from bot_worker_entropy import AX, DI, DX, SI, SP, Symbols
from function_creation import vector
from guest_random import cursor
from linux_oracle import LinuxOracle, SHA256, _require as check, emu
from normal_oracle import TABLES
from random_stream_oracle import SEEDS, Stream
from randomizer_rng import METHODS, SITES, THREAD

# Linux call sites: sample return -> (temporary handle release, role).
SAMPLES = {
    0x4EE881: (0x4EE903, "x"),
    0x4EEBFF: (0x4EEC84, "y"),
    0x4EEB9C: (0x4EEBD1, "scale"),
    0x4EED40: (0x4EED73, "replace"),
    0x4EE26E: (0x4EE281, "pad"),
    0x4EF068: (0x4EF073, "length"),
    0x4EF1DC: (0x4EF1EF, "constant"),
}


class Library(LinuxOracle):
    def __init__(self, path):
        names = Symbols(path)
        with patch.object(emu, "SO", str(path)):
            emu.Emu.__init__(self)
        check(hashlib.sha256(self.data).hexdigest() == names.sha, "player changed")
        self.sha = names.sha
        self.getter = names.one(THREAD)
        self.x_table = names.one("rand_distr::ziggurat_tables::ZIG_NORM_X")
        self.methods = []
        for method in METHODS:
            (addr,) = {
                a
                for a, n in names.symbols
                if n
                in (
                    f"<gw2_rebuild::math_function::FunctionRandomizer>::{method}",
                    f"gw2_rebuild::math_function::FunctionRandomizer::{method}",
                )
            }
            self.methods.append(addr)
        # Observe a separate sample entry if the compiler retains one.
        self.samples = {
            a
            for a, n in names.symbols
            if (
                n == "gw2_rebuild::math_function::normal"
                or (n.startswith("<rand_distr::normal::") and ">>::sample" in n)
            )
        }
        self.reads = []
        for addr, name in self.imports.copy().items():
            if name in (
                "getrandom",
                "syscall",
                "__cxa_thread_atexit_impl",
                "pthread_atfork",
                "__register_atfork",
            ):
                del self.imports[addr]
                self.hook(
                    addr,
                    {"syscall": self.syscall, "getrandom": self.getrandom}.get(name, lambda _: 0),
                )
        self.ptr = self.invoke(self.getter)
        check([n for n in self.reads if n] == [32], self.reads)

    def syscall(self, uc):
        check(uc.reg_read(DI) == 318, "unexpected syscall")
        return self.entropy(uc.reg_read(SI), uc.reg_read(DX))

    def getrandom(self, uc):
        return self.entropy(uc.reg_read(DI), uc.reg_read(SI))

    def entropy(self, p, n):
        check(n in (0, 32), "unexpected entropy request")
        self.reads.append(n)
        if n:
            self.wr(p, SEEDS[0])
        return n


def reference():
    m = Stream()
    m.sha, m.ptr, m.getter = SHA256, m.rc, SITES["linux"][-1]
    m.methods = SITES["linux"][:4]
    m.x_table, m.samples = TABLES["ZIG_NORM_X"], {0x4625B0}
    return m


class Trace:
    def __init__(self, m, table, verbose):
        self.m = m
        self.verbose = verbose
        check(m.rd(m.x_table, len(table)) == table, "normal table")
        check(m.rq(m.ptr) == 2, "expected warm thread handle")
        self.waiting = self.sampling = None
        self.roles = set()
        m.uc.hook_add(UC_HOOK_CODE, self.enter)
        m.uc.hook_add(
            UC_HOOK_MEM_READ,
            self.sampled,
            begin=m.x_table,
            end=m.x_table + len(table) - 1,
        )
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE,
            self.write,
            begin=emu.HEAP,
            end=emu.HEAP + emu.HEAP_SZ - 1,
        )
        self.real_import = m._do_import
        m._do_import = self.imported

    def log(self, name, arg=None):
        self.events.append((name, self.m.uc.reg_read(IP), arg))

    def enter(self, u, pc, *_):
        m = self.m
        if pc == m.getter:
            check(self.waiting is None and m.rq(m.ptr) == 2, "nested getter")
            self.waiting = m.rq(u.reg_read(SP))
            self.log("get", self.waiting)
        elif pc == self.waiting:
            check(u.reg_read(AX) == m.ptr and m.rq(m.ptr) == 3, "wrong temporary")
            self.waiting = None
            self.log("got")
        if pc in m.samples:
            check(self.sampling is None, "nested sample")
            self.sampling = m.rq(u.reg_read(SP))
            self.log("sample", self.sampling)
        elif pc == self.sampling:
            self.log("return")
            self.sampling = None

    def sampled(self, u, kind, addr, size, value, _):
        check(self.m.rq(self.m.ptr) == 3 and size == 8, "sample without temporary")
        self.log("x", (addr - self.m.x_table) // 8)

    def write(self, u, kind, addr, size, value, _):
        m = self.m
        if addr == m.ptr:
            check(
                size == 8 and (m.rq(addr), value) in ((2, 3), (3, 2)),
                "unexpected count",
            )
            self.log("open" if value == 3 else "drop")
        elif addr == self.src + 16:
            check(size == 8, "length width")
            self.log("len", value)
        elif self.base <= addr < self.base + self.cap * 16:
            offset = addr - self.base
            check(size == 8 and offset % 8 == 0, "token store")
            self.log("bits" if offset % 16 else "tag", (offset // 16, value & (2**64 - 1)))

    def imported(self, pc):
        m = self.m
        u = m.uc
        name = m.imports[pc].split("@")[0]
        a, b, c = map(u.reg_read, (DI, SI, DX))
        if name == "memmove":
            check(b == self.base and a == b + 16 and c in (16, 32), "insert move")
            self.log("move", c)
        if name in ("malloc", "realloc"):
            if name == "malloc":
                check(self.cap == 0, "new vector")
                size = a
            else:
                check(a == self.base and self.cap > 0, "old vector")
                size = b
            check(size % 16 == 0 and size > self.cap * 16, "growth size")
            self.cap = size // 16
            self.log("grow", self.cap)
            self.real_import(pc)
            self.base = u.reg_read(AX)
        else:
            self.real_import(pc)

    def run(self, key, cap, prior):
        m = self.m
        self.events = []
        self.src = m.alloc(24)
        dst = m.alloc(24)
        self.cap = cap
        self.base = m.alloc(cap * 16) if cap else 8
        fine = key in ("x", "y", "replace", "scale")
        if fine:
            m.wr(self.base, struct.pack("<Qd", {"x": 0, "y": 1}.get(key, 17), 5.0))
        m.wr(self.src, struct.pack("<3Q", cap, self.base, int(fine)))
        if fine:
            m.invoke(m.methods[2], dst, self.src)
        elif key == "pad":
            m.invoke(m.methods[0], dst, 0, self.src)
        else:
            m.invoke(m.methods[3], dst, 0)
        check(self.waiting is None and self.sampling is None, "unfinished call")
        check(m.rq(dst) == self.cap and m.rq(dst + 8) == self.base, "output allocation")
        check(m.rq(m.ptr) == 2, "temporary leaked")
        result = vector(m, dst)
        fields = result.split()
        used = cursor(m, m.ptr, m.ptr + 0x120)
        if self.verbose:
            print(key, cap, result, used)
            print(
                " ".join(
                    f"{name}@{pc:x}" + (f"={arg}" if arg is not None else "")
                    for name, pc, arg in self.events
                )
            )
        return result, self.cap, used, self.verify(key, cap, fields, prior)

    def verify(self, key, cap, fields, prior):
        # A token's inactive payload can contain arbitrary bits. Retain its
        # write position but compare the bit pattern only on a CONST.
        used = 0
        order, trace, returns = [], [], []
        active = False
        for pos, (name, pc, arg) in enumerate(self.events):
            if name == "sample":
                continue
            if name == "return":
                returns.append((pos, pc))
                continue
            if name == "tag":
                active = arg[1] == 17
            elif name == "bits" and not active:
                arg = (arg[0], None)
            elif name == "get":
                arg = None
                used += 1
            order.append(name)
            trace.append((name, arg))
        inserts = key in ("x", "y")
        held = inserts or key in ("replace", "scale")
        offsets = [i for i, step in enumerate(order) if step == "x"]
        check(len(offsets) % 2 == 0, "incomplete normal table pair")
        draws = offsets[::2]
        expected = [key]
        if key == "region":
            expected = ["length"] + ["constant" for token in fields if token.startswith("17:")]
        check(len(draws) == len(expected), (key, draws, expected))
        check(
            [item for item in order if item in ("get", "open", "got", "drop")]
            == ["get", "open", "got", "drop"] * used,
            "unbalanced handles",
        )
        for i, role in zip(draws, expected, strict=True):
            self.roles.add(role)
            check(
                order[i - 3 : i + 2] == ["get", "open", "got", "x", "x"],
                "sample interval",
            )
            check(trace[i + 1][1] == trace[i][1] + 1, "normal table pair")
            write = []
            if inserts:
                write = (["grow"] if cap == 1 else []) + ["move", "tag", "bits", "len"]
            elif held:
                write = ["tag", "bits"]
            elif key == "pad":
                write = (["grow"] if not cap else []) + ["tag", "bits", "len"]
            after = write + ["drop"] if held and not prior else ["drop"] + write
            check(
                order[i + 2 : i + 2 + len(after)] == after,
                ("sample lifetime", key, cap, after, order),
            )
            if held or key == "pad":
                at = order.index("tag", i + 2)
                token = fields[int(inserts)]
                check(token.startswith("17:"), (role, fields))
                value = int(token[3:], 16)
                check(
                    trace[at : at + 2] == [("tag", (0, 17)), ("bits", (0, value))],
                    "constant store",
                )
                if inserts:
                    check(trace[at + 2] == ("len", 2), "first insertion")
        if self.m.sha == SHA256:
            check(len(returns) == len(expected), "missing reference entry")
            for (pos, addr), role in zip(returns, expected, strict=True):
                release, actual = SAMPLES[addr]
                check(actual == role, ("unexpected reference site", hex(addr), role))
                check(
                    [name for name, _, _ in self.events[pos - 3 : pos]] == ["sample", "x", "x"],
                    "reference sample did not return after X",
                )
                drop = next(pc for name, pc, _ in self.events[pos:] if name == "drop")
                check(drop == release, ("reference release site", hex(drop), role))
        elif returns:
            check(len(returns) == len(expected), "incomplete sample trace")
        return trace


# A single synthetic stream. For each insertion, force growth on the
# first insert, then on the second, then provide room for both.
CASES = [
    ("x", 1),
    ("y", 1),
    *(("scale", 1) for _ in range(4)),
    ("replace", 1),
    ("pad", 0),
    ("region", 0),
    ("pad", 1),
    ("region", 0),
    ("x", 2),
    ("y", 2),
    ("x", 3),
    ("y", 3),
]


def exercise(m, table, verbose, prior=False, truth=None):
    runner = Trace(m, table, verbose)
    rows = []
    warmup = m.reads.copy()
    for i, (key, cap) in enumerate(CASES):
        row = runner.run(key, cap, prior)
        if truth is not None:
            check(
                row[:3] == truth[i][:3],
                ("tokens, capacity or cursor", key, cap, row[:3]),
            )
            expected = truth[i][3].copy()
            if prior and key in ("x", "y", "scale", "replace"):
                # Only move the expected drop. Keep the observed trace intact.
                turn = next(k for k, (name, _) in enumerate(expected) if name == "x") + 2
                expected.insert(turn, expected.pop(expected.index(("drop", None), turn)))
            check(row[3] == expected, ("operations", key, cap, row[3]))
        rows.append(row)
    check(m.reads == warmup, "unexpected entropy call during sample")
    check(runner.roles == {role for _, role in SAMPLES.values()}, "missing normal site")
    ops = [name for row in rows for name, arg in row[3]]
    counts = (
        len(rows),
        rows[-1][2],
        ops.count("got"),
        ops.count("x") // 2,
        ops.count("grow"),
        ops.count("move"),
    )
    check(counts == (15, 91, 63, 17, 10, 12), counts)
    print("calls/words/getters/samples/grows/moves", *counts)
    return rows


def negatives():
    """Reorder a release, drop a getter, and corrupt one table read per case."""
    m = reference()
    source = Trace(m, m.rd(m.x_table, 257 * 8), False)
    count = 0
    for key, cap in CASES:
        text = source.run(key, cap, False)[0]
        original = source.events

        def rejected(events, expected):
            source.events = events
            try:
                source.verify(key, cap, text.split(), False)
            except AssertionError as exc:
                check(expected in str(exc), (key, expected, exc))
                print(key, cap, "rejected", expected)
            else:
                raise AssertionError((key, "accepted", expected))
            finally:
                source.events = original

        names = [v[0] for v in original]
        end = names.index("return")
        dropped = names.index("drop", end)
        earlier = original.copy()
        # Shift only the drop across the first operation after a sample.
        if dropped == end + 1:
            if key == "region":
                pos = names.index("get", end)
                earlier.insert(pos + 1, earlier.pop(dropped))
                rejected(earlier, "unbalanced handles")
            else:
                earlier.insert(end + 2, earlier.pop(dropped))
                rejected(earlier, "sample lifetime")
        else:
            earlier.insert(end + 1, earlier.pop(dropped))
            rejected(earlier, "sample lifetime")
        # Lose the first getter and falsify the first X table lookup.
        j = names.index("got")
        rejected(original[:j] + original[j + 1 :], "unbalanced handles")
        j = names.index("x")
        wrong = original.copy()
        name, pc, value = wrong[j]
        wrong[j] = name, pc, value + 1
        rejected(wrong, "normal table pair")
        count += 3
    print("Trace changes rejected", count)
    check(count == 45, count)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="expect an early drop on all 11 fine-tune calls",
    )
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--negative", action="store_true", help="reject 45 altered traces")
    args = parser.parse_args()
    if not __debug__:
        parser.error("the upstream RNG control requires assertions")
    if args.negative:
        negatives()
    m = reference()
    table = m.rd(m.x_table, 257 * 8)
    print("Linux", m.sha)
    truth = exercise(m, table, args.trace)
    del m
    gc.collect()
    for prior, paths in ((False, args.player), (True, args.previous)):
        for path in paths:
            m = Library(path)
            print("earlier release" if prior else "player", m.sha)
            exercise(m, table, args.trace, prior, truth)
            del m
            gc.collect()


if __name__ == "__main__":
    main()
