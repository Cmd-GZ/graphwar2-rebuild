#!/usr/bin/env python3
"""Check roster changes and the first player-ID spill in x86-64 set_turn.

No OS, sockets or engine. An empty table and deque are seeded manually;
real resizing, removal, mutex fast paths and add_event run in the guest.
Stop on each failure before unwinding and reset the synthetic lock words.
A deliberate stack substitution during compare/exchange is an instruction
boundary experiment, not an event the game is known to produce."""

import gc
import re
import subprocess
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from struct import iter_unpack, pack, unpack

from entity_setup_platforms import buckets
from linux_history_contracts import CS, normalized
from linux_history_names import LINUX, WIN60, check, pinned
from player_machine import DI, R8, SI, Machine, player_elf_machines
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP as IP
from unicorn.x86_const import UC_X86_REG_RSP as SP
from windows_machine import WindowsMachine
from windows_pe_check import load_dll

NAMES = (
    "GraphwarTurnManager::set_turn",
    "GraphwarEventQueue::add_event",
    "core::cell::panic_already_borrowed",
    "core::result::unwrap_failed",
)
MASK = (1 << 64) - 1
KEYS = (11, 22)
ENTRY = 0x4638F0
TAG = 43 | 1 << 63


def specimen(path, win):
    if path in (WIN60, LINUX):
        pinned(path)
    if win:

        class Image(WindowsMachine):
            def specimen(self):
                return load_dll(path, expect_sha=path == WIN60)

        m = Image()
        m.blocks = m.memory_imports()
        nm = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True)
        symbols = [
            (int(s[0], 16), s[2])
            for line in nm.splitlines()
            if len(s := line.split(maxsplit=2)) == 3 and s[1] in ("T", "t")
        ]
        regs = m.ARGS[:2]
    else:
        m = Machine(path, reference=path == LINUX)
        symbols = m.symbols
        regs = DI, SI
    if path == LINUX:
        methods = ENTRY, 0x3D3530, 0x9252F0, 0x925430
    else:

        def resolve(s):
            [p] = [p for p, n in symbols if n.replace(">::", "::").endswith(s)]
            return p

        methods = tuple(map(resolve, NAMES))
        if path == WIN60:
            check(
                methods[0] == 0x18004B4E0 and methods[1] == 0x18018C9C0, "Win entries"
            )
    return m, methods, regs


def vec(m, addr):
    cap, ptr, n = unpack("<3Q", m.rd(addr, 24))
    check(n <= cap <= 64 and (cap == 0 or m.blocks[ptr] == (4 * cap, 4)), (n, ptr, cap))
    return list(unpack(f"<{n}I", m.rd(ptr, n * 4))) if n else []


class Failure(Exception):
    pass


A = 0x11223344
B = 0x0BADF00D
H = (1 << 32) - 1
# Slots read during other updates, matching soldiers, and removal with a free.
SLOT = {
    WIN60: (0x18004B7C4, 0x18004B84B, 0x18004B6D8),
    LINUX: (0x463BD6, 0x463C61, 0x463AE7),
}
SOURCE = b"src/graphwar_turn_manager.rs"


def code(path, win, m, pc):
    if win:
        base = m.pe.image_base
        [size] = [
            b - a
            for a, b, _ in iter_unpack("<III", m.pe.read(*m.pe.data_dirs[3]))
            if base + a == pc
        ]
    else:
        text = subprocess.check_output(["readelf", "-wF", path], text=True)
        [size] = [
            int(b, 16) - pc
            for a, b in re.findall(r" FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", text)
            if int(a, 16) == pc
        ]
    body = list(CS.disasm(m.rd(pc, size), pc))
    check(sum(i.size for i in body) == size, "incomplete disassembly")
    return normalized(body)


def classify(groups, early, poison, intervention):
    sites = [{pc for kind, pc in groups if kind == k} for k in ("other", "hit", "free")]
    check(all(len(g) == 1 for g in sites), sites)
    pcs = tuple(next(iter(g)) for g in sites)
    shapes = {(0, 0, 0): "merged", (0, 1, 2): "split"}
    layout = tuple(pcs.index(p) for p in pcs)
    check(layout in shapes, (pcs, layout))
    check(
        early == poison == intervention, ("stack timing", early, poison, intervention)
    )
    return ("early" if early else "late") + "-" + shapes[layout], pcs


