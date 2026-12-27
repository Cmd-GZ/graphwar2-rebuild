#!/usr/bin/env python3
"""Check the Linux 2.0.60 server roster through simultaneous shots and rematches.

Supply local in-memory frames and selected ticks, not real network traffic. Keep
the original level generator, owner table, turn callbacks and shot solver live.
"""

import argparse
from collections import defaultdict, Counter
from hashlib import sha256

from unicorn import UC_HOOK_CODE
from linux_oracle import REF_DIR, SHA256, emu
from node_query_sites import edges
from player_machine import SI, SP, DX, CX
from room_cycle_oracle import RoomSnapshot
from turn_lifetime_oracle import read_roster, ids
import ring_room_opening as room
from server_connection_oracle import V4, V6, frame
from turn_opening_order import pending, HELLO, JOIN, START, MODE
from v2_task_d12_calls import LinuxElf

if not __debug__:
    raise SystemExit("Run without -O or -OO")

FIRE = {0x47552C: "submit", 0x476DD2: "remove", 0x4709EC: "timeout"}
ACK = frame("FunctionsCalculated")


def sites(path):
    elf = LinuxElf(path)
    text = elf.secs[".text"]
    base = text["addr"]
    targets = {
        0x3C2530: {0x3C30C1, 0x3E2D35},
        0x4638F0: {0x3E3170},
        0x3C2BC0: {0x471825, 0x51A9A1},
        0x4433A0: {0x470157},
        0x470EB0: set(FIRE),
        0x463DA0: {0x470266, 0x475DB5},
        0x4628D0: {0x3C2C2D, 0x4634AB},
    }
    result = defaultdict(set)
    for e in edges(elf.rd(base, text["size"]), base, elf.fde_lo, set(targets), elf.rel):
        result[e.target].add(e.site)
    assert result == targets, result
    assert [elf.rel[a] for a in (0x9BAC98, 0x9BACB0, 0x9BACB8)] == [
        0x3C2530,
        0x3C2BC0,
        0x4628D0,
    ]
    print(
        "Linux calls: 3 fire callers, 2 solver callers, 1 set_turn caller in client dispatch"
    )


def edit(pid):
    return frame("FunctionUpdateRequest", player_id=pid, function="0")


def fire(pid):
    return edit(pid) + frame("FunctionFireRequest", player_id=pid)


def unique(owners, rows):
    seen = {}
    for p, roster, i in rows:
        assert 0 <= i < len(roster)
        for soldier in roster:
            assert soldier not in seen, (p, soldier, seen)
            seen[soldier] = p
            assert owners[soldier] == p
    return tuple(v[i] for _, v, i in rows)


