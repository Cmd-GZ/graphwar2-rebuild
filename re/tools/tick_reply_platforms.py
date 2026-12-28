#!/usr/bin/env python3
"""Trace the TickReply arm after decoding on five original desktop/mobile images.

Only the state byte and input event are supplied. Use each client's actual
module registry. Observe clocks, reference counts and input consumption.
"""

import argparse
import gc
from itertools import product
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from connection_removed_ingress import B, Dispatch, HIGH
from empty_request_platforms import STAMP
from linux_oracle import LinuxOracle
from macos_symbols import Mach, slices
from player_machine import player_elf_machines

# Discriminant, payload, state, tick store, state release, clock release.
# PE addresses are RVAs. Mach-O addresses are relative to the mapped slice.
SITES = {
    "linux": (0x3E284E, 0x3E288A, 0x3E28C9, 0x3E28E3, 0x3E28E7, 0x3E28F7),
    "android": (0x3E6E18, 0x3E6E5C, 0x3E6E98, 0x3E6EB0, 0x3E6EBC, 0x3E6ED4),
    "windows": (0x19B1B2, 0x19B1EB, 0x19B22A, 0x19B244, 0x19B247, 0x19B256),
    "x86_64": (0x18C991, 0x18C9CD, 0x18CA1E, 0x18CA37, 0x18CA3B, 0x18CA4C),
    "arm64": (0x091BE8, 0x091C28, 0x091C68, 0x091C80, 0x091C8C, 0x091CA4),
}
TICKS = (61, 61, 0, 0xFFFFFFFF, 0x01020304)
TAG = HIGH + 2


def run(arch, *, path=None, image=None, previous=False):
    d = Dispatch(arch, STAMP, path=path, image=image)
    m = d.vm
    base = B if d.windows else 0
    registry = m.rq(d.client + 64)
    entries = {m.rq(p + 16) for p in LinuxOracle.buckets(m, registry + 24, 32)}
    assert len(entries) == 22 and d.g in entries
    event = m.alloc(72)

    def counts():
        return {p: (m.rq(p), m.rq(p + 16)) for p in entries}

    def call(state, tick):
        m.wr(d.state, bytes([state]))
        m.wr(event, pack("<QI", TAG, tick) + b"\xa5" * 60)
        m.invoke(d.down, event, d.client, d.client + 64)
        assert counts() == before and d.queues() == ([], [])
        assert m.rd(d.state, 1) == bytes([state])

    # Identify the clock by its only write during an accepted correction.
    stores = []

    def find(_u, _kind, address, n, value, ptr):
        assert address == ptr + 88 and n == 4
        stores.append((ptr, value & 0xFFFFFFFF))

    before = counts()
    for ptr in entries:
        m.uc.hook_add(UC_HOOK_MEM_WRITE, find, ptr, begin=ptr + 88, end=ptr + 91)
    m.uc.ctl_flush_tb()
    call(0, 0x12345678)
    [(clock, initial)] = stores
    assert initial == 0x12345678 and clock != d.g
    assert before[clock] == before[d.g] == (1, 0)

    trace = []
    pcs = []

    def watch(u, kind, address, size, value, where):
        ptr, label = where
        read = kind == UC_MEM_READ
        if read:
            value = int.from_bytes(m.rd(address, size), "little")
        else:
            value &= (1 << (size * 8)) - 1
        trace.append((label, address - ptr, "r" if read else "w", size, value, m.rq(clock), m.rq(d.g)))
        pcs.append(u.reg_read(d.pc) - base)
        if mutate and not read and address == clock and value == 2:
            # A delayed load of the payload would observe the complement.
            m.wr(event + 8, pack("<I", tick ^ 0xFFFFFFFF))

    for ptr, label, length in (
        (event, "input", 72),
        (d.g, "game", 24),
        (clock, "clock", 24),
        (d.state, "state", 1),
        (clock + 88, "tick", 4),
    ):
        m.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, watch, (ptr, label), begin=ptr, end=ptr + length - 1
        )
    m.uc.ctl_flush_tb()
    matched = set()
    results = []
    for mutate, state in product((False, True), range(8)):
        for tick in TICKS:
            old = m.rd(clock + 88, 4)
            trace.clear()
            pcs.clear()
            stores.clear()
            call(state, tick)
            accepted = state not in (4, 5)
            expected = [
                ("input", 0, "r", 8, TAG, 1, 1),
                ("input", 8, "r", 4, tick, 1, 1),
                ("clock", 0, "r", 8, 1, 1, 1),
                ("clock", 0, "w", 8, 2, 1, 1),
                ("game", 0, "r", 8, 1, 2, 1),
                ("game", 0, "w", 8, 2, 2, 1),
                ("game", 16, "r", 8, 0, 2, 2),
                ("state", 0, "r", 1, state, 2, 2),
            ]
            if accepted:
                expected.extend([("clock", 16, "r", 8, 0, 2, 2), ("tick", 0, "w", 4, tick, 2, 2)])
            releases = len(expected)
            expected.extend(
                [
                    ("game", 0, "r", 8, 2, 2, 2),
                    ("game", 0, "w", 8, 1, 2, 2),
                    ("clock", 0, "r", 8, 2, 2, 1),
                    ("clock", 0, "w", 8, 1, 2, 1),
                ]
            )
            if previous:
                expected.append(expected[0])
            assert trace == expected, (arch, state, tick, trace)
            assert m.rd(event + 8, 4) == pack("<I", tick ^ (0xFFFFFFFF if mutate else 0))
            assert stores == ([(clock, tick)] if accepted else [])
            raw = m.rd(clock + 88, 4)
            assert raw == (pack("<I", tick) if accepted else old)
            results.append(raw)
            sites = (
                pcs[0],
                pcs[1],
                pcs[7],
                pcs[9] if accepted else None,
                pcs[releases + 1],
                pcs[releases + 3],
            )
            if path is None:
                origin = SITES[arch]
                assert sites == (*origin[:3], origin[3] if accepted else None, *origin[4:]), (arch, sites)
            if accepted:
                matched.add(sites)
    assert len(matched) == 1 and len(results) == 80
    print(
        "previous" if previous else "single tag read",
        *(hex(pc) for pc in matched.pop()),
        len(results),
        "cases",
        flush=True,
    )
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    parser.add_argument(
        "--previous", type=Path, action="append", default=[], help="Require one extra tag read on exit."
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    players = player_elf_machines(args.player, args.previous)
    truth = run("linux")
    for arch in ("android", "windows"):
        assert run(arch) == truth
    extra = [
        b"panic_already",
        b"__rust_dealloc",
        b"3Utc3now",
        b"5stdio6__print",
        b"5alloc3fmt6format12format_inner",
    ]
    images = slices()
    assert set(images) == {"x86_64", "arm64"}
    for arch, data in images.items():
        assert run(arch, image=Mach(arch, data, extra_crates=extra)) == truth
        gc.collect()
    for path, machine in players.items():
        arch = "android" if machine == 183 else "linux"
        assert run(arch, path=path, previous=path in args.previous) == truth
        gc.collect()
    print("5 originals,", len(args.player), "players,", len(args.previous), "previous builds")


if __name__ == "__main__":
    main()
