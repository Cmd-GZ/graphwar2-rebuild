#!/usr/bin/env python3
"""Follow downstream mode writes, connection replays and borrow failures.

The two original ELF files are mandatory. --player checks equal machine write
order. --inlined checks the alternate three inlined ARM64 write sequences.
--inline-lock-first requires an inlined ARM64 dispatch that stores the lock first.
--inline-queue requires separate ARM64 setters with queue insertion inlined.
All clients are constructed in memory. No hook replaces a called method.
"""

from argparse import ArgumentParser
from pathlib import Path
from hashlib import sha256
from struct import pack, unpack

from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_READ,
    arm64_const as a,
    x86_const as x,
)

from history_recording_pair import ArmRoom, LinuxRoom
from linux_oracle import LinuxOracle
from player_machine import player_elf_machines

HIGH = 1 << 63
FIELDS = {45: (1, 4), 46: (2, 2), 48: (0, 6)}
MANAGER = "src/graphwar_mode_manager.rs"
REMOTE = "src/graphwar_remote_event_handler.rs"


def arm_setters(symbols, field):
    # An inlined arm may not have a standalone symbol at all.
    owner = "gw2_rebuild::graphwar_mode_manager::GraphwarModeManager"
    method = f"::set_{field}_mode"
    forms = {f"<{owner}>{method}", owner + method}
    hits = [(pc, name) for pc, name in symbols if name in forms]
    assert len(hits) <= 1, ("ambiguous ARM64 setter", field, hits)
    return {pc for pc, _ in hits}


class BorrowConflict(Exception):
    """Stop when the guest reaches core::cell::panic_already_borrowed."""