class Run:
    def __init__(self):
        self.s = room.Server(77, 78901)
        s = self.s
        s.turn = s.managers[13]
        self.shots = []
        self.starts = []
        self.sent = []
        self.removed = []
        for pc in (
            0x46F690,
            0x47009B,
            0x4700A0,
            0x4433A0,
            0x463DA0,
            0x463580,
            0x4638F0,
            0x470EB0,
            0x3C2BC0,
            0x3C2C33,
        ):
            s.uc.hook_add(UC_HOOK_CODE, self.hit, begin=pc, end=pc)
        s.uc.ctl_flush_tb()
        self.tick(1, HELLO, HELLO)
        self.tick(2, JOIN)
        self.tick(3, b"", frame("NewPlayerRequest", connection_id=90))
        self.tick(4, MODE + START)
        assert self.starts == [[91, 94]] and self.sent == [(93, 96)]

    def pairs(self, slot):
        s = self.s
        t = s.managers[slot] + 24
        d = {s.u32(p): s.u32(p + 4) for p in s.buckets(t, 8)}
        assert len(d) == s.rq(t + 24)
        return d

    def rows(self):
        s = self.s
        return read_roster(s, s.rq(s.turn + 24))["entries"]

    def hit(self, u, pc, *_):
        s = self.s
        sp = u.reg_read(SP)
        turn = s.rq(s.turn + 24)
        if pc == 0x46F690:
            self.starts.append([])
        # The second iteration in start_game collects a fresh Vec for
        # each owner before inserting a TurnHolder with cursor zero.
        elif pc == 0x47009B:
            self.p = s.u32(sp + 0x18)
            self.want = [i for i, p in self.pairs(5).items() if p == self.p]
        elif pc == 0x4700A0:
            assert ids(s, sp + 0xF0) == self.want
        elif pc == 0x4433A0:
            holder = u.reg_read(CX)
            assert (
                s.rq(sp) == 0x47015C
                and u.reg_read(SI) == turn + 64
                and u.reg_read(DX) == self.p
            )
            assert ids(s, holder) == self.want and s.rq(holder + 24) == 0
            self.starts[-1].append(self.p)
        elif pc == 0x463DA0:
            if s.rq(sp) == 0x47026B:
                assert self.starts[-1] == list(self.pairs(4))
                assert {p for p, _, _ in self.rows()} == set(self.pairs(4))
                assert all(i == 0 for p, v, i in self.rows())
            else:
                assert s.rq(sp) == 0x475DBA
            unique(self.pairs(5), self.rows())
        elif pc == 0x463580:
            self.removed.append(s.u32(u.reg_read(SI) + 8))
        elif pc == 0x4638F0:
            raise AssertionError("client set_turn in server")
        elif pc == 0x470EB0:
            self.cause = FIRE[s.rq(sp) - 5]
        elif pc == 0x3C2BC0:
            assert s.rq(sp) == 0x47182B and s.rq(u.reg_read(SI) + 32) == turn
            self.expected = unique(self.pairs(5), self.rows())
        elif pc == 0x3C2C33:
            # The actual Vec returned to calculate_shot_results while
            # still holding the turn lock.
            actual = tuple(ids(s, sp + 0x1E0))
            assert actual == self.expected
            self.shots.append((self.cause, actual))

    def tick(self, n, a=b"", b=b""):
        s = self.s
        result = s.step(
            n,
            accept=[(8, V4), (9, V6)] if n == 1 else [],
            receive=[(f, v) for f, v in ((8, a), (9, b)) if v != b""],
        )
        assert not any(s.bufs.values())
        announced = [ev["TurnInfo"] for ev in result["stream"] if "TurnInfo" in ev]
        if announced:
            now = self.rows()
            assert [(d["player_id"], d["soldier_id"]) for d in announced] == [
                (p, v[i]) for p, v, i in now
            ]
            shot = unique(self.pairs(5), now)
            assert pending(s) == (2, shot)
            self.sent.append(shot)

    def submit(self, disconnect):
        self.tick(5, fire(91), fire(94))
        self.tick(6, ACK, ACK)
        if disconnect:
            self.tick(7, b"", None)
            assert self.removed == [94, 95, 96]
        assert RoomSnapshot.triggers(self.s, self.s.gsm + 232) == [[258, 1]]
        self.tick(258)
        if not disconnect:
            self.tick(259, fire(91), fire(94))
            assert self.shots == [("submit", (93, 96)), ("submit", (92, 95))]
            return
        assert pending(self.s)[0] == 6
        self.tick(559)
        assert pending(self.s)[0] == 1
        self.tick(560, JOIN)
        # On removal the stale list survives in Setup. A same-tick
        # start request is ignored. The next start refreshes the list.
        self.tick(561, frame("RemoveSoldierRequest", player_id=91) + START)
        assert pending(self.s)[0] == 1 and self.removed == [94, 95, 96, 93]
        assert self.rows() == [[91, [92, 93], 1]] and 93 not in self.pairs(5)
        assert len(self.starts) == len(self.shots) == 1
        self.tick(562, frame("AddSoldierRequest", player_id=91) + START)
        assert self.starts == [[91, 94], [102, 91]]
        assert self.rows() == [[91, [92, 105], 1], [102, [103, 104], 1]]
        self.tick(563, fire(91) + fire(102))
        assert self.shots == [("submit", (93, 96)), ("submit", (105, 104))]

    def leave(self):
        self.tick(5, fire(91))
        assert pending(self.s) == (2, (96,))
        self.tick(6, b"", None)
        assert self.removed == [94, 95, 96]
        assert self.shots == [("remove", (93,))]

    def deadline(self):
        for n in range(500, 3604, 500):
            self.tick(n, edit(91), edit(94))
        self.tick(3604)
        assert self.shots == [("timeout", (93, 96))]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.parse_args()
    path = REF_DIR / "game/libgraphwarrust.so"
    assert sha256(path.read_bytes()).hexdigest() == SHA256
    emu.SO = str(path)
    sites(path)
    try:
        unique({101: 7}, [[7, [101], 0], [8, [101], 0]])
    except AssertionError:
        pass
    else:
        raise AssertionError("aliased synthetic control accepted")
    counts = Counter()
    for case in ("normal", "rematch", "leave", "timeout"):
        run = Run()
        if case in ("normal", "rematch"):
            run.submit(case == "rematch")
        elif case == "leave":
            run.leave()
        else:
            run.deadline()
        print(
            case,
            "rosters",
            run.starts,
            "announced",
            run.sent,
            "removed",
            run.removed,
            "shots",
            run.shots,
        )
        counts.update(
            starts=len(run.starts),
            rewrites=sum(map(len, run.starts)),
            solves=len(run.shots),
            selected=sum(len(v) for _, v in run.shots),
        )
    assert counts == Counter(selected=11, rewrites=10, solves=6, starts=5)
    print(counts)


if __name__ == "__main__":
    main()
