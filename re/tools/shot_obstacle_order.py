"""Run the unmodified solver on ordinary and deliberately repeated shooter IDs.

The latter table is an artificial discriminator of per-owner clipping. It is
not claimed to be reachable through ordinary games. Only the original mask is
rasterized. The empty case records config loads without assigning Rust types
from register placement. Players are optimized Linux shared objects.
"""

import argparse
import struct
from pathlib import Path

import unicorn.arm64_const as arm
import unicorn.x86_const as x86
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from shot_player_oracle import Solver
from shot_state_oracle import SITES, Mac, board, engines, images
from linux_oracle import _require
from scoring_inputs import HIGH

CALC = "<graphwarrust::graphwar_shot_calculator::GraphwarShotCalculator>::calculate_function"


def observe(tag, m, case):
    repeated = case == "repeat"
    owners = () if case == "empty" else (101, 101 if repeated else 102)
    arcs = board(m, (int(repeated), 0, 1, 0))
    header = 32 if isinstance(m, Mac) else 24
    if repeated or not owners:
        m.table(
            arcs[3] + header + 40,
            [
                struct.pack("<I4x", p) + m.ids([owner]) + bytes(8)
                for p, owner in zip((7, 8), owners)
            ],
        )

    # The text deliberately differs from the parsed zero. Watch for access to
    # either text payload and for pointers to the original token buffers.
    payloads, tokens, rows = [], [], []
    for owner in (101, 102):
        row = struct.pack("<I4x", owner) + m.tokens(((17, 0.0),))
        tokens.append(struct.unpack_from("<Q", row, 16)[0])
        for text in (b"2*x+1", b"2*x+3.1"):
            text_vec = m.vector(len(text), text)
            payloads.append(struct.unpack("<3Q", text_vec)[1:])
            row += text_vec
        rows.append(row + struct.pack("<3Q", 0, 8, 0) + bytes(16))
    m.table(arcs[4] + header, rows)

    if isinstance(m, Solver):
        sample, free = m.sample, m.one("__rustc::__rust_dealloc")
    else:
        free = SITES[tag][2]
        sample = (
            m.image.one(CALC)
            if isinstance(m, Mac)
            else {"linux": 0x3C2530, "android": 0x3B5374}[tag]
        )
    if tag in ("arm64", "android"):
        pc, d0 = arm.UC_ARM64_REG_PC, arm.UC_ARM64_REG_D0
        args = arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1, arm.UC_ARM64_REG_X2
    else:
        pc, d0 = x86.UC_X86_REG_RIP, x86.UC_X86_REG_XMM0
        args = (
            x86.UC_X86_REG_RDI,
            x86.UC_X86_REG_RSI,
            x86.UC_X86_REG_RDX,
            x86.UC_X86_REG_RCX,
        )

    def mask_locked():
        word = m.rq(arcs[0] + 16)
        return (
            m.locks.get(word, False) if isinstance(m, Mac) else bool(word & 0xFFFFFFFF)
        )

    top = m.obj + 24
    fields, reads, sampled, released, events = [], [], [], [], []
    writes, staged = set(), {}
    marked, cut = [], []

    def entered(uc, ip, *_):
        regs = [uc.reg_read(r) for r in args]
        if ip == sample:
            p, flip, mode = regs[-3:]
            cap, q, n = struct.unpack("<3Q", m.rd(p, 24))
            _require(
                (cap, n) == (1, 1) and q not in tokens and q not in sampled, (cap, q, n)
            )
            _require(m.rd(q, 16) == struct.pack("<Qd", 17, 0.0), "wrong parsed token")
            _require(
                len(sampled) == len(released) < len(owners),
                "overlapping function clones",
            )
            right = int(owners[len(sampled)] == 102)
            xyz = struct.pack(
                "<3Q", *(uc.reg_read(d0 + i) & ((1 << 64) - 1) for i in range(3))
            )
            _require(
                xyz == struct.pack("<3d", 2.0 if right else -2.0, 0.0, 0.5), xyz.hex()
            )
            _require((flip & 255, mode & 255) == (right, 0), regs)
            sampled.append(q)
            return

        p, length, align = regs[:3]
        if p in sampled:
            _require((length, align) == (16, 8), regs)
            released.append(p)
        if 58 not in fields:
            return
        if (length, align) == (2, 1):
            bits = m.rd(p, 2)
            events.append(("flags", bits.hex(), mask_locked()))
            marked.extend(
                (site, addr - p, held)
                for site, addr, held in writes1
                if p <= addr < p + 2
            )
        if align == 8 and length >= 32 and m.rq(p) == HIGH:
            events.append(
                ("obstacles", struct.unpack("<II", m.rd(p + 24, 8)), mask_locked())
            )

    def table_read(uc, op, addr, width, value, ud):
        fields.append(addr - top)
        if addr == top + 58:
            # With the fixture's step=0.5 and zero formula, both uncleaved
            # arrays have 55 points. Identify them before any mask access.
            for a in writes:
                cap, p, n, owner, flip = struct.unpack("<QQQIB", m.rd(a - 16, 29))
                if n == 55 and cap >= n and (owner, flip) in ((101, 0), (102, 1)):
                    staged[a] = p, owner

    writes1 = []

    def write(uc, op, a, width, v, ud):
        if 58 not in fields:
            if width == 8 and v == 55:
                writes.add(a)
            return
        if width == 1 and v == 1:
            writes1.append((hex(uc.reg_read(pc)), a, mask_locked()))
        if a in staged:
            events.append(("cut", (staged[a][1], v), mask_locked()))
            cut.append(hex(uc.reg_read(pc)))

    def text_read(uc, op, a, width, *_):
        reads.append((hex(uc.reg_read(pc)), a, width))

    for address, size in payloads:
        m.uc.hook_add(
            UC_HOOK_MEM_READ, text_read, begin=address, end=address + size - 1
        )
    for address in (sample, free):
        m.uc.hook_add(UC_HOOK_CODE, entered, begin=address, end=address)
    m.uc.hook_add(UC_HOOK_MEM_READ, table_read, begin=top, end=top + 63)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, write)
    if isinstance(m, Solver):
        m.invoke(m.solve, m.ret, top)
    else:
        m.calculate()
    m.read_results(m.ret)
    _require(
        not reads and sampled == released and len(sampled) == len(owners),
        (reads, sampled, released),
    )
    _require(tuple(staged[a][1] for a in sorted(staged)) == owners, staged)
    v = m.rq(m.ret + 8)
    emitted = []
    for i, row in enumerate(m.events):
        if row[0] == "path":
            ptr = m.rq(v + i * 32 + 8)
            emitted.append((ptr, row[1]))
            if row[2] == 1:
                start = -2.0 if row[1] == 101 else 2.0
                _require(m.rd(ptr, 16) == struct.pack("<dd", start, 0.0), row)
    _require(emitted == [staged[a] for a in sorted(staged)], (emitted, staged))
    results = tuple(tuple(e[:3]) for e in m.events if e[0] in ("obstacle", "path"))
    print(
        tag,
        case,
        "fields",
        fields,
        "marks",
        marked,
        "cuts",
        cut,
        "trace",
        events,
        results,
    )
    return results, events, [(i, held) for _, i, held in marked]