def exercise(path, win, role, negative):
    m, (entry, pub, busy, poison), (arg0, arg1) = specimen(path, win)
    body = code(path, win, m, entry)
    t = m.alloc(32)
    a = m.alloc(128)
    q = m.alloc(88)
    s = m.alloc(72)
    ctrl = m.alloc(32)
    m.wr(ctrl, b"\xff" * 32)
    m.wr(t, pack("<4Q", 0, q, 0, a))
    m.wr(a, pack("<15Q", 1, 1, 0, 0, 4, 0, 0, 0, ctrl, 0, 0, 0, *KEYS, 0))
    m.wr(q, pack("<10Q", 1, 1, 0, 1, s, 0, 0, 0, 8, 0))
    stack = m.SP if win else m.STACK_BASE + m.STACK_SIZE - 0x2008
    trace = []
    slots = []
    copies = []
    events = []
    shape = []
    at_lock = []

    def state():
        rows = buckets(m, a + 64, 40)
        check(len(rows) == m.rq(a + 88), "wrong number of buckets")
        return (
            vec(m, a + 24),
            m.rq(a + 48),
            {k: (vec(m, b + 8), m.rq(b + 32)) for k, b in rows.items()},
        )

    def event(u, pc, *_):
        check(
            u.reg_read(arg0) == q + 24 and m.rq(q + 16) == MASK and m.rq(a + 16) == 1,
            "publish under both borrows",
        )
        trace.append(("send", unpack("<QII", m.rd(u.reg_read(arg1), 16))))

    def fail(u, pc, *_):
        arg = (
            u.reg_read(arg0)
            if pc == busy
            else (m.rq(u.reg_read(SP) + 40) if win else u.reg_read(R8))
        )
        f, n, line, c = unpack("<QQII", m.rd(arg, 24))
        check(n == len(SOURCE) and m.rd(f, n) == SOURCE, "Location")
        check(
            int.from_bytes(m.rd(a + 16, 1 if win else 4), "little") == 1,
            "poison without lock",
        )
        raise Failure((line, c))

    def touch(u, op, p, n, v, _):
        pc = u.reg_read(IP)
        if p == t + 8:
            check(m.rq(a + 16) == 1, "queue load unlocked")
            slots.append(pc)
            if removed is not None:
                check(removed not in m.blocks, "free after queue lookup")
            trace.append("slot")
            check(state() == expect, ("state before enqueue", state(), expect))
        elif p == q + 16 and op == UC_MEM_WRITE:
            check(n == 8 and m.rq(a + 16) == 1, "queue lock")
            trace.append(("borrow", v & MASK))
        elif p == a + 48 and op == UC_MEM_WRITE:
            check(n == 8 and m.rq(a + 16) == 1, "cursor")
            trace.append(("cursor", v & MASK))
        elif p == a + 16 and op == UC_MEM_WRITE and v == 1:
            check(n == (1 if win else 4), "lock width")
            at_lock.append(m.rd(target, 4) if target else None)
            if replace:
                m.wr(target, pack("<I", B))

    def stackwrite(u, op, p, n, v, _):
        if v == A and n == 4:
            copies.append((u.reg_read(IP), p, m.rd(a + 16, 1)))

    for k, f in ((pub, event), (busy, fail), (poison, fail)):
        m.uc.hook_add(UC_HOOK_CODE, f, begin=k, end=k)
    for k in (t + 8, q + 16, a + 16, a + 48):
        m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, touch, begin=k, end=k + 7)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, stackwrite, begin=stack - 512, end=stack - 1)
    cases = [
        (A, 71),
        (A, 71),
        (A, 99),
        (B, 71),
        (A, 71),
        (A, 0),
        (A, 0),
        (H, 0),
        (0, H),
        (H, H),
    ]
    cases.extend((A, i) for i in range(1, 10))
    cases.extend((i, 200 + i) for i in range(1, 11))
    cases.extend([(A, 9), (A, 3), (A, 0), (A, 0)])
    target = early = failed_copy = None
    intervention = None
    errors = {}
    # Replace one key only after both A and B are present. The other cases
    # run unchanged. There is no replacement on a real call.
    for branch, pid, sid in [("normal", x, y) for x, y in cases] + [
        ("busy", A, 71),
        ("busy", A, 71),
        ("busy", A, 0),
        ("busy", A, 0),
        ("poison", A, 99),
        ("normal", A, 88),
        ("replace", A, 0),
    ]:
        slots.clear()
        copies.clear()
        trace.clear()
        at_lock.clear()
        if target:
            m.wr(target, b"\xcb" * 4)
        replace = branch == "replace"
        m.wr(a + 16, pack("<Q", int(branch == "poison") << (8 if win else 32)))
        m.wr(q + 16, pack("<Q", int(branch == "busy")))
        m.wr(q + 48, pack("<Q", 0))
        m.wr(s, b"\xcc" * 72)
        order, idx, table = state()
        hit = "other"
        removed = None
        if branch != "poison":
            if pid not in order:
                order.append(pid)
            idx = order.index(pid)
            if sid:
                members, _ = table.get(pid, ([], 0))
                if sid in members:
                    hit = "hit"
                else:
                    members.append(sid)
                table[pid] = (members, members.index(sid))
            else:
                erase = B if replace and early else pid
                if erase in table:
                    hit = "free"
                    removed = m.rq(buckets(m, a + 64, 40)[erase] + 16)
                    check(removed in m.blocks, "soldier vector not live")
                    table.pop(erase)
        expect = (order, idx, table)
        try:
            m.invoke(entry, t, pid, sid)
            check(branch in ("normal", "replace"), "failure expected")
        except Failure as e:
            check(branch in ("busy", "poison"), "unexpected failure")
            check(
                errors.setdefault(branch, e.args[0]) == e.args[0],
                "changed failure Location",
            )
        check(len(at_lock) == 1, at_lock)
        check(
            m.rd(a + 56, 8) == bytes(8) and m.rd(a + 112, 1) == bytes(1),
            "changed deadline or mode",
        )
        check(m.rd(a + 96, 16) == pack("<QQ", *KEYS), "changed hash keys")
        if target is None:
            check(bool(copies), "no stack store of player ID")
            store, target, flag = copies[0]
            check(flag in (b"\0", b"\1"), "unknown lock word")
            early = flag == b"\0"
        elif branch == "poison":
            failed_copy = at_lock[0] == pack("<I", A)
            check(
                [p for _, p, _ in copies if p == target]
                == ([target] if failed_copy else []),
                "poisoned copy",
            )
        elif pid == A:
            check((at_lock[0] == pack("<I", A)) == early, "stack timing")
        if replace:
            intervention = B not in state()[2] and A in state()[2]
        check(state() == expect, "state after call")
        wanted = [] if branch == "poison" else [("cursor", idx), "slot"]
        if branch in ("normal", "replace"):
            payload = (TAG, pid, sid)
            wanted += [("borrow", MASK), ("send", payload), ("borrow", 0)]
            check(m.rq(a + 16) == 0 and m.rq(q + 16) == 0, "lock release")
            check(
                m.rq(q + 48) == 1 and unpack("<QII", m.rd(s, 16)) == payload,
                "real outgoing queue",
            )
            events.append(payload)
        else:
            check(
                m.rq(q + 48) == 0 and m.rd(s, 72) == b"\xcc" * 72, "failed publication"
            )
        check(trace == wanted, ("trace", trace, wanted))
        if branch != "poison":
            [pc] = slots
            shape.append((hit, pc))
    got, pcs = classify(shape, early, failed_copy, intervention)
    print(
        "set_turn",
        path.name,
        hex(entry),
        "store",
        hex(store),
        target - stack,
        "slot",
        *map(hex, pcs),
        got,
        errors,
        "cases",
        len(shape) + 1,
        "events",
        len(events),
    )
    if path in SLOT:
        check(len(body) == (1189 if win else 1199), "original extent")
        check(store == entry + (0x1B if win else 0x17), "original early store")
        check(
            pcs == SLOT[path] and errors == dict(busy=(402, 26), poison=(379, 41)),
            "pinned sites",
        )
    check(got == role, ("expected", role, "got", got))
    if negative:
        for vals in [
            (shape, not early, failed_copy, intervention),
            (shape, early, not failed_copy, intervention),
            (shape, early, failed_copy, not intervention),
            (shape + [(shape[0][0], 0)], early, failed_copy, intervention),
        ]:
            try:
                classify(*vals)
            except (ValueError, AssertionError):
                continue
            raise AssertionError("bad transcript accepted")
    check(len(events) == 35 and len(shape) == 39, "case count")
    return events, body


