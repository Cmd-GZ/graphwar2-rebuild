#!/usr/bin/env python3
"""Play the unmodified in-memory cuts from replay_window_pair through real Linux backends.

Only the four source streams are guest recordings. Five explicit controls isolate
the final tick, team removals and winner. No user directories, sockets or UI.
"""

import argparse
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from function_replay_loaded import Load
from history_recording_pair import arm_owner
from legacy_room import called
from linux_oracle import REF_DIR, SHA256, LinuxOracle, emu
from player_machine import (
    DI, DX, IP, SI, SP, client_process_receiver, player_elf_machines, rustc_196,
)
from replay_corpus_pair import Reader, TAGS
from replay_player_oracle import tables
from replay_seek_tail import Player, Run, T
from replay_window_pair import contrasts, replay, room
from room_recorder_pair import RecorderSymbols


# Expected file rows, execution checkpoints, clips, phase after frame 1, result.
# Checkpoints at the ticks of the last rows can precede scheduled explosions.
EXPECTED = {
    "empty": (111, [7, 8], [6, 8], 5, 0),
    "merged": (109, [7], [6, 7], 6, 0),
    "early": (108, [8, 92], [6, 8], 5, None),
    "prefix": (105, [7], [6, 7], 4, None),
    "fast": (111, [7], [6, 7], 6, 0),
    "delayed": (109, [7, 8], [6, 8], 5, 0),
    "no-team-removal": (106, [7], [6, 7], 6, 2),
    "late-no-team-removal": (106, [7, 8], [6, 8], 5, 0),
    "swap": (109, [7], [6, 7], 6, 1),
}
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
BOTH = [(92, 1), (93, 1), (95, 1), (96, 1)]
TEAMS = [(n, int(n >= 94)) for n in range(91, 97)]


def controls(files):
    # Preserve every other original byte, including decimal formatting.
    merged = gzip.decompress(files["merged"]).splitlines(keepends=True)
    split = gzip.decompress(files["empty"]).splitlines(keepends=True)
    assert split[:-4] == merged[:-2]
    early = [line.replace(b'"tick":8', b'"tick":7') for line in split[-2:]]
    assert early == merged[-2:] and all(b'"tick":8' in line for line in split[-2:])
    short = [line for line in merged[:-2] if b'"RemoveTeam"' not in line]
    assert len(short) == len(merged) - 5
    swapped = [
        line.replace(b'"Team1"', b'"Team2"')
        if b'"Team1"' in line
        else line.replace(b'"Team2"', b'"Team1"')
        for line in merged
    ]
    assert sum(x != y for x, y in zip(merged, swapped, strict=True)) == 12
    for key, lines in (
        ("fast", split[:-2] + early),
        ("delayed", merged[:-2] + split[-2:]),
        ("no-team-removal", short + early),
        ("late-no-team-removal", short + split[-2:]),
        ("swap", swapped),
    ):
        yield key, gzip.compress(b"".join(lines), mtime=0)


class WindowPlayer(RecorderSymbols, Player):
    """Share legacy name resolution, keeping offline playback's clock and host."""

    def client_entry(self, frame, replay):
        if not self.legacy:
            return super().client_entry(frame, replay)
        assert frame is not None
        client = self.pick("::GraphwarGameClient>::process")
        for pc, owner in ((replay, "GraphwarReplayPlayer"), (client, "GraphwarGameClient")):
            assert pc == called(self, frame, arm_owner(owner) + "::process", 1)
        return client, client_process_receiver(self, client)


