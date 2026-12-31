"""Trace overview diagnostic locations under synthetic guest registry states.

Only the overview body runs. We model four lookups by position, return an
empty turn list and a team value. A busy borrow is an artificial state, not
evidence of gameplay reachability. Stop before invoking panic or unwinding.
Use draw_overview_ids.py separately to check true module identities and order.
"""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from struct import pack, unpack
import capstone as cs
from desktop_history_vm import (
    BASE,
    MASK,
    source_references,
    local_image,
    source_locations,
    registers,
    call_resolver,
)
from itch_reference import require
from opening_history import AND
from module_registry_history import reference_images, player_images
from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm

OWNER = ("graphwar_draw_util", "GraphwarDrawUtil")
METHOD = (*OWNER, "get_team_overview")
DRAW = b"src/graphwar_draw_util.rs"
CLIENT = b"src/graphwar_game_client.rs"
NEW = ((28, 53), (30, 51), (31, 41), (33, 42))
OLD = ((61, 29), (62, 30), (64, 35), (70, 22))
LOOKUPS = (
    ((57, 29), (57, 81)),
    ((58, 28), (58, 69)),
    ((59, 29), (59, 74)),
    ((60, 29), (60, 74)),
)
STACK = BASE + 0x10000
END = BASE + 0x11000
CLIENT_OBJ, REG, LOCAL, BOTS, TEAMS, TURNS, IDS = [
    BASE + j * 0x1000 for j in range(1, 8)
]
HANDLES = [LOCAL, BOTS, TEAMS, TURNS]
FAULTS = (
    [("busy", j) for j in range(4)]
    + [("missing", j) for j in range(4)]
    + [("loan", j) for j in range(4)]
    + [("none", 0)]
)


def setup(img, old):
    early = (
        img.tag.startswith(("m", "w", "l"))
        and img.tag[1:3].isdigit()
        and int(img.tag[1:3]) < 53
    )
    group = 149 if early else 152
    lookups = LOOKUPS if old else (((group, 22), (group, 49)),) * 4
    loans = OLD if old else NEW
    draw_keys = set(loans) | ({k for pair in lookups for k in pair} if old else set())
    found = source_locations(img, {DRAW: "d", CLIENT: "c"})
    require(set(found["d"]) == draw_keys, (img.tag, found["d"], draw_keys))
    refs = {slot: (f, *k) for f, rows in found.items() for k, slot in rows.items()}
    entry = None
    if img.tag.startswith("l") and img.tag[1:3].isdigit():
        rows, sizes = source_references(img.tag, DRAW)
        (entry,) = rows
        actual, _ = source_references(img.tag, CLIENT)
        require(
            entry in sizes
            and set(rows[entry]) == draw_keys
            and Counter(actual[entry]) == Counter(lookups[0] * 4),
            "Linux attribution",
        )
    if img.names is not None:
        (pc,) = img.names[METHOD]
        require(entry in (None, pc), "symbol differs from Linux owner")
        entry = pc
    require(entry, "no owner")
    return entry, refs, lookups, loans


