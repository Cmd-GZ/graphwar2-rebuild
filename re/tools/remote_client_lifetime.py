"""Paired client tick and stream replay in Unicorn. No sockets, threads, or compilation.
Run from repository root with PYTHONPATH=re/tools and .reference/venv/bin/python -B.
"""

import argparse
import hashlib
import struct
from collections import Counter
from pathlib import Path

from client_function_oracle import SID, active, info, points, team
from linux_oracle import LinuxOracle, emu
from linux_oracle import _require as check
from player_machine import DI, DX, IP, SI, SP
from stream_lifetime_oracle import HIGH, Game, Probe, Rebuilt, frame
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

PREVIOUS = "e482f90071eaaa1c0d20df3eca3edf42839a1f59e97c3f853020d99b8ad45d77"
MASK = 2**64 - 1
DEFAULT_SEED = 77


def cases():
    def soldier(player):
        return frame("SoldierInfo", soldier_id=SID, player_id=player)

    remove = frame("EntityRemoved", entity_id=SID)
    lose_team = frame("RemoveTeam", entity_id=SID)

    def state(name):
        return frame("GameStateInfo", game_state=name)

    yield "minimal", [team(1), info("0"), points()]
    yield "no-team", [lose_team, points()]
    yield "no-function", [team(1, 211), points(sid=211), active(7, 211)]
    yield "both-missing", [points(sid=212)]
    yield (
        "owner-late",
        [info("0"), soldier(20), team(1), info("0"), info("0"), active(7), active(7)],
    )
    yield "owner-replaced", [info("1"), soldier(21), info("2")]
    yield "clear", [info(None), info("", ""), info("0"), points(), active(4), info(None)]
    yield "replace", [info("0"), points(), active(8), points(end=0.0), active(8), active(9)]
    yield "inverted", [points(end=-1.1)]
    yield "team2", [team(2), points(1.0, 0.0, -1.0), points(1.0, 0.0, -1.0)]
    yield "confirm", [state("CalculatingResults"), points(1.0, 0.0, -1.0), points(1.0, 0.0, -1.0)]
    yield (
        "synchronize",
        [state("SynchronizingResults"), points(1.0, 0.0, -1.0), points(1.0, 0.0, -1.0)],
    )
    yield "setup", [state("Setup")]
    yield "squad-removed", [info("x"), remove, info("0"), points(1.0, 0.0, -1.0)]
    yield "rejoin", [info("x"), soldier(22), info("0"), team(1), points(), active(1)]
    yield "expired", [frame("TickReply", current_tick=10000)]
    yield "idle", []
    yield "removed", [remove]
    yield "idle-after-removal", []


class ConfirmationWrites:
    """Require a real FIFO append for every FunctionsCalculated notification.

    The state handler may inline add_event. A reused slot can still contain
    an old event, so check the tag store as well as the value at release.
    """

    def __init__(self, trial, player, add):
        self.trial = trial
        self.direct = self.slot = self.tag_site = None
        self.calls = self.inlined = 0
        m = trial.m
        if player:

            def extent(method):
                start = m.pick(method)
                return range(start, min(pc for pc, _ in m.symbols if pc > start))

            self.add = extent("::GraphwarEventQueue>::add_event")
            self.owner = extent("::GraphwarGameStateManager>::handle_function_points")
            base, size = m.HEAP_BASE, m.HEAP_SIZE
        else:
            self.add = range(0x3D3530, 0x3D3630)
            self.owner = range(0x475954, 0x475980)
            base, size = emu.HEAP, emu.HEAP_SZ
        self.player = player
        check(self.add.start == add)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=base, end=base + size - 1)

    def enter(self, u):
        m = self.trial.m
        check(self.direct is self.slot is None)
        check(u.reg_read(DI) == m.queue + 24 and m.rq(m.queue + 16) == MASK)
        self.direct = m.rq(u.reg_read(SP))
        self.calls += 1

    def store(self, u, _, addr, size, val, __):
        t = self.trial
        m = t.m
        q = m.queue
        if addr == q + 48 and size == 8 and val == m.rq(addr) + 1:
            cap, base, head, count = struct.unpack("<4Q", m.rd(q + 24, 32))
            check(self.slot is None and head < cap and val <= cap)
            check(m.rq(q + 16) == MASK)
            self.slot = base + ((head + count) % cap) * 72
            self.length_site = u.reg_read(IP)
            self.length = val
            self.tag_site = None
        elif addr == self.slot and size == 8 and val & MASK == HIGH + 38:
            check(self.tag_site is None and m.rq(q + 16) == MASK)
            self.tag_site = u.reg_read(IP)
        elif addr == q + 16 and size == 8 and val == 0:
            if self.slot is not None and m.rq(self.slot) == HIGH + 38:
                pc = u.reg_read(IP)
                check(
                    self.tag_site is not None and pc in self.owner,
                    ("confirmation store", hex(pc)),
                )
                check(
                    m.rq(q + 16) == MASK
                    and m.rq(q + 48) == self.length
                    and m.rd(q + 80, 1) == b"\0"
                )
                cap, base, head, count = struct.unpack("<4Q", m.rd(q + 24, 32))
                check(self.slot == base + ((head + count - 1) % cap) * 72)
                check(m.rq(m.gsm - 8) == MASK)
                if self.direct is not None:
                    check(
                        self.direct == pc
                        and self.length_site in self.add
                        and self.tag_site in self.add
                    )
                else:
                    check(
                        self.player
                        and self.length_site in self.owner
                        and self.tag_site in self.owner
                    )
                    self.inlined += 1
                    t.record_entry(u, "publish38")
            else:
                check(self.direct is self.tag_site is None)
            self.direct = self.slot = self.tag_site = None


