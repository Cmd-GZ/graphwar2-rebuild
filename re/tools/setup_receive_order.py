#!/usr/bin/env python3
"""Compare one receive burst with two Tick deliveries before a single setup refresh.

Run from the project root with PYTHONPATH=re/tools. No real socket or engine.
"""

import argparse
import json
from unittest.mock import patch
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_MEM_WRITE
from id_maker_oracle import StateOracle
from linux_oracle import LinuxOracle, REF_DIR, emu, _require as check
from player_machine import TCP_HANDLER, CX, DI, DX, SI, SP
from server_connection_oracle import frame
from setup_row_handles import Run

HIGH, FD, PID = 1 << 63, 42, 72304
P = frame("PlayerInfo", player_id=PID, connection_id=733)
T = frame("TeamInfo", entity_id=PID, team="Team2")
U = frame("TeamInfo", entity_id=PID, team="Team1")
N = frame("NameInfo", entity_id=PID, name="Alex")
D = frame("EntityRemoved", entity_id=PID)
B = frame("BotAdded", player_id=PID, connection_id=733, level=3)
F = frame("NameInfo", entity_id=PID, name="机器人")
X = frame("NameInfo", entity_id=PID, name="")
L = frame("RemoveTeam", entity_id=PID)


class Burst(Run):
    def __init__(self, path):
        super().__init__(path)
        m = self.m
        self.slots = 0
        self.conn = m.conn if self.original else m.registered_module(TCP_HANDLER, m.client)
        self.stream = m.rq(self.conn + 48)
        state = m.rq(self.conn + 72)
        self.tick = 0x518240 if self.original else m.pick("::GraphwarGameClient>::tick")
        self.pump = 0x3D3630 if self.original else m.pump
        self.remote = 0x3E2830 if self.original else m.remote
        self.buf = b""
        self.err = m.alloc(4)
        m.wr(self.err, pack("<I", 11))  # EAGAIN
        if self.original:
            for slot, kind in [(0x9BDE00, "recv"), (0x9BDE08, "send"), (0x9BDD70, "__errno_location")]:
                pc = m.rq(slot)
                m.imports.pop(pc, None)
                self.hook(pc, lambda u, kind=kind: self.io(u, kind))
            for pc, name in m.imports.copy().items():
                if name in ("syscall", "pthread_atfork", "__cxa_thread_atexit_impl", "__register_atfork"):
                    del m.imports[pc]
                    self.hook(pc, StateOracle.entropy.__get__(m) if name == "syscall" else lambda u: 0)
        else:
            host = m.host
            m.host = lambda u, n: self.io(u, n) if n in ("recv", "send", "__errno_location") else host(u, n)
        self.hook(self.remote, self.recv, True)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.pop, begin=m.queue + 48, end=m.queue + 48)
        check(m.u32(self.stream + 24) == 0xFFFFFFFF)
        m.wr(self.stream + 24, pack("<I", FD))
        m.wr(state + 21, b"\x02")
        m.uc.ctl_flush_tb()
        subs = [
            m.u32(cb)
            for entry in LinuxOracle.buckets(m, m.handler + 8, 56)
            for cb in LinuxOracle.buckets(m, entry + 8, 24)
        ]
        check(sorted(subs) == list(range(1, 70)), subs)
        self.turn(b"")
        self.turn(frame("NewConnection", connection_id=92) + frame("GameStateInfo", game_state="Setup"))
        check(m.u32(self.conn) == 1 and m.u32(self.conn + 4) == 92)

    def io(self, u, kind):
        if kind == "__errno_location":
            return self.err
        fd, p, n, flags = (u.reg_read(reg) for reg in (DI, SI, DX, CX))
        check(fd == FD and self.m.u32(self.stream + 16) == 1)
        if kind == "send":
            return min(n, 17)
        check(flags in (0, 2))
        if not self.buf:
            return (1 << 64) - 1
        chunk = self.buf[: n if flags else min(n, 9)]
        if not flags:
            self.buf = self.buf[len(chunk) :]
        self.m.wr(p, chunk)
        return len(chunk)

    def recv(self, u):
        m = self.m
        check(m.u32(self.stream + 16) == 1)
        if self.original:
            check(m.rq(u.reg_read(SP)) == 0x45A144)
        self.seq.append("R" + str(m.rq(u.reg_read(DI)) - HIGH))

    def pop(self, u, access, p, n, v, _):
        m = self.m
        if v + 1 != m.rq(p):
            return
        base, head, cap = (m.rq(m.queue + i) for i in (32, 40, 24))
        self.seq.append("Q" + str(m.rq(base + 72 * ((head - 1) % cap)) - HIGH))

    def turn(self, data):
        m = self.m
        self.seq = []
        self.buf += data
        self.call(self.tick, m.client)
        self.call(self.pump, m.handler)
        check(m.rq(m.queue + 48) == m.rq(m.queue + 72) == 0)
        check(m.u32(self.stream + 16) == 0)
        return " ".join(self.seq)

    def display(self, label, *bursts):
        turns = [self.turn(buf) for buf in bursts]
        trace = self.step([])  # refresh only, no per-message injection
        key = [
            e[2]
            for e in trace
            if e[0] == "trace" and e[2][0] in ("queue_free", "new", "name", "write", "buttons")
        ]
        rows = []
        for team, off in [(1, 0x170), (2, 0x1A0)]:
            for p in LinuxOracle.buckets(self.m, self.scene + off, 24):
                check(self.m.u32(p) == PID)
                rows.append([team, self.nodes[self.m.rq(p + 8)]])
        return dict(case=label, dispatch=turns, events=key, rows=rows, pending=len(self.buf))


