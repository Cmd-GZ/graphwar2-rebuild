#!/usr/bin/env python3
"""Observe Linux local-player, clock and replay destruction in isolated guests.

Run the actual client constructor, event pump, 22-module registry and client
destructor. Also enter the typed Rc slow paths with synthetic last references.
Replay cases use the real checkpoint constructor. No external transport or
unwinding. Only --previous expects the legacy ID vector release order.
"""

import argparse
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from linux_oracle import LinuxOracle, _require as check
from local_profile_queue import HIGH, Probe
from player_machine import DI, DX, SI


def words(*xs):
    return pack(f"<{len(xs)}Q", *xs)


LOCAL = "gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager"
CLOCK = "gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler"
REPLAY = "gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer"
CLIENT = "gw2_rebuild::graphwar_game_client::GraphwarGameClient"


def cell(t):
    return f"core::cell::RefCell<{t}>"


def drops(m, original, ty):
    if m.original:
        return [original]
    names = {
        f"core::ptr::{verb}<{ty}>"
        for verb in ("drop_glue::", "drop_in_place::", "drop_in_place")
    }
    pcs = sorted({pc for pc, label in m.symbols if label in names})
    check(pcs, ("missing drop", ty))
    return pcs


def drop(m, original, ty):
    [pc] = drops(m, original, ty)
    return pc


def slow(m, clock):
    if m.original:
        return 0x525CB0 if clock else 0x525710
    return m.one(f"<alloc::rc::Rc<{cell(CLOCK if clock else LOCAL)}>>::drop_slow")


def trace(m, entry, rc, arg, counters, blocks, call):
    """Scope the trace to one object, starting at its actual drop entry."""
    out = []
    active = False
    handles = []
    free = m.one("__rustc::__rust_dealloc")
    dealloc = m.hooks[free]

    def start(u, *_):
        nonlocal active
        check(not active and not out and u.reg_read(DI) == arg, "drop entry")
        active = True

    def release(u):
        nonlocal active
        ptr, n, align = (u.reg_read(r) for r in (DI, SI, DX))
        if active and ptr in blocks:
            out.append((blocks[ptr], n, align))
            if ptr == rc:
                active = False
        return dealloc(u)

    def write(u, op, addr, width, value, _):
        if active and addr in counters:
            check(
                (width, value) == (8, m.rq(addr) - 1),
                ("Rc decrement", hex(addr), value),
            )
            out.append(counters[addr])

    handles.append(m.uc.hook_add(UC_HOOK_CODE, start, begin=entry, end=entry))
    handles.append(m.uc.hook_add(UC_HOOK_MEM_WRITE, write))
    m.hooks[free] = release
    m.uc.ctl_flush_tb()
    try:
        call()
    finally:
        m.hooks[free] = dealloc
        for h in handles:
            m.uc.hook_del(h)
        m.uc.ctl_flush_tb()
    check(not active and out and rc not in m.blocks, ("object release", hex(rc), out))
    return out


def local_order(previous, refs, vec):
    return vec + refs if previous else refs + vec


