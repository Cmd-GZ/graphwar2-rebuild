#!/usr/bin/env python3
"""Observe the last Path point between result dispatch and effect creation.

Use the Linux 22-manager room, but inject a Path without invoking the solver.
Two guest-memory interventions identify when the point was copied. Neither
models a legal concurrent write to a live game's vector.
"""

import argparse
from collections import Counter
import gc
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ

from linux_oracle import _require as check
from player_machine import DI, SI, DX, CX, IP
from result_lifetime_oracle import (
    Original,
    PlayerRoom,
    Monitor,
    EXECUTE,
    HIGH,
    words,
    triggers,
    phase,
    vec,
)

FIRST = struct.pack("<dd", 1.25, -2.75)
OTHER = struct.pack("<dd", 5.5, 8.75)
CASES = (
    (71, 0, None),
    (71, 1, None),
    (71, 29, None),
    (71, 30, None),
    (71, 30, "activate"),
    (71, 31, "clock"),
    (99, 60, "activate"),
)


def trial(path, previous, trace, owner, n, change):
    if path is None:
        m = Original(77, False, False)
        execute, setter, publish = EXECUTE, 0x456B80, 0x3D3530
        alloc = m.alloc
    else:
        m = PlayerRoom(path, 77)
        m.setup(False, False)
        execute = m.pick("::GraphwarGameStateManager>::execute_results")
        setter = m.pick("::GraphwarFunctionManager>::set_function_active_tick")
        publish = m.qadd

        def alloc(size):
            return m.new(size, 8)

    m.client_request(11, 34, m.string("0") + words(70))
    check(phase(m) == 2 and m.u32(m.tick + 64) == 120)
    check(vec(m, m.gsm + 48)[::2] == (0, 0))
    check(m.rq(m.gsm - 8) == 0)
    record = alloc(32)
    # Allocate one unused element after the endpoint to distinguish len from cap.
    cap = n + 1
    data = alloc(16 * cap)
    tail = data + 16 * (n - 1)
    m.wr(data, struct.pack("<dd", 13, -23) * cap)
    if n:
        m.wr(tail, FIRST)
    m.wr(record, struct.pack("<3QIB3x", cap, data, n, owner, int(owner != 71)))
    m.wr(m.gsm + 48, struct.pack("<3Q", 1, record, 1))
    effect_id = m.u32(m.ident)
    m.wr(m.gsm - 8, struct.pack("<q", -1))
    monitor = Monitor(m)
    log, reads = [], []
    activation = 180
    due = activation + n // 30

    def note(label):
        log.append(label)
        if trace:
            print(hex(m.uc.reg_read(IP)), label, monitor.live(), monitor.borrowed())

    def clock(u, op, address, size, *_):
        check(address == m.tick + 64 and size == 4)
        check(monitor.live() == (1,) and not monitor.borrowed())
        if not log:
            note("deadline")
        else:
            check(vec(m, m.gsm + 48)[::2] == (0, 0))
            check(monitor.first_release == [(due + 60, 1)])
            note("clock")
            if change == "clock":
                m.wr(tail, OTHER)

    def coordinate(u, op, address, size, *_):
        check(
            monitor.live() == ((1, 8) if previous else (1,)),
            ("manager lifetime", monitor.live(), log),
        )
        check(not monitor.borrowed())
        offset = address - tail
        check(
            n and 0 <= offset < 16 and size in (8, 16) and offset + size <= 16,
            ("point", n, offset, size),
        )
        reads.extend(range(offset, offset + size))
        if not log or log[-1] != "tail":
            note("tail")
        if trace:
            print(hex(u.reg_read(IP)), "read", offset, size, m.rd(address, size).hex())

    def activate(u, *_):
        check(u.reg_read(DI) == m.managers[8])
        check(
            [u.reg_read(reg) & 0xFFFFFFFF for reg in (SI, DX, CX)]
            == [owner, 1, activation]
        )
        check(monitor.live() == (1, 8) and monitor.borrowed() == ((8, -1),))
        note("activate")
        if change == "activate":
            m.wr(tail, OTHER)

    def event(u, *_):
        p = u.reg_read(SI)
        tag = m.rq(p) - HIGH
        if tag == 36:
            check(m.rd(p + 8, 8) == words(owner, activation))
            check(monitor.live() == (1, 8) and monitor.borrowed() == ((8, -1),))
        elif tag == 44:
            point = m.rd(p + 8, 16)
            expected = OTHER if change and previous else FIRST
            if trace:
                print("explosion", struct.unpack("<dd", point), "tick", m.u32(p + 28))
            check(point == expected, ("last point", point.hex(), expected.hex()))
            check(m.rd(p + 24, 9) == words(effect_id, due) + b"\0")
            check(monitor.live() == (1, 8, 14) and monitor.borrowed() == ((14, -1),))
        else:
            check(tag == 30 and m.rd(p + 8, 1) == b"\x05")
            check(not monitor.live() and not monitor.borrowed())
        note(tag)

    uc = m.uc
    uc.hook_add(UC_HOOK_MEM_READ, clock, begin=m.tick + 64, end=m.tick + 67)
    uc.hook_add(UC_HOOK_MEM_READ, coordinate, begin=data, end=data + 16 * cap - 1)
    uc.hook_add(UC_HOOK_CODE, activate, begin=setter, end=setter)
    uc.hook_add(UC_HOOK_CODE, event, begin=publish, end=publish)
    uc.ctl_flush_tb()
    m.invoke(execute, m.gsm)
    check(m.rq(m.gsm - 8) == 2 * HIGH - 1)
    m.wr(m.gsm - 8, bytes(8))
    want = ["deadline"]
    if n and not previous:
        want.append("tail")
    want += ["clock", "activate"]
    if owner == 71:
        want.append(36)
    if n and previous:
        want.append("tail")
    if n:
        want.append(44)
    want.append(30)
    check(log == want, (owner, n, change, log, want))
    check(sorted(reads) == list(range(16 if n else 0)), ("coordinate reads", reads))
    changes = [(1, 1), (1, -1), (1, 1), (8, 1)]
    if n:
        changes += [(14, 1), (14, -1)]
    changes += [(8, -1), (1, -1)]
    check(monitor.changes == changes, monitor.changes)
    check(monitor.freed.count(record) == 1 and monitor.freed.count(data) == 1)
    check(monitor.freed.index(data) < monitor.freed.index(record))
    check(phase(m) == 5 and triggers(m) == [(due + 60, 1)])
    return log


def check_image(path, previous, trace):
    counts = Counter()
    for owner, n, change in CASES:
        if trace:
            print(path or "reference", owner, n, change)
        counts.update(trial(path, previous, trace, owner, n, change))
        gc.collect()
    print(
        path or "reference",
        "late" if previous else "early",
        len(CASES),
        "cases",
        sum(counts.values()),
        "steps",
        counts,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--trace", action="store_true")
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--previous", type=Path, action="append", default=[])
    if not __debug__:
        p.error("requires assertions")
    args = p.parse_args()
    check_image(None, False, args.trace)
    for old, paths in ((True, args.previous), (False, args.player)):
        for path in paths:
            check_image(path, old, args.trace)


if __name__ == "__main__":
    main()