def exercise(path):
    c = Burst(path)
    cases = [
        ("team-first", T),
        ("player+partial-name", P + N[:-1]),
        ("name-complete", N[-1:]),
        ("single-receive", D + P + T),
        ("late-name", N),
        ("restore", P + T),
        ("two-ticks", D, P + T),
        ("new-name", F),
        ("single-with-name", D + P + T + F),
        ("only-player", P),
        ("team-no-name", T),
        ("name-before-swap", F + U),
        ("swap-back", L + T),
        ("empty-name", X),
        ("delete", D),
        ("bot-player-before-team", P + B),
        ("bot-team+partial-name", T + F[:-1]),
        ("bot-name", F[-1:]),
        ("bot-drop", D),
    ]
    return [c.display(label, *bufs) for label, *bufs in cases]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, required=True)
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    with patch.object(emu, "SO", str(REF_DIR / "game/libgraphwarrust.so")):
        x = exercise(None)
    y = exercise(args.player)
    check(len(x) == len(y) == 19)
    for a, b in zip(x, y, strict=True):
        if args.trace:
            print(json.dumps(a, ensure_ascii=False))
        check(a == b, (a, b))
    check(x[1]["pending"] == len(N) - 1 and x[16]["pending"] == len(F) - 1)
    check(all(e["pending"] == 0 for i, e in enumerate(x) if i not in (1, 16)))
    check(x[3]["dispatch"] == ["Q0 R14 R13 R24 Q14 Q13 Q24 Q25 Q6"])
    check(x[6]["dispatch"] == ["Q0 R14 Q14 Q25 Q6", "Q0 R13 R24 Q13 Q24"])
    check(x[0]["rows"] == x[9]["rows"] == x[15]["rows"] == [])
    check(x[1]["rows"] == [[2, "row1"]] and x[16]["rows"] == [[2, "row6"]])
    check(x[3]["events"] == [("queue_free", "row1")] and x[3]["rows"] == [])
    check(x[6]["events"] == [("name",)] and x[6]["rows"] == x[5]["rows"] == [[2, "row2"]])
    check(x[8]["events"] == [("queue_free", "row2")] and x[8]["rows"] == [])
    check(
        [(i, e[1]) for i, f in enumerate(x) for e in f["events"] if e[0] == "write"]
        == [
            (2, "Alex"),
            (5, "Alex"),
            (7, "机器人"),
            (11, "机器人"),
            (12, "机器人"),
            (13, ""),
            (17, "机器人"),
        ]
    )
    print("Compared", len(x), "setup frames")


if __name__ == "__main__":
    main()