class Trial(Probe):
    def __init__(self, path, seed):
        m = Game(seed) if not path else Rebuilt(path, seed)
        super().__init__(m)
        for step in ("start", "worker", "handshake"):
            self.step(step)
        self.step(
            "reply",
            frame("NewConnection", connection_id=92) + frame("GameStateInfo", game_state="Setup"),
        )
        self.absent = HIGH if self.original or self.rust_196 else MASK

        def owner(row):
            return m.rq(m.rq(row + 8))

        [self.hist] = [
            owner(row) + 24
            for entry in LinuxOracle.buckets(m, m.handler + 8, 56)
            if m.rq(entry) == 35
            for row in LinuxOracle.buckets(m, entry + 8, 24)
        ]
        self.fm = m.managers[8]
        self.teams = m.managers[10]
        self.mode = m.managers[15]
        self.soldiers = m.managers[5] if not path else m.manager("soldier_manager")
        self.table = m.rq(self.fm + 24) + 24
        check(m.rq(self.hist + 24) == self.hist - 24 and m.rq(self.hist + 32) == m.queue)
        self.manager = {
            "clock": m.managers[1],
            "soldier": self.soldiers,
            "functions": self.fm,
            "team": self.teams,
            "mode": self.mode,
            "history": self.hist,
        }
        self.writes = {}
        for label, addr in self.manager.items():
            self.writes[addr - 24] = label + "_rc"
            self.writes[addr - 8] = label + "_borrow"
        self.writes[self.hist + 16] = "history_len"
        self.writes[self.table - 8] = "function_lock"
        for addr, name in self.writes.items():
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.change, user_data=name, begin=addr, end=addr)
        entries = {
            "calculate": 0x3C2530
            if not path
            else m.pick("::GraphwarShotCalculator>::calculate_function"),
            "store": 0x456810
            if not path
            else m.pick("::GraphwarFunctionManager>::set_function_points"),
            "set": 0x455E30 if not path else m.pick("::GraphwarFunctionManager>::set_function"),
            "activate": 0x456B80
            if not path
            else m.pick("::GraphwarFunctionManager>::set_function_active_tick"),
            "publish": 0x3D3530 if not path else m.qadd,
            "remote": 0x3E2830 if not path else m.remote,
        }
        if not path:
            check(m.rq(0x9BAC98) == entries["calculate"])
            check(self.hist == m.managers[19])
        self.confirm = ConfirmationWrites(self, bool(path), entries["publish"])
        for label, pc in entries.items():
            m.uc.hook_add(UC_HOOK_CODE, self.entry, user_data=label, begin=pc, end=pc)
        m.uc.ctl_flush_tb()

    def change(self, u, access, addr, n, value, name):
        m = self.m
        check(n == (4 if name == "function_lock" else 8))
        if name == "history_len":
            check(
                m.rq(self.hist - 8) == MASK
                and m.rq(self.soldiers - 8) == 1
                and m.rq(m.queue + 16) == 0
            )
            check(
                m.u32(self.stream + 16) == 0
                and m.rq(self.soldiers - 24) == 2
                and m.rq(self.hist - 24) == 2
            )
        self.mark(u, name, value)

    def mark(self, u, *row):
        self.pc.append(hex(u.reg_read(IP)))
        self.events.append(row)

    def entry(self, u, pc, n, name):
        m = self.m
        if name == "remote":
            self.mark(u, name, m.rq(u.reg_read(DI)) - HIGH)
            return
        if name == "publish":
            tag = m.rq(u.reg_read(SI)) - HIGH
            if tag not in (35, 36, 37, 38):
                return
            name = "publish" + str(tag)
            check(m.rq(m.queue + 16) == MASK)
            if tag == 38:
                self.confirm.enter(u)
            else:
                check(m.u32(self.table - 8) == 1)
                check(m.rq(m.managers[1] - 24) == 1 + int(tag == 35))
                check(m.rq(m.managers[1] - 8) == 0)
        elif name == "store":
            self.sizes.append(m.rq(u.reg_read(DX) + 16))
        self.record_entry(u, name)

    def record_entry(self, u, name):
        m = self.m
        if name != "publish38":
            check(
                m.rq(self.fm - 8) == MASK
                and m.rq(self.fm - 24) == 2
                and m.u32(self.stream + 16) == 1
            )
        check(m.rq(self.teams - 8) == 0 and m.rq(self.mode - 8) == 0 and m.rq(self.mode - 24) == 1)
        self.mark(u, name, m.rq(self.teams - 24))

    def vector(self, a, sz=1):
        m = self.m
        cap, p, n = struct.unpack("<3Q", m.rd(a, 24))
        if cap == self.absent:
            return None
        check(n <= cap < 100000)
        return m.rd(p, n * sz) if n else b""

    def snapshot(self):
        m = self.m
        records = []
        for p in LinuxOracle.buckets(m, self.table, 120):
            row = [m.u32(p), self.vector(p + 32), self.vector(p + 56), self.vector(p + 80, 16)]
            for q in (p + 104, p + 112):
                check(m.u32(q) in (0, 1))
                row.append(m.u32(q + 4) if m.u32(q) else None)
            records.append(tuple(row))
        check(len(records) == m.rq(self.table + 24))
        a = m.rq(self.hist + 8)
        history = [
            (self.vector(p), m.u32(p + 24), m.u32(p + 28))
            for p in range(a, a + 32 * m.rq(self.hist + 16), 32)
        ]
        return tuple(sorted(records)), tuple(history)

    def play(self, trace=False):
        m = self.m
        rows = {}
        for name, packets in cases():
            self.pc = []
            self.events = []
            self.sizes = []
            self.step(name, b"".join(packets))
            check(self.confirm.slot is self.confirm.direct is None)
            check(sum(x[0] == "dispatch" for x in self.ops) == len(packets), name)
            for a in self.manager.values():
                check(m.rq(a - 24) == 1 and m.rq(a - 8) == 0)
            check(m.u32(self.table - 8) == m.rq(m.queue + 16) == 0)
            snapshot = self.snapshot()
            rows[name] = (
                tuple(self.events),
                self.sizes,
                snapshot,
                m.history[-1],
                self.out,
                m.u32(m.tick + 64),
                self.ops,
            )
            if trace:
                print(
                    "CASE",
                    name,
                    "player" if not self.original else "reference",
                    "tick",
                    m.u32(m.tick + 64),
                    "points",
                    self.sizes,
                    "history",
                    snapshot[1],
                )
                for pc, row in zip(self.pc, self.events):
                    print(pc, *row)
        check(self.confirm.calls + self.confirm.inlined == 4)
        print("FunctionsCalculated", self.confirm.calls, "calls,", self.confirm.inlined, "inline")
        return rows


