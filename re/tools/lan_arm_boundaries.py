"""Offline ARM64 cache fragments for lan_arm_roles.py --cases.

Use only the table scan, standard time methods and broadcast predicate.
Clock readings and deallocator calls are synthetic. Never reach socket I/O.
"""

from struct import pack, unpack
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_PC as PC,
    UC_ARM64_REG_SP as SP,
    UC_ARM64_REG_X29 as FP,
    UC_ARM64_REG_X30 as LR,
    UC_ARM64_REG_X20 as X20,
    UC_ARM64_REG_X22 as X22,
    UC_ARM64_REG_X0 as X0,
    UC_ARM64_REG_X1 as X1,
    UC_ARM64_REG_X2 as X2,
)

from crossarch_emu import A64, STACK

NS = 10**9
SEEN = 100 * NS + 1
EMPTY, DELETED = 255, 128


def check(test, why):
    if not test:
        raise AssertionError(why)


def trial(img, sites):
    vm = A64(img.path)
    check(vm.data == img.data, "image changed after inspection")
    u = vm.uc
    (clock,) = (p for p, name in vm.imports.items() if name == "clock_gettime")
    owner = vm.alloc(192)
    ctrl = vm.alloc(120 * 32 + 40) + 120 * 32
    names = vm.alloc(32 * 4)
    sp = STACK + 0x10000
    allowed = (
        (sites.start, sites.enter),
        (img.now, img.now + 8),
        (img.clock, img.clock + 0xE4),
        (img.clock_plt, img.clock_plt + 16),
        (img.diff, img.diff + 0xF0),
        (img.delta, img.delta + (0x4C if img.delta == img.since else 0x50)),
    )

    def dispatch(machine, pc, *_):
        if pc in (sites.stop, sites.enter):
            machine.emu_stop()
        elif pc == clock:
            check(
                machine.reg_read(X0) == 1 and times,
                "CLOCK_MONOTONIC or extra clock call",
            )
            vm.wr(machine.reg_read(X1), pack("<qq", *divmod(times.pop(0), NS)))
            machine.reg_write(X0, 0)
            machine.reg_write(PC, machine.reg_read(LR))
        elif pc == img.free:
            check(
                machine.reg_read(LR) == sites.release + 4,
                "unexpected deallocation site",
            )
            ptr = machine.reg_read(X0)
            check(
                machine.reg_read(X1) == 3 and machine.reg_read(X2) == 1,
                "room name layout",
            )
            events.append(("free", ptr - names, vm.rd(ptr, 3)))
            machine.reg_write(PC, machine.reg_read(LR))
        else:
            check(
                any(lo <= pc < hi for lo, hi in allowed),
                f"outside time fragment {pc:#x}",
            )
            if pc in (sites.cutoff, sites.due_delta + 4):
                events.append(
                    (
                        "age" if pc == sites.cutoff else "broadcast",
                        machine.reg_read(X0),
                        machine.reg_read(X1) & 0xFFFFFFFF,
                    )
                )

    h = u.hook_add(UC_HOOK_CODE, dispatch)

    def run(rooms, due=None, no_name=()):
        nonlocal times, events
        vm.wr(owner, bytes(192))
        vm.wq(owner, 1 << 63 if due is None else 0)
        vm.wr(owner + 0x48, pack("<QI", *divmod(SEEN, NS)))
        vm.wr(owner + 0x78, pack("<4Q", ctrl, 31, 28 - len(rooms), len(rooms)))
        control = bytearray([EMPTY] * 32)
        for index in rooms:
            control[index] = index + 1
            row = ctrl - 120 * (index + 1)
            vm.wr(row, bytes(120))
            ptr = names + index * 4
            vm.wr(ptr, f"R{index:02}".encode())
            name = (0, 1, 0) if index in no_name else (3, ptr, 3)
            vm.wr(row + 32, pack("<3Q", *name))
            vm.wr(row + 104, pack("<QI", *divmod(SEEN, NS)))
        vm.wr(ctrl, control + control[:8])
        vm.wq(sp + 0x18, owner)
        u.reg_write({20: X20, 22: X22}[sites.receiver], owner)
        u.reg_write(FP, sp + 0x1000)
        u.reg_write(SP, sp)
        events = []
        times = [SEEN + age for age in rooms.values()]
        if due is not None:
            times.append(SEEN + due)
        u.emu_start(sites.start, 0, count=20000)
        expected = []
        length = len(rooms)
        growth = 28 - length
        for index, age in rooms.items():
            expected.append(("age", *divmod(max(age, 0), NS)))
            if age < 10 * NS:
                continue
            length -= 1
            # A full eight-wide window spanning this bucket needs a tombstone.
            full = any(
                all(control[(index - shift + j) % 32] != EMPTY for j in range(8))
                for shift in range(8)
            )
            control[index] = DELETED if full else EMPTY
            growth += not full
            if index not in no_name:
                expected.append(("free", 4 * index, f"R{index:02}".encode()))
        if due is not None:
            expected.append(("broadcast", *divmod(max(due, 0), NS)))
        check(
            not times and events == expected,
            ("clock, subtraction, release", times, events, expected),
        )
        gate = sites.enter if due is not None and due > NS else sites.stop
        check(u.reg_read(PC) == gate, ("broadcast threshold", due, hex(u.reg_read(PC))))
        header = unpack("<4Q", vm.rd(owner + 0x78, 32))
        check(header == (ctrl, 31, growth, length), ("map header", header))
        recorded = vm.rd(ctrl, 40)
        check(recorded == control + control[:8], ("control or mirror", recorded.hex()))
        return events, header[2], header[3], recorded, u.reg_read(PC) == sites.enter

    times, events = [], []
    try:
        sparse = dict(
            zip(
                (0, 1, 3, 7, 17, 19, 31),
                (-NS, -1, 0, 1, 10 * NS - 1, 10 * NS, 10 * NS + 1),
                strict=True,
            )
        )
        dense = {i: 10 * NS - (i < 8) for i in range(28)}
        trace = [
            run({}),
            run(sparse),
            run(dense),
            run({1: 10 * NS, 27: 10 * NS}, no_name=(1,)),
        ]
        for delta in (-NS, -1, 0, NS - 1, NS, NS + 1, 2 * NS):
            trace.append(run({}, delta))
        trace.append(run({31: NS - 1}, NS + 1))
        totals = [
            sum(e[0] == tag for events, *_ in trace for e in events)
            for tag in ("age", "free", "broadcast")
        ]
        check(
            totals == [38, 23, 8]
            and trace[2][2] == 8
            and trace[2][3][:32].count(DELETED) == 20,
            "incomplete guest coverage",
        )
        print(
            f"Guest {len(trace)} cases, room clocks/free/broadcast clocks {totals}, "
            "dense 8 kept/20 deleted"
        )
        return trace
    finally:
        u.hook_del(h)
