#!/usr/bin/env python3
"""Reconstruct the §286 locks one public prefix at a time, before opening variants.

The frozen inventory is checked first. Each predictor invocation receives one
setup and its turns through the *current* request, or a block of such prefixes.
All observations stop at CalculatingResults while the prefix is being simulated.
Only anonymous counts and the existing forecast digest are printed.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import product
import json
from math import prod
import os
from pathlib import Path
from typing import NamedTuple

import ballistic_residuals as br
from ballistic_residuals import check
import prefire_corpus as pc
import prefire_history as ph
import replay_hole_census as hc
import replay_hole_routes as hr


def selected_schedule(binary, setup, turns, raw, index, visible):
    """Re-emit the chosen prefix before looking up any recorded schedule."""
    requests = [{"trial": [setup, index]}, *turns]
    rows = br.call(binary, "--send-trial", requests, None)
    check(rows[0] == raw, "different room profile")
    owners = [sid for sid, _ in turns[-1]["turn"]["shots"]]
    queues = hr.schedule(rows[-1], owners)
    [received] = br.call(binary, "--receive", [rows[-1]], None)
    check(
        ph.visible(received) == visible, "room/receiver split changed this prediction"
    )
    [notices] = br.call(
        binary.with_name("hole_notices"), "--receive", [queues[0]], None
    )
    _, _, holes = hr.deliver(queues, notices, received, owners)
    return hr.room_order(queues, holes)


def compare_schedules(plans, payload, expected):
    check(sha256(payload).hexdigest() == expected, "different schedule archive")
    stats = Counter()
    entries = map(json.loads, payload.splitlines())
    for (key, (forced, size, schedule)), (label, grid) in zip(
        plans.items(), entries, strict=True
    ):
        check(
            ph.line(key) == ph.line(label) and len(grid) == size,
            "different schedule key",
        )
        check(len(grid[forced]) == len(br.ROUTES), "route count")
        check(
            ph.line(grid[forced][0]) == ph.line(schedule), "different selected schedule"
        )
        stats.update(turns=1, life=len(schedule[0]), holes=len(schedule[1]))
    return stats


class Timetable:
    """Expose a previous closed window once its successor has requested a turn."""

    def __init__(self):
        self.closed = self.started = 0
        self.prior = self.pending = None

    def feed(self, events):
        for self.index, (kind, data, xy) in enumerate(events):
            if kind == "GameStateInfo":
                state = data["game_state"]
                if state == "CalculatingResults":
                    check(self.pending is None, "unclosed predecessor")
                    self.pending = []
                    self.started += 1
                elif state == "ExecutingResults" and self.pending is not None:
                    self.closed += 1
                    self.prior, self.pending = tuple(self.pending), None
            if xy is not None:
                check(self.pending is not None, "impact outside calculation")
                self.pending.append(xy)
            yield 0, kind, data


def enumerate_openings(raw):
    """Use a reversed Cartesian product, independent of Opening's digit loop."""
    ids = [sid for sid, _ in raw]
    check(ids == sorted(set(ids)), "unordered setup")
    axes = [axis for _, pair in raw for axis in pair]
    check(all(len(pair) == 2 for _, pair in raw), "expected XY pair")
    options = []
    for received, choices, _ in axes:
        check(choices and all(c > 0 for _, c in choices), "empty or unweighted axis")
        check(len({x for x, _ in choices}) == len(choices), "repeated axis")
        options.append(
            [
                (bits, c, (abs(ph.value(bits) - ph.value(received)), ph.value(bits)))
                for bits, c in choices
            ]
        )
    check(prod(map(len, options)) <= 4096, "outside placement envelope")
    positions, order = [], []
    for reverse in product(*reversed(options)):
        seq = reverse[::-1]
        positions.append(tuple(t[0] for t in seq))
        order.append((-prod(t[1] for t in seq), tuple(t[2] for t in seq)))
    rank = tuple(sorted(range(len(order)), key=order.__getitem__))
    check(positions[rank[0]] == tuple(s[1] for _, _, s in axes), "weighted selector")
    return {sid: i * 2 for i, sid in enumerate(ids)}, positions, rank


