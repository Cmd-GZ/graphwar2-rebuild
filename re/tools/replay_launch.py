#!/usr/bin/env python3
"""Observe the supplied clients' start_client_to_replay, stopping at checkpoint entry.

Stub the two constructors, drops, resubscription and checkpoint. Check the
original configuration and socket, old slot contents and both assignments.
Exercise missing slots by clearing them only inside the resubscription stub.
"""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm, x86_const as x86

from join_buttons import machines
from player_machine import Machine, rustc_196
from room_lookup_oracle import socket

ROLES = ("new", "replay", "drop-client", "drop-replay", "refresh", "next", "unwrap")
# Entry and ROLES. Windows entries are RVAs. All other addresses are VAs.
# fmt: off
SITES = {
    "Linux": (0x514F20, 0x517690, 0x3D6D70, 0x5215A0, 0x521930, 0x514D80, 0x3D68B0, 0x925410),
    "Windows": (0x12EF60, 0x1325D0, 0x18EAE0, 0x13DF20, 0x13E2F0, 0x12ED70, 0x18E5A0, 0x135F6B0),
    "Android": (0x4072B0, 0x409C70, 0x3D9878, 0x417758, 0x417B84, 0x407114, 0x3D929C, 0x836D74),
    "macOS arm64": (0x1491EC, 0xB9BB4, 0xF2D3C, 0x1421A4, 0x1427F4, 0x149054, 0xF2730, 0x4E2ABC),
    "macOS x86_64": (0x30CF0, 0x90E80, 0x50180, 0x27C80, 0x28250, 0x30B60, 0x4FC80, 0x5B1C00),
}
# fmt: on


def player_sites(m, legacy):
    b = "::GraphwarBackend>::"
    r = "::GraphwarReplayPlayer>::"
    drop = "drop_in_place" if legacy else "drop_glue"
    d = f"core::ptr::{drop}::<gw2_rebuild::graphwar_"
    return (
        m.pick(b + "start_client_to_replay"),
        m.pick("::GraphwarGameClient>::new"),
        m.pick(r + "new"),
        m.one(d + "game_client::GraphwarGameClient>"),
        m.one(d + "replay_player::GraphwarReplayPlayer>"),
        m.pick(b + "resubscribe_to_events"),
        m.pick(r + "go_to_next_checkpoint"),
        m.one("core::option::unwrap_failed"),
    )


def words(*xs):
    return struct.pack(f"<{len(xs)}Q", *xs)


def require(condition, label):
    if not condition:
        raise AssertionError(label)


