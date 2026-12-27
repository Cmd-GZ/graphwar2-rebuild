#!/usr/bin/env python3
"""Read order of '-skip' in each original; state 1 keeps setup inactive."""

import argparse
from struct import pack

from game_state_platforms import GSM, NAME, AndroidOracle, MachMachine, WindowsMachine
from linux_oracle import LinuxOracle
from linux_oracle import _require as check
from macos_history import load
from unicorn import UC_HOOK_MEM_READ


def samples():
    yield "Linux", LinuxOracle(), 0x473D00
    yield "Android", AndroidOracle(), 0x4A9DE0
    win = WindowsMachine()
    yield "Windows", win, win.method(GSM, "handle_chat_message", 0x590C0)
    for version, images in load()[0].items():
        for arch, image in images.items():
            yield (
                f"Mac {version} {arch}",
                MachMachine(image),
                image.one(NAME + "handle_chat_message"),
            )


def verify(name, m, pc):
    root, data, players, event, text = [m.alloc(n) for n in (296, 128, 4, 72, 16)]
    m.wr(root, bytes(296))
    m.wr(root + 284, bytes((1, 0, 0, 3, 1)))
    values = pack("<32I", *range(32))
    m.wr(data, values)
    m.wr(text, b"-skip")
    reads = []

    def read(u, access, p, n, value, _):
        reads.append((p - data, n))

    m.uc.hook_add(UC_HOOK_MEM_READ, read, begin=data, end=data + 127)
    for count in (1, 10, 15, 16, 17, 32):
        m.wr(root + 120, pack("<3Q", count, data, count))
        for owner, player in (
            (0, None),
            (0, 0),
            (count - 1, 0),
            (0, count - 1),
            (0, 100),
        ):
            m.wr(root + 24, pack("<3Q", 1, players, int(player is not None)))
            m.wr(players, pack("<I", player or 0))
            m.wr(event, pack("<4QI", (1 << 63) + 71, 5, text, 5, owner))
            reads.clear()
            m.invoke(pc, root, event)
            expected = [
                (4 * i, 4)
                for n in (owner, player)
                if n is not None
                for i in range(min(n + 1, count))
            ]
            check(reads == expected, (name, count, owner, player, reads, expected))
            check(bytes(m.rd(data, 128)) == values and m.rq(root + 136) == count)
    print(name, hex(pc), "30 scalar prefix checks")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.parse_args()
    expected = {"Linux", "Android", "Windows"} | {
        f"Mac 2.0.{version} {arch}"
        for version in (53, 54, 57, 60)
        for arch in ("x86_64", "arm64")
    }
    for case in samples():
        expected.remove(case[0])
        verify(*case)
    check(not expected, ("missing original builds", expected))
