#!/usr/bin/env python3
"""Observe Rust replay destruction on synthetic Linux data, without opening a replay.

Drive the real player constructor, including mixed string events, normal and
clip checkpoints. Also isolate empty fields with spare capacity and the None
option. ReplayEntryInfo uses the field identities checked by replay_row_unwind.
"""

import argparse
import gc
from itertools import product
from pathlib import Path
from struct import pack, pack_into, unpack

from linux_oracle import REF_DIR, _require as check
from player_machine import Machine, player_elf_machines

REPLAY = "gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer"
ENTRY = "gw2_rebuild::graphwar_replay_control::ReplayEntryInfo"
ROW = (("file", b"123"), ("timestamp", b"1970-01-01 00:02:03"), ("title", b"game"))
HI = 1 << 63


def words(*values):
    return pack(f"<{len(values)}Q", *values)


def sites(m, reference):
    if reference:
        check(m.rq(0x9BA5A0) == 0x528070)
        return 0x3D6D70, 0x4DB970, 0x521930, [0x3B7920]

    def drops(ty):
        names = {
            f"core::ptr::{s}<{ty}>"
            for s in ("drop_glue::", "drop_in_place::", "drop_in_place")
        }
        found = sorted({pc for pc, n in m.symbols if n in names})
        check(found, ("missing destructor", ty))
        return found

    [ctor] = {p for p, n in m.symbols if n in (f"<{REPLAY}>::new", f"{REPLAY}::new")}
    [entry] = drops(ENTRY)
    [direct] = drops(REPLAY)
    return ctor, entry, direct, drops(f"core::option::Option<{REPLAY}>")


def storage(m, payload, cap, stride, align):
    check(len(payload) % stride == 0 and len(payload) <= stride * cap)
    p = m.new(cap * stride, align) if cap else align
    if payload:
        m.wr(p, payload)
    return words(cap, p, len(payload) // stride), p


def release(m, dest, slot, expected):
    live = [(name, ptr) for name, ptr in expected if ptr > 8]
    names = {p: name for name, p in live}
    check(
        len(names) == len(live) and names.keys() == m.blocks.keys(),
        ("live", live, m.blocks),
    )
    first = len(m.frees)
    m.invoke(dest, slot)
    order = [names[p] for p in m.frees[first:]]
    check(
        order == [name for name, _ in live] and not m.blocks,
        (hex(dest), live, order, m.blocks),
    )
    return order


def row_cases(m, entry):
    p = m.alloc(88)
    for modes in product(range(3), repeat=3):
        owners = []
        for j, (mode, (label, text)) in enumerate(zip(modes, ROW, strict=True)):
            v, addr = storage(
                m, text if mode == 2 else b"", len(text) + 2 if mode else 0, 1, 1
            )
            m.wr(p + 24 * j, v)
            owners.append((label, addr))
        m.wr(p + 72, bytes(16))
        order = release(m, entry, p, owners)
        if modes == (2, 2, 2):
            print("metadata", *order)


def constructed(m, ctor, dest, items, spare, cursor):
    events = bytearray(len(items) * 80)
    owners = []
    normal, clips = [], []
    for i, (kind, value) in enumerate(items):
        addr = 80 * i
        if kind == "s":
            name = f"name-{i}".encode()
            v, p = storage(m, name, 15 + i, 1, 1)
            owners.append((f"string-{i}", p))
            pack_into("<Q24s", events, addr, HI + 29, v)
        else:
            check(kind in ("w", "e"))
            pack_into("<QB", events, addr, HI + 30, 2 if kind == "w" else 5)
            (clips if kind == "w" else normal).append(value)
        pack_into("<I", events, addr + 72, value)
    if items:
        normal.append(items[-1][1])
        clips.append(items[-1][1])
    header, slot = m.alloc(24), m.alloc(96)
    inp, ptr = storage(m, bytes(events), len(items) + spare, 80, 8)
    owners.append(("events", ptr))
    m.wr(header, inp)
    m.wr(slot, b"\x55" * 96)
    check(m.invoke(ctor, slot, header) == slot)
    check(m.rq(slot) == 0 and m.rd(slot + 16, 24) == inp and m.u32(slot + 88) == 0)
    if cursor:
        check(items)
        m.wr(slot, words(1, len(items) - 1))
    for name, off, expected in (("normal", 40, normal), ("clip", 64, clips)):
        cap, p, n = unpack("<3Q", m.rd(slot + off, 24))
        ticks = sorted(set(expected))
        check(n == len(ticks) and cap >= n)
        if ticks:
            check(m.rd(p, n * 4) == pack(f"<{n}I", *ticks))
            check(m.blocks[p] == (cap * 4, 4))
        else:
            check(cap == 0 and p == 4)
        owners.append((name, p))
    order = release(m, dest, slot, owners)
    if cursor:
        print(hex(dest), *order)


def replay_cases(m, ctor, dest, option):
    if option:
        slot = m.alloc(96)
        m.wr(slot, words(2) + bytes([0xA5]) * 88)
        release(m, dest, slot, [])
    mixed = [("s", 2), ("w", 10), ("e", 13), ("s", 15)]
    mixed += [("w", t) for t in (3, 1, 1, 5, 13, 19, 22, 27, 20)]
    for items, spare, cursor in (
        ([], 0, False),
        ([], 2, False),
        ([("s", 7)], 0, False),
        ([("w", 3), ("w", 4), ("w", 5)], 1, False),
        ([("e", 2), ("e", 3)], 1, False),
        (mixed, 2, False),
        (mixed, 2, True),
    ):
        constructed(m, ctor, dest, items, spare, cursor)
    # A real nonempty constructor always appends the final tick to BOTH tables.
    # Isolate the destructor's capacity checks with manually built empty vectors.
    for flags in product(range(2), repeat=3):
        owners = []
        slot = m.alloc(96)
        m.wr(slot, bytes(96))
        for i, (name, stride, align) in enumerate(
            (("events", 80, 8), ("normal", 4, 4), ("clip", 4, 4))
        ):
            vec, p = storage(m, b"", (i + 1) * flags[i], stride, align)
            owners.append((name, p))
            m.wr(slot + 16 + i * 24, vec)
        release(m, dest, slot, owners)


def suite(path):
    m = Machine(path or REF_DIR / "game/libgraphwarrust.so", reference=path is None)
    ctor, entry, direct, opts = sites(m, path is None)
    print("new, entry, direct, options", *map(hex, (ctor, entry, direct, *opts)))
    row_cases(m, entry)
    replay_cases(m, ctor, direct, False)
    for addr in opts:
        replay_cases(m, ctor, addr, True)
    print(f"PASS 27 metadata, 15 direct, {16 * len(opts)} option trials")


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", required=True)
    args = ap.parse_args()
    if not __debug__:
        ap.error("requires assertions")
    check(
        set(player_elf_machines(args.player).values()) == {62}, "requires Linux x86-64"
    )
    for path in [None, *args.player]:
        suite(path)
        gc.collect()


if __name__ == "__main__":
    main()
