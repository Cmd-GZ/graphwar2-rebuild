#!/usr/bin/env python3
"""Check per-candidate life borrows in both native Linux turn managers.

Replay the 20 roster fixtures through 22-module client registries. The
end-of-turn caller is tested separately by result_lifetime_oracle.
"""

import argparse
from collections import Counter
import gc
import json
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI

from linux_oracle import _require, LinuxOracle, ROOT
from player_client_machine import PlayerRoom
from player_machine import player_elf_machines
from result_lifetime_oracle import Original, Monitor, words, vec, play
from state_callbacks_oracle import Probe as Client


def turn_room(path, seed):
    # The recorder also inspects turn rosters. Import only when building a
    # fully registered peer so that pure roster helpers stay independent.
    from room_recorder_pair import RecorderSymbols

    class Client(RecorderSymbols, PlayerRoom):
        pass

    return Client(path, seed)


class EmptyClient(Original):
    """Keep the seeded TLS and serializer, start before adding either player."""

    def __init__(self, seed):
        self.history = []
        Client.__init__(self, seed)


class Watch(Monitor):
    def __init__(self, m):
        self.timeline = []
        super().__init__(m)
        life = m.managers[11] - 8
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.lifechange, begin=life, end=life)
        self.checks = []
        pc = fn(m, 0x454950, "LifeManager", "get_alive")
        m.uc.hook_add(UC_HOOK_CODE, self.alive, begin=pc, end=pc)
        m.uc.ctl_flush_tb()

    def alive(self, u, p, n, _):
        if not self.scope:
            return
        _require(
            u.reg_read(DI) == self.m.managers[11] and self.m.rq(self.m.managers[11] - 8) == 1,
            "missing life borrow",
        )
        self.checks.append(u.reg_read(SI) & 0xFFFFFFFF)

    def lifechange(self, u, access, p, n, v, _):
        _require(n == 8 and v in (0, 1), ("life borrow", v))
        if self.scope:
            self.timeline.append(("life", v))

    def arcwrite(self, u, access, p, n, v, _):
        super().arcwrite(u, access, p, n, v, _)
        if not self.scope:
            return
        for name in "RL":
            if p == self.tables[name] + 16 and v != self.m.u32(p):
                self.timeline.append((name, v))

    def enqueue(self, u, pc, size, _):
        super().enqueue(u, pc, size, _)
        tag = self.queue[-1]
        if self.scope and tag in (43, 49):
            args = struct.unpack("<II", self.m.rd(u.reg_read(SI) + 8, 8))
            self.timeline.append(
                (tag, args[0], args[1] & (255 if tag == 49 else 0xFFFFFFFF), self.borrowed())
            )


def fn(m, lnx, cls, method):
    return lnx if isinstance(m, Original) else m.pick("::Graphwar" + cls + ">::" + method)


def ids(m, p):
    cap, ptr, n = vec(m, p)
    _require(n <= cap and n < 128, "roster length")
    return list(struct.unpack("<" + "I" * n, m.rd(ptr, n * 4))) if n else []


def read_roster(m, t):
    entries = [[m.u32(b), ids(m, b + 8), m.rq(b + 32)] for b in LinuxOracle.buckets(m, t + 64, 40)]
    _require(len(entries) == m.rq(t + 88), "missing turn bucket")
    return dict(order=ids(m, t + 24), current=m.rq(t + 48), entries=entries)


def expected_borrows(mode, step):
    if mode == 1:
        return len(step["checks"])
    # Sequential mode looks through the order, including removed players.
    n = len(step["before"]["order"])
    if not n:
        return 0
    return (step["after"]["current"] - step["before"]["current"]) % n or n


def check_sequence(seq, mode, step):
    borrows = seq.count(("life", 1))
    _require(borrows == seq.count(("life", 0)) == expected_borrows(mode, step), ("life count", seq))
    _require([v for key, v, *_ in seq if key == "R"] == [1, 0, 1, 0], ("turn locks", seq))
    _require(
        [v for key, v, *_ in seq if key == "L"] == [1, 0] * len(step["checks"]), ("life locks", seq)
    )
    for event in seq:
        if event[0] in (43, 49):
            expected = ((11, 1),) if event[0] == 43 and event[2] else ()
            _require(event[3] == expected, ("borrow at enqueue", event))


