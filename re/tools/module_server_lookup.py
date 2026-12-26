#!/usr/bin/env python3
"""Check missed get_module calls and the five registry borrows in room updates.

The missing-key probe starts at the actual CALL in each function, with an
empty registry in RDI. The successful callback runs from its entry on the
20 real server managers. Only the room/flag storage is synthetic. The worker
and callback are never allowed to unwind. No sockets or engine are used.
"""

import argparse
from pathlib import Path
import struct

from capstone.x86_const import X86_OP_IMM
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from linux_oracle import REF_DIR, _require as check
from module_container_oracle import targets
from player_machine import DI, DX
from module_registration import Player, OriginalServer
from v2_task_d12_calls import LinuxElf

FILE = "src/graphwar_game_server.rs"


class Halt(Exception):
    pass


def run(path=None, baseline=False):
    elf = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    if path:
        m = Player(path, True)
        m.watch.finish("player server")
        c = m.watch.insertions[0][0]
        rcs = [p for _, p, _ in m.watch.insertions]
        worker = m.one("gw2_rebuild::graphwar_game_server::game_server_thread")
        room = m.pick("::RoomInfoUpdate>::call_for::<std::net::tcp::TcpListener>")
        gets = {
            pc: name
            for pc, name in m.symbols
            if "::GraphwarModuleContainer>::get_module::" in name
        }
        traps = {
            m.one("core::option::unwrap_failed"): "unwrap",
            m.one("core::option::expect_failed"): "expect",
            m.one("core::cell::panic_already_mutably_borrowed"): "conflict",
        }

        def body(pc):
            end = min(a for a, _ in m.symbols if a > pc)
            return list(elf.md.disasm(m.rd(pc, end - pc), pc))

        rel = m.relative_slots
    else:
        m = OriginalServer()
        m.watch.finish("Linux server")
        c = m.modules
        rcs = [p for _, _, _, p in m.registry]
        worker, room = 0x4500C0, 0x44E8F0
        gets = {pc: name for name, _, _, pc, _ in targets("x86") if pc}
        traps = {m.rq(0x9BA870): "unwrap", m.rq(0x9BA878): "conflict"}
        body = elf.disasm_fde
        rel = elf.rel

    def get_calls(fn):
        result = []
        for i in body(fn):
            if i.mnemonic != "call":
                continue
            pc = (
                i.operands[0].imm
                if i.operands[0].type == X86_OP_IMM
                else rel.get(elf.rip_target(i))
            )
            if pc in gets:
                result.append((i.address, pc))
        return result

    loop, calls = get_calls(worker), get_calls(room)
    check(len(loop) == 13 and len(calls) == 5, ("call sites", loop, calls))
    caught = []

    def abort(u, pc, *_):
        role = traps[pc]
        loc = u.reg_read(DX if role == "expect" else DI)
        p, n, line, col = struct.unpack("<QQII", m.rd(loc, 24))
        check(
            n == len(FILE) and m.rd(p, n).decode() == FILE, (hex(loc), p, n, line, col)
        )
        caught.append((role, line, col))
        raise Halt()

    for pc in traps:
        m.uc.hook_add(UC_HOOK_CODE, abort, begin=pc, end=pc)
    blank = m.alloc(72)
    ctrl = m.alloc(32)
    m.wr(ctrl, b"\xff" * 32)
    m.wr(blank, struct.pack("<9Q", 1, 1, 1, ctrl, 0, 0, 0, 12345, 67890))
    for site, pc in loop + calls:
        try:
            m.invoke(site, blank + 24)
        except Halt:
            print("server miss", hex(site), "->", hex(pc), *caught[-1])
        else:
            raise AssertionError(("no panic", hex(site)))
        check(
            caught[-1][0] == ("expect" if baseline else "unwrap"),
            (hex(site), caught[-1]),
        )
    check(len(caught) == 18, "missing get calls")
    check(len(set(caught)) == (6 if baseline else 18), "distinct locations")

    # The constructor reads the port and releases its temporary listener Rc
    # during actual worker startup. No patched stack or saved registers.
    port = [m.watch.port_read, m.watch.port_release]
    check([x[1] for x in port] == [0 if baseline else 1] * 2, ("port release", port))
    print("port read and release (PC, registry readers)", port)
    roots = [rcs[k - 1] for k in (7, 4, 3, 15, 13)]
    check([m.rq(r) for r in roots] == [1] * 5, "module counts before room callback")
    flag, info = m.alloc(256), m.alloc(256)
    for p in [flag, info]:
        m.wr(p, struct.pack("<QQ", 2, 1) + bytes(240))
    owner = m.alloc(24)
    m.wr(owner, struct.pack("<QQQ", c, flag, info))
    guards = []
    lookups = []
    locks = []
    drops = []

    def snapshot():
        return (
            m.rq(c + 16),
            tuple(m.rq(p + 16) for p in roots),
            tuple(m.rq(p) for p in roots),
        )

    def at_get(u, pc, *_):
        check(u.reg_read(DI) == c + 24, hex(pc))
        lookups.append((pc, snapshot()))

    for _, pc in calls:
        m.uc.hook_add(UC_HOOK_CODE, at_get, begin=pc, end=pc)

    def event(u, op, p, n, v, _):
        if p == c + 16:
            guards.append(v)
        elif p in roots and v == 1:
            drops.append((roots.index(p), len(locks)))
        elif p in (flag + 16, info + 16):
            locks.append(("state" if p == flag + 16 else "info", v, snapshot()))

    m.uc.hook_add(UC_HOOK_MEM_WRITE, event)
    m.uc.ctl_flush_tb()
    m.invoke(room, owner)
    print(
        "room callback",
        hex(room),
        "readers",
        guards,
        "get (registry, manager borrows, Rc)",
        lookups,
    )
    print(
        "room locks (which, new mutex, counters)",
        locks,
        "Rc releases (index, mutex writes)",
        drops,
    )
    check(guards == [1, 0] * (1 if baseline else 5), guards)
    check([pc for pc, _ in lookups] == [pc for _, pc in calls], lookups)
    check(
        [row[:2] for row in locks]
        == [("state", 1), ("info", 1), ("info", 0), ("state", 0)],
        locks,
    )
    for j, (_, snap) in enumerate(lookups):
        held = tuple(int(baseline and k < j and k != 2) for k in range(5))
        check(snap == (1, held, (2,) * j + (1,) * (5 - j)), ("get", j, snap))
    check(
        all(
            snap == (0, (0,) * 5, ((1 if baseline else 2),) * 5) for _, _, snap in locks
        ),
        locks,
    )
    check(drops == [(k, 0 if baseline else 4) for k in reversed(range(5))], drops)
    check(snapshot() == (0, (0,) * 5, (1,) * 5), "released")
    print(
        "PASS",
        len(caught),
        "get_module misses, port ownership and five-manager room callback",
    )


def main():
    if not __debug__:
        raise RuntimeError("run without -O")
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--baseline", type=Path)
    group.add_argument("--player", type=Path)
    args = ap.parse_args()
    run()
    if path := args.player or args.baseline:
        run(path, baseline=bool(args.baseline))


if __name__ == "__main__":
    main()