class Playback(Run):
    player_type = WindowPlayer

    def record(self, u, pc, *args):
        # The seek-tail fixture uses different checkpoint values.
        if args[-1] == "I":
            assert u.reg_read(DI) == self.backend
            until = u.reg_read(DX) & 0xFFFFFFFF
            assert until in self.points
            self.commands.append("I")
            self.ranges.append((u.reg_read(SI), until))
        else:
            super().record(u, pc, *args)
            if args[-1] == "E":
                i, tag, _ = self.injected[-1]
                assert 0 <= i < len(self.lines)
                [(name, event)] = self.lines[i]["event"].items()
                p = u.reg_read(DI) + 8
                assert TAGS[name] == tag
                if name == "GameStateInfo":
                    assert self.m.rd(p, 1)[0] == STATES.index(event["game_state"])
                elif name in ("EntityRemoved", "RemoveTeam", "TeamInfo", "LifeInfo"):
                    assert self.m.u32(p) == event["entity_id"]
                    if name == "TeamInfo":
                        assert self.m.rd(p + 4, 1)[0] == ("Team1", "Team2").index(
                            event["team"]
                        )
                    if name == "LifeInfo":
                        assert self.m.rd(p + 4, 1)[0] == int(event["alive"])
                elif name == "TurnCountInfo":
                    assert self.m.u32(p) == event["turn_count"]

    def load(self, source, packed, key):
        self.load_expected(source, packed, *EXPECTED[key][:3])

    def load_expected(self, source, packed, count, points, clips):
        m, b = self.m, self.backend
        self.points = points
        lines = [json.loads(line) for line in gzip.decompress(packed).splitlines()]
        assert len(lines) == count
        self.lines = lines
        # Load verifies the actual decoded vector against this independent signature.
        source.loaded = [(TAGS[next(iter(r["event"]))], r["tick"]) for r in lines]
        vec = Load(self.rebuilt, source, packed)(self)
        before = m.rd(vec, 24)
        self.call(self.start, b, vec)
        assert m.rd(b + 16, 24) == before
        assert tables(m, b) == dict(checkpoints=self.points, clips=clips)
        self.queue = m.rq(self.client)
        m.modules = self.client + 64
        assert m.rq(m.rq(m.modules) + 48) == 22
        if self.rebuilt:
            m.handler = self.client + 8
            assert m.rq(m.handler) == self.queue
            assert m.u32(m.pick("::GraphwarIdMaker>::get_unique_id::CURRENT_ID")) == 70
            self.tick, self.gsm = (
                m.manager("tick_handler"),
                m.manager("game_state_manager"),
            )
            self.team, self.life = m.manager("team_manager"), m.manager("life_manager")
            alive = m.pick("::GraphwarGameStateManager>::get_alive_teams")
        else:
            assert len(m.registry) == 22 and len(m.subscriptions) == 69
            self.tick, self.gsm, self.team, self.life = (
                m.registry[i][-1] + 24 for i in (0, 6, 9, 10)
            )
            alive = 0x473520
        self.none = 3 if not self.rebuilt or rustc_196(self.rebuilt) else 255
        self.decisions = []
        m.uc.hook_add(UC_HOOK_CODE, self.alive, begin=alive, end=alive)
        slot = self.gsm + 287
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.result, begin=slot, end=slot)
        m.uc.ctl_flush_tb()
        self.snapshot("open")

    def maps(self):
        m = self.m

        def entries(manager, offset):
            arc = m.rq(manager + offset)
            assert m.rq(manager - 8) == m.u32(arc + 16) == 0
            return sorted(
                (m.u32(p), m.rd(p + 4, 1)[0])
                for p in LinuxOracle.buckets(m, arc + 24, 8)
            )

        return entries(self.life, 16), entries(self.team, 24)

    def alive(self, u, *_):
        m = self.m
        assert u.reg_read(DI) == self.gsm and m.u32(self.gsm + 280) == 1
        assert self.rebuilt or m.rq(u.reg_read(SP)) == 0x47813B
        self.decisions.append(("alive", *self.maps(), m.rq(self.queue + 48)))

    def result(self, u, kind, addr, size, value, _):
        assert addr == self.gsm + 287 and size == 1
        assert self.rebuilt or u.reg_read(IP) == 0x478236
        self.decisions.append(("result", value))

    def snapshot(self, op):
        row = super().snapshot(op)
        result = self.m.rd(self.gsm + 287, 1)[0]
        assert result in (0, 1, 2, self.none)
        row["winner"] = None if result == self.none else result
        row["turn"] = self.m.u32(self.gsm + 280)
        row["life"], row["team"] = self.maps()
        row["decisions"], self.decisions = self.decisions, []
        return row


