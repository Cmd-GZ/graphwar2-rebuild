#!/usr/bin/env python3
"""Run the real local-player subscriptions on Linux, then misroute events manually.

The original constructor is inlined. With newer players use the real client
constructor and its local subscriptions. No profile is present.
Stop fault injections at panic, before unwind.
Only the --baseline option accepts the former custom error strings.
"""

import argparse
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, x86_const as x
from linux_oracle import REF_DIR, LinuxOracle, _require as check
from manager_callbacks import handler_inputs
from player_client_machine import PLAYER_CLIENT_CTOR, PlayerRoom
from manager_sync_oracle import words
from player_machine import Machine, DI, SI, DX, CX, R8, SP, IP

# tag, subscription, handler, former diagnostic, Linux target, panic call, line
CASES = (
    (
        7,
        "connected_to_server_event",
        "handle_connected_to_server",
        "ConnectedToServer",
        0x51A570,
        0x51A5E8,
        81,
    ),
    (13, "player_info_event", "handle_player_info", "PlayerInfo", 0x519F40, 0x51A47D, 128),
    (
        14,
        "entity_removed_event",
        "handle_entity_removed_event",
        "EntityRemoved",
        0x51A610,
        0x51A6E0,
        146,
    ),
)
TAGS = (1, 5, 7, 13, 14)
FILE = b"src/graphwar_local_player_manager.rs"


class Stop(Exception):
    pass


class ClientGuest(PlayerRoom):
    def __init__(self, path):
        self.seed = 77
        Machine.__init__(self, path)