def run(m, row):
    t = m.managers[13]
    arc = m.rq(t + 24)
    key = struct.unpack("<QQ", m.rd(arc + 96, 16))
    _require(key == (12345, 45678), ("expected original fixture key", key))
    for pid, sid in row["roster"]:
        m.invoke(fn(m, 0x4638F0, "TurnManager", "set_turn"), t, pid, sid)
    m.invoke(fn(m, 0x462D20, "TurnManager", "set_turn_mode"), t, row["mode"])
    m.step()
    for sid in row["alive"] + row["dead"]:
        m.invoke(
            fn(m, 0x454B40, "LifeManager", "set_alive"),
            m.managers[11],
            sid,
            int(sid in row["alive"]),
            0,
            0,
        )
    m.step()
    for removed in row["removed"]:
        m.step(14, words(removed))
    a = Watch(m)
    seq = []
    out = m.alloc(24)
    has_setter = isinstance(m, Original) or any(
        name.endswith(("::GraphwarModeManager>::set_time_mode", "::GraphwarModeManager::set_time_mode")) for _, name in m.symbols
    )
    for j, step in enumerate(row["steps"]):
        m.wr(m.tick + 64, words(step["tick"]))
        if has_setter:
            m.invoke(fn(m, 0x518530, "ModeManager", "set_time_mode"), m.managers[15], step["time"])
            m.step()
        else:
            # Inlined players still dispatch TimeModeInfo through the real manager.
            m.step(48, words(step["time"]))
        _require(m.rd(m.managers[15] + 24, 1) == bytes([step["time"]]), "time mode")
        i = len(a.timeline)
        a.checks = []
        before = read_roster(m, arc)
        _require(before == step["before"], ("before", j, before, step["before"]))
        a.scope = "rotation"
        changes = len(a.changes)
        m.invoke(fn(m, 0x463DA0, "TurnManager", "next_turn"), t)
        a.scope = None
        m.step()
        _require(not a.live() and not a.borrowed() and not a.queue, "turn leaked")
        _require(
            a.changes[changes:] == [(11, 1), (11, -1), (1, 1), (15, 1), (15, -1), (1, -1)],
            ("manager refs", a.changes[changes:]),
        )
        seq.append(a.timeline[i:])
        if isinstance(m, Original):
            check_sequence(seq[-1], row["mode"], step)
        after = read_roster(m, arc)
        events = [list(x[:3]) for x in seq[-1] if x[0] in (43, 49)]
        _require(a.checks == step["checks"], ("checks", a.checks, step["checks"]))
        _require(after == step["after"], ("after", j, after, step["after"]))
        _require(events == step["events"], ("events", events, step["events"]))
        _require([m.u32(arc + 56), m.u32(arc + 60)] == step["timer"], "timer")
        current = []
        for va, name in ((0x463340, "players"), (0x463460, "soldiers")):
            m.invoke(fn(m, va, "TurnManager", "get_current_turn_" + name), out, t)
            current.append(ids(m, out))
        _require(current == step["current"], ("current", current, step["current"]))
    return dict(changes=a.changes, events=a.events, seq=seq, locks=a.locks, history=m.history)


def short_borrows(seq):
    # Before the fix, both modes reacquired the borrow once per life
    # lookup and returned it as soon as the inner mutex was released.
    old = []
    for entry in seq:
        if entry[0] == "life":
            continue
        if entry == ("L", 1):
            old.append(("life", 1))
        old.append((*entry[:3], ()) if entry[0] == 43 else entry)
        if entry == ("L", 0):
            old.append(("life", 0))
    return old


def compare(actual, expected, previous):
    if previous:
        expected = dict(expected)
        expected["seq"] = [short_borrows(s) for s in expected["seq"]]
        expected["events"] = [
            (code, target, lock, live, () if code == 43 else refs)
            for code, target, lock, live, refs in expected["events"]
        ]
    for field, v in expected.items():
        _require(actual[field] == v, ("turn mismatch", field))


def check_old_caller(path):
    # Repeat the wall case through the timer, not a direct next_turn call.
    expected = play(Original(77, True, False), "wall")
    room = PlayerRoom(path, 77)
    room.setup(True, False)
    previous = play(room, "wall")
    for k, v in expected.items():
        if k not in ("end_changes", "end_events"):
            _require(previous[k] == v, ("old caller", k))
    _require(previous["end_changes"] != expected["end_changes"], "old caller count order")
    _require(
        [x for x in previous["end_events"] if x[0] in (43, 49, 30)]
        == [
            (43, None, "R", (11, 13), ((13, 1),)),
            (43, None, "R", (11, 13), ((13, 1),)),
            (49, None, "R", (1, 13, 15), ((13, 1),)),
            (30, 2, "", (), ()),
        ],
        "old caller scopes",
    )
    print("old end trigger detected at both TurnInfo events, the timer and the state transition")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check all cases (default)")
    parser.add_argument(
        "--player", type=Path, action="append", default=[], help="Unstripped Linux player library"
    )
    parser.add_argument("--previous", type=Path, help="Pre-fix player from 9f3b0a3c")
    args = parser.parse_args()
    if args.previous and not args.player:
        parser.error("--previous requires --player")
    if not __debug__:
        parser.error("run without -O")
    previous = [args.previous] if args.previous else []
    if args.player or previous:
        _require(
            set(player_elf_machines(args.player, previous).values()) == {62},
            "Linux x86-64 required",
        )
    subjects = [(p, False) for p in args.player] + [(p, True) for p in previous]
    # 64 hash seeds are consumed before the roster table in the full client.
    seed = 12281
    rows = map(json.loads, (ROOT / "fixtures/turn_manager_truth.jsonl").read_text().splitlines())
    counts = Counter()
    old = Counter()
    seen = set()
    for row in rows:
        if "steps" not in row:
            continue
        label = (row["mode"], row["case"])
        _require(label not in seen and len(row["steps"]) == 6, label)
        seen.add(label)
        ref = run(EmptyClient(seed), row)
        gc.collect()
        for seq in ref["seq"]:
            counts["turns"] += 1
            counts["checks"] += seq.count(("L", 1))
            counts["borrows"] += seq.count(("life", 1))
            for entry in seq:
                if entry[0] == 43:
                    counts["active" if entry[2] else "eliminated"] += 1
                elif entry[0] == 49:
                    counts["timer"] += 1
        for path, previous in subjects:
            actual = run(turn_room(path, seed), row)
            if previous:
                old["events"] += actual["events"] != ref["events"]
                old["seq"] += actual["seq"] != ref["seq"]
            try:
                compare(actual, ref, previous)
            except AssertionError as exc:
                raise AssertionError((label, str(path), str(exc))) from exc
            gc.collect()
    _require(
        len(seen) == 20
        and counts
        == {"turns": 120, "timer": 120, "checks": 310, "borrows": 266, "active": 132, "eliminated": 24},
        ("turn coverage", counts),
    )
    print("20 rosters", dict(counts), len(args.player), "current players")
    if args.previous:
        _require(old == {"events": 14, "seq": 16}, ("old cases", old))
        print("old player differing borrows in 16/20 cases, including 14/20 at enqueue")
        check_old_caller(args.previous)


if __name__ == "__main__":
    main()
