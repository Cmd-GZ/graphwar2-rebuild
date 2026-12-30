#!/usr/bin/env python3
"""Play the three complete removal recordings in Linux guest memory.

No files are created. FileAccess, clock, RandomState and profile are controlled.
The control recompresses the recording without one of two identical deaths.
Only aggregate counts, relative ticks and trace hashes leave the guest harness.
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
from linux_oracle import LinuxOracle
from player_machine import DI, SI, DX, player_elf_machines
import removal_replays as raw
from replay_catchup import math_bind
from replay_removal_chain import census, trace_removal
from replay_hole_census import snapshot as snapshot_files
from replay_window_playback import Playback, Reader, T, TAGS


def candidates(root):
    hits = census(root)
    seen = set()
    for path in snapshot_files(root):
        if not any(path.name == name for name, start in hits):
            continue
        rows = list(raw.read(path))
        for a, i, b in raw.windows(rows):
            if (path.name, rows[i][0]) not in hits:
                continue
            t = rows[i][0]
            end = next(j for j in range(i + 1, b) if rows[j][1] == "GameStateInfo")
            stop = next(u - t for u, k, v in rows[i:end] if k == "EntityRemoved")
            assert stop not in seen
            seen.add(stop)
            yield stop, path.read_bytes(), rows, i, end
    assert seen == {0, 91, 579}


def cp(rows):
    pts = {rows[-1][0]}
    clip = {rows[-1][0]}
    for t, k, v in rows:
        if k == "GameStateInfo":
            if v["game_state"] == "ExecutingResults":
                pts.add(t)
            elif v["game_state"] == "WaitingForFunctions":
                clip.add(t)
        elif k == "EffectInfo" and v["effect_type"] == "ExplosionEffect":
            pts.add(v["start_tick"] + 9)
    return sorted(pts), sorted(clip)


class Probe(Playback):
    def alive(self, u, *_):
        assert u.reg_read(DI) == self.gsm
        self.decisions.append(("alive", *self.maps(), self.m.rq(self.queue + 48)))

    def record(self, u, pc, *args):
        if args[-1] == "E":
            self.flush()
        super().record(u, pc, *args)
        if args[-1] == "E" and hasattr(self, "watched"):
            i, tag, _ = self.injected[-1]
            self.idx = i

    def flush(self):
        if not getattr(self, "pending", None):
            return
        kind, num, clock = self.pending
        live, stamps, pending = state(self.m, self.life)
        assert not pending
        if kind == "remove":
            assert num not in live and num not in stamps
        else:
            assert live[num] == int(kind == "live")
            assert stamps.get(num) == (clock if kind == "dead" else None)
        self.pending = None

    def snapshot(self, op):
        self.flush()
        row = super().snapshot(op)
        live, stamps, delayed = state(self.m, self.life)
        assert sorted(live.items()) == row["life"] and not delayed
        row["death"] = stamps
        return row

    def observe(self):
        self.watched = []
        self.idx = None
        self.pending = None
        m = self.m

        def receive(kind, u):
            assert u.reg_read(DI) == self.life
            clock = m.u32(self.tick + 64)
            if kind == "remove":
                p = u.reg_read(SI)
                assert m.rq(p) == (1 << 63) + 14
                num = m.u32(p + 8)
            else:
                kind = "live" if u.reg_read(DX) & 255 else "dead"
                num = u.reg_read(SI) & 0xFFFFFFFF
            ptr = m.rq(self.life + 16) + 24
            live = {m.u32(b): m.rd(b + 4, 1)[0] for b in LinuxOracle.buckets(m, ptr, 8)}
            stamps = {
                m.u32(b): m.u32(b + 4) for b in LinuxOracle.buckets(m, ptr + 48, 8)
            }
            if self.pending:
                k0, n0, t0 = self.pending
                if k0 == "remove":
                    assert n0 not in live and n0 not in stamps
                else:
                    assert live[n0] == int(k0 == "live")
                    assert stamps.get(n0) == (t0 if k0 == "dead" else None)
            self.watched.append(
                (
                    len(self.logs),
                    self.idx,
                    kind,
                    num,
                    clock,
                    live.get(num),
                    stamps.get(num),
                )
            )
            self.pending = (kind, num, clock)

        for pc, name, kind in (
            (0x454420, "handle_entity_removed_event", "remove"),
            (0x454B40, "set_alive", "life"),
        ):
            addr = m.pick("::GraphwarLifeManager>::" + name) if self.rebuilt else pc
            m.uc.hook_add(
                UC_HOOK_CODE,
                lambda u, p, n, k: receive(k, u),
                begin=addr,
                end=addr,
                user_data=kind,
            )
        m.uc.ctl_flush_tb()


def insertion_order(data, seek, watched, records):
    """Track both local and received insertions, independent of final contents."""
    stop, _, rows, start, end = data
    clock = rows[start][0]
    recorded = [v["entity_id"] for _, k, v in rows[start:end] if k == "EntityRemoved"]
    soldiers = {
        v["soldier_id"]
        for _, k, v in rows[:start]
        if k == "SoldierInfo" and v["player_id"] == recorded[0]
    }
    assert len(soldiers) == 2
    visits, writes = records
    assert [i for _, i in writes] == [i for _, i, *_ in visits]
    assert [i for origin, i in writes if origin == "wire"] == recorded
    assert Counter(i for origin, i in writes if origin == "local") == Counter(soldiers)
    assert [(t, n, live.get(n), deaths.get(n)) for t, n, live, deaths, _ in visits] == [
        (time, num, alive, stamp)
        for _, idx, kind, num, time, alive, stamp in watched
        if idx >= start and kind == "remove"
    ]
    order = "".join(("R" if owner == "wire" else "L") for owner, _ in writes)
    expected = (
        "RLL" + "R" * (len(recorded) - 1)
        if seek and stop
        else "R" * len(recorded) + "LL"
    )
    assert order == expected

    offsets = tuple(t - clock for t, *_ in visits)
    expected_clocks = {
        (0, False): (1,) * 7,
        (0, True): (1,) * 7,
        (91, False): (92,) * 8,
        (91, True): (0,) * 3 + (91,) * 5,
        (579, False): (580,) * 7,
        (579, True): (335,) * 3 + (579,) * 4,
    }
    assert offsets == expected_clocks[stop, seek]
    return order, offsets, visits, writes


def play(path, reader, data, seek):
    stop, blob, rows, i, end = data
    game = Probe(path)
    pts, clips = cp(rows)
    math_bind(game.m, path)
    game.call = partial(game.call, timeout_us=300_000_000)
    game.load_expected(reader, blob, len(rows), pts, clips)
    game.observe()
    m = game.m
    m.queue, m.tick = game.queue, game.tick
    if path:
        m.qadd = m.pick("::GraphwarEventQueue>::add_event")
        m.remote = m.pick("::GraphwarRemoteEventHandler>::handle_server_remote_event")
    queues = trace_removal(m, path, game.life)
    game.step("frame")
    if seek:
        for _ in pts[1:]:
            game.step("next")
            game.step("frame")
    else:
        game.step("toggle")
        for _ in range(pts[-1] - pts[0]):
            game.step("frame", T + 1)
        game.step("frame")
    game.step("frame")
    insertions = insertion_order(data, seek, game.watched, queues)
    return (game.logs, game.watched), insertions


def shorter(data):
    stop, blob, rows, i, end = data
    assert stop == 579
    lines = gzip.decompress(blob).splitlines(keepends=True)
    assert lines[i + 2] == lines[i + 3]
    assert lines[i + 2] != lines[i + 1]
    assert rows[i + 2] == rows[i + 3] and rows[i + 2][1] == "LifeInfo"
    lines.pop(i + 3)
    shorter_blob = gzip.compress(b"".join(lines), mtime=0)
    return stop, shorter_blob, rows[: i + 3] + rows[i + 4 :], i, end - 1


# Paths are keyed only by the relative removal tick, which is unique here.
# File length, execution event, relative standard checkpoints, winner, turn count.
EXPECTED = {
    0: (233, 218, [0, 329, 384], 0, 1),
    91: (234, 220, [0, 626, 670], 1, 1),
    579: (284, 270, [-1860, -1712, -1120, 0, 134, 732, 777], 1, 2),
}


def verify(data, seek, traces, drop):
    stop, _, rows, i, end = data
    logs, watch = traces
    n, index, relative, winner, turn = EXPECTED[stop]
    assert len(rows) == n - int(drop) and i == index and end == len(rows) - 1
    assert not drop or stop == 579
    t = rows[i][0]
    pts, _ = cp(rows)
    assert [x - t for x in pts] == relative
    assert all(a[0] <= b[0] for a, b in zip(rows, rows[1:]))
    assert rows[-1][2]["game_state"] == "EndingGame"
    assert [x[1] for x in rows[-2:]] == ["TurnCountInfo", "GameStateInfo"]
    assert rows[-2][0] == rows[-1][0] == pts[-1]
    a, b = pts[0], pts[-1]
    plan = [("open", a, a), ("frame", a, a)]
    if seek:
        for p in pts[1:]:
            plan.extend([("next", p, p), ("frame", p, p)])
    else:
        plan.append(("toggle", a, a))
        plan.extend(("frame", x, x + 1) for x in range(a, b))
        plan.append(("frame", b, b))
    plan.append(("frame", b, b))
    pos = 0
    for log, (op, tick, clock) in zip(logs, plan, strict=True):
        assert (log["op"], log["tick"], log["clock"]) == (op, tick, clock)
        jump = op in ("open", "next")
        assert log["calls"] == (
            ["next", "I"] if jump else ["P", "C"] if op == "frame" else ["toggle"]
        )
        assert log["ranges"] == ([(pos, tick)] if jump else [])
        applied = []
        while pos < len(rows) and rows[pos][0] < tick + int(not jump):
            applied.append((pos, TAGS[rows[pos][1]]))
            pos += 1
        assert [(j, n) for j, n, _ in log["events"]] == applied
        assert log["cursor"] == pos - 1
    assert pos == len(rows)
    assert logs[-1]["state"] == 6 and logs[-1]["winner"] == winner
    assert logs[-1]["turn"] == turn and logs[-1]["queues"] == [2, 0]
    assert [bool(r["decisions"]) for r in logs] == [False] * (len(logs) - 2) + [
        True,
        False,
    ]
    assert logs[-2]["decisions"][-1] == ("result", winner)
    # Every stored EntityRemoved is dispatched. Player removal additionally
    # triggers both owned soldiers. Check multiplicities without requiring
    # a particular hash iteration order for those two callbacks.
    life = [
        (idx, num, clock - t)
        for _, idx, k, num, clock, _, _ in watch
        if idx >= i and k == "dead"
    ]
    removed = [
        (num, clock - t, v, None if stamp is None else stamp - t)
        for _, idx, k, num, clock, v, stamp in watch
        if idx >= i and k == "remove"
    ]
    ids = [v["entity_id"] for _, k, v in rows[i:end] if k == "EntityRemoved"]
    owner = ids[0]
    soldiers = {
        v["soldier_id"]
        for _, k, v in rows[:i]
        if k == "SoldierInfo" and v["player_id"] == owner
    }
    assert len(soldiers) == 2
    assert Counter(x[0] for x in removed) == Counter(ids) + Counter(soldiers)
    expected = {0: [1] * 7, 91: [0] * 3 + [91] * 5, 579: [335] * 3 + [579] * 4}
    assert [x[1] for x in removed] == (
        expected[stop] if seek else [stop + 1] * (len(ids) + 2)
    )
    stamps = [x[2] for x in life]
    entries = sorted(x[3] for x in removed if x[3] is not None)
    if stop == 579:
        assert stamps == ([134, 242, 335] if seek else [242, 335, 335])[: 3 - int(drop)]
        assert [(j, num) for j, num, _ in life] == [
            (j, rows[j][2]["entity_id"]) for j in range(i + 1, i + 4 - int(drop))
        ]
        assert all(not rows[j][2]["alive"] for j, _, _ in life)
        assert {num for j, num, _ in life} == soldiers
        assert entries == [stamps[0], stamps[-1]]
        # The first removal consumes the latest stamp for this soldier.
        remaining = {num: when for _, num, when in life}
        for num, _, _, before in removed:
            assert before == remaining.pop(num, None)
        assert not remaining
    else:
        assert not life and not entries
    return len(logs), len(rows), stamps, [x[1] for x in removed], entries, winner


def final(traces):
    last = traces[0][-1]
    return {
        k: last[k]
        for k in (
            "tick",
            "clock",
            "life",
            "death",
            "team",
            "state",
            "winner",
            "turn",
            "queues",
        )
    }


def reject_swapped_deaths(data, seek, pair, insertions):
    """Keep the same times and final state, but switch their owners."""
    logs, seen = pair
    watch = list(seen)
    a, b = [
        i
        for i, row in enumerate(watch)
        if row[1] >= data[3] and row[2] == "remove" and row[-1] is not None
    ]
    first, second = watch[a][-1], watch[b][-1]
    assert first != second and watch[a][3] != watch[b][3]
    watch[a] = (*watch[a][:-1], second)
    watch[b] = (*watch[b][:-1], first)
    for fn, args in (
        (verify, (data, seek, (logs, watch), False)),
        (insertion_order, (data, seek, watch, insertions[2:])),
    ):
        try:
            fn(*args)
        except AssertionError:
            continue
        raise AssertionError(f"{fn.__name__} accepted swapped death times")


def inspect(path, cases, negative):
    source = Reader(path)
    out = {}
    for data in cases:
        stop = data[0]
        for seek in (True, False):
            gc.collect()
            pair, insertions = play(path, source, data, seek)
            summary = verify(data, seek, pair, False)
            key = (stop, seek)
            out[key] = pair
            out[stop, seek, "sources"] = insertions
            print(
                "first-removal",
                stop,
                "jump" if seek else "linear",
                *insertions[:2],
                flush=True,
            )
            if not seek:
                assert final(out[stop, True]) == final(pair)
            print("natural", *key, *summary, flush=True)
            if negative and stop == 579:
                reject_swapped_deaths(data, seek, pair, insertions)
                reduced = shorter(data)
                gc.collect()
                variant, controls = play(path, source, reduced, seek)
                assert controls[:2] == insertions[:2] and controls[3] == insertions[3]
                out[stop, seek, "drop-sources"] = controls
                s = verify(reduced, seek, variant, True)
                assert final(variant) == final(pair)
                try:
                    verify(data, seek, variant, False)
                except AssertionError:
                    pass
                else:
                    raise AssertionError("deleting an execution row escaped comparison")
                out[stop, seek, "drop"] = variant
                print("control", *key, *s, flush=True)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--player", action="append", type=Path, default=[])
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("requires Python assertions")
    cases = list(candidates(args.snapshot))
    assert len(cases) == 3
    if args.player:
        assert set(player_elf_machines(args.player).values()) == {62}
    result = inspect(None, cases, args.negative)
    for key, v in sorted(result.items()):
        print(
            "trace",
            key,
            sha256(
                json.dumps(v, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
            flush=True,
        )
    for path in args.player:
        their = inspect(path, cases, args.negative)
        assert result.keys() == their.keys()
        for k, val in result.items():
            assert val == their[k], ("trace", k)
    print("PASS original=1 players=", len(args.player), "negative=", args.negative)


if __name__ == "__main__":
    main()