def earlier_release(events):
    """Check the precise negative control by relocating one Rc drop per sampled path."""
    result = []
    early = False
    for event in events:
        if event == ("mode_rc", 2):
            check(not early and result[-1] == ("team_borrow", 0))
            result.append(("team_rc", 1))
            early = True
        if event == ("team_rc", 1) and early:
            early = False
            continue
        if event[0] in ("calculate", "store", "publish37"):
            check(early and event[1] == 2)
            event = (event[0], 1)
        result.append(event)
    check(not early)
    return tuple(result)


def verify(rows):
    def snapshot(key):
        return rows[key][2]

    def history(key):
        return snapshot(key)[1]

    counts = Counter(r[0] for trial in rows.values() for r in trial[0])
    check(len(rows) == 19 and counts["remote"] == 54 and counts["set"] == 15)
    check(counts["calculate"] == counts["store"] == 13)
    check(counts["publish37"] == 12 and counts["history_len"] == 11)
    check(counts["publish35"] == 15 and counts["publish36"] == 7 and counts["publish38"] == 4)
    check(rows["minimal"][1] == [214] and history("minimal") == ())
    for key in ("no-team", "no-function", "both-missing"):
        check(snapshot(key) == snapshot("minimal"))
    check(history("owner-late") == ((b"0", 20, SID),) * 3)
    check(history("owner-replaced")[3:] == ((b"1", 21, SID), (b"2", 21, SID)))
    check(history("clear")[5:] == ((b"", 21, SID), (b"0", 21, SID)))
    check(snapshot("clear")[0] == ((SID, b"x", None, None, 9, None),))
    check(rows["replace"][1] == [214, 107] and snapshot("replace")[0][0][-2:] == (10, 9))
    check(snapshot("inverted")[0][0][3] == b"")
    for key in ("confirm", "synchronize"):
        check(rows[key][4] == frame("FunctionsCalculated") * 2)
    check(snapshot("synchronize") == snapshot("setup"))
    check(history("squad-removed")[8:] == ((b"x", 21, SID),))
    check(history("rejoin")[9:] == ((b"x", 22, SID), (b"0", 22, SID)))
    for key in ("expired", "idle", "removed", "idle-after-removal"):
        check(snapshot(key) == snapshot("rejoin"))
    check(rows["idle-after-removal"][5] == 10003)
    print("19 client ticks, 54 inbound frames, 13 stores, 12 path events, 11 history entries")


