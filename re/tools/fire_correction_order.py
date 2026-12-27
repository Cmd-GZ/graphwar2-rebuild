"""Trace an emulated Linux room from the turn lookup to the call to the solver.

All runs use the real 22 managers. Stop before calculating any trajectories.
The borrowed text passed to the correction function and the write must point
at the second allocation for nonempty strings, except in a pre-fix image.
"""

import argparse
from collections import Counter
from dataclasses import dataclass
import gc
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

from crossarch_emu import STACK, STACK_SZ
from linux_oracle import _require as check
from player_client_machine import PlayerRoom
from player_machine import DI, SI, DX, CX, R8, R9, IP, AX, rustc_196
from result_lifetime_oracle import Original, vec
from result_scope_oracle import FIRE, HIGH, words


@dataclass(frozen=True)
class Case:
    name: str
    seed: int = 77
    ode: bool = False
    missing: bool = False
    team: bool = True
    text: str | None = "x+2"
    radius: float = 0.40625
    idle: bool = False

    def pos(self, sid):
        return struct.pack(
            "<ddd",
            -4.0 if sid == 71 else 4.0,
            float(sid - 73),
            self.radius + (0.0625 if sid == 74 else 0.0),
        )

    def active(self):
        if self.idle:
            return ()
        return (71,) if self.missing else (71, 74) if self.seed == 5 else (74, 71)

    def writes(self, sid):
        return self.ode or (not self.missing and (self.team or sid == 74))


CASES = (
    Case("normal"),
    Case("radius", radius=0.875),
    Case("reverse", 5),
    Case("ode", 5, ode=True),
    Case("no_pos", missing=True),
    Case("ode_no_pos", ode=True, missing=True),
    Case("no_team", team=False),
    Case("ode_no_team", ode=True, team=False),
    Case("no_text", text=None),
    Case("ode_no_text", ode=True, text=None),
    Case("empty", text=""),
    Case("incomplete", text="x/"),
    Case("no_turn", idle=True),
)


def prepare(path, case):
    if path:
        m = PlayerRoom(path, case.seed)
        m.setup(False, case.missing)
    else:
        m = Original(case.seed, False, case.missing)
    if case.ode:
        m.step(46, words(1))
    for sid in case.active():
        if not case.missing:
            m.step(26, case.pos(sid) + words(sid))
    if not case.team:
        m.step(25, words(71))
    if case.text is not None:
        m.client_request(11, 34, m.string(case.text) + words(70))
    if not case.missing:
        m.client_request(12, 34, m.string("x*2") + words(73))
    if case.idle:
        reset = m.pick("::GraphwarTurnManager>::set_turn") if path else 0x4638F0
        for pid in (70, 73):
            m.invoke(reset, m.managers[13], pid, 0)
        m.step()
    check(m.rq(m.gsm - 8) == 0 and m.rd(m.gsm + 288, 1) == b"\x02")
    m.wr(m.gsm - 8, struct.pack("<q", -1))
    return m


def addresses(m):
    if isinstance(m, Original):
        check(
            [m.rq(p) for p in (0x9BA8F0, 0x9BA5A0, 0x9BACE8, 0x9BACF0, 0x9BACB0)]
            == [0x91E260, 0x528070, 0x3C5C50, 0x3C5F70, 0x3C2BC0]
        )
        return dict(
            fire=FIRE,
            turn=0x463460,
            position=0x3C62B0,
            team=0x3C2120,
            read=0x4565F0,
            clone=0x91E260,
            write=0x455E30,
            correct=0x3C5C50,
            offset=0x3C5F70,
            free=0x528070,
            solve=0x3C2BC0,
        )
    return dict(
        fire=m.pick("::GraphwarGameStateManager>::fire_functions"),
        turn=m.pick("::GraphwarTurnManager>::get_current_turn_soldiers"),
        position=m.pick("::GraphwarPlanePosManager>::get_position"),
        team=m.pick("::GraphwarTeamManager>::get_team"),
        read=m.pick("::GraphwarFunctionManager>::get_function_text"),
        clone=m.one("<alloc::string::String as core::clone::Clone>::clone"),
        write=m.pick("::GraphwarFunctionManager>::set_function"),
        correct=m.pick("::GraphwarShotCalculator>::calculate_corrected_function"),
        offset=m.pick("::GraphwarShotCalculator>::calculate_function_offset_str"),
        free=m.one("__rustc::__rust_dealloc"),
        solve=m.pick("::GraphwarShotCalculator>::calculate_shot_results"),
    )


