"""Trace the winner used by a Tick with existing memory for the same soldier.

Uses in-memory guest snapshots. Answer the poll, formatter and hash at the call
sites. Stop at the third formatting call, or before any panic machinery. The
two interventions mutate only the returned poll buffer in the emulator. They
distinguish load sources, not events that must occur during an actual match.
"""

import argparse
import gc
from hashlib import sha256
from itertools import chain
from pathlib import Path
import struct

import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn import arm64_const as arm

from bot_profile_sites import BASE as SITES, FILE
from desktop_history_vm import (
    BASE,
    HIGH,
    Image,
    call_resolver,
    images,
    local_image,
    registers,
    source_locations,
    source_references,
)
from itch_reference import require
from opening_history import AND
from pending_state_history import check_platform, check_producer

PROFILES = ("linux96v0", "linux99", "linux96", "arm96", "arm99", "win96")
OWNER = ("graphwar_computer_player_manager", "GraphwarComputerPlayerManager")
TICK = (*OWNER, "handle_tick")
REFERENCE = {tuple(map(int, p.split(":"))) for p in SITES}
INDEX = (197, 33)
CASES = (
    "empty",
    "ordinary",
    "empty_format",
    "other_format",
    "empty_hash",
    "other_hash",
)
MANAGER, QUEUE, EVENT, CHANNEL, CURRENT, OTHER, CTRL, SOLDIERS, STACK, END = (
    BASE + n * 0x1000 for n in (1, 2, 3, 4, 5, 6, 7, 8, 16, 17)
)
BOT = CTRL - 120
PRIOR = SOLDIERS - 80


def q(*xs):
    return struct.pack("<" + "Q" * len(xs), *xs)


def resolve_owner(img, old, first):
    sites = source_locations(img, {FILE: 0})[0]
    t = None
    if first == (221, 72):
        extra = {(369, 35)} if int(img.tag[1:3]) <= 56 else set()
        require(
            set(sites) == REFERENCE | extra, (img.tag, "reference sites", sorted(sites))
        )
    else:
        require(
            len(sites) == 27 + int(old) and (INDEX in sites) == old,
            (img.tag, "player sites", sorted(sites)),
        )
    require(first in sites, (img.tag, "first winner", first))
    if isinstance(img, Image) and img.tag.startswith("l"):
        rows, lengths = source_references(img.tag, FILE)
        (t,) = [k for k, v in rows.items() if first in v]
        require(
            t in lengths
            and sorted(rows[t]) == [(221, 72), (245, 42), (246, 42), (248, 48)],
            (img.tag, "Tick attribution", rows[t]),
        )
    if img.names is not None:
        (p,) = img.names[TICK]
        require(t in (None, p), (img.tag, "wrong symbol", p, t))
        t = p
    require(t, (img.tag, "no owner"))
    return t, {addr: p for p, addr in sites.items()}


def validate(case, old, first, records, end, reads):
    late = old and case.startswith("empty_")
    if case == "empty":
        calls, stop, access = [], (0, first), []
    elif late:
        calls, stop, access = [CURRENT], (2, INDEX), [(16, 8)]
    else:
        candidate = OTHER if old and case.startswith("other_") else CURRENT
        calls, stop = [CURRENT, PRIOR, candidate], "three"
        access = [(16, 8), (8, 8)] if old else []
    require(records == calls, ("formatted objects", case, records, calls))
    require(end == stop, ("terminal", case, end, stop))
    require(
        [(off, n) for _, off, n in reads] == access,
        ("poll buffer reads", case, reads, access),
    )


