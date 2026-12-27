#!/usr/bin/env python3
"""Check original parsers, converter associativity and larger closed spans.

Run with polish_spans and the repo tools on PYTHONPATH. Both the normalized
input and the prefix below come from the original Linux and Android parsers.
In addition to comparing 12 original images, use the candidate as a separate
prediction of dispatch, reload positions, and the recursive argument ranges.
The preallocated output avoids OOM/reallocation paths; stack deltas belong to
each build individually and are not a test of byte-identical stack layouts.
"""

import argparse
import itertools
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn import arm64_const as a, x86_const as x

import polish_spans as ps
from linux_oracle import _require as require
from math_function_oracle import AndroidOracle, LinuxOracle, Parser

OPS = "+-*/^"
FUN = "sqrt log ln exp abs sin cos tan".split()


def examples():
    for left, right in itertools.product(OPS, repeat=2):
        yield f"x{left}y{right}2"
        yield f"(x{left}y){right}2"
        yield f"x{left}(y{right}2)"
    for left, right in itertools.product(FUN, repeat=2):
        yield f"{left} {right} x"
    yield from [
        "x^-y^2",
        "x^(-y)^2",
        "-x^-y^2",
        "-(x^-y)^2",
        "y'/x/y",
        "2(x+y)^2(y-x)",
        "sin -x^2",
        "sin(-x)^2",
        "-sin -cos x^2",
        "x--y^2",
        "x/(-y)/2",
        "x^(-y^2)",
        "((x+(y-2)))",
        "x+(y-(2/(x*y)))",
        "cos(sin(cos(-x)))",
        "((+x))",
        "x*(+y)",
        "+x",
        "x^(-(+y))",
        "(-x)/(+y)",
    ]
    yield "(" * 40 + "x+y" + ")" * 40
    yield "sin " * 40 + "x"
    yield "sin(" * 32 + "x" + ")" * 32
    yield "-" * 40 + "x"
    for op in OPS:
        yield ("x" + op) * 31 + "y"
        yield ("x" + op + "(") * 24 + "y" + ")" * 24
    yield "(x+y)" * 17


def candidate(src, *, old=False):
    """Structural prediction only. Parser and converter executions are the independent check."""
    prec = (2, 2, 2, 7, 7, 4, 6, 6, 4, 3, 3, 3, 3, 3, 3, 3, 3, 2, 1, 1)
    binary = {3, 4, 6, 7, 8}
    calls = []
    written = []
    output = []
    scans = []

    def walk(start, end, depth=0):
        calls.append((start, end, len(output), depth))
        while start <= end:
            best = None
            score = 2**31 - 1
            level = 0
            for i in range(start, end + 1):
                token = src[i][0]
                if token in (18, 19):
                    level += 1 if token == 18 else -1
                    continue
                if level < score:
                    best, score = i, level
                elif level == score and best is not None:
                    current = src[best][0]
                    if prec[token] > prec[current] or (
                        token in binary
                        and current in binary
                        and prec[token] == prec[current]
                    ):
                        best = i
            scans.append((start, end, best))
            if best is None:
                break
            tag = src[best][0]
            output.append(src[best])
            written.append(best if not old else None)
            if tag in {5, *range(9, 17)}:
                start = best + 1
                continue
            if tag not in binary:
                break
            before = len(output)
            if best > 0:
                walk(start, best - 1, depth + 1)
            if tag in (3, 4) and before == len(output):
                output.append((17, 0))
                written.append(None)
            if old and tag in (6, 7, 8):
                start = best + 1
                continue
            before = len(output)
            walk(best + 1, end, depth + 1)
            if tag in (3, 4) and before == len(output):
                output.append((17, 0))
                written.append(None)
            break

    walk(0, len(src) - 1)
    return output, calls, written, scans


def dataset():
    linux, android = Parser(LinuxOracle()), Parser(AndroidOracle())
    expressions = list(examples())
    require(len(expressions) == len(set(expressions)), "duplicate expressions")
    for s in expressions:
        one = linux.parse(s)
        require(one == android.parse(s), ("cross-platform parser", s))
        src, tgt = ps.tokens(one["infix"]), ps.tokens(one["prefix"])
        require(0 < len(src) <= 200 and 0 < len(tgt) <= 200, ("bounds", s))
        prediction = candidate(src)
        require(prediction[0] == tgt, ("model", s, prediction[0], tgt))
        yield s, src, tgt


