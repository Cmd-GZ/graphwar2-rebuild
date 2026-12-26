#!/usr/bin/env python3
"""Report the Linux and Android subscription register residues and observable state.

Never treat the scratch registers of a unit
function as a source-level API.
"""

import argparse
import hashlib
from pathlib import Path
import struct

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_X0 as X0,
    UC_ARM64_REG_X1 as X1,
    UC_ARM64_REG_X4 as X4,
)

import crossarch_emu as ce
from game_client_oracle import PROFILE
from linux_oracle import _require as check
from player_machine import AX

from backend_subscription_player import Halt, Trace

ARM_HASH = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"


def linux(path, previous=False):
    t = Trace(path)
    check(t.boxed, "requires caller-side boxing")
    [sub] = t.subpcs
    end = 0x514D20 if t.ref else min(p for p, _ in t.symbols if p > sub)
    ins = Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(t.rd(sub, end - sub), sub)
    returns = [pc for pc, _, op, _ in ins if op == "ret"]
    check(returns, "missing registration return")
    sub_al = []
    for pc in returns:
        t.observe(pc, lambda u, _: sub_al.append(u.reg_read(AX) & 255))
    if t.ref:
        check(t.rq(0x9BAC88) == 0x3D38F0, "handler GOT")
    state = []

    def step(label, fn, next_id, strong, expected_keys):
        t.cells.clear()
        t.installations.clear()
        result = fn()
        keys = [r[1] for r in t.installations]
        proxies = sorted(row[:3] for row in t.proxies())
        check(
            (t.u32(t.ident), t.rq(t.table), t.borrow()) == (next_id, strong, 0), label
        )
        check(strong == 1 + len(proxies), (label, proxies))
        check(sorted(keys) == sorted(expected_keys), (label, keys))
        state.append((list(t.installations), list(t.cells), proxies))
        print(
            label, "keys", keys, "next", next_id, "owners", strong, "proxies", proxies
        )
        return result

    def again():
        return t.invoke(t.resub, t.backend)

    resub = [step("empty", again, 1, 1, [])]
    check(t.cells == [("borrow", 1, 0), ("borrow", 0, 1)], "empty registry borrow")
    step("idle+", t.screen, 3, 1, [1, 2])
    resub.append(step("idle*", again, 3, 1, [1, 2]))
    check(
        t.cells
        == [
            ("borrow", 1, 0),
            ("strong", 2, 1),
            ("strong", 1, 1),
            ("strong", 2, 1),
            ("strong", 1, 1),
            ("borrow", 0, 1),
        ],
        "missing client must not bypass the loop",
    )
    seeds = [0x123456789ABCDE02, 0x123456789ABCDEFF]
    none = []
    for seed in seeds:
        name = t.alloc(19)
        t.wr(name, b"function_info_event")
        t.wr(t.table, struct.pack("<Q", t.rq(t.table) + 1))
        t.uc.reg_write(AX, seed)
        none.append(t.invoke(t.install, t.table, 0, name, 19, 999))
        check(
            t.rq(t.table) == 1 and t.u32(t.ident) == 3,
            "None path leaked or allocated an ID",
        )
    step("replay", t.open, 74, 3, [1, 2])
    step("live+", t.screen, 78, 5, [74, 76])
    resub.append(step("live*", again, 82, 9, [1, 2, 74, 76]))
    print(
        "registry",
        hex(t.table),
        "without-client RAX",
        [hex(n) for n in none],
        "registration AL",
        sub_al,
        "resub RAX",
        [hex(n) for n in resub],
    )
    check(len(sub_al) == 4, sub_al)
    if t.ref:
        check(
            none == seeds and resub == [t.table] * 3 and sub_al == [0] * 4,
            "reference drift",
        )
    elif previous:
        check(
            [n & 255 for n in none] == [0, 0] and sub_al == [0, 0, 1, 1],
            "missing former bool results",
        )
        check(resub == [0, 0, 4], "missing former installation counts")
    else:
        check(
            [n & 255 for n in none] != [0, 0] or sub_al != [0, 0, 1, 1],
            "still observed the old bool results",
        )
        check(resub != [0, 0, 4], "still observed the old installation counts")

    empty = Trace(path)
    empty.wr(empty.table + 16, struct.pack("<q", -1))
    try:
        empty.invoke(empty.resub, empty.backend)
    except Halt:
        check(
            empty.at_panic[0] == "read" and empty.at_panic[3:] == (-1, 1),
            empty.at_panic,
        )
        if empty.ref:
            check(empty.at_panic[1:3] == (350, 70), empty.at_panic)
        print("empty registry with writer", empty.at_panic)
    else:
        raise AssertionError("empty registry skipped the existing writer")
    return state