def calls(m, addrs):
    start = addrs["fire"]
    end = (
        0x472470
        if isinstance(m, Original)
        else min(a for a, _ in m.symbols if a > start)
    )
    names = {v: k for k, v in addrs.items()}
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    for pc, n, op, arg in cs.disasm_lite(m.rd(start, end - start), start):
        if op != "call":
            continue
        target = None
        if arg.startswith("0x"):
            target = int(arg, 16)
        elif arg.startswith("qword ptr [rip + 0x"):
            target = m.rq(pc + n + int(arg.split("+")[-1].rstrip("]"), 16))
        if target in names:
            yield pc, n, names[target]


class Solving(Exception):
    pass


def expected(c, prev):
    order = [("borrow", 13, 1), ("turn", c.active())]
    for sid in c.active():
        text = c.text if sid == 71 else "x*2"
        order.extend(
            [
                ("borrow", 6, 1),
                ("position", sid),
                ("borrow", 10, 1),
                ("team", sid),
                ("borrow", 10, 0),
                ("borrow", 8, 1),
                ("read", sid, text),
            ]
        )
        if not prev:
            order.append(("clone", sid))
            if text:
                order.append(("drop", "source"))
        order.extend([("borrow", 8, 0), ("borrow", 15, 1)])
        if c.writes(sid):
            if not c.ode:
                order.extend([("correct", sid), ("offset", sid)])
            order.extend([("borrow", 8, -1), ("write", sid), ("borrow", 8, 0)])
            if not c.ode:
                order.append(("drop", "corrected"))
        if text:
            order.append(("drop", "input"))
        order.extend([("borrow", 6, 0), ("borrow", 15, 0)])
    if c.active():
        order.append(("drop", "turn"))
    order.append(("borrow", 13, 0))
    for i in (12, 6, 11, 13, 8, 10):
        order.extend([("borrow", i, 1), ("borrow", i, 0)])
    order.append(("solve",))
    return order


