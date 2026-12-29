#!/usr/bin/env python3
"""Run the four neighboring FunctionData accessors in the supplied 2.0.60 PE.

The table and its insertion order are synthetic. Hashing, lookup and copying
are guest code. Only the allocator and standard memory operations are stubbed.
"""

import argparse
from collections import Counter
from struct import pack, unpack

from windows_machine import WindowsMachine, _require as check

HIGH = 1 << 63
OWNER = ("graphwar_function_manager", "GraphwarFunctionData")
TEXT = (("get_function_text", 0xD83A0), ("get_corrected_function_text", 0xD8840))
TICKS = (("get_function_update_tick", 0xD8650), ("get_function_active_tick", 0xD8580))
STRIDE = 120
SEED = (0x492A, 0x197F5311)
# Original / corrected / edited at / active at.
VALUES = (
    (None, None, None, None),
    ("x", "(-x)", 23, 91),
    ("", "x+λ", 0, None),
    ("x*α", "", 0xFFFFFFFF, 0),
    ("sin x", None, 2**31, 2**32 - 1),
    (None, "x", None, 14),
)


def text(m, value):
    if value is None:
        return pack("<QQQ", HIGH, 0, 0)
    raw = value.encode()
    cap = len(raw) + 11
    data = m.alloc(cap)
    if raw:
        m.wr(data, raw)
    return pack("<QQQ", cap, data, len(raw))


def tick(value):
    return pack("<II", value is not None, value if value is not None else 0xA1B2C3D4)


def entry(m, key, row):
    raw, corrected, update, launch = row
    return (
        pack("<I4x3Q", key, 0, 8, 0)
        + text(m, raw)
        + text(m, corrected)
        + pack("<3Q", HIGH, 0, 0)
        + tick(update)
        + tick(launch)
    )


def read_text(m, live, pc, table, key, value):
    buf = m.alloc(56)
    marker = b"!" * 16
    m.wr(buf, marker + b"?" * 24 + marker)
    check(m.invoke(pc, buf + 16, table, key)[0] == buf + 16)
    check(m.rd(buf, 16) == m.rd(buf + 40, 16) == marker)
    cap, ptr, length = unpack("<3Q", m.rd(buf + 16, 24))
    if value is None:
        check(cap == HIGH and not live, (key, "None", cap, live))
        return
    raw = value.encode()
    check((cap, length) == (len(raw), len(raw)), (key, cap, length))
    if raw:
        check(
            live == {ptr: (length, 1)} and m.rd(ptr, length) == raw, (key, length, live)
        )
        m.wr(ptr, b"!" * length)
        live.pop(ptr)
    else:
        check(ptr != 0 and not live)


def run():
    m = WindowsMachine()
    check(any("11BuildHasher8hash_one17h" in name for name in m.text[0x1800664F0]))
    live = m.memory_imports()
    texts, ticks = (
        [m.method(OWNER, name, va) for name, va in pairs] for pairs in (TEXT, TICKS)
    )
    size = 16
    buckets = m.alloc(STRIDE * size + 32)
    ctrl = buckets + size * STRIDE
    table = m.alloc(48)
    key_at = m.alloc(4)
    owners = {}
    totals = Counter()

    def lookup(key, values):
        before = m.rd(buckets, STRIDE * size + 32), m.rd(table, 48)
        for i, pc in enumerate(texts):
            read_text(m, live, pc, table, key, values[i])
            totals["text"] += 1
        for i, pc in enumerate(ticks):
            flag, payload = m.invoke(pc, table, key)
            want = values[i + 2]
            check(flag & 0xFFFFFFFF == int(want is not None), (key, want, flag))
            if want is not None:
                check(payload & 0xFFFFFFFF == want, (key, want, payload))
            totals["ticks"] += 1
        check(before == (m.rd(buckets, STRIDE * size + 32), m.rd(table, 48)))
        check(not live)

    m.wr(ctrl, b"\xff" * 32)
    m.wr(table, pack("<6Q", ctrl, 15, 14, 0, *SEED))
    lookup(0, VALUES[0])

    # Find a cluster that wraps through slot zero. The last query misses in
    # the occupied cluster with the same hash fragment as the first two keys.
    def hashed(key):
        m.wr(key_at, pack("<I", key))
        return m.invoke(0x1800664F0, table + 32, key_at)[0]

    colliders = (18, 2575, 3832)
    hashes = [hashed(key) for key in colliders]
    check({h & 15 for h in hashes} == {15}, hashes)
    check(len({h >> 57 for h in hashes}) == 1, hashes)
    keys = (*colliders[:2], 0xFFFFFFFF, 0x80000000, 0, 0xA1B2C3D4)
    check(len(set(keys + (colliders[2],))) == len(VALUES) + 1)
    for key, data in zip(keys, VALUES):
        h = hashed(key)
        slot = h & 15
        while slot in owners:
            slot = (slot + 1) & 15
        owners[slot] = key
        buf = entry(m, key, data)
        check(len(buf) == STRIDE)
        m.wr(ctrl - STRIDE * (1 + slot), buf)
        m.wr(ctrl + slot, bytes([h >> 57]))
    m.wr(ctrl + 16, m.rd(ctrl, 16))
    m.wq(table + 16, 14 - len(owners))
    m.wq(table + 24, len(owners))
    check(owners[15] == colliders[0] and owners[0] == colliders[1], owners)
    lookup(colliders[2], VALUES[0])
    for key, data in zip(keys, VALUES):
        lookup(key, data)
        lookup(key, data)
    check(totals == {"text": 28, "ticks": 28}, totals)
    print("Windows 2.0.60", dict(totals), "collision cluster", colliders)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.parse_args()
    run()