class Android(ce.A64):
    def _do_import(self, name):
        if name == "clock_gettime":
            self.wr(self.uc.reg_read(X1), struct.pack("<2q", 1234, 0))
            return 0
        return super()._do_import(name)


def android():
    digest = hashlib.sha256(Path(ce.SO_ANDROID).read_bytes()).hexdigest()
    check(digest == ARM_HASH, "wrong ARM64 image")
    print("Android ARM64", digest)
    a = Android()
    backend, cfg = a.alloc(608), a.alloc(200)
    a.wr(cfg, struct.pack("<3Q", 1, 1, 0))
    for i, field in enumerate(PROFILE):
        data = field.encode()
        ptr = a.alloc(len(data))
        a.wr(ptr, data)
        a.wr(cfg + 24 * (i + 1), struct.pack("<3Q", len(data), ptr, len(data)))
    a.call(0x407D08, (cfg,), sret=backend, max_steps=2_000_000)
    table = a.rq(backend + 0x1D8)
    print("backend", hex(backend), "registry", hex(table))
    calls = []

    def cursor():
        return int.from_bytes(a.rd(0x8B4378, 4), "little")

    def installing(u, *_):
        check(u.reg_read(X0) == table, "registry argument")
        client = backend + 0x1E0
        check(u.reg_read(X1) == (client if a.rq(client) else 0), "client argument")
        calls.append((u.reg_read(X4), cursor(), a.rq(table), a.rq(table + 16)))

    a.uc.hook_add(UC_HOOK_CODE, installing, begin=0x407580, end=0x407580)

    def step(pc, args, expected_reg, next_id, strong, expected_keys):
        calls.clear()
        reg = a.call(pc, (backend, *args), max_steps=2_000_000)
        check(
            (cursor(), a.rq(table), a.rq(table + 16)) == (next_id, strong, 0), hex(pc)
        )
        check(sorted(c[0] for c in calls) == sorted(expected_keys), calls)
        check(all(c[3] == int(pc != 0x406E80) for c in calls), calls)
        if expected_reg is not None:
            check(reg == expected_reg, (hex(pc), hex(reg)))
        print(
            hex(pc),
            "x0",
            hex(reg),
            "calls (key,next,owners,borrow)",
            calls,
            "next",
            next_id,
            "owners",
            strong,
        )

    def pair(active):
        for i, (name, vt) in enumerate(((0x19BC3F, 0x84D408), (0x19BC2C, 0x84D448))):
            check(
                a.rd(name, 19) == (b"function_info_event", b"function_fire_event")[i],
                "name",
            )
            env = a.alloc(8)
            a.wq(
                env, -1
            )  # Empty Weak in the PlayScreen box. No callback is dispatched.
            key = (74 + 2 * i) if active else (1 + i)
            step(
                0x406E80,
                (name, 19, env, vt),
                0 if active else table,
                key + (2 if active else 1),
                4 + i if active else 1,
                [key],
            )

    step(0x407114, (), backend, 1, 1, [])
    pair(False)
    step(0x407114, (), table, 3, 1, [1, 2])
    events = a.alloc(24)
    a.wr(events, struct.pack("<3Q", 0, 8, 0))
    step(0x4072B0, (events,), None, 74, 3, [1, 2])
    pair(True)
    step(0x407114, (), 0, 82, 9, [1, 2, 74, 76])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument(
        "--player",
        type=Path,
        help="unstripped player with unit-returning subscriptions",
    )
    ap.add_argument(
        "--previous",
        type=Path,
        help="caller-boxed player with old bool and count results",
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("Use a Python interpreter with assertions enabled")
    if args.previous and args.player and args.previous.samefile(args.player):
        ap.error("provide separate player and previous libraries")
    ref = linux(None)
    android()
    for lib, old in ((args.previous, True), (args.player, False)):
        if lib:
            check(linux(lib, old) == ref, "proxy, borrow or installation order")
    print("Linux and Android subscription state checked")


if __name__ == "__main__":
    main()
