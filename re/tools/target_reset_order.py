#!/usr/bin/env python3
"""Observe target ID loads relative to the LifeState borrow on Linux x86-64.

Use a synthetic HashSet and both teams alive. Stub the lookup and reset calls
to isolate argument evaluation. Stop at turn lookup. In the last case only,
mutate the current ID at the borrow store and restore it at function entry.
This is an artificial order discriminator, not a gameplay sample.
"""

import argparse
import struct
from pathlib import Path

from linux_oracle import LinuxOracle
from linux_oracle import _require as check
from player_machine import AX, CX, DI, DX, IP, SI, SP, Machine
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

MUT = (1 << 64) - 1
MASK = (1 << 32) - 1
REF = {
    "entry": 0x4759F0,
    "count": 0x3D3530,
    "teams": 0x473520,
    "targets": 0x46EE00,
    "life": 0x46D6A0,
    "turn": 0x46CE20,
    "get": 0x454950,
    "set": 0x454B40,
}


def addresses(m):
    gsm = "GraphwarGameStateManager>::"
    life = "GraphwarLifeManager>::"
    entries = {
        "entry": gsm + "queue_end_turn_trigger::{closure#0}",
        "count": "GraphwarEventQueue>::add_event",
        "teams": gsm + "get_alive_teams",
        "get": life + "get_alive",
        "set": life + "set_alive",
    }
    for key, part in (("targets", "Target"), ("life", "Life"), ("turn", "Turn")):
        entries[key] = (
            f"::get_module_wk::<gw2_rebuild::graphwar_{part.lower()}_manager::Graphwar{part}Manager>"
        )
    return {name: m.pick(suffix) for name, suffix in entries.items()}


def run(path, previous, trace):
    m = Machine(path) if path else LinuxOracle()
    sites = addresses(m) if path else REF
    u = m.uc
    gsm, queue, targets, life = (m.alloc(n) for n in (296, 128, 128, 128))
    ctrl = (m.alloc(128) + 79) & -16
    stack = 0x7000000000
    u.mem_map(stack, 0x10000)

    def add(*event):
        if trace:
            print(hex(u.reg_read(IP)), *event)
        log.append(event)

    def ptr(i):
        return ctrl - 4 * (i + 1)

    def record(u, pc, n, key):
        a, b = u.reg_read(DI), u.reg_read(SI)
        result = 0
        if key == "count":
            check(a == queue + 24 and m.rq(queue + 16) == MUT)
            add(key)
        else:
            check(m.rq(queue + 16) == 0)
        if key == "teams":
            check(a == gsm)
            u.reg_write(DX, 1)
            result = 1
            add(key)
        if key in ("targets", "life", "turn"):
            check(a == gsm + 224)
            add(key)
            if key == "turn":
                check(m.rq(targets) == m.rq(life) == 1)
                check(m.rq(targets + 16) == m.rq(life + 16) == 0)
                u.emu_stop()
                return
            result = targets if key == "targets" else life
        if key in ("get", "set"):
            check(a == life + 24 and m.rq(targets + 16) == 1)
            check(m.rq(life + 16) == (1 if key == "get" else MUT))
            i = indexes[key]
            add(key, i, b & MASK)
            if key == "set":
                check(u.reg_read(DX) & 255 == 1 and u.reg_read(CX) & 1 == 0)
            else:
                result = int(i == first)
            m.wr(ptr(i), struct.pack("<I", ids[i]))
            indexes[key] += 1
        u.reg_write(AX, result)
        sp = u.reg_read(SP)
        u.reg_write(IP, m.rq(sp))
        u.reg_write(SP, sp + 8)

    def read(u, access, p, n, value, _):
        check(n == 4 and (ctrl - p) % 4 == 0 and m.rq(targets + 16) == 1)
        add("id", (ctrl - p) // 4 - 1, int.from_bytes(m.rd(p, 4), "little"), m.rq(life + 16))

    def loan(u, access, p, n, value, table):
        check(n == 8 and p == table + 16)
        new = value & MUT
        add("targets-loan" if table == targets else "life-loan", new)
        if table == life and new and change:
            i = indexes["get" if new == 1 else "set"]
            m.wr(ptr(i), struct.pack("<I", ids[i] ^ MASK))

    for key, pc in sites.items():
        if key != "entry":
            u.hook_add(UC_HOOK_CODE, record, key, begin=pc, end=pc)
    u.hook_add(UC_HOOK_MEM_READ, read, begin=ctrl - 64, end=ctrl - 1)
    for p in (targets, life):
        u.hook_add(UC_HOOK_MEM_WRITE, loan, p, begin=p + 16, end=p + 23)
    for ids, first, change in (
        ([], None, False),
        ([3, 4], None, False),
        ([7], 0, False),
        ([2, 0, MASK], 1, False),
        ([2, 0, MASK], 1, True),
    ):
        indexes = {"get": 0, "set": 0}
        log = []
        m.wr(gsm, bytes(296))
        m.wr(gsm + 216, struct.pack("<Q", queue))
        m.wr(gsm + 285, b"\x01")
        m.wr(gsm + 288, b"\x05")
        for p in (queue, targets, life):
            m.wr(p, struct.pack("<3Q", 2, 1, 0))
        m.wr(targets + 48, struct.pack("<4Q", ctrl, 15, 14 - len(ids), len(ids)))
        m.wr(ctrl, bytes(len(ids)) + b"\xff" * (16 - len(ids)))
        for i, entity in enumerate(ids):
            m.wr(ptr(i), struct.pack("<I", entity))
        u.reg_write(DI, 1)
        u.reg_write(SI, gsm)
        u.reg_write(SP, stack + 0xEFF8)
        u.emu_start(sites["entry"], 0, count=4096)
        want = [("count",), ("teams",), ("targets",), ("life",)]
        for method, value in (("get", 1), ("set", MUT)):
            if method == "set" and first is None:
                break
            want.append(("targets-loan", 1))
            for i, entity in enumerate(ids):
                after = entity ^ MASK if change and not previous else entity
                order = [("life-loan", value), ("id", i, after, 0 if previous else value)]
                want.extend(order[::-1] if previous else order)
                want.extend([(method, i, after), ("life-loan", 0)])
                if method == "get" and i == first:
                    break
            want.append(("targets-loan", 0))
        want.append(("turn",))
        check(log == want, (path, log, want))
    print(
        path or "Linux",
        hex(sites["entry"]),
        "load-before-borrow" if previous else "borrow-before-load",
        "5 cases, last intervention:",
        [row for row in log if row[0] in ("get", "set")],
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", action="append", type=Path, default=[])
    p.add_argument("--previous", action="append", type=Path, default=[])
    p.add_argument("--trace", action="store_true")
    args = p.parse_args()
    run(None, False, args.trace)
    for path in args.previous:
        run(path, True, args.trace)
    for path in args.player:
        run(path, False, args.trace)


if __name__ == "__main__":
    main()
