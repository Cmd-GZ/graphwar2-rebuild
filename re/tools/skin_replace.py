#!/usr/bin/env python3
"""Observe replacing one existing skin with a full table and a full event buffer."""

import argparse
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_MEM_WRITE
from linux_oracle import REF_DIR, _require as check
from player_machine import DI, SI, DX, SP, IP, Machine, player_elf_machines

HIGH = 1 << 63
K = 0x80000001
NEIGHBOR = 1


def table(m, t):
    ctrl, mask, _, count = unpack("<4Q", m.rd(t, 32))
    rows = {}
    for i, byte in enumerate(m.rd(ctrl, mask + 1)):
        if byte < 128:
            key, cap, ptr, size = unpack("<I4xQQQ", m.rd(ctrl - (i + 1) * 32, 32))
            check(key not in rows and size <= cap, ("slot", key, cap, size))
            check(m.blocks.get(ptr) == (cap, 1), "stale slot")
            rows[key] = cap, ptr, m.rd(ptr, size)
    check(len(rows) == count, ("item count", count, rows))
    return rows


def queue(m, q, staging):
    cap, buf, head, count, spare, tmp, n = unpack("<7Q", m.rd(q + 24, 56))
    if staging:
        check(count == 0, "unexpected primary queue")
        cap, buf, head, count = spare, tmp, 0, n
    else:
        check(n == 0, "unexpected staged events")
    check(count <= cap and m.blocks.get(buf) == (cap * 72, 8), "queue layout")
    events = []
    for i in range(count):
        p = buf + (head + i) % cap * 72
        tag, cap_s, ptr, length, key = unpack("<4QI", m.rd(p, 36))
        check(tag == HIGH + 51 and cap_s == length, "invalid clone")
        check(not length or m.blocks.get(ptr) == (length, 1), "stale queue string")
        events.append((key, m.rd(ptr, length) if length else b"", ptr))
    return events