def check(tag, m, case, previous=False):
    results, events, marked = observe(tag, m, case)
    if case == "empty":
        _require(not m.events, m.events)
        _require((results, events, marked) == ((), [], []), (results, events, marked))
        return
    repeat = case == "repeat"
    obstacles = [("obstacle", 101, 0)]
    if not repeat:
        obstacles.append(("obstacle", 102, 0))
    paths = [
        ("path", 101, 1),
        ("path", 101 if repeat else 102, 55 if previous and repeat else 1),
    ]
    _require(results == tuple(obstacles + paths), results)
    hits = [row for row in m.events if row[0] == "hit"]
    misses = [row for row in m.events if row[0] == "miss"]
    _require(
        hits == ([["hit", 103, 6], ["hit", 102, 8]] if previous and repeat else []),
        hits,
    )
    _require(len(misses) == (4 if previous and repeat else 6), misses)
    print("contacts", tag, case, hits, len(misses))
    stops = obstacles if previous else paths
    expected = (
        []
        if previous
        else [
            ("flags", "0100" if repeat else "0101", False),
            ("obstacles", (101, 0), False),
        ]
    )
    expected.extend(("cut", (owner, 1), previous) for _, owner, _ in stops)
    _require(events == expected, (tag, case, events, expected))
    _require(
        marked == ([] if previous else [(i, True) for i in range(len(obstacles))]),
        marked,
    )


def main():
    if not __debug__:
        raise SystemExit("Do not disable oracle assertions with -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    args = parser.parse_args()
    macs = images()
    for case in ("ordinary", "repeat", "empty"):
        expected = None
        for tag, m in engines(macs):
            check(tag, m, case)
            if expected is None:
                expected = m.events, m.flips
            _require((m.events, m.flips) == expected, (tag, case, m.events))
        for previous, paths in ((False, args.player), (True, args.previous)):
            for path in paths:
                m = Solver(path)
                check(path.parent.name, m, case, previous=previous)
                equal = (m.events, m.flips) == expected
                _require(
                    equal == (not previous or case != "repeat"), (path, case, m.events)
                )


if __name__ == "__main__":
    main()
