#!/usr/bin/env python3
"""Check Count staging and handoff in both local 2.0.60 Mach-O slices."""

import argparse
from struct import unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_LR

from linux_oracle import _require as check
from macos_machine import HEAP, STACK
from scoring_inputs import HIGH
from shot_count_transfer import (
    CASES,
    count_write,
    count_bytes,
    setup,
    linux_results,
    result,
)
from shot_state_oracle import Mac, images


# Solver, lock wrapper, unlock wrapper, count write, memcpy call, dealloc call.
SITES = {
    "x86_64": (0xDEEA0, 0x54AA70, 0x54AA90, 0xE0F56, 0xE1161, 0xE118C),
    "arm64": (0x9DC00, 0x487894, 0x4878B0, 0x9F278, 0x9F3B4, 0x9F3D8),
}


LOCK_PAIRS = {
    "x86_64": [(0xDF8C8, 0xDFC95), (0xE0ED2, 0xE111D)],
    "arm64": [(0x9E350, 0x9E610), (0x9F1FC, 0x9F384)],
}


def validate(name, trace, on_release, source, destination, base, cap, counts):
    expected = CASES[name]
    check(on_release == expected, "counts on release")
    wanted = ["lock", "unlock"] if name == "both" else []
    if name != "off":
        wanted += ["lock"] + ["write"] * len(expected) + ["unlock"]
    if expected:
        check(len(source) == len(counts) == len(expected), "record count")
        check(
            source == [source[0] + 32 * i for i in range(len(expected))],
            "source stride",
        )
        check(
            source[0] + count_bytes(len(source)) <= base
            or base + cap * 32 <= source[0],
            "aliased source",
        )
        check(
            counts == [counts[0] + 32 * i for i in range(len(expected))],
            "output stride",
        )
        check(destination == counts[:1], "copy destination")
        wanted += ["copy", "free"]
    check(trace == wanted, "handoff order")


def reject_changes(trace, on_release, source, destination, base, cap, counts):
    # Change copies of the trace after execution. Keep the original machine untouched.
    args = [trace, on_release, source, destination, base, cap, counts]
    cases = [
        (0, trace[:-3] + ["copy", "unlock", "free"], "handoff order"),
        (0, trace[:-1], "handoff order"),
        (1, on_release[::-1], "counts on release"),
        (2, counts, "aliased source"),
        (3, counts[1:], "copy destination"),
    ]
    for field, value, reason in cases:
        bad = args.copy()
        bad[field] = value
        try:
            validate("both", *bad)
        except AssertionError as exc:
            check(str(exc) == reason, ("unexpected rejection", exc))
        else:
            raise AssertionError(f"unexpectedly accepted {reason}")
    print("Rejected", len(cases), "trace changes")


def observe(image, name, negative):
    m = Mac(image)
    # On Darwin the protected data starts after the mutex pointer and poison flag.
    field = setup(m, name, header=32)
    solve, lock, unlock, put, copy, free = SITES[image.arch]
    check(m.solve == solve, "solver entry")
    trace, source, destination, on_release, callers = [], [], [], [], []
    expected = CASES[name]

    def write(u, access, addr, size, value, _):
        if size == 8 and value % (1 << 64) == HIGH + 3:
            check(u.reg_read(m.pc) == put, "Count site")
            check(m.locks[m.rq(field)], "Count outside lock")
            trace.append("write")
            count_write(m, source, addr, expected)

    def call(u, pc, *_):
        a, b, c = (u.reg_read(r) for r in m.args[:3])
        if pc in (lock, unlock):
            if m.rq(field) != a:
                return
            check(a and m.locks[a] == (pc == unlock), "mutex state")
            origin = (
                u.reg_read(UC_ARM64_REG_LR) - 4 if m.arm else m.rq(u.reg_read(m.sp)) - 5
            )
            callers.append(origin)
            if pc == unlock:
                on_release.extend(unpack("<II", m.rd(p + 8, 8)) for p in source)
                trace.append("unlock")
            else:
                trace.append("lock")
        elif pc == copy:
            check(not m.locks[m.rq(field)], "merge before unlock")
            check(b == source[0] and c == len(source) * 32, "copy source or size")
            destination.append(a)
            trace.append("copy")
        else:
            check(pc == free and not m.locks[m.rq(field)], "free before unlock")
            check(
                (a, b, c) == (source[0], count_bytes(len(source)), 8)
                and m.blocks[a] == b,
                "deallocation",
            )
            check(
                m.rd(destination[0], 32 * len(source)) == m.rd(a, 32 * len(source)),
                "copied data",
            )
            trace.append("free")

    m.uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=HEAP, end=STACK - 0x10000 - 1)
    for pc in (lock, unlock, copy, free):
        m.uc.hook_add(UC_HOOK_CODE, call, begin=pc, end=pc)
    m.calculate()
    m.read_results(m.ret)
    cap, base, n = unpack("<QQQ", m.rd(m.ret, 24))
    check(n <= cap and not any(m.locks.values()), "solver exit")
    counts = [base + 32 * i for i, e in enumerate(m.events) if e[0] == "count"]
    check([tuple(e[1:]) for e in m.events if e[0] == "count"] == expected, m.events)
    first, second = LOCK_PAIRS[image.arch]
    pairs = ([*first] if name == "both" else []) + ([*second] if name != "off" else [])
    check(callers == pairs, ("lock sites", callers))
    validate(name, trace, on_release, source, destination, base, cap, counts)
    if expected:
        check(source[0] not in m.blocks, "temporary allocation retained")
    if negative and name == "both":
        reject_changes(trace, on_release, source, destination, base, cap, counts)
    print(
        image.arch, name, *trace, on_release, "lock/unlock", *(hex(p) for p in callers)
    )
    return result(m, base)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    truth = linux_results()
    macs = images()
    check(macs.keys() == SITES.keys() and len(CASES) == 13)
    for name in CASES:
        x86, arm = (observe(image, name, args.negative) for image in macs.values())
        check(x86 == arm == truth[name], ("result mismatch", name))
    print("PASS", len(CASES), "boards", len(macs), "architectures")


if __name__ == "__main__":
    main()