STATES = (
    "Connecting",
    "Setup",
    "WaitingForFunctions",
    "CalculatingResults",
    "SynchronizingResults",
    "ExecutingResults",
    "EndingGame",
    "Disconnected",
)


class TickReply(Probe):
    def __init__(self, path):
        m = Rebuilt(path, 77) if path else Game(77)
        super().__init__(m)
        self.tag = None
        for op in ("start", "worker", "handshake"):
            self.step(op)
        self.step(
            "hello",
            frame("NewConnection", connection_id=92) + frame("GameStateInfo", game_state="Setup"),
        )
        self.fields_by_name = {
            "clock": m.tick,
            "game": m.gsm,
            "life": m.managers[11],
            "player": m.managers[4] if self.original else m.manager("player_manager"),
            "soldier": m.managers[5] if self.original else m.manager("soldier_manager"),
        }

        def watch(addr, label, mode=UC_HOOK_MEM_WRITE):
            m.uc.hook_add(mode, self.observe, user_data=label, begin=addr, end=addr)

        for key, ptr in self.fields_by_name.items():
            watch(ptr - 24, key + "_rc")
            watch(ptr - 8, key + "_borrow", UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ)
        watch(m.gsm + 288, "state", UC_HOOK_MEM_READ)
        watch(m.tick + 64, "tick")
        m.uc.ctl_flush_tb()

    def dispatch(self, u):
        super().dispatch(u)
        self.tag = self.m.rq(u.reg_read(DI)) - HIGH

    def read_event(self, u):
        self.tag = None
        super().read_event(u)

    def observe(self, u, access, addr, size, value, label):
        if self.tag is None:
            return
        m = self.m
        check(m.u32(self.stream + 16) == 1 and size == {"tick": 4, "state": 1}.get(label, 8))
        if access == UC_MEM_READ:
            if self.tag != 2:
                return
            value = int.from_bytes(m.rd(addr, size), "little")
            label = "read_" + label
        row = (self.tag, label, value)
        if label in ("tick", "read_clock_borrow"):
            row += (m.rq(m.gsm - 24),)
        self.changes.append(row)
        self.sites_used.append(hex(u.reg_read(IP)))

    def sample(self, key, frames, trace):
        m = self.m
        self.changes, self.sites_used = [], []
        self.step(key, b"".join(frames))
        check(sum(op[0] == "dispatch" for op in self.ops) == len(frames) and self.tag is None)
        for p in self.fields_by_name.values():
            check(m.rq(p - 24) == 1 and m.rq(p - 8) == 0)
        tick, state = m.u32(m.tick + 64), m.rd(m.gsm + 288, 1)[0]
        if trace:
            print(key, "original" if self.original else "player", tick, m.history[-1])
            for pc, change in zip(self.sites_used, self.changes, strict=True):
                print(pc, *change)
        return (self.changes, tick, state, self.ops, self.out, m.history[-1])

    def run(self, trace):
        rows = {}
        for i, state in enumerate(STATES):
            rows[state] = self.sample(
                state,
                [
                    frame("GameStateInfo", game_state=state),
                    frame("TickReply", current_tick=100 * (i + 1)),
                ],
                trace,
            )
        rows["players"] = self.sample(
            "players",
            [
                frame("GameStateInfo", game_state="Setup"),
                frame("PlayerInfo", player_id=20, connection_id=92),
                frame("SoldierInfo", soldier_id=210, player_id=20),
            ],
            trace,
        )

        def life(value):
            return frame("LifeInfo", entity_id=210, alive=value)

        rows["pending"] = self.sample(
            "pending",
            [life(True), frame("LifeQueuedDeath", entity_id=210, tick=900), life(False)],
            trace,
        )
        rows["remove"] = self.sample("remove", [frame("EntityRemoved", entity_id=210)], trace)
        rows["reset"] = self.sample("reset", [life(False)], trace)
        return rows


