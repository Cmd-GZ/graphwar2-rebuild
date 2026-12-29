#!/usr/bin/env python3
"""Observe the same Tick advancing, publishing a turn, then checking expiration.

Use room_cycle_oracle's offline 22-manager client with the server-role flag.
Player 70 (soldier 71) has no position. This schedules an actual end trigger
for the next tick. Guest code then selects soldier 74 with a valid position.
The last three inputs deliberately separate the Tick event from the clock
field, without claiming normal consumers can inject such a discrepancy.
"""

import argparse
import gc
import json
from collections import Counter
from pathlib import Path

from linux_oracle import _require as check
from player_machine import DI, IP, SI, player_elf_machines
from turn_lifetime_oracle import turn_room
from result_lifetime_oracle import Original, ids, phase, triggers, words
from turn_deadline_sites import deadline_entry
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

if not __debug__:
    raise SystemExit("turn_deadline_frame requires assertions")
TICKS = (1800, 3600, 7200, 10800, 18000, None)
MODES = ("Timer30s", "Timer1m", "Timer2m", "Timer3m", "Timer5m", "TimerInf")
WRAP = 1 << 32
HIGH = 1 << 63
STALE = 0xCAFE


def cases():
    for mode, d in enumerate(TICKS[:-1]):
        for now in (121, WRAP - 1 - d, WRAP - d, WRAP + 1 - d, WRAP - 1):
            yield mode, now, now
    for now in (121, WRAP - 1800, WRAP - 1):
        yield 5, now, now
    for due in (120, 121, 122):
        yield 0, 121, WRAP - 1800 + due


class Trace:
    def __init__(self, m):
        self.m = m
        self.rows = []
        self.active = False
        self.start_count = 0
        self.turn = m.managers[13]
        self.arc = m.rq(self.turn + 24)
        self.mode = m.managers[15]
        fields = {
            m.tick + 64: "clock",
            self.mode + 24: "mode",
            self.turn - 8: "turn.br",
            self.turn - 24: "turn.rc",
            self.arc + 16: "lock",
            self.arc + 56: "timer",
            self.arc + 60: "end",
            m.gsm + 288: "state",
            m.gsm + 88: "pending",
            m.queue + 16: "q",
            m.gsm + 284: "server",
            m.gsm + 192: "back",
            self.mode - 24: "mode.rc",
            m.tick - 24: "clock.rc",
            self.mode - 8: "mode.br",
            m.tick - 8: "clock.br",
        }
        for addr, name in fields.items():
            access = UC_HOOK_MEM_WRITE
            if name in ("clock", "mode", "timer", "end", "server", "state", "back"):
                access |= UC_HOOK_MEM_READ
            m.uc.hook_add(access, self.mem, name, begin=addr, end=addr)
        self.reference = isinstance(m, Original)
        for pc, suffix in [
            (0x463DA0, "TurnManager>::next_turn"),
            (0x4780C0, "GameStateManager>::set_state"),
            (0x3D3530, "EventQueue>::add_event"),
            (0x470EB0, "GameStateManager>::fire_functions"),
            (0x462EC0, "TurnManager>::get_end_of_turn_tick"),
        ]:
            if self.reference:
                p = pc
            elif suffix == "TurnManager>::get_end_of_turn_tick":
                p = deadline_entry(m)
            else:
                p = m.pick("::Graphwar" + suffix)
            m.uc.hook_add(UC_HOOK_CODE, self.code, suffix.split("::")[-1], begin=p, end=p)
        self.detour = None
        if not self.reference:
            old = [
                addr
                for addr, name in m.symbols
                if name.endswith("::GraphwarTurnManager>::server_deadline")
            ]
            fn = old[0] if old else m.pick("::GraphwarGameStateManager>::handle_tick")
            self.detour = (fn, min(address for address, _ in m.symbols if address > fn))
        m.uc.ctl_flush_tb()

    def mem(self, u, access, p, n, val, name):
        if not self.active:
            return
        if access == UC_MEM_READ:
            val = int.from_bytes(self.m.rd(p, n), "little")
            name += "?"
        self.rows.append((u.reg_read(IP), name, n, val))
        if name == "back?":
            self.active = False

    def code(self, u, pc, size, fn):
        m = self.m
        if fn == "next_turn":
            check(
                u.reg_read(DI) == self.turn
                and m.rq(self.turn - 8) == 2 * HIGH - 1
                and m.rq(self.turn - 24) == 2,
                "turn ownership",
            )
            self.start_count += 1
            self.active = True
        if not self.active:
            return
        value = 0
        if fn == "add_event":
            addr = u.reg_read(SI)
            tag = m.rq(addr) - HIGH
            check(
                u.reg_read(DI) == m.queue + 24 and m.rq(m.queue + 16) == 2 * HIGH - 1,
                "enqueue without exclusive borrow",
            )
            value = (tag, m.rd(addr + 8, 1)[0] if tag == 30 else 0)
        if fn == "set_state":
            value = u.reg_read(SI) & 255
        if fn == "get_end_of_turn_tick":
            check(u.reg_read(DI) == self.turn and m.rq(self.turn - 8) == 1, "getter receiver")
        self.rows.append((pc, fn, 0, value))
        if fn == "fire_functions":
            check(
                u.reg_read(DI) == m.gsm and ids(m, 72) == [74], "new pending roster before timeout"
            )
            self.active = False


