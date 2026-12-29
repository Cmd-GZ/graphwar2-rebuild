#!/usr/bin/env python3
"""Run the guest's handle_tick with distinguishable synthetic FnMut callbacks.

The tick handler, key hashing, map removal, iteration, destruction dispatch and
return are guest code. Supply prebuilt buckets and callback bodies, including
same-key reinsertion after the original vector has detached. These are order
controls, not claims that a normal match supplies any of these callbacks.
"""

import argparse
from pathlib import Path
from struct import pack, unpack
import subprocess

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X30

from crossarch_emu import A64
from linux_oracle import LinuxOracle, REF_DIR, _require as check
from module_container_oracle import AndroidOracle
from player_machine import DI, SI, SP, Machine, player_elf_machines
from turn_deadline_sites import call_target, instructions

MAX = (1 << 32) - 1
# Labels in forward vector order, deliberately unrelated to the key order.
INITIAL = {40: "A", 42: "BCD", 43: "EF", MAX: "X"}
APPEND = {
    "B": [(42, "G"), (43, "H"), (44, "I")],
    "C": [(42, "J"), (40, "K")],
    "X": [(0, "L")],
}
STEPS = (
    (41, ""),
    (42, "BCD"),
    (43, "EFH"),
    (44, "I"),
    (42, "GJ"),
    (42, ""),
    (45, ""),
    (40, "AK"),
    (0, ""),
    (MAX, "X"),
    (0, "L"),
)


class ArmPlayer(A64):
    invoke = AndroidOracle.invoke


def resolve(path, arm):
    if path is None:
        if arm:
            return AndroidOracle(), 0x4A6AD4
        return Machine(
            REF_DIR / "upstream/libgraphwarrust.so", reference=True
        ), 0x470840
    m = ArmPlayer(str(path)) if arm else Machine(path)
    rows = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
    names = (
        "::GraphwarGameStateManager>::handle_tick",
        "::GraphwarGameStateManager::handle_tick",
    )
    [entry] = [int(s.split()[0], 16) for s in rows.splitlines() if s.endswith(names)]
    return m, entry


def run(path, arm, trace=False):
    m, entry = resolve(path, arm)
    first, second = (UC_ARM64_REG_X0, UC_ARM64_REG_X1) if arm else (DI, SI)
    calls = [
        p for i in instructions(m, arm, (entry, 128)) if (p := call_target(m, i, arm))
    ]
    check(len(calls) >= 2, calls)
    hash_key, remove = calls[:2]
    if path is None:
        anchors = (0x3EC7F0, 0x3C6620) if arm else (0x47DEC0, 0x4863A0)
        check((hash_key, remove) == anchors)
    g, event = m.alloc(296), m.alloc(72)
    m.wr(g, bytes(296))
    m.wr(g + 288, b"\x05")  # ExecutingResults, no timer or setup transition.
    table = g + 232
    # 64 non-overlapping buckets and their control bytes with trailing mirror.
    ctrl = (m.alloc(64 * 32 + 96) + 15) // 16 * 16 + 64 * 32
    m.wr(ctrl, b"\xff" * 80)
    m.wr(table, pack("<6Q", ctrl, 63, 56, 0, 12345, 67890))
    hashes = {}
    for key in (40, 42, 43, 44, MAX, 0):
        m.wr(event, pack("<I", key))
        hashes[key] = m.invoke(hash_key, g + 264, event)
    check(
        len({h & 63 for h in hashes.values()}) == len(hashes),
        "fixture needs distinct buckets",
    )
    body, drop, vtable = m.alloc(16), m.alloc(16), m.alloc(40)
    ret = bytes.fromhex("c0035fd6") if arm else b"\xc3"
    for p in (body, drop):
        m.wr(p, ret)
    m.wr(vtable, pack("<5Q", drop, 8, 8, 0, body))
    labels = {}

    def owned(size):
        ptr = m.alloc(size)
        if isinstance(m, Machine):
            m.blocks[ptr] = (size, 8)
        return ptr

    def append(key, label):
        h = hashes[key]
        slot = h & 63
        bucket = ctrl - 32 * (slot + 1)
        if m.rd(ctrl + slot, 1) == b"\xff":
            ptr = owned(8 * 16)
            n = 0
            m.wr(bucket, pack("<4Q", key, 8, ptr, n))
            m.wr(ctrl + slot, bytes([h >> 57]))
            if slot < 16:
                m.wr(ctrl + slot + 64, bytes([h >> 57]))
            left, live = m.rq(table + 16), m.rq(table + 24)
            m.wr(table + 16, pack("<2Q", left - 1, live + 1))
        else:
            k, cap, ptr, n = unpack("<4Q", m.rd(bucket, 32))
            check(k == key and n < cap == 8)
        data = owned(8)
        labels[data] = label
        m.wr(ptr + n * 16, pack("<2Q", data, vtable))
        m.wr(bucket + 24, pack("<Q", n + 1))

    def observe(stage):
        got = {}
        for p in LinuxOracle.buckets(m, table, 32):
            key, cap, ptr, n = unpack("<4Q", m.rd(p, 32))
            check(key not in got and n <= cap == 8)
            got[key] = "".join(labels[m.rq(ptr + 16 * i)] for i in range(n))
        check(got == expected and len(got) == m.rq(table + 24), (stage, got, expected))
        if trace:
            print(now, stage, got)

    def visit(u, pc, _, kind):
        if path is None:
            ret_addr = u.reg_read(UC_ARM64_REG_X30) if arm else m.rq(u.reg_read(SP))
            call_site, drop_site = (0x4A6B84, 0x4A6B94) if arm else (0x470922, 0x470930)
            check(ret_addr == (call_site if pc == body else drop_site), hex(ret_addr))
        name = labels[u.reg_read(first)]
        events.append(kind + name)
        observe(kind + name)
        if pc == body:
            check(u.reg_read(second) == g, "callback receiver")
            for key, label in APPEND.get(name, ()):
                append(key, label)
                expected[key] = expected.get(key, "") + label

    for addr, kind in ((body, "+"), (drop, "-")):
        m.uc.hook_add(UC_HOOK_CODE, visit, user_data=kind, begin=addr, end=addr)
    m.uc.ctl_flush_tb()
    expected = INITIAL.copy()
    for key, names in INITIAL.items():
        for name in names:
            append(key, name)
    for now, order in STEPS:
        events = []
        observe("before")
        check(expected.pop(now, "") == order, "fixture order")
        m.wr(event, pack("<QI", 1 << 63, now))
        m.invoke(entry, g, event)
        wanted = [mark + name for name in order for mark in "+-"]
        check(events == wanted, (now, events, wanted))
        observe("returned")
    check(not expected)
    if isinstance(m, Machine):
        check(not m.blocks, "missing guest deallocation")
    print(
        path or ("android" if arm else "linux"),
        hex(entry),
        hex(remove),
        len(STEPS),
        "ticks,",
        len(labels),
        "calls + drops",
    )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", action="append", default=[], type=Path)
    p.add_argument("--trace", action="store_true")
    args = p.parse_args()
    players = player_elf_machines(args.player)
    for arm in (False, True):
        run(None, arm, args.trace)
    for path, cpu in players.items():
        run(path, cpu == 183, args.trace)


if __name__ == "__main__":
    main()