def check(name, m, mode, negative):
    win = name == "Windows"
    a64 = name == "Android" or name.endswith("arm64")
    old_advance = mode in ("previous", "address-only")
    legacy = mode != "reference" and rustc_196(m.binary_file)
    if a64:
        pc, sp = arm.UC_ARM64_REG_PC, arm.UC_ARM64_REG_SP
        regs = arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2
    else:
        pc, sp = x86.UC_X86_REG_RIP, x86.UC_X86_REG_RSP
        regs = (
            m.ARGS[:3]
            if win
            else (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX)
        )
    base = m.pe.image_base if win else 0
    if mode == "reference":
        entry, *targets = [base + p for p in SITES[name]]
        if win:
            assert entry == m.method(
                ("graphwar_backend", "GraphwarBackend"),
                "start_client_to_replay",
                0x12EF60,
            )
        elif name.startswith("macOS"):
            assert entry == m.image.one(
                "<graphwarrust::graphwar_backend::GraphwarBackend>::start_client_to_replay"
            )
        elif name == "Linux":
            assert m.rq(0x9BC458) == targets[0] and m.rq(0x9BA870) == targets[-1]
    else:
        entry, *targets = player_sites(m, legacy)
    sites = dict(zip(targets, ROLES, strict=True))
    assert len(sites) == len(ROLES)
    u = m.uc
    be, cfg, vec, data = [m.alloc(n) for n in (0x400, 200, 24, 80 * 8)]
    stack = (m.alloc(0x10000) + 0x8000) & -16
    stop = m.alloc(16)
    cl = be + (0x1E8 if win else 0x1E0)
    old_cl = words(*range(21, 30))
    new_cl = words(*range(101, 110))
    old_rp = words(0, *range(41, 52))
    new_rp = words(1, *range(141, 152))
    addr = socket("::1", 0)
    errors = {}
    endpoints = set()

    def access(uc, kind, ptr, size, value, _):
        if ptr == cfg:
            writes.append((size, value, uc.reg_read(pc)))
        elif events and events[-1] == "refresh":
            reads.append((ptr, uc.reg_read(pc)))

    def at(uc, ip, *_):
        key = sites[ip]
        events.append(key)
        rsp = uc.reg_read(sp)
        a, b = [uc.reg_read(r) for r in regs[:2]]
        end = uc.reg_read(arm.UC_ARM64_REG_LR) if a64 else m.rq(rsp)
        if key in ("new", "replay"):
            dest, arg = (uc.reg_read(arm.UC_ARM64_REG_X8), a) if a64 else (a, b)
            assert stack - 0x1000 <= dest < stack
            if legacy and mode == "previous" and key == "replay":
                # The earlier 1.96 build forwards the original Vec header.
                assert arg == vec
            else:
                assert stack - 0x1000 <= arg < stack
            assert m.rd(cl, 72) == initial_cl and m.rd(be, 96) == initial_rp
            if key == "new":
                config = regs[1 if a64 else 2]
                if fault == "config":
                    uc.reg_write(config, cfg + 8)
                require(
                    uc.reg_read(config) == cfg and m.rd(cfg, 16) == words(3, 7),
                    "config",
                )
                assert [(size, value) for size, value, _ in writes] == [(8, 3)]
                if fault == "port":
                    m.wr(arg + 28, b"\x01\x00")
                if fault == "tag":
                    m.wr(arg, b"\x00\x00")
                value = m.rd(arg, 32)
                if mode == "previous":
                    require(value[:2] == b"\x02\x00", "tag")
                else:
                    require(value[:2] == addr[:2], "tag")
                    # Ignore the two padding bytes on either side of the payload.
                    require(value[4:30] == addr[4:30], "port")
                endpoints.add((value[:2], value[4:30] if mode != "previous" else b""))
                m.wr(dest, new_cl)
            else:
                if fault == "vector":
                    m.wr(arg, words(0))
                require(m.rd(arg, 24) == header, "vector")
                m.wr(dest, new_rp)
        elif key == "drop-client":
            assert a == cl and m.rd(cl, 72) == old_cl and m.rd(be, 96) == initial_rp
        elif key == "drop-replay":
            if fault == "order":
                m.wr(cl, old_cl)
            require(
                a == be and m.rd(cl, 72) == new_cl and m.rd(be, 96) == old_rp, "order"
            )
        elif key == "refresh":
            assert a == be and m.rd(cl, 72) == new_cl and m.rd(be, 96) == new_rp
            if clear & 1:
                m.wr(cl, words(0))
            if clear & 2:
                m.wr(be, words(2))
        elif key == "next":
            assert not clear and a == be and b == cl
            assert m.rd(cl, 72) == new_cl and m.rd(be, 96) == new_rp
        else:
            assert key == "unwrap" and clear and not old_advance
            src, size, line, col = struct.unpack("<QQII", m.rd(a, 24))
            assert m.rd(src, size) == b"src/graphwar_backend.rs"
            if mode == "reference":
                assert (line, col) == (173, 37 if clear & 2 else 99)
            errors[clear] = line, col
            uc.emu_stop()
            return
        if not a64:
            uc.reg_write(x86.UC_X86_REG_RAX, a)
            uc.reg_write(sp, rsp + 8)
        uc.reg_write(pc, end)

    for target in sites:
        u.hook_add(UC_HOOK_CODE, at, begin=target, end=target)
    for slot in (be, cl):
        u.hook_add(UC_HOOK_MEM_READ, access, begin=slot, end=slot + 7)
    u.hook_add(UC_HOOK_MEM_WRITE, access, begin=cfg, end=cfg + 7)

    def run(flags, missing, inject=""):
        # Bit 0 is the client, bit 1 the replay. Populate before entry and
        # optionally clear either or both at the end of resubscription.
        nonlocal clear, fault, writes, reads, events, header, initial_cl, initial_rp
        clear, fault = missing, inject
        writes, reads, events = [], [], []
        initial_cl = old_cl if flags & 1 else bytes(72)
        initial_rp = old_rp if flags & 2 else words(2) + bytes(88)
        header = words(8, data, flags)
        m.wr(vec, header)
        m.wr(be, bytes(0x400))
        m.wr(cl, initial_cl)
        m.wr(be, initial_rp)
        m.wr(cl - 16, words(cfg))
        m.wr(cfg, words(2, 7))
        m.wr(stack - 0x1000, b"\xb7" * 0x1000)
        u.reg_write(regs[0], be)
        u.reg_write(regs[1], vec)
        if a64:
            u.reg_write(arm.UC_ARM64_REG_LR, stop)
            u.reg_write(sp, stack)
        else:
            u.reg_write(sp, stack - 8)
            m.wr(stack - 8, words(stop))
        u.emu_start(entry, stop, count=600)
        assert u.reg_read(pc) == (targets[-1] if clear and not old_advance else stop)
        assert m.rd(cfg, 16) == words(3, 7) and m.rq(cl - 16) == cfg
        expect = ["new", "replay"]
        if flags & 1:
            expect.append("drop-client")
        if flags & 2:
            expect.append("drop-replay")
        expect.append("refresh")
        if not clear:
            expect.append("next")
        elif not old_advance:
            expect.append("unwrap")
        assert events == expect, (name, flags, clear, events)
        if not clear or old_advance:
            assert u.reg_read(sp) == stack
        first, second = (cl, be) if old_advance else (be, cl)
        expected = [first]
        if not (clear & (1 if old_advance else 2)):
            expected.append(second)
        assert [a for a, _ in reads] == expected, (name, flags, clear, reads)
        return [hex(site) for _, site in reads]

    clear = fault = writes = reads = events = header = initial_cl = initial_rp = None
    for flags in range(4):
        reads_at = run(flags, 0)
    for missing in (1, 2, 3):
        run(3, missing)
    if not old_advance:
        assert errors[2] == errors[3] != errors[1]
    assert len(endpoints) == 1
    bad = ["tag", "config", "vector", "order"]
    if mode != "previous":
        bad.append("port")
    if negative:
        for label in bad:
            try:
                run(3, 0, label)
            except AssertionError as exc:
                if exc.args != (label,):
                    raise
            else:
                raise AssertionError(f"accepted {label}")
    print(
        name,
        mode,
        hex(entry),
        "None" if mode == "previous" else "[::1]:0",
        "refresh reads",
        reads_at,
        "unwrap",
        errors,
        "cases=7",
        "negative",
        len(bad) if negative else 0,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    ap.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="None and optional advance",
    )
    ap.add_argument(
        "--address-only",
        type=Path,
        action="append",
        default=[],
        help="loopback and optional advance",
    )
    ap.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="loopback and mandatory advance",
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("assertions required")
    seen = []
    for name, m, *_ in machines():
        check(name, m, "reference", args.negative)
        seen.append(name)
    assert sorted(seen) == sorted(SITES)
    for mode, paths in (
        ("previous", args.previous),
        ("address-only", args.address_only),
        ("player", args.player),
    ):
        for path in paths:
            check("Linux", Machine(path), mode, args.negative)


if __name__ == "__main__":
    main()