def check_image(
    arm, path=None, inline=False, lock_first=False, *, observe=None, inline_queue=False
):
    assert arm or not inline, "only ARM64 allows alternate order"
    assert not lock_first or inline
    assert not inline_queue or (path and arm and not inline)
    field_first = inline and not lock_first
    g = (ArmRoom if arm else LinuxRoom)(path)
    r0, r1, pc = (
        (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_PC)
        if arm
        else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RIP)
    )
    if path:
        callback = g.pick(
            "::GraphwarModeManager>::subscribe_to_events_event_handler::{closure#0}"
        )
        add = g.pick("::GraphwarEventQueue>::add_event")
        panic = g.pick("core::cell::panic_already_borrowed")
    elif arm:
        callback, add, panic = 0x498064, 0x3D7A40, 0x836C70
    else:
        callback, add, panic = 0x5186A0, 0x3D3530, g.rq(0x9BA6D0)
        assert panic == 0x9252F0
    if path:
        print("sha256", sha256(path.read_bytes()).hexdigest())
    print(
        path or ("Android" if arm else "Linux"),
        "callback",
        hex(callback),
        "add",
        hex(add),
        "dispatch",
        hex(g.remote),
        "queue inlined"
        if inline_queue
        else "inlined lock first"
        if lock_first
        else "inlined order"
        if inline
        else "reference order",
    )

    trace = []
    sites = []
    hooks = []
    called = []
    if arm:
        # Track all three original targets, including calls omitted by inlining.
        for tag, field, ref in [
            (45, "axis", 0x497DC8),
            (46, "function", 0x497EC0),
            (48, "time", 0x497E44),
        ]:
            pcs = arm_setters(g.names, field) if path else {ref}

            def reached(u, address, size, _, tag=tag):
                called.append((tag, u.reg_read(a.UC_ARM64_REG_X30) - 4, address))

            for entry in pcs:
                g.uc.hook_add(UC_HOOK_CODE, reached, begin=entry, end=entry)

    def state():
        return tuple(g.rd(m + 24, 3))

    def refs():
        return unpack("<QQq", g.rd(rc, 24))

    def watch(u, op, p, n, v, _):
        nonlocal before_count
        sites.append(hex(u.reg_read(pc)))
        if op == UC_MEM_READ:
            assert n == 1
            trace.append(("read", p - (m + 24)))
        elif p == q + 16:
            assert n == 8
            if inline_queue and before_count is not None and v == 0:
                # No add_event entry. Inspect the new payload just before the
                # queue borrow is returned, before running any subscriber.
                assert g.rq(q + 16) == 2 * HIGH - 1 and refs() == (
                    2,
                    4 if replaying else 3,
                    -1,
                )
                packets = queued()
                assert len(packets) == before_count + 1
                tag, byte = packets[-1]
                assert state()[FIELDS[tag][0]] == byte
                trace.append(("inserted", tag, byte))
                before_count += 1
                if changing and tag == 45:
                    g.wr(m + 24, b"\x02\x01\x00")
            trace.append(("queue", v))
        elif p >= m + 24:
            assert n == 1
            trace.append(("write", p - (m + 24), v))
        else:
            assert n == 8
            trace.append(("rc", p - rc, v))

    def publish(u, *_):
        if not active:
            return
        assert not inline_queue or before_count is None, "unexpected direct queue call"
        p = u.reg_read(r1)
        tag, byte = event(p)
        assert u.reg_read(r0) == q + 24 and g.rq(q + 16) == 2 * HIGH - 1
        assert refs() == (2, 4 if replaying else 3, -1)
        assert state()[FIELDS[tag][0]] == byte
        sites.append(hex(add))
        trace.append(("add", tag, byte))
        if changing and tag == 45:
            # Synthetic replacement after the first byte was read, before the next two.
            g.wr(m + 24, b"\x02\x01\x00")

    def stop(u, *_):
        loc = u.reg_read(r0)
        p, n, line, col = unpack("<QQII", g.rd(loc, 24))
        assert n < 256
        raise BorrowConflict(g.rd(p, n).decode(), line, col)

    def event(p):
        return g.rq(p) - HIGH, g.rd(p + 8, 1)[0]

    def queued():
        cap, buf, head, count = unpack("<4Q", g.rd(q + 24, 32))
        assert count <= cap and not g.rq(q + 72)
        return [event(buf + ((head + i) % cap) * 72) for i in range(count)]

    def reset():
        nonlocal q, m, rc, env, active
        active = False
        for hook in hooks:
            g.uc.hook_del(hook)
        hooks.clear()
        g.open_client()
        q = g.queue
        [env] = [
            g.rq(v + 8)
            for b in LinuxOracle.buckets(g, g.handler + 8, 56)
            if g.rq(b) == 5
            for v in LinuxOracle.buckets(g, b + 8, 24)
            if g.rq(g.rq(v + 16) + 32) == callback
        ]
        rc = g.rq(env)
        m = rc + 24
        assert g.rq(m + 8) == q and g.rq(m) == rc and g.rq(m + 16) == g.rq(g.modules)
        assert state() == (1, 3, 0) and refs() == (1, 3, 0) and queued() == []
        hooks.extend(
            [
                g.uc.hook_add(
                    UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                    watch,
                    begin=m + 24,
                    end=m + 26,
                ),
                g.uc.hook_add(UC_HOOK_MEM_WRITE, watch, begin=rc, end=rc + 23),
                g.uc.hook_add(UC_HOOK_MEM_WRITE, watch, begin=q + 16, end=q + 23),
            ]
        )
        g.uc.ctl_flush_tb()
        active = True

    g.uc.hook_add(UC_HOOK_CODE, publish, begin=add, end=add)
    g.uc.hook_add(UC_HOOK_CODE, stop, begin=panic, end=panic)
    active = False
    q = m = rc = env = 0
    reset()
    up = ("rc", 0, 2)
    lock = ("rc", 16, -1)
    release = [("rc", 16, 0), ("rc", 0, 1)]
    begin = ("queue", -1)
    end = ("queue", 0)

    def dispatch(tag, value):
        nonlocal replaying, before_count
        before_count = len(queued()) if inline_queue else None
        replaying = tag == 5
        buf = g.alloc(72)
        g.wr(buf, pack("<QI60x", HIGH + tag, value))
        trace.clear()
        sites.clear()
        called.clear()
        if replaying:
            g.invoke(callback, env, buf)
        else:
            g.invoke(g.remote, buf, g.client, g.modules)

    def prefix(tag, value):
        wr = ("write", FIELDS[tag][0], value)
        return [up] + ([wr, lock] if field_first else [lock, wr])

    def drain(expected):
        nonlocal before_count
        before_count = None
        assert refs() == (1, 3, 0) and queued() == expected and not g.rq(q + 16)
        g.invoke(g.pump, g.handler)
        assert refs() == (1, 3, 0) and queued() == [] and not g.rq(q + 16)

    changing = replaying = False
    before_count = None
    marker = "inserted" if inline_queue else "add"
    for tag, (index, count) in FIELDS.items():
        for value in range(count):
            expected = list(state())
            expected[index] = value
            for twice in range(2):
                dispatch(tag, value)
                assert state() == tuple(expected)
                actual = (
                    prefix(tag, value) + [begin, (marker, tag, value), end] + release
                )
                assert trace == actual, ("downstream order", tag, trace, actual, sites)
                if arm:
                    if inline:
                        assert called == [], ("unexpected setter call", tag, called)
                    else:
                        assert len(called) == 1, ("setter call", tag, called)
                        [(seen, call, entry)] = called
                        assert seen == tag
                        if not path:
                            assert (
                                call == {45: 0x3E74CC, 46: 0x3E70DC, 48: 0x3E774C}[tag]
                            )
                if value == twice == 0:
                    if observe and arm:
                        observe(g, tag, sites, called)
                    print(
                        "receive",
                        tag,
                        *sites,
                        "calls",
                        [(hex(c), hex(d)) for _, c, d in called],
                    )
            drain([(tag, value)] * 2)

    for changing in (False, True):
        initial = state()
        dispatch(5, 42)
        events = [(45, initial[1]), (46, state()[2]), (48, state()[0])]
        expected = [("rc", 8, 4), up, lock]
        for tag, byte in events:
            read = ("read", FIELDS[tag][0])
            expected += ([read, begin] if arm else [begin, read]) + [
                (marker, tag, byte),
                end,
            ]
        expected += release + [("rc", 8, 3)]
        assert trace == expected, (trace, expected, sites)
        assert events == (
            [(45, 3), (46, 0), (48, 2)] if changing else [(45, 3), (46, 1), (48, 5)]
        )
        print("replay", events, *sites)
        drain(events)

    changing = False
    for busy in ("manager", "queue"):
        for tag, (index, count) in FIELDS.items():
            reset()
            value = (state()[index] + 1) % count
            expected = list(state())
            flag = rc + 16 if busy == "manager" else q + 16
            g.wr(flag, pack("<Q", 1))
            try:
                dispatch(tag, value)
            except BorrowConflict as cause:
                print("busy", busy, tag, *cause.args)
                assert cause.args[0] == (REMOTE if busy == "manager" else MANAGER)
                if not path:
                    loc = (
                        ({45: 750, 46: 757, 48: 771}[tag], 22)
                        if busy == "manager"
                        else ({45: 79, 46: 97, 48: 113}[tag], 26)
                    )
                    assert cause.args[1:] == loc
            else:
                raise AssertionError(("no borrow panic", busy, tag))
            if busy == "manager":
                assert trace == [up] and refs() == (2, 3, 1)
            else:
                expected[index] = value
                assert trace == prefix(tag, value) and refs() == (2, 3, -1)
            assert state() == tuple(expected) and queued() == [] and g.rq(flag) == 1
    print(
        "checked 24 downstream events including 12 adjacent duplicates, 2 callbacks, 6 borrow stops"
    )


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", action="append", default=[], type=Path)
    p.add_argument("--inlined", action="append", default=[], type=Path)
    p.add_argument("--inline-lock-first", action="append", default=[], type=Path)
    p.add_argument("--inline-queue", action="append", default=[], type=Path)
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    targets = player_elf_machines(
        args.player, args.inlined, args.inline_lock_first, args.inline_queue
    )
    for arm in (False, True):
        check_image(arm)
    for path in args.player + args.inlined + args.inline_lock_first + args.inline_queue:
        check_image(
            targets[path] == 183,
            path,
            path in args.inlined or path in args.inline_lock_first,
            path in args.inline_lock_first,
            inline_queue=path in args.inline_queue,
        )


if __name__ == "__main__":
    main()
