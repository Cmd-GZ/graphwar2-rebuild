"""Observe tag 39 to normal return in the supplied Android game and ARM64 players.

Use a synthetic manager with an uncontended lock, one preallocated queue and
a fully populated byte grid. Model only successful lookup and libc memset.
"""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import re
from subprocess import check_output

import capstone as cs
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_HOOK_CODE, UC_MEM_READ
from unicorn.arm64_const import UC_ARM64_REG_LR

from desktop_history_vm import (
    BASE,
    EVENT,
    WEAK,
    MANAGER,
    MASK,
    HIGH,
    LOOKUP,
    registers,
    call_resolver,
)
from desktop_effect_history import QUEUE, RING, BUFFER, SP, END, q
from effect_replacement_history import machine, AND
from naming_android import Side

ARC = BASE + 0x800
PIX, SIZE = BASE + 0x20000, 600_000
TAG = HIGH + 39
ITEM = q(HIGH, 10).ljust(72, b"x")
SLOTS = ITEM * 4
GRID = b"\x00" + b"x" * SIZE + b"\x00"
LAYOUTS = ((0, 0, 0, 0), (3, 2, 2, 0), (3, 2, 2, 1))


def run(path, profile, old):
    image = machine(path, profile)
    assert image.arm
    m = image.vm
    pc, sp, ret, args = registers(image)
    md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    md.detail = True
    called = call_resolver(image, md)
    plt = Side(path, "android").pltmap
    syms = check_output(["nm", "-C", "--defined-only", path], text=True)

    def entries(pattern):
        return {
            int(v, 16)
            for v in re.findall(r"^([0-9a-f]+) [tT] " + pattern + r"$", syms, re.M)
        }

    crate = "gw2_rebuild" if profile else "graphwarrust"
    [clear] = entries(
        r"<?"
        + crate
        + r"::graphwar_obstacle_manager::GraphwarObstacleManager>?::clear_obstacles"
    )
    [add] = entries(
        r"<?" + crate + r"::graphwar_event_queue::GraphwarEventQueue>?::add_event"
    )
    drops = entries(
        r"core::ptr::drop_(?:glue|in_place)(?:::)?<"
        + crate
        + r"::graphwar_event::GraphwarEvent>(?: \(\.llvm\.\d+\))?"
    )
    assert not old or drops
    print(
        profile or "android",
        path.name,
        sha256(path.read_bytes()).hexdigest(),
        "handler",
        hex(image.entry),
        "clear",
        hex(clear),
        "add",
        hex(add),
    )
    m.mem_map(BASE, 0xC0000)
    event = q(TAG) + b"z" * 64
    manager = q(2, 1, 0, MANAGER, QUEUE, WEAK, ARC) + b"p" * 48
    arc = q(1, 1, 0, SIZE, PIX, SIZE)

    def step(u, a, n, _):
        dst = called(a, n)
        if dst is None:
            return
        x, y, z = map(m.reg_read, args)
        if dst in image.names[LOOKUP]:
            assert x == WEAK
            timeline.append("lookup")
            m.reg_write(ret, MANAGER)
            m.reg_write(pc, a + n)
        elif dst == clear:
            assert x == MANAGER + 24
            timeline.append("clear")
        elif plt.get(dst) == "memset":
            assert (x, y, z) == (PIX, 255, SIZE)
            timeline.append("fill")
            m.mem_write(x, bytes([y]) * z)
            m.reg_write(ret, x)
            m.reg_write(pc, a + n)
        elif dst == add:
            assert (
                x == QUEUE + 24 and SP - 2048 <= y < SP and m.mem_read(y, 8) == q(TAG)
            )
            assert not helper
            helper.append(a)
        else:
            assert dst in drops and x == EVENT, (hex(a), hex(dst), hex(x))
            timeline.append("drop")
            trace.append(("drop", hex(dst)))

    def event_access(u, t, a, n, v, _):
        assert t == UC_MEM_READ and a == EVENT and n == 8
        timeline.append("read")
        trace.append(("read", hex(u.reg_read(pc))))

    def write(u, t, a, n, v, _):
        if slot <= a < slot + 72:
            assert n == 8 and a % 8 == 0 and a not in words
            words.add(a)
            if a == slot:
                assert v & MASK == TAG
                timeline.append("tag")
            return
        assert n == (4 if a == ARC + 16 else 8)
        kind = {
            MANAGER: "refs",
            MANAGER + 16: "exclusive",
            ARC + 16: "lock",
            QUEUE + 16: "loan",
            counter: "len",
        }[a]
        timeline.append((kind, v & MASK))
        if kind == "refs":
            trace.append(("release", hex(u.reg_read(pc))))

    m.hook_add(UC_HOOK_CODE, step)
    m.hook_add(
        UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, event_access, begin=EVENT, end=EVENT + 71
    )
    m.hook_add(UC_HOOK_MEM_WRITE, write, begin=MANAGER, end=BUFFER + 287)
    for head, count, buffered, stage in LAYOUTS:
        slot = BUFFER + 72 * buffered if stage else RING + 72 * ((head + count) % 4)
        counter = QUEUE + (72 if stage else 48)
        new = (buffered if stage else count) + 1

        def header(k):
            return q(
                1,
                1,
                0,
                4,
                RING,
                head,
                count + (1 - stage) * k,
                4,
                BUFFER,
                buffered + stage * k,
                stage,
            )

        for addr, data in [
            (EVENT, event),
            (MANAGER, manager),
            (ARC, arc),
            (QUEUE, header(0)),
            (RING, SLOTS),
            (BUFFER, SLOTS),
            (PIX - 1, GRID),
        ]:
            m.mem_write(addr, data)
        m.reg_write(sp, SP)
        m.reg_write(UC_ARM64_REG_LR, END)
        for reg, v in zip(args, (EVENT, 0, WEAK), strict=True):
            m.reg_write(reg, v)
        timeline, trace, words, helper = [], [], set(), []
        m.emu_start(image.entry, END, count=1200)
        assert m.reg_read(pc) == END and m.reg_read(sp) == SP
        expected = [
            "read",
            "lookup",
            ("exclusive", MASK),
            "clear",
            ("lock", 1),
            "fill",
            ("loan", MASK),
            *(("tag", ("len", new)) if stage else (("len", new), "tag")),
            ("loan", 0),
            ("lock", 0),
            ("exclusive", 0),
            ("refs", 1),
        ]
        if old:
            expected += ["drop", "read"]
        assert timeline == expected, (profile, old, timeline)
        assert bool(helper) == (profile != "arm99")
        assert words == set(range(slot, slot + 72, 8))
        assert m.mem_read(QUEUE, 88) == header(1)
        assert m.mem_read(EVENT, 72) == event
        assert m.mem_read(MANAGER, len(manager)) == q(1) + manager[8:]
        assert m.mem_read(ARC, len(arc)) == arc
        assert m.mem_read(PIX - 1, SIZE + 2) == b"\0" + b"\xff" * SIZE + b"\0"
        for addr in (RING, BUFFER):
            for p in range(addr, addr + 288, 72):
                if p != slot:
                    assert m.mem_read(p, 72) == ITEM
        if not profile:
            assert trace == [("read", "0x3e6e18"), ("release", "0x3e7afc")]
        print(
            (head, count, buffered, stage),
            "target",
            hex(slot),
            "calls_add",
            len(helper),
            trace,
        )


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--previous", type=Path, help="directory containing arm96/ and arm99/"
    )
    parser.add_argument(
        "--matrix",
        type=Path,
        help="directory containing baseline, down, up and candidate for arm96 and arm99",
    )
    args = parser.parse_args()
    if not __debug__ or bool(args.previous) == bool(args.matrix):
        parser.error("Require assertions and one of --previous or --matrix")
    run(AND, "", False)
    for profile in ("arm96", "arm99"):
        if args.matrix:
            run(args.matrix / profile / "baseline.so", profile, True)
            run(args.matrix / profile / "up.so", profile, True)
            run(args.matrix / profile / "down.so", profile, False)
        run(
            (args.matrix or args.previous) / profile / "candidate.so",
            profile,
            bool(args.previous),
        )


if __name__ == "__main__":
    main()