def client(m, previous, events):
    if events:
        row = m.batch(
            [(5, 51), (13, 11, 51), (13, 11, 51)]
            + ([(14, 11)] if events == "remove" else []),
            "level_3",
        )
        check(row["ids"] == ([11, 11] if events == "repeat" else []), row)
        check(m.rd(m.local + 48, 8) == pack("<II", 1, 51), "connection")
    cap, ids = m.rq(m.local + 24), m.rq(m.local + 32)
    check(cap == (4 if events else 0), ("ids capacity", cap))
    registry = m.rq(m.modules)
    slots = {
        m.rq(b + 16): m.rq(b + 24) for b in LinuxOracle.buckets(m, registry + 24, 32)
    }
    local_drop = drop(m, 0x47CDF0, cell(LOCAL))
    tick_drop = drop(m, 0x47BC50, cell(CLOCK))
    whole = drop(m, 0x5215A0, CLIENT)
    [tick] = [rc for rc, vt in slots.items() if m.rq(vt) == tick_drop]
    check(len(slots) == 22 and m.rq(slots[m.local]) == local_drop, "module drop slots")
    check(m.rd(tick + 72, 16) == words(tick, m.queue), "clock layout")
    for owner, n in ((m.local, 88), (tick, 96)):
        check(
            m.rd(slots[owner] + 8, 16) == words(n - 16, 8)
            and m.blocks[owner] == (n, 8),
            "Rc layout",
        )
    if m.original:
        check(m.rd(0x958398, 32) == words(local_drop, 72, 8, 0x47AB20))
        check(m.rd(0x958438, 32) == words(tick_drop, 80, 8, 0x47AB30))
        check(m.rq(0x9BAC98) == 0x3C2530 and m.rq(0x9BA5A0) == 0x528070)
    references = ["weak", "queue", "modules"]
    vec = [("ids", cap * 4, 4)] if cap else []
    tail = (["config"] if m.cfg else []) + ["weak", ("local", 88, 8)]
    local_cells = {
        m.local + 8: "weak",
        m.queue: "queue",
        registry + 8: "modules",
        m.cfg: "config",
    }
    local_blocks = {m.local: "local", ids: "ids"}
    clock_cells = {tick + 8: "weak", m.queue: "queue"}

    def destroy():
        got = trace(
            m,
            tick_drop,
            tick,
            tick + 16,
            clock_cells,
            {tick: "clock"},
            lambda: m.invoke(whole, m.client),
        )
        check(got == ["weak", "queue", "weak", ("clock", 96, 8)], ("clock", got))

    got = trace(
        m, local_drop, m.local, m.local + 16, local_cells, local_blocks, destroy
    )
    check(got == local_order(previous, references, vec) + tail, ("local", got))
    check(
        set(m.blocks) == (set(m.strings) | {m.cfg} if m.cfg else set()),
        "client leftovers",
    )
    if m.cfg:
        check(m.rq(m.cfg) == 1, "configuration ownership")
    print(
        "client",
        *(hex(pc) for pc in (whole, local_drop, tick_drop)),
        events or "empty",
        got,
    )


