#!/usr/bin/env python3
"""Observe the two color tables and subscriptions while the manager is constructed."""

import argparse
import gc
from pathlib import Path
from struct import unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_LR as LR, UC_ARM64_REG_SP as ASP
from level_preview_sites import services, SEEDS, X0, X8, PC, MAGIC
from ordinary_layout_sites import load, players
from color_selection import buckets, LinuxOracle
from manager_callbacks import handler_inputs
from player_machine import DI, SI, DX, CX, IP, SP


def symbols(m, tag, path):
    if tag == "linux" and not path:
        assert m.rq(0x9BAC88) == 0x3D38F0
        return 0x465620, 0x465070, 0x3D38F0

    def entry(owner, method):
        [pc] = {
            pc
            for pc, sym in m.symbols
            if f"::{owner}" in sym and sym.endswith("::" + method)
        }
        return pc

    return (
        entry("GraphwarColorManager", "new"),
        entry("GraphwarColorManager", "init_team_colors"),
        entry("GraphwarEventHandler", "subscribe_to_event"),
    )


def invoke(m, tag, pc, args, out=None):
    if tag == "android":
        result = m.call(pc, args, sret=out, max_steps=1_000_000)
        assert m.uc.reg_read(PC) == MAGIC
        return result
    if out is not None:
        if tag == "mac_arm":
            m.uc.reg_write(X8, out)
        else:
            args = (out, *args)
    return m.invoke(pc, *args)


