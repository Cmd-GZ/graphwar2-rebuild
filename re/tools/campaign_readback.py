"""Read controlled, whole level_0 files through the real replay and client.

Use with the room/recorder producer. The controls are not a general replay model.
"""

import gzip
from hashlib import sha256
import json

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RBX

from campaign_contacts import vectors
from player_machine import DI, SP
from replay_receipt_guest import Sample
from replay_window_playback import TAGS, T


class CampaignPlayback(Sample):
    """Reuse the receipt observer, including its checks between repeated deaths."""

    def check_clock(self, u, *_):
        # 0x3d63ad has just written [rbx+88] after dispatch in states below 2.
        if not self.logs:
            base = u.reg_read(UC_X86_REG_RBX)
            assert base == self.m.registry[0][-1]
            self.clock_writes.append((len(self.injected), self.m.u32(base + 88)))

    def record(self, u, pc, *args):
        super().record(u, pc, *args)
        if args[-1] == "E" and not self.logs and not self.rebuilt:
            # The Linux runtime exposes the registry even during backend startup.
            clock = self.m.registry[0][-1] + 24
            self.opening_clocks.append(self.m.u32(clock + 64))

    def alive(self, u, *_):
        m = self.m
        assert u.reg_read(DI) == self.gsm and m.u32(self.gsm + 280) == self.shots
        assert self.rebuilt or m.rq(u.reg_read(SP)) == 0x47813B
        self.decisions.append(("alive", *self.maps(), m.rq(self.queue + 48)))


def schedule(points, seek):
    yield "open", 4, 4
    yield "frame", 4, 4
    if seek:
        for at in points[1:]:
            yield "next", at, at
            yield "frame", at, at
    else:
        yield "toggle", 4, 4
        for tick in range(4, points[-1]):
            yield "frame", tick, tick + 1
        yield "frame", points[-1], points[-1]
    yield "frame", points[-1], points[-1]


def verify_ticks(run, end, due, delayed, copies):
    shots, rows = run.shots, run.lines
    ticks = [r["tick"] for r in rows]
    assert all(type(t) is int for t in ticks)
    assert ticks[:60] == [1] + [3 if delayed else 2] * 6 + [2] * 47 + [3] * 6
    if not run.rebuilt:
        assert run.opening_clocks == [0, *ticks[:59]]
        assert run.clock_writes == list(enumerate(ticks[:35], 1))
    assert ticks[60:] == (
        ([4] * 4 if shots == 1 else [4] * 3 + [270] * 4 + [271] * 6 + [272] * 4)
        + [due] * copies
        + [end] * 2
    )
    return ticks


def verify(run, points, seek, delayed, copies):
    shots, rows, end = run.shots, run.lines, points[-1]
    due = 141 if shots == 1 else 409
    ticks = verify_ticks(run, end, due, delayed, copies)
    expected = []
    life = [(92, 1), (93, 1)]
    team = [(90, 0), (92, 0), (93, 1)]
    index = player = turn = 0
    phase, death = None, {}
    for k, (row, (op, tick, clock)) in enumerate(
        zip(run.logs, schedule(points, seek), strict=True)
    ):
        jump = op in ("open", "next")
        assert (row["op"], row["tick"], row["clock"]) == (op, tick, clock)
        assert row["calls"] == (
            ["next", "I"] if jump else ["toggle"] if op == "toggle" else ["P", "C"]
        )
        assert row["ranges"] == ([(index, tick)] if jump else [])
        assert row["frozen"] == (0 if seek or k < 2 else None)
        assert row["elapsed"] == (clock - 2) * T
        assert row["base"] == -(clock - 2 if seek else 2) * T
        assert row["ns"] == (0 if seek else (clock - 4) * (T + 1))
        # Consume in file order. The opening prefix may run backwards in time.
        batch = []
        limit = tick if jump else tick + 1
        while index < len(rows) and ticks[index] < limit:
            [(name, body)] = rows[index]["event"].items()
            batch.append((index, TAGS[name], player))
            if name == "GameStateInfo":
                phase = body["game_state"]
            elif name == "TurnCountInfo":
                turn = body["turn_count"]
            elif name == "LifeInfo" and not body["alive"]:
                assert body == {"entity_id": 93, "alive": False} and ticks[index] == due
                stamp = player if jump else tick
                expected.append((stamp, ["life", 93, False]))
                life, death = [(92, 1), (93, 0)], {93: stamp}
            if jump:
                player = ticks[index]
            index += 1
        assert row["events"] == batch and row["cursor"] == index - 1
        player = tick
        assert row["life"] == life and row["death"] == death and row["team"] == team
        assert row["turn"] == turn
        assert (
            row["state"]
            == {
                "WaitingForFunctions": 2,
                "SynchronizingResults": 4,
                "ExecutingResults": 5,
                "EndingGame": 6,
            }[phase]
        )
        ending = k >= len(run.logs) - 2
        assert row["winner"] == (0 if ending else None)
        queued = len(batch) if op == "frame" and tick == clock else 0
        if op == "toggle" or k == len(run.logs) - 1:
            queued = run.logs[k - 1]["queues"][0]
        assert row["queues"] == [queued, 0]
        decision = [("alive", life, team, 2), ("result", 0)]
        assert row["decisions"] == (decision if k == len(run.logs) - 2 else [])
    assert index == len(rows) and phase == "EndingGame" and turn == shots
    assert run.applied == expected and len(expected) == copies
    stamps = [stamp for stamp, _ in run.applied]
    assert stamps == (
        [(4 if shots == 1 else 272) if seek else due] + [due] * (copies - 1)
    )
    return stamps


def play(path, source, blob, shots, delayed, copies, seek, expected_points):
    if not __debug__:
        raise RuntimeError("campaign playback requires assertions")
    assert type(shots) is type(copies) is int and shots in (1, 2) and copies in (1, 2)
    assert type(seek) is type(delayed) is bool
    points = [4, 219, 270] if shots == 1 else [4, 219, 272, 487, 538]
    clips = [2, 270] if shots == 1 else [2, 270, 538]
    run = CampaignPlayback(path)
    run.shots, run.opening_clocks, run.decoded = shots, [], []
    if path is None:
        run.clock_writes = []
        run.m.uc.hook_add(UC_HOOK_CODE, run.check_clock, begin=0x3D63B0, end=0x3D63B0)
        run.m.uc.ctl_flush_tb()
    for line in gzip.decompress(blob).splitlines():
        row = json.loads(line)
        life = row["event"].get("LifeInfo")
        event = ["life", life["entity_id"], life["alive"]] if life else ["other"]
        run.decoded.append((row["tick"], event))
    points_seen = vectors(run.m, path)
    run.load_expected(source, blob, (66 if shots == 1 else 79) + copies, points, clips)
    run.observe()
    for op, _, clock in schedule(points, seek):
        if op != "open":
            delta = clock - run.logs[-1]["clock"] if not seek else 0
            run.step(op, delta * (T + 1))
    assert points_seen == expected_points, ("playback points", len(points_seen))
    stamps = verify(run, points, seek, delayed, copies)
    payload = json.dumps((run.logs, run.applied), separators=(",", ":"), sort_keys=True)
    return len(run.logs), stamps, sha256(payload.encode("ascii")).hexdigest()
