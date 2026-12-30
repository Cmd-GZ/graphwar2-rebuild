#!/usr/bin/env python3
"""Distinguish a copied TickEvent key from a reference in a synthetic guest.

Exercise the real subscribed callback after two duplicate QueueDestroy entries
plus a different future one. Late writes are emulation-only timing controls;
nothing here implies that ordinary Rust callers can mutate a shared event.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_CODE

from campaign_roundtrip import OriginalRoom, RecorderRoom
from linux_oracle import LinuxOracle, SHA256, REF_DIR, emu
from obstacle_pending_pair import VM, A, B, WALL, queue, tick, BORROW, HIGH
from player_machine import DI, SI, CX, IP, SP, XMM0, player_elf_machines


def callback(m, o, cb, weak, event, pc, original, direct, phase, seed, buckets):
    key_sites = [
        addr
        for addr, _, op, _ in Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(m.rd(pc, 128), pc)
        if op == "call"
    ][:2]
    assert len(key_sites) == 2
    if original:
        assert pc == 0x3F1D30 and key_sites == [0x3F1D6D, 0x3F1D80]
    keys, actions, reads = [], [], []
    chosen = 78 if phase == "entry" or (direct and phase == "hash") else 77

    def read(u, kind, addr, width, value, _):
        assert (addr, width) == (event + 8, 4)
        reads.append((len(keys), u.reg_read(IP)))

    def mark(u, addr, size, label):
        actions.append(label)
        if label == "entry":
            assert (u.reg_read(DI), u.reg_read(SI)) == (o, event)
        if label == phase:
            m.wr(event + 8, pack("<I", 78))
        if label == "entry":
            return
        if label == "hash":
            assert u.reg_read(DI) == o + 64
            key = u.reg_read(SI)
        else:
            assert label == "remove" and u.reg_read(SI) == o + 32
            key = u.reg_read(CX)
        assert m.rq(o - 8) == BORROW and m.rq(o - 24) == 2
        assert m.u32(key) == chosen
        if direct:
            assert key == event + 8
        else:
            assert u.reg_read(SP) <= key < u.reg_read(SP) + 128 and key != event + 8
        keys.append(key)
        if label == "remove":
            # Keep the parent probe's bookkeeping consistent with the actual
            # key argument, even after the synthetic timing control.
            if buckets is not None:
                m.due, m.vec = chosen, buckets[chosen][0]

    m.uc.hook_add(UC_HOOK_MEM_READ, read, begin=event + 8, end=event + 11)
    for addr, name in zip([pc, *key_sites], ["entry", "hash", "remove"], strict=True):
        m.uc.hook_add(UC_HOOK_CODE, mark, user_data=name, begin=addr, end=addr)
    m.uc.ctl_flush_tb()
    m.invoke(cb, weak, event)
    assert actions == ["entry", "hash", "remove"] and keys[0] == keys[1]
    assert m.u32(event + 8) == (77 if phase == "unchanged" else 78)
    expected = [A, A] if chosen == 77 else [B]
    if original:
        assert reads == [(0, 0x3F1D56)] and keys[0] != event + 8
    print(
        "room" if buckets is None else "client",
        "late" if direct else "copy",
        phase,
        seed,
        "key",
        chosen,
        "calls",
        [hex(a) for a in key_sites],
        "read",
        [(i, hex(a)) for i, a in reads],
        "emits",
        len(expected),
    )
    assert [i for i, _ in reads] == ([1, 2] if direct else [0])
    return chosen


def client(path, direct, phase, seed):
    gc.collect()
    m = VM(path, seed)
    m.run([(40, WALL), queue(A, 77), queue(A, 77), queue(B, 78)])
    buckets = m.pending()
    assert {k: v[2] for k, v in buckets.items()} == {77: [A, A], 78: [B]}
    event = m.event(*tick(77))
    pc = m.entries["tick"]
    m.reset()
    base = len(m.frees)
    chosen = callback(
        m, m.m, m.cb, m.weak, event, pc, path is None, direct, phase, seed, buckets
    )
    expected = buckets[chosen][2]
    assert m.pending() == {k: v for k, v in buckets.items() if k != chosen}
    assert m.frees[base:] == [buckets[chosen][0]], m.frees[base:]
    assert m.published == [(41, data) for data in expected]
    assert m.calls == ["callback", "tick"] + ["dig", "draw", "publish41"] * len(
        expected
    )
    assert m.changes == (
        [("manager", -1)]
        + [("lock", 1), ("lock", 0), ("queue", -1), ("queue", 0)] * len(expected)
        + [("manager", 0)]
    )
    assert m.rq(m.m - 24) == 1 and m.rq(m.m - 8) == m.rq(m.queue + 16) == 0
    m.invoke(m.pump, m.handler)
    assert [row[:32] for row in m.delivered] == [
        pack("<Q", HIGH + 41) + data for data in expected
    ]
    first = m.published, m.changes, m.edits, m.state(), m.mask()
    echo = m.run([(41, A), (41, B)])
    # Only a circle whose bucket is already gone is drawn again.
    assert echo[0] == [(41, expected[0])]
    assert m.pending() == {k: v for k, v in buckets.items() if k != chosen}
    assert echo[2].count("hit") == echo[2].count("draw") == 1
    return first, echo


def room(path, direct, phase, seed):
    gc.collect()
    r = (
        RecorderRoom(path, 78901, first=seed)
        if path
        else OriginalRoom(78901, first=seed)
    )
    o = r.manager("obstacle_manager") if path else r.managers[12]
    [(weak, cb)] = [
        (r.rq(s + 8), r.rq(r.rq(s + 16) + 32))
        for e in LinuxOracle.buckets(r, r.handler + 8, 56)
        if r.rq(e) == 0
        for s in LinuxOracle.buckets(r, e + 8, 24)
        if r.rq(r.rq(s + 8)) + 24 == o
    ]

    def entry(n, v):
        return r.pick("::GraphwarObstacleManager>::" + n) if path else v

    assert cb == entry("new::{closure#1}", 0x3F2460)
    q = entry("queue_destroy_obstacle", 0x3F20F0)
    tick = entry("handle_tick_event", 0x3F1D30)
    xy = r.alloc(24)
    for data, t in [(A, 77), (A, 77), (B, 78)]:
        r.wr(xy, data)
        r.uc.reg_write(XMM0, int.from_bytes(data[16:], "little"))
        r.invoke(q, o, xy, t)

    qptr = r.rq(o + 8)
    assert r.rq(o + 56) == 2 and r.rq(o - 24) == 1 and not r.rq(o - 8)

    def events():
        cap, back, head, n = [r.rq(qptr + i) for i in (24, 32, 40, 48)]
        assert n <= cap and head < cap
        return cap, [r.rd(back + ((head + i) % cap) * 72, 36) for i in range(n)]

    base = [
        pack("<Q", HIGH + 42) + data + pack("<I", t)
        for data, t in ((A, 77), (A, 77), (B, 78))
    ]
    assert events() == (4, base)
    event = r.alloc(72)
    r.wr(event, pack("<QI", HIGH, 77).ljust(72, b"\0"))
    chosen = callback(
        r, o, cb, weak, event, tick, path is None, direct, phase, seed, None
    )
    cap, rows = events()
    assert rows[:3] == base
    expected = [A, A] if chosen == 77 else [B]
    assert cap == (8 if chosen == 77 else 4)
    assert [row[:32] for row in rows[3:]] == [
        pack("<Q", HIGH + 41) + data for data in expected
    ]
    assert (
        r.rq(o + 56) == 1
        and r.rq(o - 24) == 1
        and not r.rq(o - 8)
        and not r.rq(qptr + 16)
    )
    [remaining] = LinuxOracle.buckets(r, o + 32, 32)
    assert r.u32(remaining) == (78 if chosen == 77 else 77)
    return chosen, cap, [row[:32] for row in rows[3:]]


def check(path, direct, phase, seed):
    return client(path, direct, phase, seed), room(path, direct, phase, seed)


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    for role in ("player", "previous"):
        ap.add_argument("--" + role, type=Path, action="append", default=[])
    opt = ap.parse_args()
    if not __debug__:
        ap.error("requires assertions")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    paths = opt.player + opt.previous
    if not paths:
        ap.error("supply at least one player or previous")
    h = player_elf_machines(paths)
    assert len(h) == len(paths) and all(a == 62 for a in h.values())
    for seed in (77, 12345):
        truth = {
            phase: check(None, False, phase, seed)
            for phase in ("unchanged", "entry", "hash")
        }
        assert truth["unchanged"] == truth["hash"] != truth["entry"]
        for path in paths:
            prev = path in opt.previous
            for phase in truth:
                ref = "entry" if prev and phase == "hash" else phase
                assert check(path, prev, phase, seed) == truth[ref]
    print("PASS", 1 + len(paths), "libraries, 2 seeds and 3 timings each")


if __name__ == "__main__":
    main()