def last(m, previous, clock, *, detached=False):
    """Last typed Rc, empty queue and terminal module/config references."""
    n = 96 if clock else 88
    rc, queue, holder = m.new(n, 8), m.new(88, 8), m.alloc(8)
    m.wr(holder, words(rc))
    m.wr(rc, words(0, 1 if detached else 2, 0))
    m.wr(queue, words(1, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
    own = 2**64 - 1 if detached else rc
    counters = {rc + 8: "weak", queue: "queue"}
    blocks = {rc: "outer", queue: "q"}
    refs = ([] if detached else ["weak"]) + ["queue", ("q", 88, 8)]
    if clock:
        m.wr(rc + 24, words(1, 0, 0, 0, 0, 0, own, queue, 0))
        expected = refs
    else:
        registry, cfg, ids = m.new(72, 8), m.new(200, 8), m.new(28, 4)
        m.wr(registry, words(0, 1))
        m.wr(cfg, words(1, 1, 0) + words(0, 1, 0) * 7 + words(0))
        m.wr(ids, pack("<2I", 11, 12))
        m.wr(rc + 24, words(7, ids, 2, 0, own, queue, registry, cfg))
        counters.update({registry + 8: "modules", cfg: "config"})
        blocks.update({registry: "table", cfg: "cfg", ids: "ids"})
        refs += ["modules", ("table", 72, 8)]
        expected = local_order(previous, refs, [("ids", 28, 4)]) + [
            "config",
            ("cfg", 200, 8),
        ]
    pc = slow(m, clock)
    got = trace(m, pc, rc, holder, counters, blocks, lambda: m.invoke(pc, holder))
    expected += ["weak", ("outer", n, 8)]
    check(got == expected, ("drop_slow", hex(pc), got, expected))
    print("last", hex(pc), got)
    return got


def replay(m, pc, option, *, swap=False, empty=False):
    obj, vec = m.alloc(96), m.alloc(24)
    events, text = [], []
    if not empty:
        for tick, state in ((2, 5), (3, "a"), (4, 2), (5, 5), (6, "名"), (8, 6)):
            if isinstance(state, int):
                item = pack("<QQ56xII", HIGH + 30, state, tick, 0)
            else:
                name = state.encode()
                p = m.new(4 + len(name), 1)
                m.wr(p, name)
                text.append(p)
                item = pack(
                    "<4QI36xII", HIGH + 60, len(name) + 4, p, len(name), 17, tick, 0
                )
            events.append(item)
    n = len(events)
    buf = m.new(80 * (n + 1), 8)
    m.wr(buf, b"".join(events))
    m.wr(vec, words(n + 1, buf, n))
    build = m.site(0x3D6D70, "::GraphwarReplayPlayer>::new")
    m.invoke(build, obj, vec)
    check(m.rq(obj) == 0 and m.u32(obj + 88) == 0, "replay cursor and clock")
    check(m.rd(obj + 16, 24) == words(n + 1, buf, n), "replay event ownership")
    expected = text + [buf]
    for offset, ticks in [(40, [2, 5, 8]), (64, [4, 8])]:
        at = obj + offset
        cap, p, count = [m.rq(at + i) for i in (0, 8, 16)]
        if empty:
            check(cap == count == 0, "empty checkpoints")
            continue
        check(
            count == len(ticks) and m.rd(p, count * 4) == pack(f"<{count}I", *ticks),
            "checkpoint values",
        )
        check(m.blocks[p] == (cap * 4, 4), "checkpoint allocation")
        expected.append(p)
    if swap:
        left, right = m.rd(obj + 40, 24), m.rd(obj + 64, 24)
        m.wr(obj + 40, right + left)
    pos = len(m.frees)
    m.invoke(pc, obj)
    got = m.frees[pos:]
    check(
        got == (expected[:-2] + expected[-2:][::-1] if swap else expected),
        ("replay", hex(pc), got, expected),
    )
    if swap:
        check(got != expected, "checkpoint swap undetected")
    if option:
        none = m.alloc(96)
        m.wr(none, words(2) + b"\xaa" * 88)
        pos = len(m.frees)
        m.invoke(pc, none)
        check(len(m.frees) == pos, "empty option")
    print(
        "replay",
        hex(build),
        hex(pc),
        len(events),
        len(got),
        "swapped" if swap else "normal",
    )


def order_check(m, previous):
    try:
        last(m, not previous, False)
    except AssertionError as exc:
        [payload] = exc.args
        check(payload[:2] == ("drop_slow", hex(slow(m, False))), exc)
        _, _, got, expected = payload
        check(got.index(("ids", 28, 4)) == (0 if previous else 5), got)
        check(
            [x for x in got if x != ("ids", 28, 4)]
            == [x for x in expected if x != ("ids", 28, 4)],
            got,
        )
    else:
        raise AssertionError("wrong ID release order accepted")


def run(path, previous, negative):
    for events, profile in (("", True), ("remove", False), ("repeat", True)):
        m = Probe(path, with_profile=profile)
        client(m, previous, events)
    held = set(m.blocks)
    last(m, previous, False)
    clock = last(m, previous, True)
    sites = [
        (False, drops(m, 0x521930, REPLAY)),
        (True, drops(m, 0x3B7920, f"core::option::Option<{REPLAY}>")),
    ]
    for option, pcs in sites:
        for pc in pcs:
            for empty in (True, False):
                replay(m, pc, option, empty=empty)
            if negative:
                replay(m, pc, option, swap=True)
    if negative:
        order_check(m, previous)
        check(last(m, previous, True, detached=True) == clock[1:], "missing weak")
        print(
            "negative: opposite ID release order, detached clock,",
            sum(len(pcs) for _, pcs in sites),
            "checkpoint swaps",
        )
    check(set(m.blocks) == held, "unexpected guest leaks")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--negative", action="store_true")
    cli.add_argument("--previous", type=Path, action="append", default=[])
    cli.add_argument("--player", type=Path, action="append", default=[])
    args = cli.parse_args()
    check(
        not {p.resolve() for p in args.previous} & {p.resolve() for p in args.player},
        "player in both groups",
    )
    run(None, False, args.negative)
    for path in args.player + args.previous:
        run(path, path in args.previous, args.negative)
    print(
        "PASS: 1 original,",
        len(args.previous),
        "previous,",
        len(args.player),
        "players",
    )
