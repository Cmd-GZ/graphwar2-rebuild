#!/usr/bin/env python3
"""Inspect natural execution prefixes that run out of events before the next state.

No replay is rewritten on disk. Commands drive the actual Linux reader, backend,
replay controls and client. FileAccess, profile, wall clock and seed are controlled.
"""

import argparse
from collections import Counter
from functools import partial
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path

from unicorn import UC_HOOK_CODE

from life_delivery_matrix import state
from player_machine import DI, SI, DX, player_elf_machines
from removal_replays import read, windows
from replay_catchup import math_bind
from replay_hole_census import snapshot
from replay_window_playback import Playback, Reader, T, TAGS


def checkpoints(rows):
    points = {rows[-1][0]}
    clips = {rows[-1][0]}
    for tick, name, v in rows:
        if name == "GameStateInfo":
            if v["game_state"] == "ExecutingResults":
                points.add(tick)
            elif v["game_state"] == "WaitingForFunctions":
                clips.add(tick)
        elif name == "EffectInfo" and v["effect_type"] == "ExplosionEffect":
            points.add(v["start_tick"] + 9)
    return sorted(points), sorted(clips)


def samples(folder):
    count = 0
    all_cases = []
    files = snapshot(folder)
    for p in files:
        rows = list(read(p))
        for a, i, b in windows(rows):
            count += 1
            if any(k == "GameStateInfo" for _, k, _ in rows[i + 1 : b]):
                continue
            assert b == len(rows)
            assert rows[i][2]["game_state"] == "ExecutingResults"
            assert any(k == "FunctionActive" for _, k, _ in rows[a:i])
            assert any(k == "FunctionPoints" for _, k, _ in rows[a:i])
            assert all(k == "LifeInfo" and not v["alive"] for _, k, v in rows[i + 1 :])
            assert all(x[0] <= y[0] for x, y in zip(rows, rows[1:]))
            points, clips = checkpoints(rows)
            start = rows[i][0]
            end = rows[-1][0]
            assert points[-2] == end == clips[-1]
            assert end < points[-1]
            assert points[-(2 + int(end > start))] == start
            [x] = [
                v["start_tick"]
                for _, k, v in rows[a:i]
                if k == "EffectInfo" and v["effect_type"] == "ExplosionEffect"
            ]
            assert x + 9 == points[-1]
            all_cases.append((p.read_bytes(), rows, i))
    assert (len(files), count, len(all_cases)) == (401, 1088, 18)
    assert Counter(len(rows) - i - 1 for _, rows, i in all_cases) == {0: 13, 1: 2, 2: 3}
    endings = Counter(
        k for _, rows, _ in all_cases for t, k, _ in rows if t == rows[-1][0]
    )
    assert endings == {
        "GameStateInfo": 13,
        "FunctionActive": 13,
        "EffectInfo": 27,
        "LifeInfo": 5,
    }
    gaps = [checkpoints(rows)[0][-1] - rows[-1][0] for _, rows, _ in all_cases]
    assert (min(gaps), max(gaps), gaps.count(50), gaps.count(60)) == (50, 734, 1, 1)
    return all_cases


class Trial(Playback):
    def alive(self, u, *_):
        assert u.reg_read(DI) == self.gsm
        self.decisions.append(("alive", *self.maps(), self.m.rq(self.queue + 48)))

    def snapshot(self, op):
        row = super().snapshot(op)
        live, stamps, delayed = state(self.m, self.life)
        assert sorted(live.items()) == row["life"] and not delayed
        row["death"] = sorted(stamps.items())
        return row

    def observe(self):
        self.writes = []
        m = self.m
        obstacle = (
            m.manager("obstacle_manager") if self.rebuilt else m.registry[11][-1] + 24
        )

        def observe(u, pc, size, kind):
            i = self.injected[-1][0] if self.injected else None
            clock = m.u32(self.tick + 64)
            if kind == "LifeInfo":
                assert u.reg_read(DI) == self.life
                self.writes.append(
                    (
                        len(self.logs),
                        i,
                        clock,
                        kind,
                        u.reg_read(SI) & 0xFFFFFFFF,
                        u.reg_read(DX) & 255,
                    )
                )
            else:
                assert u.reg_read(DI) == obstacle
                self.writes.append((len(self.logs), i, clock, kind, None, None))

        for pc, name, kind in (
            (0x454B40, "GraphwarLifeManager>::set_alive", "LifeInfo"),
            (0x3F1B30, "GraphwarObstacleManager>::destroy_obstacle", "DestroyObstacle"),
        ):
            addr = m.pick("::" + name) if self.rebuilt else pc
            m.uc.hook_add(UC_HOOK_CODE, observe, begin=addr, end=addr, user_data=kind)
        m.uc.ctl_flush_tb()