def probe(tag, path):
    m = load(tag, path)
    services(m, tag, path)
    new, init, sub = symbols(m, tag, path)
    arm = tag in ("mac_arm", "android")
    arg = (X0, X0 + 1, X0 + 2, X0 + 3) if arm else (DI, SI, DX, CX)
    ip, sp = (PC, ASP) if arm else (IP, SP)

    def caller(u):
        return u.reg_read(LR) if arm else m.rq(u.reg_read(SP))

    sys_return = X8 if arm else DI
    handler, queue, container = handler_inputs(m)
    hooks = []

    def observe(where, fn):
        hooks.append(m.uc.hook_add(UC_HOOK_CODE, fn, begin=where, end=where))

    events = []

    def entered(u, pc, *_):
        end = caller(u)
        out = u.reg_read(sys_return)
        events.append(("init", end, out, u.reg_read(sp)))

        def done(u, pc, *_):
            events.append(("done", pc, out, m.rd(out, 48)))

        observe(end, done)

    def subscription(u, pc, *_):
        h, p, n, r = map(u.reg_read, arg)
        rc = m.rq(r)
        assert h == handler and n == 20
        events.append(
            (
                "sub",
                caller(u),
                rc,
                m.rd(p, n).decode(),
                unpack("<6Q", m.rd(rc, 48)),
                m.rd(rc + 48, 96),
            )
        )

    def written(u, op, p, n, v, _):
        events.append(("wr", u.reg_read(ip), p, n, v))

    observe(init, entered)
    observe(sub, subscription)
    hooks.append(m.uc.hook_add(UC_HOOK_MEM_WRITE, written))
    m.uc.ctl_flush_tb()
    rc = invoke(m, tag, new, (handler, queue, container))
    for h in hooks:
        m.uc.hook_del(h)
    used, pools = rc + 48, rc + 96
    # Observe the counter itself. Stack copies of the counter value are not advances.
    lo, hi = SEEDS
    spots = {}
    for i, row in enumerate(events):
        if row[0] != "wr":
            continue
        _, pc, p, n, v = row
        if n == 8 and lo < v <= lo + 4:
            spots.setdefault(p, []).append((i, pc, v - lo))
    [ticks] = [lst for lst in spots.values() if [t[2] for t in lst] == [1, 2, 3, 4]]
    k0, k1, k2, k3 = (i for i, _, _ in ticks)

    def writes(offset):
        return [
            (i, r[1], r[4])
            for i, r in enumerate(events)
            if r[0] == "wr" and r[2] == rc + offset and r[3] == 8
        ]

    (before, _, zero), (publish, site, one) = writes(0)
    assert (zero, one) == (0, 1)
    assert [n for _, _, n in writes(8)] == [2, 3, 4]
    assert before < writes(8)[0][0] < k0
    [entry_index] = [i for i, r in enumerate(events) if r[0] == "init"]
    [done] = [i for i, r in enumerate(events) if r[0] == "done"]
    _, ret, out, frame = events[entry_index]
    assert (
        frame <= out
        and out + 48 <= frame + 4096
        and (out + 48 <= rc or rc + 144 <= out)
    )
    assert events[done][1:] == (ret, out, m.rd(pools, 48))
    first, second = [i for i, e in enumerate(events) if e[0] == "sub"]
    assert before < k0 < entry_index < k1 < done < publish < first < k2 < second < k3
    assert publish < writes(8)[1][0] < first < writes(8)[2][0] < second
    for offset in range(24, 144, 8):
        [(index, _, _)] = writes(offset)
        assert done < index < publish
    for i, count, name in (
        (first, 3, "new_connection_event"),
        (second, 4, "entity_removed_event"),
    ):
        _, _, ident, key, h, maps = events[i]
        assert (ident, key) == (rc, name)
        assert h == (1, count, (1 << 64) - 1, rc, queue, container)
        assert maps == m.rd(used, 96)
    assert unpack("<6Q", m.rd(rc, 48)) == (1, 4, 0, rc, queue, container)
    assert m.rq(used + 24) == 0 and m.rq(pools + 24) == 2
    assert unpack("<2Q", m.rd(used + 32, 16)) == (lo, hi)
    assert unpack("<2Q", m.rd(pools + 32, 16)) == (lo + 1, hi)
    grouped = sorted(
        (m.rq(b), m.rq(b + 40), m.rq(b + 48))
        for b in LinuxOracle.buckets(m, handler + 8, 56)
    )
    assert grouped == [(5, lo + 2, hi), (14, lo + 3, hi)]
    # A fresh caller supplies only the return slot. Check reads, the complete
    # write set, both guards, the preserved manager, and the returned map.
    palette = buckets(m, pools)
    initial = m.rd(rc, 144)
    for i, raw in enumerate((b"\x5a", b"\xa5"), 4):
        out = m.alloc(80) + 16
        m.wr(out - 16, raw * 80)
        reads = []
        stores = []

        def note(u, op, p, n, v, _):
            reads.append((p, n))

        def sent(u, op, p, n, v, _):
            stores.append((u.reg_read(ip), p - out, n))

        h0 = m.uc.hook_add(UC_HOOK_MEM_READ, note, begin=out, end=out + 47)
        h1 = m.uc.hook_add(UC_HOOK_MEM_WRITE, sent, begin=out, end=out + 47)
        m.uc.ctl_flush_tb()
        invoke(m, tag, init, (0,) * (8 if arm else 5), out)
        m.uc.hook_del(h0)
        m.uc.hook_del(h1)
        assert not reads and sorted(
            b for _, p, n in stores for b in range(p, p + n)
        ) == list(range(48))
        assert m.rd(out - 16, 16) == raw * 16 and m.rd(out + 48, 16) == raw * 16
        assert unpack("<2Q", m.rd(out + 32, 16)) == (lo + i, hi)
        assert m.rq(out) != m.rq(pools) and m.rd(rc, 144) == initial
        assert buckets(m, out) == palette
    print(
        "PASS",
        tag,
        "new",
        hex(new),
        "init",
        hex(init),
        "ret",
        hex(ret),
        "key advances",
        *(hex(pc) for _, pc, _ in ticks),
        "strong=1",
        hex(site),
        "subscription returns",
        hex(events[first][1]),
        hex(events[second][1]),
        "output",
        *(hex(a) for a in dict.fromkeys(pc for pc, _, _ in stores)),
    )
    return palette


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    for tag in ("linux", "android", "mac_x86", "mac_arm"):
        colors = probe(tag, None)
        if tag == "linux":
            base = colors
        assert colors == base
        gc.collect()
    for path, tag in players(args.player).items():
        if tag not in ("linux", "android"):
            parser.error("ELF candidates only")
        assert probe(tag, path) == base
        gc.collect()
