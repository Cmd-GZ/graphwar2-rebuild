"""Play the 16 interrupted guest recordings in full, without altering the bytes.

Use the supplied Linux x86-64 guest for recording. Replay each gzip both
linearly and by checkpoint in independent guest sessions. Inspect queued events
at frame boundaries and before final notifications. Only the guest drains them.
"""

import argparse
import gc
from hashlib import sha256
from copy import deepcopy
from types import SimpleNamespace
from pathlib import Path
from struct import unpack

from game_client_oracle import HIGH
from linux_oracle import REF_DIR, SHA256, emu
from player_machine import player_elf_machines
from replay_hole_delivery import pending
from replay_receipt_guest import Sample
from replay_stop_boundary import (
    CIRCLE,
    DEAD,
    LOST,
    downstream,
    guest,
    projections,
    unpack as inflate,
    verify_projection,
)
from replay_window_playback import Reader, STATES, T, TAGS
from room_cycle_oracle import RoomSnapshot, digest

CARVE = ["hole", *unpack("<3Q", CIRCLE)]
KILL = ["life", 95, False]


def label(event):
    if event == DEAD:
        return KILL
    if "DestroyObstacle" in event:
        return CARVE
    return ["other"]


def notice(event):
    """Only compare live payload fields for the final notifications."""
    [(name, data)] = event.items()
    if name == "GameStateInfo":
        return TAGS[name], STATES.index(data["game_state"])
    if name == "LifeInfo":
        assert event == DEAD
        return TAGS[name], (95, 0)
    if name == "DestroyObstacle":
        return TAGS[name], CIRCLE
    return TAGS[name], None


class Cut(Sample):
    def fifo(self):
        m = self.m
        cap, ptr, head, n = unpack("<4Q", m.rd(self.queue + 24, 32))
        assert n <= cap and n <= 10
        result = []
        for j in range(n):
            p = ptr + 72 * ((head + j) % cap)
            tag, data = m.rq(p) - HIGH, None
            if tag == TAGS["GameStateInfo"]:
                data = m.rd(p + 8, 1)[0]
            elif tag == TAGS["LifeInfo"]:
                data = unpack("<IB", m.rd(p + 8, 5))
            elif tag == TAGS["DestroyObstacle"]:
                data = bytes(m.rd(p + 8, 24))
            result.append((tag, data))
        return result

    def terrain(self):
        # Compare full masks. Count writes only after the opening prefix.
        n = sum(event == CARVE for _, event in getattr(self, "applied", ()))
        grid = RoomSnapshot.grid(self.m, self.m.rq(self.obstacle + 24))
        assert grid == self.surfaces.setdefault(n, bytes(grid))
        return n

    def snapshot(self, op):
        row = super().snapshot(op)
        if op == "open":
            # manager() invokes guest code. Do not call it recursively inside hooks.
            self.obstacle = (
                self.m.manager("obstacle_manager")
                if self.rebuilt
                else self.m.registry[11][-1] + 24
            )
        assert not pending(self.m, self.obstacle)
        row["fifo"] = self.fifo()
        row["paint"] = self.terrain()
        return row

    def record(self, u, pc, *args):
        super().record(u, pc, *args)
        if args[-1] == "E" and hasattr(self, "applied"):
            i, _, tick = self.injected[-1]
            event = self.lines[i]["event"]
            if event == LOST or label(event) != ["other"]:
                # Values at the next inbound event, before it runs.
                self.before.append(
                    (
                        i,
                        self.m.u32(self.tick + 64),
                        tick,
                        self.m.rd(self.gsm + 288, 1)[0],
                        self.fifo(),
                        len(self.applied),
                        self.terrain(),
                    )
                )


def schedule(points, seek):
    begin, end = points[0], points[-1]
    yield "open", begin, begin
    yield "frame", begin, begin
    if seek:
        for t in points[1:]:
            yield "next", t, t
            yield "frame", t, t
        yield "next", end, end  # Already at the last checkpoint.
        yield "frame", end, end
    else:
        yield "toggle", begin, begin
        for t in range(begin, end + 4):
            yield "frame", t, t + 1