def verify(key, log, signature):
    n, points, _, first, winner = EXPECTED[key]
    first_tick = points[0]
    first_cursor = 104 if first_tick == 8 else 98
    assert len(log) == 16 and log[0]["ranges"] == [(0, first_tick)]
    assert log[0]["cursor"] == first_cursor and log[0]["state"] == (
        4 if first_tick == 8 else 2
    )
    assert log[0]["winner"] is None and log[0]["life"] == BOTH
    assert log[0]["team"] == (
        [(i, 1 - t) for i, t in TEAMS] if key == "swap" else TEAMS
    )
    late = points == [7, 8]
    first_end = n - 2 if late else n
    queued = first_end - first_cursor - 1
    for i in (1, 2):
        row = log[i]
        assert row["tick"] == row["clock"] == first_tick and row["state"] == first
        assert row["cursor"] == first_end - 1 and row["queues"] == [queued, 0]
        assert row["frozen"] == 0 and row["life"] == BOTH
    assert log[4]["clock"] == first_tick + 1 and log[4]["queues"] == [0, 0]
    assert log[4]["life"] == (BOTH if winner is None else BOTH[:2])
    assert log[4]["state"] == first and log[4]["tick"] == first_tick
    assert log[5]["state"] == (6 if late else first) and log[5]["cursor"] == n - 1
    initial = [event for row in log[:8] for event in row["events"]]
    assert [i for i, *_ in initial] == list(range(n))
    assert [tag for _, tag, _ in initial] == [tag for tag, _ in signature]
    assert [len(row["events"]) for row in log[:8]] == [
        first_cursor + 1,
        queued,
        0,
        0,
        0,
        2 if late else 0,
        0,
        0,
    ]
    start = first_cursor + 1
    back = first_end if late else start
    for row, (lo, hi) in zip(
        log[8:],
        [
            (0, back),
            (back, n),
            (0, start),
            (start, first_end),
            (0, 0),
            (first_end, n),
            (0, 0),
            (0, 0),
        ],
        strict=True,
    ):
        assert [j for j, *_ in row["events"]] == list(range(lo, hi))
    assert log[8]["ranges"] == [(0, 8 if late else first_tick)]
    assert log[10]["ranges"] == [(0, first_tick)]
    assert log[12]["ranges"] == ([(first_end, points[1])] if len(points) == 2 else [])
    assert log[14]["ranges"] == []
    assert log[10]["life"] == BOTH and log[10]["turn"] == 0
    assert log[10]["state"] == log[0]["state"] and log[10]["team"] == log[0]["team"]
    assert log[-1]["clock"] == log[-1]["tick"] == points[-1]
    assert log[-1]["state"] == log[5]["state"]
    for i, row in enumerate(log):
        for j, tag, _ in row["events"]:
            assert 0 <= j < n and tag == signature[j][0]
        assert row["winner"] == (None if i < (5 if late else 1) else winner)
        assert row["turn"] == int(row["state"] == 6)
    decisions = [i for i, row in enumerate(log) if row["decisions"]]
    if winner is None:
        assert not decisions
        return
    assert decisions == ([5, 9, 13] if late else [1, 9, 11])
    teams = TEAMS if winner == 2 else [(i, winner) for i in (91, 92, 93)]
    for i in decisions:
        assert log[i]["decisions"] == [
            ("alive", BOTH[:2] if late else BOTH, teams, 2 if late else queued),
            ("result", winner),
        ], (key, i, log[i]["decisions"])


def play(path, source, key, packed):
    session = Playback(path)
    session.load(source, packed, key)
    session.step("frame")
    session.step("frame", 3 * T)
    session.step("toggle")
    for _ in range(4):
        session.step("frame", T + 1)
    for action in ("previous", "previous", "next", "next"):
        session.step(action)
        session.step("frame")
    verify(key, session.logs, source.loaded)
    return session.logs


def trial(path):
    files, recording, logs = {}, [], {}
    for base, extra in (("empty", "merged"), ("early", "prefix")):
        rows = room(path, base)
        records = {k: replay(path, k, rows) for k in (base, extra)}
        contrasts(base, records)
        recording.append((rows, records))
        # The second merged file is a separate manual flush of two pending records.
        files.update({k: record[1][0] for k, record in records.items()})
        gc.collect()
    source = Reader(path)
    files.update(controls(files))
    assert files.keys() == EXPECTED.keys()
    for key, packed in files.items():
        logs[key] = play(path, source, key, packed)
        gc.collect()
        print(
            key,
            "boundaries",
            len(logs[key]),
            "first",
            logs[key][1]["state"],
            "winner",
            logs[key][5]["winner"],
            flush=True,
        )
    return recording, files, logs


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", action="append", type=Path, required=True)
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    assert set(player_elf_machines(args.player).values()) == {62}
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    print("Linux", SHA256)
    original = trial(None)
    for path in args.player:
        print(
            "player",
            sha256(path.read_bytes()).hexdigest(),
            "None",
            3 if rustc_196(path) else 255,
            flush=True,
        )
        actual = trial(path)
        for i, (a, b) in enumerate(zip(original, actual, strict=True)):
            assert a == b, ("recording", "gzip", "playback")[i]
    print("PASS", len(args.player), "players, 4 recordings and 5 controls")


if __name__ == "__main__":
    main()
