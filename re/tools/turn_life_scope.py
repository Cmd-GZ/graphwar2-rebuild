#!/usr/bin/env python3
"""Compare the life guard, queue borrow and removal-list append during next_turn.

Two native x86-64 ABIs. The Linux and Windows sibling probes supply the three
module getters and memory services. The guest runs rotation, get_alive and
add_event. Stop busy cases at the error helper before unwinding.
"""

from argparse import ArgumentParser
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RIP as IP

import turn_announce_windows as win
import turn_rotation_lengths as elf


class Scope:
    def __init__(self, linux, path, windows):
        self.windows = windows
        self.original = path in (elf.LINUX, win.DEFAULT_DLL)
        self.rows = None
        if windows:
            b = win.Bench(win.Image(path), linux)
            m = b.m
            self.inner, self.queue = b.life_arc, b.queue
            self.args = m.ARGS[:2]
            get = m.symbol("::GraphwarLifeManager::get_alive")
            add = m.symbol("::GraphwarEventQueue::add_event")
            [grow] = [
                target
                for name, calls in b.calls.items()
                if name.endswith("::grow_one")
                for _, target in calls
            ]
            growth = [grow]
        else:
            b = elf.Bench(linux, path)
            m = b.m
            self.inner, self.queue = b.inner, b.q
            self.args = b.regs[:2]
            if path == elf.LINUX:
                get, add, busy = 0x454950, 0x3D3530, 0x9252F0
                growth = [m.rq(0x9BAF48)]
                assert growth == [0x82FE80] and m.rq(0x9BA6D0) == busy
            else:
                get = m.pick("::GraphwarLifeManager>::get_alive")
                add = m.pick("::GraphwarEventQueue>::add_event")
                busy = m.one("core::cell::panic_already_borrowed")
                growth = [
                    q for q, s in m.symbols if s.endswith("RawVec<u32>>::grow_one")
                ]
                assert growth
            m.uc.hook_add(UC_HOOK_CODE, self.busy, begin=busy, end=busy)
        self.b = b
        self.regions = {
            b.life + 16: "life",
            self.inner + 16: "inner",
            self.queue + 16: "queue",
            b.arc + 16: "turn",
            b.life: "rc",
        }
        for addr, fun in [
            (b.entry, self.enter),
            (get, self.get),
            (add, self.add),
            *[(q, self.grow) for q in growth],
        ]:
            m.uc.hook_add(UC_HOOK_CODE, fun, begin=addr, end=addr)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write)
        m.uc.ctl_flush_tb()

    def record(self, u, label, value, caller=False):
        pc = (
            (self.b.call() if self.windows else self.b.caller(u))
            if caller
            else u.reg_read(IP)
        )
        self.rows.append((label, value, hex(pc)))

    def enter(self, u, *_):
        m = self.b.m
        if self.blocked and not self.windows:
            m.wr(self.queue + 16, pack("<Q", 1))
        assert m.rq(self.queue + 16) == int(self.blocked)
        assert (
            m.rq(self.b.life + 16)
            == m.rq(self.inner + 16)
            == m.rq(self.b.arc + 16)
            == 0
        )

    def get(self, u, *_):
        self.record(u, "check", u.reg_read(self.args[1]) & win.WORD, True)

    def grow(self, u, *_):
        assert self.list_ptr is None
        self.list_ptr = u.reg_read(self.args[0])
        assert unpack("<3Q", self.b.m.rd(self.list_ptr, 24)) == (0, 4, 0)
        self.record(u, "grow", self.b.m.rq(self.b.life + 16), True)

    def add(self, u, *_):
        m = self.b.m
        self.record(
            u,
            "event",
            (win.event(m, u.reg_read(self.args[1])), m.rq(self.b.life + 16)),
            True,
        )

    def write(self, u, _, addr, size, value, __):
        label = self.regions.get(addr)
        if label:
            assert size == (
                (1 if self.windows else 4) if label in ("turn", "inner") else 8
            ), (
                label,
                size,
            )
            self.record(u, label, value & win.U64)
        elif (
            self.list_ptr is not None
            and addr == self.list_ptr + 16
            and size == 8
            and value == 1
        ):
            m = self.b.m
            cap, buf = unpack("<QQ", m.rd(self.list_ptr, 16))
            assert (
                cap >= 1 and m.rq(self.b.life + 16) == 0 and m.rq(self.b.arc + 16) == 1
            )
            self.record(u, "remove", unpack("<I", m.rd(buf, 4))[0])

    def busy(self, u, *_):
        assert self.blocked
        raise elf.Fault(
            "busy",
            hex(self.b.caller(u)),
            elf.location(self.b.m, u.reg_read(self.args[0])),
        )

    def run(self, mode, length, winner, blocked):
        b = self.b
        self.blocked, self.rows, self.list_ptr = blocked, [], None
        ids = [1010, 1020, 1030][:length]
        if self.windows:
            b.put(
                mode,
                [101],
                {101: ids},
                {i: i == winner for i in ids},
                busy="first" if blocked else None,
            )
            if blocked:
                caller, point = b.failures[-1]
        else:
            b.run("sim" if mode else "seq", length, max(length - 1, 0), (winner,))
            assert bool(b.fault) == blocked
            if blocked:
                kind, where, point = b.fault
                assert kind == "busy"
                caller = int(where, 16)
        if blocked:
            assert b.m.rq(self.queue + 16) == 1 and b.m.rq(b.arc + 16) == 1
            self.rows.append(("busy", b.m.rq(b.life + 16), hex(caller)))
            if self.original:
                assert point == (
                    (269, 46) if not mode else (287, 50) if winner else (294, 46)
                )
        return self.rows