def play(path, reader, case):
    packed, rows, i = case
    first, end = rows[i][0], rows[-1][0]
    points, clips = checkpoints(rows)
    game = Trial(path)
    math_bind(game.m, path)
    game.call = partial(game.call, timeout_us=300_000_000)
    game.load_expected(reader, packed, len(rows), points, clips)
    game.observe()
    game.step("frame")
    for _ in points[1 : points.index(first) + 1]:
        game.step("next")
        game.step("frame")
    game.step("toggle")
    for _ in range(end - first + 1):
        game.step("frame", T + 1)
    game.step("frame")
    game.step("next")
    game.step("frame")
    game.step("next")
    game.step("previous")
    game.step("frame")
    return game.logs, game.writes


def verify(case, result):
    """Reconstruct boundaries from the uncompressed rows, independently of the guests."""
    _, rows, i = case
    logs, writes = result
    start, end = rows[i][0], rows[-1][0]
    points, _ = checkpoints(rows)
    future = points[-1]
    route = []
    for cp in points:
        if cp > start:
            break
        route.extend(
            [("next" if route else "open", cp, cp, True), ("frame", cp, cp, False)]
        )
    resume = len(route)
    route.append(("toggle", start, start, False))
    route += [("frame", tick, tick + 1, False) for tick in range(start, end + 1)]
    route += [
        ("frame", end + 1, end + 1, False),
        ("next", future, future, True),
        ("frame", future, future, False),
        ("next", future, future, False),
        ("previous", end, end, True),
        ("frame", end, end, False),
    ]
    assert len(logs) == len(route)
    cursor = 0
    old = 0
    for j, (rec, (op, tick, clock, jump)) in enumerate(zip(logs, route, strict=True)):
        if op == "previous":
            assert cursor == len(rows)
            cursor = 0
        assert (rec["op"], rec["tick"], rec["clock"]) == (op, tick, clock), ("clock", j)
        assert rec["calls"] == (
            ["P", "C"]
            if op == "frame"
            else ["next" if op == "open" else op] + ["I"] * jump
        )
        assert [tuple(r) for r in rec["ranges"]] == (
            [(cursor, tick)] if jump else []
        ), ("range", j)
        seq = []
        if jump or op == "frame":
            while cursor < len(rows) and rows[cursor][0] < tick + int(not jump):
                ts, key, _ = rows[cursor]
                seq.append((cursor, TAGS[key], old))
                cursor += 1
                if jump:
                    old = ts
        assert [tuple(x) for x in rec["events"]] == seq, ("dispatch", j)
        assert rec["cursor"] == cursor - 1
        old = tick
        assert (rec["frozen"] is None) == (resume <= j < len(logs) - 5)
        assert not rec["decisions"] and rec["winner"] is None
        if j >= resume - 1:
            assert rec["state"] == (4 if op == "previous" and end == start else 5), (
                "state",
                j,
            )
        if resume < j < len(logs) - 1:
            assert rec["queues"] == [0, 0], ("queue", j)
    assert cursor == len(rows)
    # For a same-tick cutoff opening already dispatched E on the paused frame.
    final = sum(t == end for t, _, _ in rows)
    assert len(logs[-1]["events"]) == final and logs[-1]["queues"] == [final, 0]
    assert logs[-2]["cursor"] == len(rows) - 1 - final
    assert sum(len(r["events"]) for r in logs) == 2 * len(rows)
    assert [n for rec in logs for n, _, _ in rec["events"]] == list(
        range(len(rows))
    ) * 2
    diffs = 0
    for key in ("life", "death", "turn", "team", "winner", "state", "cursor"):
        assert all(rec[key] == logs[-7][key] for rec in logs[-6:-2]), ("post-EOF", key)
    assert logs[-7]["team"] == logs[-1]["team"]
    assert logs[-7]["life"] == logs[-1]["life"]
    assert logs[-7]["turn"] == logs[-1]["turn"]
    # The callback probes start immediately after open. Earlier complete
    # turns serve as positive controls for obstacle writes on this same route.
    expected = [
        (j, idx, rows[idx][1])
        for j, rec in enumerate(logs)
        if j
        for idx, _, _ in rec["events"]
        if rows[idx][1] in ("LifeInfo", "DestroyObstacle")
    ]
    assert [(j, idx, kind) for j, idx, _, kind, _, _ in writes] == expected
    seen = []
    for j, index, clock, key, entity, alive in writes:
        if key == "LifeInfo":
            value = rows[index][2]
            assert (entity, alive) == (value["entity_id"], int(value["alive"]))
        if j < resume - 1 or (j == len(logs) - 2 and index < i):
            continue
        assert i < index < len(rows)
        assert rows[index][1] == key == "LifeInfo" and alive == 0
        assert rows[index][2]["entity_id"] == entity
        assert (
            dict(logs[j]["life"])[entity] == 0
            and dict(logs[j]["death"])[entity] == clock
        )
        seen.append((index, clock))
    forward = [(idx, rows[idx][0]) for idx in range(i + 1, len(rows))]
    rewind = [(idx, rows[idx - 1][0] if tick < end else tick) for idx, tick in forward]
    assert seen == forward + rewind, ("life callbacks", len(seen))
    # The 189/192 pair has a single target. Compare both writes above,
    # then only the last stamp per entity at each route's endpoint.
    first, second = {}, {}
    for (idx, x), (_, y) in zip(forward, rewind, strict=True):
        num = rows[idx][2]["entity_id"]
        first[num], second[num] = x, y
        diffs += int(x != y)
    for num in first:
        assert dict(logs[-7]["death"])[num] == first[num]
        assert dict(logs[-1]["death"])[num] == second[num]
    changed = {k for k in first if first[k] != second[k]}
    expected_stamps = dict(logs[-7]["death"])
    expected_stamps.update(second)
    assert expected_stamps == dict(logs[-1]["death"])
    counts = Counter(
        cases=1,
        different_stamps=len(changed),
        rows=len(rows),
        observations=len(logs),
        events=2 * len(rows),
        final=final,
        callbacks=len(writes),
        holes=sum(k == "DestroyObstacle" for _, _, k in expected),
        deaths=len(forward),
        earlier=diffs,
        started=int(start == end),
    )
    return counts