def scenario(m, sites, n, staged, value, *, grow_queue, mutation=None):
    # The two high-bit neighbors differ only by bit 31.
    cap_q = n if grow_queue else n + 1
    setter, remove = sites
    obj, q, ctrl, arg = (m.alloc(size) for size in (168, 88, 16, 72))
    t = obj + 24
    m.wr(ctrl, b"\xff" * 16)
    m.wr(obj + 8, pack("<Q", q))
    for i in range(3):
        m.wr(t + 48 * i, pack("<6Q", ctrl, 0, 0, 0, 11, 22))
    buf = m.new(cap_q * 72, 8)
    fifo, stash = (0, 8, 0, 0), (0, 8, 0)
    if staged:
        stash = (cap_q, buf, 0)
    else:
        fifo = (cap_q, buf, cap_q - 2, 0)
    m.wr(q, pack("<11Q", 2, 1, 0, *fifo, *stash, int(staged)))

    def prepare(text):
        cap = len(text) + 19
        ptr = m.new(cap, 1)
        m.wr(ptr, text.ljust(cap, b"!"))
        m.wr(arg, pack("<3Q", cap, ptr, len(text)))
        return cap, ptr, text

    entries = {}
    for k in [NEIGHBOR, K, 0xFFFFFFFF, *range(2, n - 1)][:n]:
        data = b"old\x00side" if k == K else f"keep{k}".encode()
        entries[k] = prepare(data)
        m.invoke(setter, obj, k, arg)
    check(len(entries) == n and table(m, t) == entries, "setup")
    count = m.rq(t + 8) + 1
    full = n in (3, 7, 14, 28)
    check(
        count == {2: 4, 3: 4, 6: 8, 7: 8, 13: 16, 14: 16, 27: 32, 28: 32}[n]
        and m.rq(t + 16) == int(not full),
        ("initial occupancy", count, n),
    )
    old = entries[K]
    before = queue(m, q, staged)
    check(
        [(i, s) for i, s, p in before] == [(i, a[2]) for i, a in entries.items()],
        "order",
    )
    check(before[1][2] != old[1], "aliased old queue copy")
    new = prepare(value)
    current = entries | {K: new}
    trace = []
    previous = m.rq(t) - count * 32
    start_free = len(m.frees)
    at = {}
    insert_queues = []

    def check_events():
        queued = queue(m, q, staged)
        check(len(queued) == n + 1 and queued[:-1] == before, "earlier events changed")
        i, text, p = queued[-1]
        check((i, text) == (K, value), "replacement payload")
        check(
            p not in (new[1], old[1]) and p not in {row[2] for row in before}, "clone"
        )
        insert_queues.append(queued)

    def lock(u, op, p, size, value_, _):
        check(size == 8, "borrow counter")
        if value_:
            check(value_ & 0xFFFFFFFFFFFFFFFF == 0xFFFFFFFFFFFFFFFF, "exclusive")
            trace.append("borrow")
        else:
            check_events()
            trace.append("queued")
        at[trace[-1]] = hex(u.reg_read(IP))
        check(table(m, t) == entries, "early replacement")

    def accessed(u, op, p, size, val, _):
        if p == t or p == t + 24:
            check(
                trace and "queued" in trace and m.rq(q + 16) == 0, "early table resize"
            )
            if p == t:
                trace.append("resize")
                at["resize"] = hex(u.reg_read(IP))

    # During replacement the current table must retain its occupied controls
    # and key fields. Rehashing may write the new slab before it is installed.
    start = m.rq(t)
    base = previous
    writes = set()
    active = True

    def bucket_write(u, op, p, size, val, _):
        if not active:
            return
        if p <= t + 24 < p + size:
            check(p == t + 24 and size == 8 and val == n, "transient count change")
        if not base <= p < start + (start - base) // 32 + 16:
            return
        check("queued" in trace and not m.rq(q + 16), "early bucket store")
        check(p + size <= start, "changed active controls")
        offset = (p - base) % 32
        check(8 <= offset and offset + size <= 32, "overwrote key")
        check(m.u32(p - offset) == K, "wrote neighbor")
        writes.update(range(offset, offset + size))
        at.setdefault("write", hex(u.reg_read(IP)))

    free = m.one("__rustc::__rust_dealloc")
    real = m.hooks[free]

    def release(u):
        nonlocal base, start
        p = u.reg_read(DI)
        if p == previous:
            check(
                table(m, t) == entries and m.rq(q + 16) == 0,
                "old missing during resize",
            )
            check(not writes, "wrote old table before rehash")
            start = m.rq(t)
            base = start - (m.rq(t + 8) + 1) * 32
            trace.append("old.table")
        elif p == old[1]:
            check(
                (u.reg_read(SI), u.reg_read(DX)) == (old[0], 1), "old allocation shape"
            )
            check(
                m.rq(q + 16) == 0 and table(m, t) == current,
                "old freed before replacement",
            )
            check(writes == set(range(8, 32)), "incomplete new String")
            trace.append("old.value")
        elif p == new[1]:
            check(
                m.rq(q + 16) == 0
                and table(m, t) == {k: v for k, v in entries.items() if k != K},
                "old still present during removal",
            )
            trace.append("removed.value")
        else:
            raise AssertionError(("unexpected release", p))
        at[trace[-1]] = hex(m.rq(u.reg_read(SP)))
        check_events()
        return real(u)

    lhook = m.uc.hook_add(UC_HOOK_MEM_WRITE, lock, begin=q + 16, end=q + 23)
    thook = m.uc.hook_add(UC_HOOK_MEM_WRITE, accessed, begin=t, end=t + 31)
    whook = m.uc.hook_add(UC_HOOK_MEM_WRITE, bucket_write)
    m.hooks[free] = release
    try:
        m.invoke(setter, obj, NEIGHBOR if mutation == "neighbor" else K, arg)
        active = False
        check(table(m, t) == current, "replacement")
        check_events()
        grown = m.rq(t + 8) + 1
        m.wr(arg, pack("<QI", HIGH + 14, K).ljust(72, b"\0"))
        if mutation == "clone":
            # A queue copy pointing at the discarded table string must be rejected.
            fifo_cap, fifo_buf, fifo_head = unpack("<3Q", m.rd(q + 24, 24))
            m.wr(fifo_buf + ((fifo_head + 1) % fifo_cap) * 72 + 16, pack("<Q", old[1]))
        if mutation == "omit":
            m.wr(arg + 8, pack("<I", 0))
        m.invoke(remove, obj, arg)
        check(K not in table(m, t) and trace[-1] == "removed.value", "first removal")
        removed_frees = len(m.frees)
        check_events()
        m.invoke(remove, obj, arg)
        check(len(m.frees) == removed_frees, "second removal")
        check_events()
        check(all(row == insert_queues[0] for row in insert_queues), "queue mutated")
        check(
            table(m, t) == {k: v for k, v in entries.items() if k != K},
            "neighbor changed",
        )
        result = (
            n,
            staged,
            value,
            count,
            grown,
            trace,
            [
                {old[1]: "old", new[1]: "new", previous: "table", buf: "buffer"}[p]
                for p in m.frees[start_free:]
            ],
        )
        check(grown == (count * 2 if full else count), "unexpected growth")
        check(
            trace
            == ["borrow", "queued"]
            + (["resize", "old.table"] if full else [])
            + ["old.value", "removed.value"],
            "release order",
        )
        check(
            result[-1]
            == (["buffer"] if grow_queue else [])
            + (["table"] if full else [])
            + ["old", "new"],
            "allocation lifetime",
        )
        return result, at
    finally:
        m.hooks[free] = real
        m.uc.hook_del(lhook)
        m.uc.hook_del(thook)
        m.uc.hook_del(whook)


def trial(path=None):
    m = Machine(path or REF_DIR / "game/libgraphwarrust.so", reference=not path)
    if path:

        def resolve(name):
            suffix = (
                "::GraphwarGraphicsManager>::" + name,
                "::GraphwarGraphicsManager::" + name,
            )
            sites = {pc for pc, n in m.symbols if n.endswith(suffix)}
            check(len(sites) == 1, ("method", name, sites))
            return sites.pop()

        sites = resolve("set_skin_graphics"), resolve("handle_entity_removed_event")
    else:
        sites = 0x468C70, 0x469220
    result = []
    for n in (2, 3, 6, 7, 13, 14, 27, 28):
        for staged in (False, True):
            for value in (b"old\x00side", "新⚽".encode(), b""):
                for grow_queue in (False, True):
                    row, at = scenario(
                        m, sites, n, staged, value, grow_queue=grow_queue
                    )
                    if (
                        n in (2, 3)
                        and not staged
                        and value.startswith(b"old")
                        and grow_queue
                    ):
                        print(row, at, flush=True)
                    result.append(row)
    if not path:
        for mutation, expect in [
            ("neighbor", "replacement payload"),
            ("clone", "stale queue string"),
            ("omit", "first removal"),
        ]:
            try:
                scenario(m, sites, 7, False, b"new", grow_queue=True, mutation=mutation)
            except AssertionError as exc:
                check(expect in str(exc), ("unexpected rejection", mutation, str(exc)))
                print("rejected", mutation, expect)
            else:
                raise AssertionError(("accepted", mutation))
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--player", type=Path, action="append", required=True)
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if any(v != 62 for v in player_elf_machines(args.player).values()):
        p.error("Linux x86-64 ELF only")
    expected = trial()
    for path in args.player:
        check(trial(path) == expected, ("differs", path))
    print("ok", len(expected), "cases per library")