class Trace:
    def __init__(self, m, c, previous, show):
        self.m, self.c, self.previous, self.show = m, c, previous, show
        self.none = (
            HIGH
            if isinstance(m, Original) or rustc_196(m.binary_file)
            else 2 * HIGH - 1
        )
        self.targets = addresses(m)
        self.live = {}
        self.pos_words = []
        self.arg = None
        self.read_bytes = set()
        if isinstance(m, Original):
            stack, size = STACK, STACK_SZ
        else:
            stack, size = m.STACK_BASE, m.STACK_SIZE
        m.uc.hook_add(UC_HOOK_MEM_READ, self.access, begin=stack, end=stack + size - 1)
        self.events = []
        self.outputs = []
        self.out = {}
        self.sid = None
        counts = Counter()
        for pc, n, name in calls(m, self.targets):
            counts[name] += 1
            m.uc.hook_add(UC_HOOK_CODE, self.call, name, begin=pc, end=pc)
            if name in ("read", "clone", "position", "turn", "team", "correct"):
                m.uc.hook_add(UC_HOOK_CODE, self.after, name, begin=pc + n, end=pc + n)
        for name in ("read", "position", "turn", "team", "correct", "solve"):
            check(counts[name] == 1, (name, counts))
        check(
            counts["write"] == 2
            and counts["free"] > 0
            and counts["clone"] == int(not previous),
            counts,
        )
        pc = self.targets["offset"]
        m.uc.hook_add(UC_HOOK_CODE, self.call, "offset", begin=pc, end=pc)
        for i in (6, 8, 10, 11, 12, 13, 15):
            p = m.managers[i] - 8
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.borrow, i, begin=p, end=p + 7)
        m.uc.ctl_flush_tb()

    def log(self, *row):
        self.events.append(row)
        if self.show:
            print(f"{self.m.uc.reg_read(IP):#x}", row)

    def owner(self, label, ptr, n, align=1):
        if n:
            check(ptr > 1 and ptr not in self.live, ("aliased", label, ptr, self.live))
            self.live[ptr] = (label, n, align)

    def borrow(self, u, _, addr, n, v, i):
        v = struct.unpack("<q", struct.pack("<Q", v % (1 << 64)))[0]
        check(addr == self.m.managers[i] - 8 and n == 8 and v in (-1, 0, 1))
        self.log("borrow", i, v)

    def access(self, u, _op, p, size, *_):
        if self.arg is None:
            return
        offset = p - self.arg
        if offset < 24 and offset + size > 0:
            check(0 <= offset and offset + size <= 24, ("crossing read", offset, size))
            self.read_bytes.update(range(offset, offset + size))
            if self.show:
                print(f"{u.reg_read(IP):#x} coordinate load +{offset} size {size}")

    def call(self, u, pc, size, k):
        m, c = self.m, self.c
        di, si, dx, cx, r8, r9 = [u.reg_read(r) for r in (DI, SI, DX, CX, R8, R9)]
        self.out[k] = di
        if k == "turn":
            check(si == m.managers[13] and m.rq(m.gsm + 88) == 0)
        elif k == "position":
            self.sid = dx & 0xFFFFFFFF
            check(si == m.managers[6])
            self.log(k, self.sid)
        elif k == "team":
            check(di == m.managers[10] and si & 0xFFFFFFFF == self.sid)
            self.log(k, self.sid)
        elif k == "read":
            check(si == m.managers[8] and dx & 0xFFFFFFFF == self.sid)
        elif k == "clone":
            check(vec(m, si) == self.raw)
            self.log(k, self.sid)
        elif k in ("correct", "offset"):
            check((si, dx) == self.text and bool(r8 & 255) == (self.sid == 74))
            if k == "correct":
                check(self.arg is None, "nested correction")
                self.arg = cx
                self.read_bytes.clear()
                check(m.rd(cx, 16) == c.pos(self.sid)[:16])
                # Pre-fix images only passed the first 16 bytes. The next
                # word is not part of their argument and has no fixed value.
                self.pos_words.append(m.rd(cx + 16, 8) == c.pos(self.sid)[16:])
                if not self.previous:
                    check(m.rd(cx, 24) == c.pos(self.sid), ("missing radius", self.sid))
            else:
                check(cx == self.arg)
            self.log(k, self.sid)
        elif k == "write":
            check(di == m.managers[8] and si & 0xFFFFFFFF == self.sid)
            check(
                (dx, cx) == self.text
                and (r8, r9) == (self.text if c.ode else self.adjusted)
            )
            self.outputs.append(
                (self.sid, m.rd(dx, cx) if cx else b"", m.rd(r8, r9) if r9 else b"")
            )
            self.log(k, self.sid)
        elif k == "free":
            label, n, align = self.live.pop(di)
            check((n, align) == (si, dx))
            self.log("drop", label)
        elif k == "solve":
            check(
                not self.live and m.rd(si + 56, 4) == bytes([1, int(c.ode), 1, 0]),
                self.live,
            )
            self.log(k)
            raise Solving()
        else:
            raise AssertionError(k)

    def after(self, u, pc, size, k):
        p = self.out[k]
        m, c, sid = self.m, self.c, self.sid
        if k == "turn":
            cap, ptr, n = vec(m, p)
            check(n <= cap < 32 and bool(cap) == bool(n))
            self.log(k, struct.unpack(f"<{n}I", m.rd(ptr, 4 * n)) if n else ())
            self.owner(k, ptr, 4 * cap, 4)
        elif k == "position":
            check(m.rd(p, 1) == bytes([not c.missing]))
            if not c.missing:
                check(m.rd(p + 8, 24) == c.pos(sid))
        elif k == "team":
            check(
                u.reg_read(AX) & 255
                == (2 if sid == 71 and not c.team else int(sid == 74))
            )
        elif k == "read":
            cap, ptr, n = vec(m, p)
            value = c.text if sid == 71 else "x*2"
            if value is None:
                check(cap == self.none, (cap, self.none))
                cap, ptr, n = 0, 1, 0
            else:
                check(cap == n == len(value.encode()))
                check(m.rd(ptr, n) == value.encode() if n else ptr == 1)
            self.log(k, sid, value)
            self.raw = (cap, ptr, n)
            self.text = (ptr, n)
            self.owner("input" if self.previous else "source", ptr, cap)
        elif k == "clone":
            cap, ptr, n = vec(m, p)
            check(cap == n == self.raw[2])
            check(m.rd(ptr, n) == m.rd(self.raw[1], n) if n else ptr == 1)
            self.text = (ptr, n)
            self.owner("input", ptr, cap)
        elif k == "correct":
            self.arg = None
            check(
                self.read_bytes == set(range(16)),
                ("coordinate mask", sid, self.read_bytes),
            )
            cap, ptr, n = vec(m, p)
            check(0 < n <= cap < 256)
            self.adjusted = (ptr, n)
            self.owner("corrected", ptr, cap)

    def run(self):
        try:
            self.m.invoke(self.targets["fire"], self.m.gsm)
        except Solving:
            pass
        else:
            raise AssertionError("missing solver call")
        target = expected(self.c, self.previous)
        check(self.events == target, (self.c.name, self.events, target))
        return self.outputs, self.pos_words, self.events