def controls(case):
    """Keep the previous events and explosion byte-exact. Vary only the tail."""
    raw, rows, i = case
    lines = gzip.decompress(raw).splitlines(keepends=True)
    assert len(lines) == len(rows) and rows[-1][1] == "LifeInfo"
    start = rows[i][0]
    effects = sorted(
        v["start_tick"] - start
        for t, k, v in rows
        if t == start and k == "EffectInfo" and v["effect_type"] == "DeathEffect"
    )
    if len(rows) == i + 3:
        assert rows[-2][1:] == rows[-1][1:]
        assert effects == [189] and [t - start for t, _, _ in rows[-2:]] == [189, 192]
        yield (
            "first",
            (
                gzip.compress(b"".join(lines[:-2] + lines[-1:]), mtime=0),
                rows[:-2] + rows[-1:],
                i,
            ),
        )
        return
    assert len(rows) == i + 2
    assert effects == [139, 162] and rows[-1][0] - start == 139
    assert lines[-1].endswith(b"\n")
    yield "drop", (gzip.compress(b"".join(lines[:-1]), mtime=0), rows[:-1], i)
    t, k, v = rows[-1]

    def line(ts, name, detail):
        return (
            json.dumps(
                {"tick": ts, "event": {name: detail}}, separators=(",", ":")
            ).encode()
            + b"\n"
        )

    old, new = (f'"tick":{u}'.encode() for u in (t, t + 1))
    assert lines[-1].count(old) == 1
    later = lines[:-1] + [lines[-1].replace(old, new)]
    yield (
        "later",
        (gzip.compress(b"".join(later), mtime=0), rows[:-1] + [(t + 1, k, v)], i),
    )
    new = t, "GameStateInfo", {"game_state": "EndingGame"}
    yield (
        "ending",
        (gzip.compress(b"".join(lines + [line(*new)]), mtime=0), rows + [new], i),
    )


