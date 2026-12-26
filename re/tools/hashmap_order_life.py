#!/usr/bin/env python3
"""Compare the three life-manager map fields with the guest TLS writes.

Execute only Rc::new_cyclic_in. Start with a synthetic initialized RandomState
and a non-dereferenced event queue. Compare the stored fields independently of
the site labels attached by the live tracer.
"""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP

from hashmap_order_analysis import expand_canonical, release_site_ordinals
from hashmap_order_static import extract_rebuilt_release_k0_sites
from linux_oracle import LinuxOracle, _require as check
from player_machine import DI, SI, Machine

MASK = (1 << 64) - 1
QUEUE = 0x12345678
INITIAL = (0x1234, MASK - 1, MASK, 0)
FIELDS = ("alive", "death_tick", "pending_deaths")
SITES = (0x523E3E, 0x523E98, 0x52400D)


class Player(Machine):
    def host(self, u, name):
        if name == "__tls_get_addr":
            return self.slot
        return super().host(u, name)


def record(m, entry, sites):
    # Capture the actual width and value, including partial coalescing.
    writes = []
    m.slot = m.alloc(24)

    def store(u, _, addr, size, value, __):
        check((addr, size) == (m.slot, 8), (addr, size))
        before = m.rq(addr)
        writes.append((u.reg_read(UC_X86_REG_RIP), before, (value - before) & MASK))

    m.uc.hook_add(UC_HOOK_MEM_WRITE, store, begin=m.slot, end=m.slot + 7)
    result = []
    for start in INITIAL:
        writes.clear()
        m.wr(m.slot, struct.pack("<QQQ", start, 0x5678, 1))
        rc = m.invoke(entry, QUEUE)
        check((m.rq(rc), m.rq(rc + 8), m.rq(rc + 24), m.rq(rc + 32)) == (1, 2, rc, QUEUE))
        arc = m.rq(rc + 40)
        check((m.rq(arc), m.rq(arc + 8)) == (1, 1))
        # Each map has 32 bytes of table state followed by the two hasher words.
        data = tuple(m.rd(p, 16) for p in (arc + 0x38, arc + 0x68, rc + 0x50))
        check(data == tuple(struct.pack("<QQ", (start + i) & MASK, 0x5678) for i in range(3)), data)
        check(m.rq(m.slot) == (start + 3) & MASK)
        check([(a, d) for a, _, d in writes] == sites, writes)
        check(
            [((k + j) & MASK) for _, k, width in writes for j in range(width)]
            == [struct.unpack_from("<Q", row)[0] for row in data],
            writes,
        )
        result.append(data)
    print(hex(entry), "writes", [(hex(a), d) for a, d in sites], "fields", FIELDS, len(result), "inputs")
    return result


def original():
    m = LinuxOracle()
    m.hook(0x94ECD0, lambda _: m.slot)
    m.hook(0x528060, lambda u: m.alloc(u.reg_read(DI), u.reg_read(SI)))
    m.hook(0x5280A0, lambda _: 0)
    return record(m, 0x523DE0, [(a, 1) for a in SITES])


def player(path):
    m = Player(path)
    sites, names = extract_rebuilt_release_k0_sites(path)
    entries = [a for a, name in names.items() if "GraphwarLifeManager>>>::new_cyclic_in::" in name]
    check(len(entries) == 1, entries)
    entry = entries[0]
    group = [s for s in sites if s["fn"] == entry]
    ranks = release_site_ordinals(group)
    events = [
        dict(
            ordinal=ranks[s["addr"]],
            site_rank=ranks[s["addr"]],
            release=True,
            label=names[entry],
            phase="new",
            delta=s["delta"],
        )
        for s in group
    ]
    tags = [(i, t) for i, t, _, _ in expand_canonical("rebuild", events)]
    check(
        tags == [(i, f"GraphwarLifeManager::new#{i}({field})") for i, field in enumerate(FIELDS)], tags
    )
    return record(m, entry, [(s["addr"], s["delta"]) for s in group])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    args = parser.parse_args()
    truth = original()
    for path in args.player:
        check(player(path) == truth, path)


if __name__ == "__main__":
    main()
