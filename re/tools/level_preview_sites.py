#!/usr/bin/env python3
"""Compare 21 campaign preview insertions and lookup ownership in Unicorn.

Trace constructor calls and the temporary lookup keys. The original libraries
and each candidate are required to have independent call sites for each
record. Use --loop for the earlier run-time LEVEL_INFO traversal.
"""

import argparse
from collections import Counter
import gc
import json
from pathlib import Path
from struct import pack, unpack
import zlib

from capstone import (
    Cs,
    CS_ARCH_ARM64,
    CS_ARCH_X86,
    CS_MODE_ARM,
    CS_MODE_64,
    CS_OP_IMM,
    CS_OP_MEM,
)
from capstone.x86_const import X86_REG_RIP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.arm64_const import (
    UC_ARM64_REG_X0 as X0,
    UC_ARM64_REG_X8 as X8,
    UC_ARM64_REG_PC as PC,
)
from unicorn.x86_const import UC_X86_REG_R13 as R13
from campaign_open_oracle import Campaign
from level_manager_oracle import OUT, SEEDS
from macos_machine import mac_imports
from module_container_oracle import MAGIC
from ordinary_layout_sites import load
from plane_state_oracle import GodotCalls
from player_machine import IP, AX, DI, SI, DX, CX, player_elf_machines

# Constructor, lookup, Rust allocator, hash map insertion
ORIGINAL = {
    "linux": (0x4AD380, 0x4A51C0, 0x528060, 0x442AA0),
    "windows": (0x18007CF50, 0x1800757C0, 0x1801E3150, 0x1800F2960),
    "android": (0x404760, 0x3FC6D4, 0x4D93F0, 0x465F94),
    "mac_x86": (0x176AC0, 0x172570, 0x1963C0, 0x10ABD0),
    "mac_arm": (0x71E90, 0x6D38C, 0x174070, 0xAB53C),
}


def addresses(m, tag, path):
    if tag == "linux" and not path:
        assert m.rq(0x9BAC98) == 0x3C2530 and m.rq(0x9BA630) == 0x528060
        return ORIGINAL[tag]

    def method(name):
        found = {
            addr
            for addr, s in m.symbols
            if "::graphwar_level_manager::GraphwarLevelManager" in s
            and s.endswith("::" + name)
        }
        assert len(found) == 1, (tag, name, found)
        return next(iter(found))

    if path:
        [alloc] = {
            pc for pc, name in m.symbols if name.endswith("__rustc::__rust_alloc")
        }
        [insert] = {
            pc
            for pc, s in m.symbols
            if "::graphwar_level_manager::LevelData," in s
            and s.endswith("::insert")
            and "hashbrown::map::HashMap" in s
        }
    else:
        _, _, alloc, insert = ORIGINAL[tag]
        assert any(
            pc == insert and "hashbrown::map::HashMap" in s and s.endswith("::insert")
            for pc, s in m.symbols
        )
    result = (method("new"), method("get_level_data"), alloc, insert)
    assert path or result == ORIGINAL[tag]
    return result


def services(m, tag, path):
    state = pack("<QQQ", *SEEDS, 1)
    if tag.startswith("mac_"):
        mac_imports(m, random_bytes=state[:16])
        return
    tls = m.alloc(len(state))
    m.wr(tls, state)
    if tag == "android" and path:
        # Keep the actual key creation and supply the two words at the first lookup.
        system = m._do_import

        def lookup(name):
            if name == "pthread_getspecific":
                key = m.uc.reg_read(X0)
                assert key == 1 and m.tls[key] in (0, tls)
                m.tls[key] = tls
            return system(name)

        m._do_import = lookup
    elif tag == "android":
        GodotCalls(m).hook(None, 0x4D4C10, lambda: tls)
    elif tag == "windows":
        m.memory_imports()
        m.hook(0x1800E2700, lambda *_: tls)
    else:
        host = m.host
        m.host = lambda u, name: tls if name == "__tls_get_addr" else host(u, name)


def sites(m, tag, start, arm, path, compares):
    end = (
        {0x4AD380: 0x4AF54A, 0x4A51C0: 0x4A5384}[start]
        if tag == "linux" and not path
        else min(pc for pc, _ in m.symbols if pc > start)
    )
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    byte_load = None
    for ins in md.disasm(m.rd(start, end - start), start):
        if (
            not arm
            and ins.mnemonic == "cmp"
            and ins.op_str.startswith("byte ptr [")
            and ins.op_str.endswith(", 0xa")
        ):
            compares.add(ins.address)
        if arm:
            # Only count a byte followed by a comparison of that register with 10.
            if (
                byte_load is not None
                and ins.mnemonic == "cmp"
                and ins.op_str == byte_load + ", #0xa"
            ):
                compares.add(ins.address - 4)
            byte_load = ins.op_str.split(",")[0] if ins.mnemonic == "ldrb" else None
        if ins.mnemonic not in ("bl", "call"):
            continue
        arg = ins.operands[0]
        if arg.type == CS_OP_IMM:
            yield ins.address, ins.size, arg.imm
        elif not arm and arg.type == CS_OP_MEM and arg.mem.base == X86_REG_RIP:
            yield ins.address, ins.size, m.rq(ins.address + ins.size + arg.mem.disp)