def run(path, case, previous, verbose):
    mode, now, clock = case
    finite = mode != 5
    due = (clock + TICKS[mode]) % WRAP if finite else 0
    expired = finite and now >= due
    if path is None:
        m = Original(77, 0, True)
    else:
        m = turn_room(path, 77)
        m.setup(False, True)
    m.step(48, words(mode))
    m.step(49, words(STALE, 0))
    m.wr(m.tick + 64, words(now - 1))
    m.client_request(11, 34, m.string("0") + words(70))
    m.client_request(11, 32, words(70))
    check(
        phase(m) == 5 and triggers(m) == [(now, 1)] and ids(m, 72) == [], "missing active trigger"
    )
    watch = Trace(m)
    check(m.rd(watch.arc + 56, 8) == words(1, STALE), "initial timer")
    m.step(0, words(now), tick=clock)
    check(watch.start_count == 1 and not watch.active, "did not finish expiry check")
    check(m.rd(watch.arc + 56, 8) == words(int(finite), due if finite else STALE), "timer fields")
    check(phase(m) == (4 if expired else 2) and not triggers(m), "phase after trigger")
    check(ids(m, 72) == ([] if expired else [74]), "pending after trigger")
    check(
        m.rq(watch.turn - 24) == 1 and m.rq(watch.turn - 8) == 0 and m.u32(watch.arc + 16) == 0,
        "leaked turn borrow",
    )
    expected = [
        ("next_turn", 0, 0),
        ("lock", 4, 1),
        ("q", 8, -1),
        ("add_event", 0, (43, 0)),
        ("q", 8, 0),
        ("lock", 4, 0),
        ("clock.rc", 8, 2),
        ("clock?", 4, clock),
        ("mode.rc", 8, 2),
        ("mode?", 1, mode),
        ("lock", 4, 1),
        ("timer", 4, int(finite)),
    ]
    if finite:
        expected.append(("end", 4, due))
    expected += [("q", 8, -1), ("timer?", 1, int(finite))]
    if finite:
        expected.append(("end?", 4, due))
    expected += [
        ("add_event", 0, (49, 0)),
        ("q", 8, 0),
        ("lock", 4, 0),
        ("mode.rc", 8, 1),
        ("clock.rc", 8, 1),
        ("turn.br", 8, 0),
        ("set_state", 0, 2),
        ("state", 1, 2),
        ("q", 8, -1),
        ("add_event", 0, (30, 2)),
        ("q", 8, 0),
        ("turn.rc", 8, 3),
        ("turn.br", 8, 1),
        ("lock", 4, 1),
        ("lock", 4, 0),
        ("pending", 8, 1),
        ("turn.br", 8, 0),
        ("turn.rc", 8, 2),
        ("turn.rc", 8, 1),
        ("state?", 1, 2),
        ("turn.rc", 8, 2),
        ("turn.br", 8, 1),
    ]
    if previous:
        span = watch.detour
        [pc] = [p for p, name, size, _ in watch.rows if name == "timer?" and size == 4]
        check(span[0] <= pc < span[1], ("previous sample site", hex(pc), span))
    else:
        expected.append(("get_end_of_turn_tick", 0, 0))
    expected += [("lock", 4, 1), ("timer?", 4, int(finite))]
    if finite or not previous:
        expected.append(("end?", 4, due if finite else STALE))
    expected += [("lock", 4, 0), ("turn.br", 8, 0)]
    if expired:
        expected += [("server?", 1, 1), ("fire_functions", 0, 0)]
    else:
        expected.append(("turn.rc", 8, 1))
        if previous:
            expected.append(("server?", 1, 1))
        expected.append(("back?", 4, 0))
    actual = [row[1:] for row in watch.rows]
    if verbose:
        print(case, *[(hex(pc), *rest) for pc, *rest in watch.rows], sep="\n")
    check(expected == actual, (case, "clock to trigger access order", actual, expected))
    if watch.reference:
        sites = [
            pc
            for pc, name, n, v in watch.rows
            if name in ("clock?", "mode?", "timer?", "end?", "state?", "server?", "back?")
        ]
        check(
            sites
            == [0x464468, 0x464496, 0x46454C]
            + ([0x464557] if finite else [])
            + [0x470989, 0x462EFE, 0x462F02, 0x4709E0 if expired else 0x4709FB],
            ("reference reads", sites),
        )
    batch = m.history[-1]
    parsed = [json.loads(e) for e in batch]
    check(
        parsed[:5]
        == [
            {"Tick": {"current_tick": now}},
            {"TurnCountInfo": {"turn_count": 1}},
            {"TurnInfo": {"player_id": 73, "soldier_id": 74}},
            {"EndOfTurnInfo": {"end_of_turn_tick": due, "time_mode": MODES[mode]}},
            {"GameStateInfo": {"game_state": "WaitingForFunctions"}},
        ],
        ("turn publication", case, parsed[:5]),
    )
    if expired:
        check(
            [next(iter(r)) for r in parsed[5:]]
            == [
                "GameStateInfo",
                "FunctionFire",
                "FunctionInfo",
                "FunctionPoints",
                "GameStateInfo",
                "FunctionsCalculated",
            ],
            "timeout order",
        )
        check(
            parsed[5:7]
            == [
                {"GameStateInfo": {"game_state": "CalculatingResults"}},
                {"FunctionFire": {"soldier_id": 74}},
            ]
            and parsed[9] == {"GameStateInfo": {"game_state": "SynchronizingResults"}},
            "timeout payload",
        )
    else:
        check(len(parsed) == 5, "unexpected expiry")
    return batch


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--verbose", action="store_true")
    opts = parser.parse_args()
    paths = opts.player + opts.previous
    check(set(player_elf_machines(paths).values()) == {62}, "expected distinct x86-64 player(s)")
    rows = list(cases())
    check(len(set(rows)) == len(rows) == 31, "case count")
    baseline = []
    for path in [None, *paths]:
        counts = Counter()
        for i, case in enumerate(rows):
            gc.collect()
            batch = run(path, case, path in opts.previous, opts.verbose)
            if path is None:
                baseline.append(batch)
            else:
                check(batch == baseline[i], ("serialized frame", path, case))
            counts.update(
                cases=1,
                events=len(batch),
                immediate=int(len(batch) == 11),
                split=int(case[1] != case[2]),
            )
        check(counts == dict(cases=31, events=257, immediate=17, split=3), counts)
        print(path or "original", dict(counts))


if __name__ == "__main__":
    main()