class Pick(NamedTuple):
    pool: tuple
    possible: int
    forced: int
    survivor: int


def choose(opening, shots, pool):
    offsets, positions, rank = opening
    axes = [offsets[s] + d for s, _ in shots for d in (0, 1)]
    possible = len({tuple(positions[i][axis] for axis in axes) for i in pool})
    return Pick(
        pool,
        possible,
        pool[0] if possible == 1 else rank[0],
        pool[0] if pool else rank[0],
    )


def trials(predict, setup, turns, raw, size, earlier):
    """Fresh full-prefix trials. Also check that earlier emitted wires were stable."""
    width = max(1, min(32, 128 // (len(turns) + 1)))
    for start in range(0, size, width):
        ids = range(start, min(start + width, size))
        rows = predict([req for i in ids for req in ({"trial": [setup, i]}, *turns)])
        n = len(turns) + 1
        check(len(rows) == n * len(ids), "missing prefix trial")
        for at, i in enumerate(ids):
            check(rows[at * n] == raw, "changed trial profile")
            series = [ph.visible(w) for w in rows[at * n + 1 : (at + 1) * n]]
            check(
                series[:-1] == earlier[i],
                "a later request changed an earlier prediction",
            )
            earlier[i].append(series[-1])
            yield series[-1]


class Record(NamedTuple):
    locked: bytes
    pick: Pick
    shots: int
    size: int
    schedule: tuple | None


def replay(events, predict, room=None):
    """Both selection and prediction finish before reading the next event."""
    clock = Timetable()
    prefix = sha256()
    turns, records = [], []
    prior_predictions = None
    for at, request in pc.project(clock.feed(events)):
        check(clock.index == at and clock.pending == [], "read beyond request")
        prefix.update(ph.line(request))
        if "open" in request:
            setup = request["open"]
            [raw] = predict([request])
            opening = enumerate_openings(raw)
            pool = opening[2]
            size = len(pool)
            earlier = [[] for _ in pool]
            continue

        check(clock.closed == len(records), "wrong predecessor")
        if prior_predictions is not None:
            check(clock.prior is not None, "missing previous execution")
            pool = tuple(i for i in pool if prior_predictions[i] == clock.prior)
        shots = request["turn"]["shots"]
        pick = choose(opening, shots, pool)

        # Only now simulate this request. No current observation or vote table
        # can enter the selection. The previous execution can never be reused.
        clock.prior = None
        turns.append(request)
        outputs = list(trials(predict, setup, turns, raw, size, earlier))
        prior_predictions = [
            tuple(xy for w in wires if (xy := ph.explosion(w)) is not None)
            for wires in outputs
        ]
        check(
            all(len(hits) == len(shots) for hits in prior_predictions), "impact count"
        )
        distinct = len({outputs[i] for i in pool})
        a, b = pick.forced, pick.survivor
        decision = [pool, pick.possible, distinct, a, b]
        seal = ph.line([prefix.hexdigest(), decision, outputs[a], outputs[b]])
        schedule = (
            selected_schedule(room, setup, turns, raw, a, outputs[a]) if room else None
        )
        records.append(Record(seal, pick, len(shots), size, schedule))

    check(clock.started == len(records), "missing or extra calculation")
    return records, clock.closed


def lock(files, binary, workers, schedules=False):
    def run(path):
        return replay(
            ph.events(path),
            lambda requests: pc.invoke(binary, "--predict", requests),
            binary if schedules else None,
        )

    digest, chosen, plans = sha256(), {}, {}
    stats = Counter()
    for path, (rows, closed) in zip(files, workers.map(run, files), strict=True):
        stats.update(
            files=1,
            openings=int(bool(rows)),
            branches=rows[0].size if rows else 0,
            turns=len(rows),
            incomplete=len(rows) - closed,
        )
        for j, row in enumerate(rows):
            digest.update(row.locked)
            if schedules:
                plans[path.name, j] = row.pick.forced, row.size, row.schedule
            stats.update(
                branch_turns=row.size,
                prefix_trial_turns=row.size * (j + 1),
                outside_pool=int(row.pick.forced not in row.pick.pool),
                pool_empty=int(not row.pick.pool),
            )
            if j >= closed:
                continue
            if row.shots == 0:
                stats["empty"] += 1
                continue
            stats.update(batches=1, shots=row.shots, branch_rows=row.size)
            chosen[path.name, j] = row.size, row.pick.forced, row.shots

    ref = json.loads(ph.OUT.read_bytes())
    for k in ("files", "empty", "incomplete", "batches", "branch_rows", "shots"):
        check(stats[k] == ref["sample"][k], "coverage " + k)
    for k, v in ref["blind"].items():
        check(stats[k] == v, "blind coverage " + k)
    check(digest.hexdigest() == ref["forecast_digest"], "history digest mismatch")
    return digest.hexdigest(), chosen, stats, plans


def compare(chosen, entries, verdict_sha256):
    digest = sha256()
    for (expected, choice), ((name, j), (grid, forced, shots)) in zip(
        chosen.items(), entries, strict=True
    ):
        check(type(j) is type(forced) is type(shots) is int, "integer indices required")
        check((name, j) == expected, "missing or reordered vote")
        check(
            (len(grid), forced, shots) == choice,
            "different forced choice or trial count",
        )
        check(
            all(
                type(row) is list
                and len(row) == len(br.ROUTES)
                and all(type(status) is bool for status in row)
                for row in grid
            ),
            "invalid route verdict",
        )
        digest.update(ph.line([name, j, forced, shots, grid]))
    check(digest.hexdigest() == verdict_sha256, "different score archive")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True, help="prefire executable")
    parser.add_argument("--variants", type=Path, required=True)
    parser.add_argument(
        "--schedules",
        type=Path,
        help="also verify host delivery via sibling hole_notices",
    )
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=2)
    args = parser.parse_args()
    if (
        not __debug__
        or os.getenv("LD_PRELOAD")
        or os.getenv("GW2_SETTLE_ORDER", "sample") != "sample"
    ):
        parser.error("enable assertions and use host math and sample settlement order")
    binary = args.binary.resolve(strict=True)
    bins = [binary]
    if args.schedules:
        bins.append(binary.with_name("hole_notices"))

    def digests():
        return [sha256(path.read_bytes()).hexdigest() for path in bins]

    before = digests()
    files = hc.snapshot(args.snapshot)
    with ThreadPoolExecutor(args.jobs) as workers:
        key, chosen, stats, plans = lock(
            files, binary, workers, args.schedules is not None
        )
    check(before == digests() and files == hc.snapshot(args.snapshot), "changed inputs")
    check(
        stats["prefix_trial_turns"] == 92600 and stats["outside_pool"] == 6,
        "prefix coverage",
    )
    print("Locked", key, dict(stats), flush=True)
    with args.variants.open("rb") as rows:
        compare(
            chosen,
            map(json.loads, rows),
            json.loads(br.OUT.read_bytes())["verdict_sha256"],
        )
    print("Matched archived choices", len(chosen))
    if args.schedules:
        ref = json.loads((hc.FIX / "replay_joint_schedule.json").read_bytes())
        verified = compare_schedules(
            plans, args.schedules.read_bytes(), ref["schedule_sha256"]
        )
        check(verified == dict(turns=1089, life=876, holes=350), "schedule coverage")
        print("Matched selected host schedules", dict(verified))
    else:
        print("Schedules not checked")


if __name__ == "__main__":
    main()