def control_result(case, source, key, other, result):
    _, rows, _ = case
    logs, _ = source
    trace, _ = result
    end, _, final = rows[-1]
    entity = final["entity_id"]
    a, b = logs[-7], trace[-7]
    # The last ordinary checkpoint stays fixed in each group.
    assert logs[-4]["tick"] == trace[-4]["tick"]
    assert dict(a["death"])[entity] == end and dict(a["life"])[entity] == 0
    if key == "first":
        assert verify(other, result)["deaths"] == 1
        assert checkpoints(rows) == checkpoints(other[1])
        assert len(logs) == len(trace)
        for field in (
            "tick",
            "clock",
            "winner",
            "state",
            "life",
            "team",
            "death",
            "turn",
            "queues",
        ):
            assert a[field] == b[field] and logs[-1][field] == trace[-1][field]
        assert dict(logs[-2]["life"])[entity] == 0
        assert dict(trace[-2]["life"])[entity] == 1
        assert entity not in dict(trace[-2]["death"])
    elif key in ("drop", "later"):
        counts = verify(other, result)
        assert counts["deaths"] == int(key == "later")
        if key == "drop":
            assert entity not in dict(b["death"]) and dict(b["life"])[entity] == 1
        else:
            assert a["life"] == b["life"] and dict(b["death"])[entity] == end + 1
    else:
        assert key == "ending"
        assert a["winner"] is None and a["state"] == 5
        assert b["winner"] is not None and b["state"] == 6
        assert [d[0] for d in b["decisions"]] == ["alive", "result"]
        assert a["life"] == b["life"] and a["death"] == b["death"]
        assert trace[-1]["winner"] == b["winner"] and trace[-1]["state"] == 6
    try:
        verify(case, result)
    except AssertionError:
        pass
    else:
        raise AssertionError("tail modification not detected")


def encode(data):
    return json.dumps(
        data, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def run(args):
    import io
    from contextlib import redirect_stdout

    cases = samples(args.snapshot)
    players = args.player
    if players:
        assert set(player_elf_machines(players).values()) == {62}
    inputs = [(p, Reader(p)) for p in [None, *players]]
    counts = Counter()
    digest = sha256()
    tested = 0
    for n, case in enumerate(cases):
        _, rows, i = case
        gap = checkpoints(rows)[0][-1] - rows[-1][0]
        if args.focus and gap not in (50, 60):
            continue
        originals = {}
        for player, reader in inputs:
            trials = [("natural", case)]
            if args.negative and gap in (50, 60):
                trials.extend(controls(case))
            for key, other in trials:
                gc.collect()
                with redirect_stdout(io.StringIO()):
                    trace = play(player, reader, other)
                if key == "natural":
                    stats = verify(case, trace)
                    if args.negative:
                        logs, writes = trace
                        altered = [*logs[:-1], dict(logs[-1], team=[[9, 9]])]
                        assert altered[-1]["team"] != logs[-1]["team"]
                        try:
                            verify(case, (altered, writes))
                        except AssertionError:
                            pass
                        else:
                            raise AssertionError("altered team after rewind")
                    source = trace
                else:
                    control_result(case, source, key, other, trace)
                value = encode(trace)
                if player is None:
                    originals[key] = value
                    if key == "natural":
                        counts.update(stats)
                        digest.update(bytes.fromhex(sha256(value).hexdigest()))
                    else:
                        tested += 1
                else:
                    assert originals[key] == value, ("trace mismatch", n, key)
        print(
            "checked",
            n,
            "gap",
            gap,
            "rows",
            len(rows),
            "steps",
            stats["observations"],
            flush=True,
        )
    assert tested == 4 * int(args.negative)
    expected = (
        dict(
            cases=2,
            different_stamps=0,
            callbacks=48,
            holes=0,
            rows=760,
            observations=355,
            events=1520,
            final=2,
            deaths=3,
            earlier=1,
            started=0,
        )
        if args.focus
        else dict(
            cases=18,
            different_stamps=2,
            callbacks=374,
            holes=4,
            rows=4561,
            observations=1702,
            events=9122,
            final=58,
            deaths=8,
            earlier=3,
            started=13,
        )
    )
    assert dict(counts) == expected
    print("natural", dict(counts), digest.hexdigest())
    print("PASS original=1 players=", len(players), "controls=", tested)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument(
        "--focus", action="store_true", help="only the 50- and 60-tick gaps"
    )
    parser.add_argument(
        "--negative",
        action="store_true",
        help="also run four controlled suffix variants",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    run(args)


if __name__ == "__main__":
    main()
