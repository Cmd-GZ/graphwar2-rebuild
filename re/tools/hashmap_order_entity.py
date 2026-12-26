#!/usr/bin/env python3
"""Check actual EntityDrawer map fields against the order seen by the TLS tracer.

The player can either inline the three-sprite array or call its Default
implementation. Derive labels from the observed writes and verify all five
map payloads separately. Only TLS access and seed acquisition are simulated.
"""
import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP

from hashmap_order_analysis import expand_canonical, release_site_ordinals
from hashmap_order_life import Player
from hashmap_order_static import extract_rebuilt_release_k0_sites
from linux_oracle import REF_DIR, _require as check
from player_machine import DX

MASK = (1 << 64) - 1
CASES = (
    ("warm", 1000, 2000, True),
    ("cold", 0x1122334455667788, 0x99AABBCCDDEEFF00, False),
    ("wrap", MASK - 2, 0x123456789ABCDEF0, True),
)
OFFSETS = (0x18, 0x48, 0x78, 0xA8, 0xD8)


def inputs(path):
    if path is None:
        machine = Player(REF_DIR / "game/libgraphwarrust.so", reference=True)
        return machine, 0x4B3FF0, {machine.rq(0x9BA798)}, {
            0x4B4047: dict(label="EntityDrawer::init", delta=5, site_rank=0)
        }
    machine = Player(path)
    sites, names = extract_rebuilt_release_k0_sites(path)
    candidates = [pc for pc, name in names.items()
                  if "::EntityDrawer as " in name and name.endswith("::IControl>::init")]
    check(len(candidates) == 1, candidates)
    seeds = {pc for pc, name in machine.symbols if name.endswith("::hashmap_random_keys")}
    check(seeds, "missing seed provider")
    ranks = release_site_ordinals(sites)
    return machine, candidates[0], seeds, {
        s["addr"]: dict(label=names[s["fn"]], delta=s["delta"], site_rank=ranks[s["addr"]])
        for s in sites
    }


def fields(machine, output, a, b):
    rows = []
    for offset in OFFSETS:
        ctrl, mask, growth, n, k0, k1 = struct.unpack("<6Q", machine.rd(output + offset, 48))
        check(ctrl and machine.rd(ctrl, 16) == b"\xff" * 16, ("control", offset))
        check((mask, growth, n, k1) == (0, 0, 0, b), ("map", offset))
        rows.append(((k0 - a) & MASK, k1))
    return rows


def run(path):
    m, entry, seeds, sites = inputs(path)
    m.slot = m.alloc(24)
    output, base = m.alloc(0x120) + 8, m.alloc(24)
    m.wr(base, bytes(range(24)))
    seed_calls, writes = [], []

    def seed(u):
        seed_calls.append((a, b))
        u.reg_write(DX, b)
        return a

    def record(u, _, addr, size, value, __):
        check((addr, size) == (m.slot, 8), (addr, size))
        writes.append((u.reg_read(UC_X86_REG_RIP), (value - a) & MASK))

    for pc in seeds:
        check(pc not in m.hooks, hex(pc))
        m.hooks[pc] = seed
        m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, record, begin=m.slot, end=m.slot + 7)
    for case, a, b, warm in CASES:
        writes.clear()
        seed_calls.clear()
        m.wr(m.slot, struct.pack("<QQQ", a if warm else 0, b if warm else 0, warm))
        m.wr(output - 8, b"\x5a" * 0x119)
        check(m.invoke(entry, output, base) == output)
        check(seed_calls == ([] if warm else [(a, b)]), seed_calls)
        check(m.rd(output - 8, 8) == m.rd(output + 0x109, 8) == b"\x5a" * 8)
        check(m.rd(output, 24) == bytes(range(24)) and m.rd(output + 0x108, 1) == b"\1")
        check(m.rd(m.slot, 17) == struct.pack("<QQB", (a + 5) & MASK, b, 1))
        if not warm:
            check(writes and writes[0][1] == 0, writes)
        events, start = [], 0
        for pc, end in writes[int(not warm):]:
            check(pc in sites and sites[pc]["delta"] == end - start, (hex(pc), start, end))
            events.append(dict(**sites[pc], ordinal=start, phase="init", release=path is not None,
                               site=hex(pc)))
            start = end
        tags = [(i, tag) for i, tag, _, _ in expand_canonical("original" if path is None else "rebuild", events)]
        expected = ["EntityDrawer::init#0(closing_ticks)", *["EntityDrawer::init#sprite"] * 3,
                    "EntityDrawer::init#4(name_labels)"]
        check(tags == list(enumerate(expected)), tags)
        rows = fields(m, output, a, b)
        check(rows == [(i, b) for i in range(5)], (case, rows))
        print(case, hex(entry), "writes", [(hex(pc), n) for pc, n in writes],
              "field offsets", [x for x, _ in rows])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", type=Path, default=[])
    args = parser.parse_args()
    run(None)
    for path in args.player:
        run(path)


if __name__ == "__main__":
    main()