def main():
    args = ArgumentParser(description=__doc__, allow_abbrev=False)
    args.add_argument("--check", action="store_true", required=True)
    args.add_argument("--negative", action="store_true")
    args.add_argument(
        "--require-body",
        action="store_true",
        help="compare complete normalized extents for early-split players",
    )
    roles = ["early-split", "early-merged", "late-split", "late-merged"]
    for k in roles:
        args.add_argument("--" + k, dest=k, type=Path, action="append", default=[])
    groups = args.parse_args()
    if not __debug__:
        args.error("run without -O")
    if groups.require_body and not vars(groups)["early-split"]:
        args.error("--require-body needs --early-split")
    jobs = [(LINUX, "early-split"), (WIN60, "early-split")]
    jobs.extend((p, k) for k in roles for p in vars(groups)[k])
    players = [p for p, k in jobs[2:] if p.suffix.lower() != ".dll"]
    check(
        all(x == 62 for x in player_elf_machines(players).values()), "Linux x86-64 only"
    )
    seen = set()
    reference = {}
    for path, role in jobs:
        win = path.suffix.lower() == ".dll"
        digest = sha256(path.read_bytes()).hexdigest()
        check(digest not in seen, "duplicate input or reference used as player")
        seen.add(digest)
        events, body = exercise(path, win, role, groups.negative)
        check(digest == sha256(path.read_bytes()).hexdigest(), "subject changed")
        if path == LINUX:
            base = events
        check(events == base, "outgoing events differ")
        if path in SLOT:
            reference[win] = body
        elif groups.require_body and role == "early-split":
            check(reference[win] == body, ("normalized extent mismatch", digest))
        print(
            digest,
            "size",
            len(body),
            "normalized",
            sha256(body).hexdigest(),
            "matches",
            reference[win] == body,
        )
        gc.collect()
    print(
        "PASS reference=2 players=",
        len(jobs) - 2,
        "negative controls per image=",
        4 if groups.negative else 0,
    )


if __name__ == "__main__":
    main()