def exercise(img, old=False, first=(221, 72), negative=False):
    t, sites = resolve_owner(img, old, first)
    d = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if img.arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    d.detail = True
    u = img.vm
    resolve = call_resolver(img, d)
    pc, sp, ret, args = registers(img)
    u.mem_map(BASE, 0x13000)
    # One live receiver. One matching entry in a nonempty soldier map.
    control = (b"\0" + b"\xff" * 15) * 2
    u.mem_write(MANAGER, q(0, QUEUE, 0, CTRL, 15, 13, 1, 42, 24))
    u.mem_write(CTRL, control)
    u.mem_write(BOT, q(13, 1, CHANNEL, 7, 0, 0, 101, SOLDIERS, 15, 13, 1, 11, 22, 3, 0))
    u.mem_write(SOLDIERS, control)
    u.mem_write(SOLDIERS - 88, q(101))
    u.mem_write(QUEUE, q(2, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
    u.mem_write(EVENT, q(HIGH, 1))

    def stack(addr):
        return STACK - 0xE00 <= addr <= STACK - 8

    def read(vm, op, addr, n, value, _):
        if len(calls) >= 2 and addr < hdr + 24 and addr + n > hdr:
            reads.append((u.reg_read(pc), addr - hdr, n))

    def edit(phase):
        if case.endswith("_" + phase):
            require(u.mem_read(hdr, 24) == q(2, CURRENT, 1), "reused poll storage")
            if case.startswith("empty"):
                u.mem_write(hdr + 16, q(0))
            else:
                u.mem_write(hdr + 8, q(OTHER))

    def code(vm, p, n, _):
        nonlocal hdr, end
        dest = resolve(p, n)
        if dest is None:
            return
        a, b, c = (u.reg_read(x) for x in args)
        output = u.reg_read(arm.UC_ARM64_REG_X8) if img.arm else a
        k = len(calls)
        calls.append((p, dest))
        if k == 0:
            require(
                (a if img.arm else b) in (BOT + 8, CHANNEL) and stack(output),
                ("receive", calls),
            )
            hdr = output
            u.mem_write(output, q(2, CURRENT, int(case != "empty")))
            retv = output
        elif k == 1 and a in sites:
            end = (0, sites[a])
            u.emu_stop()
            return
        elif k == 3 and a == b == 0 and c in sites:
            end = (2, sites[c])
            u.emu_stop()
            return
        elif k == 2:
            require((a, b) == (BOT + 88, BOT + 48), ("hash", calls))
            edit("hash")
            retv = 0
        elif k in (1, 3, 4):
            if img.arm and a in (CURRENT, PRIOR, OTHER):
                recv, cursor = a, b
            else:
                recv, cursor, output = b, c, a
            require(
                stack(output) and stack(cursor) and u.mem_read(cursor, 8) == q(0),
                ("formatter", calls),
            )
            require(dest == calls[1][1], ("other formatter", calls))
            records.append(recv)
            if k == 4:
                end = "three"
                u.emu_stop()
                return
            if k == 1:
                edit("format")
            u.mem_write(output, q(0, 1, 0))
            retv = output
        else:
            raise ValueError((img.tag, calls))
        u.reg_write(ret, retv)
        u.reg_write(pc, p + n)

    hdr = 0
    u.hook_add(UC_HOOK_CODE, code)
    u.hook_add(UC_HOOK_MEM_READ, read, begin=STACK - 0x1000, end=STACK)
    checks = 0
    seen = {}
    for case in CASES:
        calls, reads, records, end = [], [], [], None
        u.mem_write(STACK - 0x1000, b"\0" * 0x1000)
        if img.arm:
            u.reg_write(sp, STACK)
            u.reg_write(arm.UC_ARM64_REG_LR, END)
        else:
            u.mem_write(STACK - 8, q(END))
            u.reg_write(sp, STACK - 8)
        u.reg_write(args[0], MANAGER)
        u.reg_write(args[1], EVENT)
        u.reg_write(args[2], 0)
        u.emu_start(t, END, count=2000)
        validate(case, old, first, records, end, reads)
        require(
            len(calls) == (2 if case == "empty" else 5 if end == "three" else 4),
            (case, calls),
        )
        seen[case] = calls, reads
        if negative and case != "empty":
            # A second read, a changed receiver or a late bounds panic must distinguish
            # the two projections even when the unmodified inputs produce the same calls.
            try:
                validate(case, not old, first, records, end, reads)
            except ValueError:
                checks += 1
            else:
                raise ValueError(("accepted opposite load path", img.tag, case))
    regular, extra = seen["ordinary"]
    require(
        len(set(p for p, _ in regular)) == 5 and len(set(x for _, x in regular)) == 3,
        ("distinct calls", regular),
    )
    require(seen["empty"][0][0] == regular[0], ("receiver", img.tag))
    for case in CASES[2:]:
        calls, _ = seen[case]
        require(
            calls == regular
            or (
                old
                and case.startswith("empty")
                and calls[:3] == regular[:3]
                and calls[-1] != regular[3]
            ),
            ("unrelated path", img.tag, case, calls),
        )
    if img.tag == "l60":
        require(
            t == 0x4785F0
            and regular
            == [
                (0x4786C2, 0x3F99E0),
                (0x478727, 0x4EC160),
                (0x478756, 0x47DEC0),
                (0x4789B3, 0x4EC160),
                (0x4789DC, 0x4EC160),
            ]
            and seen["empty"][0][-1] == (0x478E8B, 0x925410),
            "Linux control",
        )
    output = [hex(p) for p, _ in regular]
    print(
        img.tag,
        img.arch,
        len(sites),
        hex(t),
        "first",
        first,
        "empty",
        hex(seen["empty"][0][-1][0]),
        "calls",
        *output,
        "reads",
        [(hex(a), off, n) for a, off, n in extra],
        "late stop",
        hex(seen["empty_hash"][0][-1][0]),
        "rejected",
        checks,
        flush=True,
    )
    return len(CASES), checks


def players(root, role, old, negative, updated):
    digests = set()
    count = reject = 0
    for tag in PROFILES:
        path = root / tag / (role + (".dll" if tag == "win96" else ".so"))
        data = path.read_bytes()
        check_producer(tag, data)
        digests.add(sha256(data).digest())
        img = local_image(path, owners=[OWNER])
        check_platform(img, tag, path)
        img.tag = tag
        n, b = exercise(img, old, (434, 49) if old else updated, negative)
        count += n
        reject += b
        del img
        gc.collect()
    require(
        len(digests) == 6 and count == 36 and reject == 30 * negative,
        ("incomplete player matrix", role),
    )
    print(
        "player",
        role,
        "double" if old else "single",
        count,
        "cases",
        reject,
        "rejected",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, help="pre-change candidate matrix")
    matrix = parser.add_mutually_exclusive_group()
    matrix.add_argument("--players", type=Path, help="baseline and candidate matrix")
    matrix.add_argument(
        "--managers", type=Path, help="single lookup in both manager_order_build.sh roles"
    )
    parser.add_argument(
        "--updated",
        nargs=2,
        type=int,
        metavar=("LINE", "COLUMN"),
        default=None,
        help="candidate first().unwrap() coordinates",
    )
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if args.updated and not args.players:
        parser.error("--updated requires --players")
    updated = tuple(args.updated or (432, 49))
    require(__debug__, "run without -O")
    seen = set()
    count = reject = 0
    for img in chain(images(), [local_image(AND, True, owners=[OWNER])]):
        require((img.tag, img.arch) not in seen, "duplicate release")
        seen.add((img.tag, img.arch))
        n, b = exercise(img, negative=args.negative)
        count += n
        reject += b
        del img
        gc.collect()
    require(
        len(seen) == 41 and count == 246 and reject == 205 * args.negative,
        "incomplete releases",
    )
    print("references", len(seen), count, "cases", reject, "rejected")
    if args.previous:
        players(args.previous, "candidate", True, args.negative, updated)
    if args.players:
        players(args.players, "baseline", True, args.negative, updated)
        players(args.players, "candidate", False, args.negative, updated)
    elif args.managers:
        players(args.managers, "baseline", False, args.negative, (432, 49))
        players(args.managers, "candidate", False, args.negative, (320, 49))
    else:
        print("NOT RUN: new paired players")


if __name__ == "__main__":
    main()