def probe(image, name, samples, *, old=False, original_linux=False):
    u, pc, arm, win, locations = image
    if arm:
        regs = (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2)
        ip, sp = a.UC_ARM64_REG_PC, a.UC_ARM64_REG_SP
    else:
        regs = (
            (x.UC_X86_REG_RCX, x.UC_X86_REG_RDX, x.UC_X86_REG_R8)
            if win
            else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX)
        )
        ip, sp = x.UC_X86_REG_RIP, x.UC_X86_REG_RSP
    base = 0x10000000
    inp, out, stop, stack = (base + i for i in (0x1000, 0x2000, 0x3000, 0x1F000))
    u.mem_map(base, 0x20000)
    events, calls, writes = [], [], []
    stack_step = set()
    n_calls = n_read = n_write = n_scan = max_depth = 0
    post_sites = set()
    scan_steps = []
    actual_roots = []
    saved = {}

    def entry(uc, *_):
        vec, start, end = (uc.reg_read(r) for r in regs)
        require(vec == base, (name, text, vec))
        (current,) = struct.unpack("<Q", uc.mem_read(base + 40, 8))
        require(current == len(writes), (name, text, current))
        frame = first_sp - uc.reg_read(sp)
        calls.append((start, end, current, frame))
        events.append(("call", start, pc))

    def on_access(uc, op, addr, size, value, _):
        if op == UC_MEM_WRITE:
            if addr == base + 40:
                require(size == 8 and value == len(writes) + 1, (name, text, value))
                writes.append(len(events))
                events.append(("write", value, uc.reg_read(ip)))
            elif addr < out:
                raise ValueError((name, text, "input write", hex(addr)))
            return
        if addr < inp:
            events.append(("header", addr - base, 0))
        elif addr < out:
            require(addr + size <= inp + 16 * n, (name, text, addr, size))
            index = (addr - inp) // 16
            site = uc.reg_read(ip)
            events.append(("tag" if (addr - inp) % 16 == 0 else "bits", index, site))
            if original_linux:
                if site == 0x4F5507:
                    scan_steps.append(index)
                elif site == 0x4F562E:
                    actual_roots.append(index)

    u.hook_add(UC_HOOK_CODE, entry, begin=pc, end=pc)
    u.hook_add(
        UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, on_access, begin=base, end=out + 4095
    )
    first_sp = stack if arm else stack - 8
    for text, src, expected in samples:
        model, predicted_calls, post, scans = candidate(src, old=old)
        require(model == expected, (text, "model disagreement"))
        events.clear()
        calls.clear()
        writes.clear()
        scan_steps.clear()
        actual_roots.clear()
        n = len(src)
        raw = b"".join(ps.pack(t, b or 0) for t, b in src)
        u.mem_write(inp, raw)
        u.mem_write(out, b"\xa5" * 4096)
        u.mem_write(base, ps.pack(n, inp, n, 256, out, 0))
        u.reg_write(sp, first_sp)
        if arm:
            u.reg_write(a.UC_ARM64_REG_LR, stop)
        else:
            u.mem_write(first_sp, ps.pack(stop))
        for r, v in zip(regs, (base, 0, n - 1), strict=True):
            u.reg_write(r, v)
        u.emu_start(pc, stop, count=2_000_000)
        require(
            u.reg_read(ip) == stop and u.reg_read(sp) == stack, (name, text, "return")
        )
        require(
            u.mem_read(base, 48) == ps.pack(n, inp, n, 256, out, len(expected)), text
        )
        require(u.mem_read(inp, 16 * n) == raw, (name, text, "input"))
        actual = [
            (t, b if t == 17 else None)
            for t, b in struct.iter_unpack("<QQ", u.mem_read(out, 16 * len(expected)))
        ]
        require(actual == expected, (name, text, "prefix", actual, expected))
        require(len(writes) == len(expected), (name, text, "length writes"))
        observed = []
        for i in writes:
            if i + 1 < len(events) and events[i + 1][0] == "tag":
                after = events[i + 1]
                observed.append(after[1])
                post_sites.add(after[2])
            else:
                observed.append(None)
        require(observed == post, (name, text, "reload", observed, post))
        require(
            [c[:3] for c in calls] == [c[:3] for c in predicted_calls],
            (name, text, "calls", calls[:7], predicted_calls[:7]),
        )
        for got, want in zip(calls, predicted_calls, strict=True):
            depth = want[3]
            if not depth:
                require(not got[3], (name, text, "stack root"))
            else:
                require(got[3] > 0 and got[3] % depth == 0, (name, text, got, depth))
                stack_step.add(got[3] // depth)
            max_depth = max(max_depth, depth)
        if original_linux:
            require(
                scan_steps == [i for s, e, _ in scans for i in range(s, e + 1)],
                (name, text, "scan"),
            )
            require(
                actual_roots == [i for _, _, i in scans if i is not None],
                (name, text, "root"),
            )
            n_scan += len(scan_steps)
        n_calls += len(calls)
        n_write += len(writes)
        n_read += sum(i is not None for i in observed)
        if text in (
            "x*(+y)",
            "x^(-y)^2",
            "+x",
            "x/y*2",
            "x^-y^2",
            "x^y^2",
            "x-(y-2)",
        ):
            saved[text] = (calls[:], observed, actual)
    totals = n_calls, n_write, n_read, max_depth
    require(
        totals == ((870, 1429, 0, 31) if old else (1167, 1429, 1424, 31)),
        (name, totals),
    )
    require(len(stack_step) == 1, (name, stack_step))
    require(len(post_sites) == int(not old), (name, post_sites))
    require(len(locations) == 2 + int(old), (name, locations))
    print(
        name,
        "rows calls writes reads depth step scan",
        len(samples),
        n_calls,
        n_write,
        n_read,
        max_depth,
        stack_step.pop(),
        n_scan if original_linux else "-",
        flush=True,
    )
    if original_linux:
        require(n_scan == 20337 and post_sites == {0x4F54B0}, (n_scan, post_sites))
        require(saved["+x"][1] == [0, None, 1], saved["+x"])
        require(saved["x*(+y)"][1] == [1, 0, 3, None, 4], saved["x*(+y)"])
        require(saved["x^y^2"][1] == saved["x/y*2"][1] == [3, 1, 0, 2, 4])
        for expr, steps in saved.items():
            print(expr, steps, flush=True)


def main():
    if not __debug__:
        raise SystemExit("image readers expect assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--previous", type=Path, action="append", default=[])
    p.add_argument("--player", type=Path, action="append", default=[])
    options = p.parse_args()
    samples = list(dataset())
    counts = (
        len(samples),
        sum(len(s) for _, s, _ in samples),
        sum(len(t) for _, _, t in samples),
    )
    require(counts == (174, 1990, 1429), counts)
    print("expressions infix prefix", *counts, flush=True)
    probe(
        ps.elf(ps.REF_DIR / "game/libgraphwarrust.so", ps.SHA256),
        "linux",
        samples,
        original_linux=True,
    )
    probe(
        ps.elf(ps.REF_DIR / "steam/android-2.0.60/libgraphwarrust.so", ps.ANDROID),
        "android",
        samples,
    )
    for ver, digest in ps.DLL.items():
        probe(
            ps.win(ps.REF_DIR / f"windows/graphwarrust-{ver}.dll", digest),
            "win" + ver,
            samples,
        )
    original_count = 2 + len(ps.DLL)
    for ver, bundle in ps.load()[0].items():
        for arch, img in bundle.items():
            original_count += 1
            probe(ps.mac(img), "mac" + ver + arch, samples)
    require(original_count == 12, original_count)
    paths = options.previous + options.player
    require(len(set(path.resolve() for path in paths)) == len(paths), "duplicate path")
    for old, paths in ((True, options.previous), (False, options.player)):
        for path in paths:
            probe(
                (ps.win if path.suffix == ".dll" else ps.elf)(path),
                path.parent.name,
                samples,
                old=old,
            )


if __name__ == "__main__":
    main()