def read(m, key, value):
    def string(addr):
        cap, p, n = unpack("<3Q", m.rd(addr, 24))
        assert cap == n and 0 < n < 1024
        return p, bytes(m.rd(p, n))

    pointers, data = zip(*(string(a) for a in (key, value, value + 24)), strict=True)
    tag, limit, modes = unpack("<3I", m.rd(value + 48, 12))
    assert tag in (0, 1)
    return pointers, (*data, limit if tag else None, modes)


def check_setup_base():
    """Trace the largest R13 offset in the LevelManager audit window."""
    m = Campaign()
    seen = []

    def access(u, pc):
        p = u.reg_read(R13)
        assert p + 24 == m.gsm == m.managers[7]
        assert m.rq(p + 16) == (1 << 64) - 1
        assert m.rq(p + 40) == 7 and m.rd(m.rq(p + 32), 7) == b"Level 0"
        assert bytes(m.rd(pc, 7)) == bytes.fromhex("4d 8b a5 f0 00 00 00")
        seen.append(pc)

    m.trace(0x499BA9, access)
    m.dispatch("level_0")
    assert seen == [0x499BA9]
    print("Linux level_0: R13 + 24 is the game state manager at", hex(seen[0]))


def run(tag, path=None, loop=False):
    m = load(tag, path)
    new, get, alloc, insert = addresses(m, tag, path)
    services(m, tag, path)
    arm = tag in ("android", "mac_arm")
    args = (
        (X0, X0 + 1, X0 + 2)
        if arm
        else m.ARGS[1:]
        if tag == "windows"
        else (SI, DX, CX)
    )
    layout = (X0, X0 + 1) if arm else m.ARGS[:2] if tag == "windows" else (DI, SI)
    # Include only direct allocations in this constructor, not table growth.
    levels = []
    allocs = []
    observed = []
    buffers = []

    def allocation(u, pc, *_):
        n, a = map(u.reg_read, layout)
        assert a == 1
        allocs.append((pc, n))

    def returned(u, pc, *_):
        p = u.reg_read(X0 if arm else AX)
        assert p and len(buffers) + 1 == len(allocs)
        buffers.append(p)

    def insertion(u, pc, *_):
        table, key, value = map(u.reg_read, args)
        row = read(m, key, value)
        assert m.rq(table + 24) == len(levels)
        assert tuple(buffers[-3:]) == row[0]
        assert [n for _, n in allocs[-3:]] == list(map(len, row[1][:3]))
        assert len(allocs) == 3 * (len(levels) + 1)
        levels.append(row)
        observed.append(pc)

    bindings = {alloc: allocation, insert: insertion}
    compares, indices = set(), []
    calls = {
        pc: (n, dest)
        for pc, n, dest in sites(m, tag, new, arm, path, compares)
        if dest in bindings
    }

    def index_read(u, access, addr, size, value, data):
        pc = u.reg_read(PC if arm else IP)
        if pc in compares:
            assert size == 1
            indices.append((pc, addr, m.rd(addr, 1)[0]))

    if compares:
        m.uc.hook_add(UC_HOOK_MEM_READ, index_read)
    print(
        tag,
        "constructor",
        hex(new),
        "lookup",
        hex(get),
        "calls",
        dict(Counter(hex(dst) for _, dst in calls.values())),
        flush=True,
    )
    for pc, (n, dest) in calls.items():
        if dest == alloc:
            m.uc.hook_add(UC_HOOK_CODE, returned, begin=pc + n, end=pc + n)
        m.uc.hook_add(UC_HOOK_CODE, bindings[dest], begin=pc, end=pc)
    base = m.alloc(80)
    guard = b"\xa5" * 16
    m.wr(base, guard * 5)
    table = base + 16
    if tag == "android":
        m.call(new, sret=table, max_steps=1000000)
        assert m.uc.reg_read(PC) == MAGIC
    elif tag == "mac_arm":
        m.uc.reg_write(X8, table)
        m.invoke(new)
    elif tag == "windows":
        assert m.invoke(new, table)[0] == table
    else:
        assert m.invoke(new, table) == table
    assert m.rd(base, 16) == m.rd(base + 64, 16) == guard
    assert unpack("<3Q", m.rd(table + 24, 24)) == (21, *SEEDS)
    assert len(allocs) == 63 and len(levels) == 21
    assert len({p for ptrs, _ in levels for p in ptrs}) == 63
    assert set(observed) | {pc for pc, _ in allocs} == set(calls)
    assert len(set(observed)) == (1 if loop else 21), (
        "insert call sites",
        len(set(observed)),
        loop,
    )
    assert len(set(pc for pc, _ in allocs)) == (3 if loop else 63), (
        "allocation call sites",
        len(set(pc for pc, _ in allocs)),
        loop,
    )

    # Distinguish a temporary owned key from a borrowed slice lookup.
    if tag == "linux" and not path:
        free = m.rq(0x9BA5A0)
        assert free == 0x528070
    else:
        [free] = {
            pc for pc, name in m.symbols if name.endswith("__rustc::__rust_dealloc")
        }
    words = (
        (X0, X0 + 1, X0 + 2)
        if arm
        else m.ARGS[:3]
        if tag == "windows"
        else (DI, SI, DX)
    )
    requests, releases, copies = [], [], []

    def take(u, pc, *_):
        requests.append(tuple(map(u.reg_read, words[:2])))

    def taken(u, pc, *_):
        copies.append(u.reg_read(X0 if arm else AX))

    def release(u, pc, *_):
        p, n, a = map(u.reg_read, words)
        assert 0 < n <= 64 and a == 1
        releases.append((p, n, a, bytes(m.rd(p, n))))

    for pc, n, dest in sites(m, tag, get, arm, path, set()):
        if dest == alloc:
            m.uc.hook_add(UC_HOOK_CODE, take, begin=pc, end=pc)
            m.uc.hook_add(UC_HOOK_CODE, taken, begin=pc + n, end=pc + n)
        if dest == free:
            m.uc.hook_add(UC_HOOK_CODE, release, begin=pc, end=pc)

    def lookup(key):
        requests.clear()
        releases.clear()
        copies.clear()
        q = m.alloc(len(key) + 1)
        m.wr(q, key + b"!")
        if tag == "android" and path:
            v = m.call(get, (table, q, len(key)), max_steps=1_000_000)
            assert m.uc.reg_read(PC) == MAGIC
        else:
            v = m.invoke(get, table, q, len(key))
            if tag == "windows":
                v = v[0]
        if key:
            assert requests == [(len(key), 1)] and len(copies) == 1, (
                key,
                requests,
                copies,
                releases,
            )
            assert copies[0] and copies[0] != q
            assert releases == [(copies[0], len(key), 1, key)], (key, releases)
        else:
            assert not requests and not copies and not releases
        assert m.rd(q, len(key) + 1) == key + b"!"
        return v

    if loop:
        assert len(set(pc for pc, _, _ in indices)) == 1
        assert [v for _, _, v in indices] == list(range(21))
        assert all(
            addr == indices[0][1] + 88 * i for i, (_, addr, _) in enumerate(indices)
        )
        print(
            "index == 10", dict(Counter(hex(pc) for pc, _, _ in indices)), "stride 88"
        )
    else:
        assert not indices
    # Growth can move entries between buckets. Check the original buffers.
    for i, row in enumerate(levels):
        key, title, description, limit, modes = row[1]
        assert key == f"level_{i}".encode() and title == f"Level {i}".encode()
        p = lookup(key)
        assert p and read(m, p - 24, p) == row
    for miss in (b"", b"level_", b"Level_0", b"level_00", b"level_21", b"level_0\0"):
        assert not lookup(miss)
    rows = [row for _, row in levels]
    assert [
        dict(
            key=k.decode(),
            title=t.decode(),
            description_len=len(d),
            description_crc32=zlib.crc32(d),
            turn_limit=limit,
            mode_word=modes,
        )
        for k, t, d, limit, modes in rows
    ] == [json.loads(line) for line in OUT.read_bytes().splitlines()]
    print(
        "matched",
        len(rows),
        "insertions",
        len(allocs),
        "string allocations, 21 hits and 6 misses, 26 copied keys. First and last insert",
        hex(observed[0]),
        hex(observed[-1]),
        flush=True,
    )
    return rows


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--loop", type=Path, action="extend", nargs="+", default=[])
    p.add_argument("--player", type=Path, action="extend", nargs="+", default=[])
    p.add_argument("--check", action="store_true", required=True)
    args = p.parse_args()
    if not args.player and not args.loop:
        p.error("supply --loop or --player")
    cpus = player_elf_machines(args.loop, args.player)
    assert set(cpus.values()) <= {62, 183}
    check_setup_base()
    expected = None
    for tag in ORIGINAL:
        rows = run(tag)
        if expected is None:
            expected = rows
        assert rows == expected
        gc.collect()
    for path in args.loop + args.player:
        tag = {62: "linux", 183: "android"}[cpus[path]]
        assert run(tag, path, path in args.loop) == expected
        gc.collect()