def run(player=None, baseline=False):
    m = (
        ClientGuest(player)
        if player
        else Machine(REF_DIR / "game/libgraphwarrust.so", reference=True)
    )
    registered = {}
    subs, calls, faults, writes = [], [], [], []

    def watch(pc, fn):
        m.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)

    def register(u, pc, *_):
        name, length, env, vt = map(u.reg_read, (SI, DX, CX, R8))
        if player:
            registered[env] = (m.rd(name, length).decode(), vt, len(registered))
            return
        check(u.reg_read(DI) == h and m.rq(vt + 8) == 8, "handler or capture")
        subs.append((m.rd(name, length).decode(), env, m.rq(vt + 32)))

    if player:
        # Do not depend on the compiler keeping a separate local constructor.
        watch(m.pick("::GraphwarEventHandler>::subscribe_to_event"), register)
        client, addr = m.alloc(72), m.alloc(64)
        m.wr(addr, words(2))
        m.invoke(m.pick(PLAYER_CLIENT_CTOR), client, addr, 0, 0, 0)
        h, q = client + 8, m.rq(client)
        m.invoke(m.pick("::GraphwarEventHandler>::process_events"), h)
        by_rc = {}
        for e in LinuxOracle.buckets(m, h + 8, 56):
            for s in LinuxOracle.buckets(m, e + 8, 24):
                env, table = struct.unpack("<2Q", m.rd(s + 8, 16))
                by_rc.setdefault(m.rq(env), {})[m.rq(e)] = (env, table)
        [rc] = [p for p, group in by_rc.items() if group.keys() == {7, 13, 14}]
        check(m.rq(rc + 64) == q and m.rq(rc + 80) == 0, "local configuration")
        last = -1
        for tag, *_ in CASES:
            env, table = by_rc[rc][tag]
            name, original_table, index = registered[env]
            check(
                table == original_table and last < index and m.rq(table + 8) == 8,
                "weak-only callback",
            )
            last = index
            subs.append((name, env, m.rq(table + 32)))
        # Give the actual client queue enough storage for the wraparound probe.
        cap, ptr = struct.unpack("<QQ", m.rd(q + 24, 16))
        check(m.rq(q + 48) == 0, "initial drain")
        if cap:
            m.discard(ptr, cap * 72, 8)
        m.wr(q + 24, struct.pack("<QQQQ", 16, m.new(16 * 72, 8), 0, 0))
    else:
        h, q, c = handler_inputs(m)
        watch(0x3D38F0, register)
        # 0x517915..0x517a81 in GameClient::new. Its handler lives at RSP.
        sp = m.STACK_BASE + m.STACK_SIZE - 0x2000
        m.wr(sp, m.rd(h, 56))
        h = sp
        for reg, val in (
            (SP, sp),
            (x.UC_X86_REG_R14, q),
            (x.UC_X86_REG_R15, c),
            (x.UC_X86_REG_R12, 0),
        ):
            m.uc.reg_write(reg, val)
        m.uc.emu_start(0x517915, 0x517A81, timeout=3_000_000)
        check(m.uc.reg_read(IP) == 0x517A81 and m.uc.reg_read(SP) == sp, "constructor")
        rc = m.uc.reg_read(x.UC_X86_REG_RBP)
        h = m.alloc(56)
        m.wr(h, m.rd(sp, 56))
    check([s[0] for s in subs] == [row[1] for row in CASES], subs)
    check(
        (player or m.rq(h + 32) == 3) and all(m.rq(env) == rc for _, env, _ in subs),
        "subscriptions",
    )

    def called(u, pc, *_):
        check(u.reg_read(DI) == rc + 24 and m.rq(rc + 16) == 2**64 - 1, "borrow")
        calls.append((pc, m.rq(u.reg_read(SI)) - 2**63))

    targets = {}
    for tag, _, name, _, addr, _, _ in CASES:
        targets[tag] = m.pick("::GraphwarLocalPlayerManager>::" + name) if player else addr
        watch(targets[tag], called)

    def event(tag):
        return struct.pack("<QII56x", 2**63 + tag, 42, 99)

    # Unrelated TickRequest/NewConnection do not visit these handlers.
    # PlayerInfo's connection 99 differs from the assigned 42.
    pump = m.pick("::GraphwarEventHandler>::process_events") if player else 0x3D3630
    buf = m.rq(q + 32)
    for tag in TAGS:
        calls.clear()
        m.wr(q + 40, struct.pack("<QQ", 15, 1))
        m.wr(buf + 15 * 72, event(tag))
        m.invoke(pump, h)
        check(calls == ([(targets[tag], tag)] if tag in targets else []), (tag, calls))
        check(m.rq(q + 48) == 0, "queue not drained")
    check(m.rq(rc + 48) == 1 + (42 << 32), "connection")
    print("process_events: 1,5 ignored; 7,13,14 routed to matching methods")

    panic = m.one("core::panicking::panic") if player else 0x925660
    fmt = m.one("core::panicking::panic_fmt") if player else 0x925680

    def trap(u, pc, *_):
        msg, n, loc = map(u.reg_read, (DI, SI, DX))
        if pc == fmt:
            check(n & 1, "expected literal fmt::Arguments")
            n >>= 1
        ptr, size, line, col = struct.unpack("<QQII", m.rd(loc, 24))
        check(size == len(FILE) and m.rd(ptr, size) == FILE, (line, col))
        ret = m.rq(u.reg_read(SP))
        faults.append((pc, m.rd(msg, n), ret, line, col))
        raise Stop()

    watch(panic, trap)
    watch(fmt, trap)
    ids = m.new(12, 4)
    m.wr(ids, struct.pack("<III", 42, 17, 42))
    m.wr(rc + 24, struct.pack("<QQQ", 3, ids, 3))
    for start, n in ((rc + 24, 64), (ids, 12), (q, 88), (buf, 16 * 72)):
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE,
            lambda u, op, p, *_: writes.append(hex(p)),
            begin=start,
            end=start + n - 1,
        )
    m.uc.ctl_flush_tb()
    header = m.rd(rc, 24)
    arg = m.alloc(72)
    for (tag, name, _, old, _, site, line), (_, env, entry) in zip(CASES, subs, strict=True):
        faults.clear()
        for wrong in TAGS:
            if wrong == tag:
                continue
            calls.clear()
            m.wr(arg, event(wrong))
            try:
                m.invoke(entry, env, arg)
            except Stop:
                m.wr(rc, header)  # Discard the interrupted WeakCaller frame's counts and borrow.
            else:
                raise AssertionError(("missing panic", name, wrong))
            check(calls == [(targets[tag], wrong)] and not writes, (calls, writes))
        check(len(faults) == 4 and len(set(faults)) == 1, faults)
        pc, message, ret, row, col = faults[0]
        print(name, hex(entry), "->", hex(targets[tag]), "->", hex(pc), message, row, col)
        if not player:
            check((ret, row, col) == (site + 6, line, 18), faults)
        expected = (fmt, ("expected " + old).encode()) if baseline else (panic, b"explicit panic")
        check((pc, message) == expected, (name, faults))
    print("PASS 12 misrouted closure calls, no manager data or queue writes before panic")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--player", type=Path)
    group.add_argument("--baseline", type=Path)
    args = p.parse_args()
    run()
    if path := args.player or args.baseline:
        run(path, bool(args.baseline))