def verify_tick(rows, early):
    for i, state in enumerate(STATES):
        changes, tick, disc, _, out, _ = rows[state]
        expected = [
            (2, "clock_rc", 2),
            (2, "game_rc", 2),
            (2, "read_game_borrow", 0),
            (2, "read_state", i),
        ]
        if early:
            expected.append((2, "game_rc", 1))
        if i not in (4, 5):
            rc = 1 if early else 2
            expected += [(2, "read_clock_borrow", 0, rc), (2, "tick", 100 * (i + 1), rc)]
        if not early:
            expected.append((2, "game_rc", 1))
        expected.append((2, "clock_rc", 1))
        observed = [c for c in changes if c[0] == 2]
        check(observed == expected, (state, observed, expected))
        check(disc == i and tick == [100, 200, 300, 400, 401, 402, 700, 800][i] and not out)
    for key in ("pending", "reset"):
        check(
            [x for x in rows[key][0] if x[1] == "clock_rc"]
            == [(27, "clock_rc", 2), (27, "clock_rc", 1)]
        )
        check(sum(b'"LifeInfo"' in b for b in rows[key][-1]) == 1)


def compare_replies(ref, path, early, trace):
    player = TickReply(path).run(trace)
    verify_tick(player, early)
    for key, row in ref.items():
        check(row[1:] == player[key][1:], (key, "payload, tick, state or stream mismatch"))
        if early:

            def non_reply(entry):
                return [x for x in entry[0] if x[0] != 2]

            check(non_reply(row) == non_reply(player[key]), (key, "non-reply mismatch"))
        else:
            check(row == player[key], (key, "transition mismatch"))
    diff = [k for k in ref if ref[k] != player[k]]
    check(diff == ([s for s in STATES if s not in STATES[4:6]] if early else []))
    print("12 ticks / 24 inbound frames, 8 TickReply states, 6 writes, 2 suppressed")
    print("Early state Rc release on clock access:", diff)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--previous", type=Path)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, required=True)
    ap.add_argument("--trace", action="store_true")
    ns = ap.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O for upstream checks")
    ref = Trial(None, DEFAULT_SEED).play(ns.trace)
    verify(ref)
    replies = TickReply(None).run(ns.trace)
    verify_tick(replies, False)
    if ns.previous:
        check(hashlib.sha256(ns.previous.read_bytes()).hexdigest() == PREVIOUS)
        compare_replies(replies, ns.previous, True, ns.trace)
        old = Trial(ns.previous, DEFAULT_SEED).play(ns.trace)
        different = []
        for name, row in ref.items():
            check(row[1:] == old[name][1:], (name, "payload/state mismatch"))
            check(earlier_release(row[0]) == old[name][0], (name, "unexpected transition"))
            if row[0] != old[name][0]:
                different.append(name)
        check(len(different) == 9)
        print("Early team handle release reproduced in", different)
    compare_replies(replies, ns.player, False, ns.trace)
    latest = Trial(ns.player, DEFAULT_SEED).play(ns.trace)
    for name, row in ref.items():
        check(row == latest[name], (name, "new player mismatch"))
    print("Matched", len(ref), "function dispatch transitions and states")


if __name__ == "__main__":
    main()