def trials(path, prev, show):
    result = {}
    counts = Counter()
    for case in CASES:
        m = prepare(path, case)
        outputs, pos, events = Trace(m, case, prev, show).run()
        counts.update(e[0] for e in events)
        if show:
            print(case.name, outputs, "radius match", pos)
        result[case.name] = (outputs, pos)
        del m
        gc.collect()
    check(result["normal"][0] == result["radius"][0])
    sweep = result["normal"][1] + result["radius"][1]
    check(len(sweep) == 4 and all(sweep) != prev, "radius sweep")
    print(
        path or "original", len(result), "cases", sum(counts.values()), "steps", counts
    )
    return {k: v[0] for k, v in result.items()}


def input_position(path, previous, show):
    """Enter the input controller with two radii and both function modes."""
    from input_signal_lifetime import refresh, registrations, turn

    tables = registrations()
    matches = []
    for radius in (0.5, 2.75):
        m = turn(tables, path, True, None, "")
        pc = (
            m.pick("::GraphwarShotCalculator>::calculate_function_offset_str")
            if path
            else 0x3C5F70
        )
        values = []

        def read(u, *_):
            check(u.reg_read(R8) & 255 == 1, "Team2 flag")
            values.append(bytes(u.mem_read(u.reg_read(CX), 24)))

        m.uc.hook_add(UC_HOOK_CODE, read, begin=pc, end=pc)
        m.uc.ctl_flush_tb()
        refresh(m, False, show, radius=radius)
        (value,) = values
        check(value[:16] == struct.pack("<dd", 2.0, 5.0))
        matches.append(value[16:] == struct.pack("<d", radius))
        del m
        gc.collect()
    check(all(matches) != previous, ("offset input radius", path, matches))
    print(path or "original", "input radius matches", matches)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--player", type=Path, action="append", default=[])
    if not __debug__:
        parser.error("run with assertions enabled")
    args = parser.parse_args()
    input_position(None, False, args.trace)
    truth = trials(None, False, args.trace)
    for prev, paths in ((True, args.previous), (False, args.player)):
        for path in paths:
            input_position(path, prev, args.trace)
            check(
                trials(path, prev, args.trace) == truth,
                ("changed write arguments", path),
            )


if __name__ == "__main__":
    main()