def exercise(img, old=False):
    entry, refs, lookups, loans = setup(img, old)
    u = img.vm
    pc, sp, ret, args = registers(img)
    md = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if img.arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    md.detail = True
    called = call_resolver(img, md)
    u.mem_map(BASE, 0x20000)

    def put(a, *xs):
        u.mem_write(a, pack("<" + "Q" * len(xs), *xs))

    def get(a):
        return unpack("<Q", u.mem_read(a, 8))[0]

    def borrows():
        return tuple(get(p + 16) for p in [REG, *HANDLES])

    def call(vm, p, n, _):
        nonlocal end
        target = called(p, n)
        if target is None:
            return
        a, b = (vm.reg_read(k) for k in args[:2])
        if a in refs:
            end = (p, refs[a], borrows())
            vm.emu_stop()
            return
        step = len(ops)
        if step < 4:
            require(
                a == REG + 24 and get(REG + 16) == 1,
                (img.tag, "registry", step, hex(a), borrows()),
            )
            val = 0 if fault == ("missing", step) else HANDLES[step]
            # While returning from lookup N, make the artificial count zero.
            # The real decrement then leaves -1 before the next lookup.
            if fault == ("busy", step + 1):
                put(REG + 16, 0)
        elif step == 4:
            dst, receiver = (vm.reg_read(arm.UC_ARM64_REG_X8), a) if img.arm else (a, b)
            require(
                receiver == TURNS + 24 and borrows()[0] == 0 and borrows()[-1] == 1,
                (img.tag, "turn", hex(dst), hex(receiver), borrows()),
            )
            require(STACK - 0x1000 < dst < STACK, (img.tag, "result out of stack"))
            put(dst, 0, 4, 0)
            val = dst
        elif step == 5:
            require(
                a == TEAMS + 24
                and (b & 0xFFFFFFFF) == 7
                and borrows() == (0, 1, MASK, 1, 0),
                (img.tag, "team", hex(a), b, borrows()),
            )
            val = 0
        else:
            raise ValueError((img.tag, hex(p), hex(target), hex(a), fault, ops))
        ops.append((p, target))
        vm.reg_write(ret, val)
        vm.reg_write(pc, p + n)

    u.hook_add(UC_HOOK_CODE, call)
    events = []
    longest = []
    for fault in FAULTS:
        kind, k = fault
        put(CLIENT_OBJ + 64, REG)
        for h in [REG, *HANDLES]:
            put(h, 2, 2, 0)
        put(LOCAL + 24, 1, IDS, 1)
        put(IDS, 7)
        if kind == "loan":
            put([TURNS, LOCAL, TEAMS, BOTS][k] + 16, MASK)
        if fault == ("busy", 0):
            put(REG + 16, MASK)
        ops = []
        end = None
        u.reg_write(args[0], 0 if kind == "none" else CLIENT_OBJ)
        if img.arm:
            u.reg_write(sp, STACK)
            u.reg_write(arm.UC_ARM64_REG_LR, END)
        else:
            put(STACK - 8, END)
            u.reg_write(sp, STACK - 8)
        u.emu_start(entry, END, count=2000)
        if kind == "none":
            require(
                not ops
                and end is None
                and u.reg_read(pc) == END
                and u.reg_read(ret) & 0xFFFFFFFF == 0,
                (img.tag, "null client"),
            )
            continue
        require(end, (img.tag, "failure missed", fault, hex(u.reg_read(pc))))
        at, site, state = end
        if kind == "loan":
            want = ("d", *loans[k])
            count = (4, 5, 5, 6)[k]
            statuses = [0, 0, 0, 0, 0]
            statuses[[4, 1, 3, 2][k]] = MASK
            if k >= 2:
                statuses[1] = 1
            require(
                tuple(statuses) == state,
                (img.tag, "manager state", fault, state, statuses),
            )
        else:
            miss = int(kind == "missing")
            want = ("d" if old else "c", *lookups[k][miss])
            count = k + miss
            require(
                state == ((1 if miss else MASK), 0, 0, 0, 0),
                (img.tag, "registry state", fault, state),
            )
        require(
            site == want and len(ops) == count, (img.tag, fault, site, want, ops, count)
        )
        if len(ops) > len(longest):
            longest = ops
        events.append((fault, at, site))
    require(
        len(longest) == 6 and len(set(t for _, t in longest)) == 6,
        (img.tag, "call uniqueness"),
    )
    print(
        img.tag,
        img.arch,
        hex(entry),
        "old" if old else "new",
        "calls",
        ",".join(f"{p:x}>{t:x}" for p, t in longest),
        "stops",
        ",".join(f"{p:x}={f}{line}:{c}" for _, p, (f, line, c) in events),
        flush=True,
    )
    return len(FAULTS)


def run(root, role, old):
    n = 0
    for img, _ in player_images(root, role, OWNER):
        n += exercise(img, old)
    require(n == 78, ("player cases", role, n))
    print("player", role, "old" if old else "new", n, "cases", flush=True)


def negative(players):
    # Permute two labels, keeping the same set of diagnostic coordinates.
    from unittest.mock import patch

    def reject(image, old, label):
        try:
            exercise(image, old)
        except ValueError as exc:
            require(exc.args[0][:2] == (image.tag, label), exc.args)
        else:
            raise AssertionError(("accepted swapped stops", label))

    a, b, c, d = NEW
    with patch(__name__ + ".NEW", (a, b, d, c)):
        reject(local_image(AND, True, owners=(OWNER,)), False, ("loan", 2))
    try:
        exercise(local_image(AND, True, owners=(OWNER,)), True)
    except ValueError as exc:
        require(exc.args[0][0] == "a60" and set(exc.args[0][1]) == set(NEW), exc.args)
    else:
        raise AssertionError("accepted Android as old player")
    print("Rejected swapped team/bot stops and wrong Android attribution")
    if players:
        img = local_image(players / "linux99/baseline.so", owners=(OWNER,))
        img.tag = "linux99"
        a, b, c, d = LOOKUPS
        with patch(__name__ + ".LOOKUPS", ((a[0], b[1]), (b[0], a[1]), c, d)):
            reject(img, True, ("missing", 0))
        print("Rejected swapped local/bot lookup failures on baseline")
    else:
        print("NOT RUN: baseline lookup order control")


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--players", type=Path)
    p.add_argument("--negative", action="store_true")
    opts = p.parse_args()
    if not __debug__:
        p.error("no -O")
    n = 0
    for img in reference_images(OWNER):
        n += exercise(img)
    require(n == 533, ("reference cases", n))
    print("original 41 images", n, "cases")
    if opts.players:
        run(opts.players, "baseline", True)
        run(opts.players, "candidate", False)
    else:
        print("NOT RUN: post-change player pairs")
    if opts.negative:
        negative(opts.players)
    else:
        print("Negative controls NOT RUN")