def verify(run, hole, seek):
    points, rows = run.points, run.lines
    i, state, previous = 0, None, 0
    fifo, applied, before, stamps = [], [], [], {}
    full = {92: 1, 93: 1, 95: 1, 96: 1} if hole else {93: 1, 95: 1}
    paint = 0
    for log, (op, tick, clock) in zip(run.logs, schedule(points, seek), strict=True):
        assert (log["op"], log["tick"], log["clock"]) == (op, tick, clock)
        jump = op == "open" or (op == "next" and tick > previous)
        assert log["ranges"] == ([(i, tick)] if jump else [])
        assert log["calls"] == (
            ["next", "I"] if jump else ["P", "C"] if op == "frame" else [op]
        )
        paused = seek or op == "open" or (op == "frame" and clock == tick)
        assert log["frozen"] == (0 if paused else None)
        batch = []
        limit = tick - 1 if jump else tick if op == "frame" else -1
        while i < len(rows) and rows[i]["tick"] <= limit:
            at, event = rows[i]["tick"], rows[i]["event"]
            tag = TAGS[next(iter(event))]
            batch.append((i, tag, previous))
            effect = label(event)
            if effect != ["other"] or event == LOST:
                now = previous if jump else tick
                before.append(
                    (i, now, previous, state, fifo.copy(), len(applied), paint)
                )
                if effect == CARVE:
                    paint += 1
                elif effect == KILL:
                    stamps[95] = now
                    full[95] = 0
                if effect != ["other"]:
                    applied.append((now, effect))
            if "GameStateInfo" in event:
                state = STATES.index(event["GameStateInfo"]["game_state"])
            if jump:
                previous = at
                fifo = []
            else:
                fifo.append(notice(event))
            i += 1
        if jump or clock > tick:
            fifo = []
        assert log["cursor"] == i - 1 and log["events"] == batch
        assert log["state"] == state and log["turn"] == 0
        assert log["winner"] is None and not log["decisions"]
        assert log["queues"] == [len(fifo), 0] and log["fifo"] == fifo
        assert log["death"] == stamps and log["life"] == sorted(full.items())
        assert log["paint"] == paint
        previous = tick
    assert i == len(rows) and run.applied == applied and run.before == before


def play(path, reader, surfaces, recording, hole, seek):
    blob, rows = recording
    last = rows[-1]["tick"]
    points = [7] if last == 7 else sorted({8, last, 92 if hole else 207})
    run = Cut(path)
    run.surfaces, run.before = surfaces, []
    run.decoded = [(r["tick"], label(r["event"])) for r in rows]
    run.load_expected(reader, blob, len(rows), points, [6, last])
    assert run.lines == rows
    run.observe()
    for op, tick, clock in schedule(points, seek):
        if op != "open":
            run.step(op, (clock - tick) * (T + 1))
    verify(run, hole, seek)
    return run.logs, run.applied, run.before


def record(hole, due):
    stream = downstream(hole)
    records = [
        guest(stream, hole, cut, "eof" if eof else "exit", key)
        for cut, key, eof in projections(due)
    ]
    verify_projection(records, hole, due)
    a, b = [inflate(blob).splitlines(keepends=True) for blob, _ in records[6:]]
    assert a == b[:-2] + b[-2:][::-1]
    return records


def controls(runs, cases):
    """Mutate copies of observations without changing either input or guest code."""
    count = 0
    for hole, due, end in ((False, 144, 207), (True, 83, 92)):
        for idx in (4, 6):
            logs, applied, before = runs[hole, idx, True]
            run = SimpleNamespace(
                lines=cases[hole][idx][1],
                points=[8, due if idx == 6 else due + 2, end],
                logs=logs,
                applied=applied,
                before=before,
            )
            verify(run, hole, True)
            edits = [
                lambda c: c.logs[-1].update(winner=0),
                lambda c: c.logs[3]["events"].pop(),
                lambda c: c.before.pop(),
                lambda c: c.logs[3].update(paint=4, death={95: 1}),
                lambda c: c.logs[3]["fifo"].reverse()
                if idx == 6
                else c.applied.__setitem__(0, (due, c.applied[0][1])),
            ]
            for change in edits:
                other = deepcopy(run)
                change(other)
                try:
                    verify(other, hole, True)
                except AssertionError:
                    count += 1
                else:
                    raise AssertionError((hole, idx, change))
    print("PASS", count, "mutations rejected")


def trial(path, cases, surfaces, reference=None):
    reader = Reader(path)
    runs = {}
    for hole, records in cases.items():
        for idx, recording in enumerate(records):
            for seek in (False, True):
                gc.collect()
                key = (hole, idx, seek)
                runs[key] = play(path, reader, surfaces, recording, hole, seek)
                logs, applied, before = runs[key]
                if reference is not None:
                    assert runs[key] == reference[key], key
                print(
                    "hole" if hole else "life",
                    idx,
                    "seek" if seek else "linear",
                    len(logs),
                    [t for t, _ in applied],
                    logs[-1]["state"],
                    [r[3] for r in before],
                    flush=True,
                )
        for seek in (False, True):
            assert runs[hole, 1, seek] == runs[hole, 2, seek]
    assert [digest(surfaces[i]) for i in range(3)] == [
        "8a8ba32e5797973a",
        "a8c8c545f2825af7",
        "40a2f096468d4df6",
    ]
    counts = [
        sum(len(logs) for (_, _, s), (logs, *_) in runs.items() if s == seek)
        for seek in (False, True)
    ]
    print("PASS", len(runs), "sessions, snapshots", *counts, "(linear, seek)")
    return runs


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--player", type=Path, action="append", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("assertions required")
    if args.player:
        assert set(player_elf_machines(args.player).values()) == {62}
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    print("Linux", SHA256)
    cases = {hole: record(hole, due) for hole, due in ((False, 144), (True, 83))}
    assert len({blob for records in cases.values() for blob, _ in records}) == 14
    surfaces = {}
    original = trial(None, cases, surfaces)
    controls(original, cases)
    for path in args.player:
        print("player", sha256(path.read_bytes()).hexdigest())
        trial(path, cases, surfaces, original)


if __name__ == "__main__":
    main()