def expected(mode, length, winner, blocked, late):
    out = [("turn", 1)]
    checks = [1010, 1020, 1030][:length]
    if not mode:
        out.append(("life", 1))
    for sid in checks:
        if mode:
            out.append(("life", 1))
        out.extend((("check", sid), ("inner", 1), ("inner", 0)))
        if winner == sid:
            break
        if mode:
            out.append(("life", 0))
    if not mode and not winner:
        out.append(("life", 0))
    append = [("grow", 0), ("remove", 101)] if mode and not winner else []
    if not late:
        out.extend(append)
    if blocked:
        assert mode or winner
        return out + [("busy", int(bool(winner)))]
    if mode or winner:
        out.extend(
            (
                ("queue", win.U64),
                ("event", ((43, 101, winner), int(bool(winner)))),
                ("queue", 0),
            )
        )
    if late:
        out.extend(append)
    if winner:
        out.append(("life", 0))
    return out + [
        ("turn", 0),
        ("rc", 8),
        ("turn", 1),
        ("queue", win.U64),
        ("event", ((49, 3600, 1), 0)),
        ("queue", 0),
        ("turn", 0),
    ]


def verify(rows, required):
    got = [(k, v) for k, v, _ in rows]
    if got != required:
        raise ValueError(("guard timeline", rows, required))


def negative(rows, required):
    # Preserve row count and all payloads. Every adjacent edge has to matter.
    for i in range(1, len(rows)):
        changed = rows.copy()
        changed[i - 1], changed[i] = changed[i], changed[i - 1]
        try:
            verify(changed, required)
        except ValueError:
            continue
        raise AssertionError(("accepted changed order", i, rows))
    return len(rows) - 1


def run(scope, late, check_negative, verbose):
    count = blocked = controls = 0
    for mode in (0, 1):
        for length in range(4):
            for winner in [0, 1010, 1020, 1030][: length + 1]:
                for busy in (False, True):
                    if busy and not mode and not winner:
                        continue
                    rows = scope.run(mode, length, winner, busy)
                    required = expected(mode, length, winner, busy, late)
                    verify(rows, required)
                    if check_negative:
                        controls += negative(rows, required)
                    if verbose and length == 3 and winner in (0, 1030):
                        print("trace", mode, length, winner, busy, rows)
                    count += 1
                    blocked += busy
    assert (count, blocked) == (36, 16)
    print(
        "normal",
        count - blocked,
        "busy",
        blocked,
        "negatives",
        controls,
        "late_append",
        late,
        flush=True,
    )


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--negative", action="store_true")
    p.add_argument("--trace", action="store_true")
    for role in ("linux", "windows"):
        p.add_argument("--" + role, action="append", type=Path, default=[])
        p.add_argument(
            "--" + role + "-late",
            action="append",
            type=Path,
            default=[],
            help="expect remove-list append after queue release",
        )
    args = p.parse_args()
    if not __debug__:
        p.error("assertions disabled")
    assert all(
        a == 62 for a in elf.player_elf_machines(args.linux, args.linux_late).values()
    )
    linux = win.LinuxOracle()
    paths = [(elf.LINUX, False, False), (win.DEFAULT_DLL, True, False)]
    for windows, group, late in [
        (False, args.linux, args.linux_late),
        (True, args.windows, args.windows_late),
    ]:
        paths.extend((q.resolve(strict=True), windows, False) for q in group)
        paths.extend((q.resolve(strict=True), windows, True) for q in late)
    seen = set()
    for q, windows, late in paths:
        digest = sha256(q.read_bytes()).hexdigest()
        assert digest not in seen, ("duplicate", q.name)
        seen.add(digest)
        scope = Scope(linux, q, windows)
        print("image", q.name, digest, hex(scope.b.entry), flush=True)
        run(scope, late, args.negative, args.trace)
        assert digest == sha256(q.read_bytes()).hexdigest()
        del scope
        gc.collect()
    print("PASS images", len(paths))


if __name__ == "__main__":
    main()
