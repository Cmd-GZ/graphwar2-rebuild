#!/usr/bin/env python3
"""C-13. Refilter fixed opening trials using earlier, closed explosion windows.

Run --predict on the public §165 projection. Select before grading and check
every changed assignment in a fresh predictor with no later requests. No
replay, prediction cache or per-player data is written to disk. Optionally
check both choices and all their prefix shots against the Linux release.
"""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
from itertools import islice
import json
import math
import os
from pathlib import Path
import re
import struct
import sys
from typing import NamedTuple

import bit_exact_attrib
import prefire_corpus as pc

OUT = Path(__file__).resolve().parents[1] / "fixtures/prefire_history.json"
SNAPSHOT = pc.ROOT.parent / ".reference/replays/gw2-replays-snapshot/replays"


def snapshot():
    guard = json.loads((pc.ROOT / "fixtures/guardrails.json").read_bytes())["corpus"]
    files, names, digest, count = bit_exact_attrib.corpus_scan(SNAPSHOT)
    assert (len(files), count, names, digest) == (
        guard["count"],
        guard["replays"],
        guard["names_sha256"],
        guard["digest_sha256"],
    ), "frozen replay snapshot mismatch"
    return [SNAPSHOT / name for name in sorted(files) if name.isdigit()]


def line(value):
    return (pc.compact(value) + "\n").encode()


def explosion(wire):
    """Keep decimal spellings and event order. No conversion through binary64."""
    effect = json.loads(wire, parse_float=str, parse_int=str)
    data = effect.get("event", effect).get("EffectInfo")
    if data and data["effect_type"] == "ExplosionEffect":
        return data["pos_x"], data["pos_y"]


def visible(wires):
    # The process-wide counter is not part of the §165 comparison.
    return tuple(re.sub(r'"effect_id":[0-9]+', '"effect_id":0', w) for w in wires)


def value(word):
    return struct.unpack("<d", struct.pack("<Q", word))[0]


class Opening:
    def __init__(self, raw):
        self.raw = raw
        self.offset = {sid: 2 * i for i, (sid, _) in enumerate(raw)}
        assert list(self.offset) == sorted(sid for sid, _ in raw)
        assert all(len(pair) == 2 for _, pair in raw)
        self.axes = [axis for _, pair in raw for axis in pair]
        for _, options, _ in self.axes:
            assert options and all(count > 0 for _, count in options)
            assert len({word for word, _ in options}) == len(options)
        self.positions = []
        weights = []
        # The first axis is the least significant digit of the trial number.
        for n in range(math.prod(len(options) for _, options, _ in self.axes)):
            bits, ties, support = [], [], 1
            for received, options, _ in self.axes:
                n, digit = divmod(n, len(options))
                word, count = options[digit]
                bits.append(word)
                support *= count
                ties.append((abs(value(word) - value(received)), value(word)))
            self.positions.append(tuple(bits))
            weights.append((-support, ties))
        self.rank = tuple(sorted(range(len(weights)), key=weights.__getitem__))
        self.weighted = self.rank[0]
        self.control = self.positions.index(tuple(s[0] for _, _, s in self.axes))
        assert self.positions[self.weighted] == tuple(s[1] for _, _, s in self.axes)

    def origins(self, turn):
        axes = [self.offset[sid] + i for sid, _ in turn["shots"] for i in (0, 1)]
        return [tuple(bits[i] for i in axes) for bits in self.positions]


class Forecast:
    def __init__(self, opening, turn, baseline, trials):
        self.opening = opening
        self.shots = len(turn["shots"])
        self.origins = opening.origins(turn)
        self.baseline = baseline
        self.trials = trials
        self.messages = [visible(wires) for wires in trials]
        self.impacts = [tuple(xy for w in wires if (xy := explosion(w))) for wires in trials]
        assert len(trials) == len(opening.rank)
        assert all(len(xy) == self.shots for xy in self.impacts)
        for n, wires in zip((opening.control, opening.weighted), baseline, strict=True):
            assert self.messages[n] == visible(wires)


def predict(files, baseline, matrix, workers):
    """Only open/trial and turn requests cross the prediction process boundary."""
    jobs = [[r for _, r in pc.project(pc.read(path))] for path in files]
    rows = iter(pc.invoke(baseline, "--predict", (r for job in jobs for r in job)))
    results = []
    stats = Counter()
    for job in jobs:
        if not job:
            results.append([])
            continue
        setup, turns = job[0]["open"], job[1:]
        opening = Opening(next(rows))
        count = len(opening.rank)
        stats.update(openings=1, turns=len(turns), branches=count, branch_turns=count * len(turns))

        def trial(start):
            requests = []
            for n in range(start, min(start + width, count)):
                requests.append({"trial": [setup, n]})
                requests.extend(turns)
            block = pc.invoke(matrix, "--predict", requests)
            assert len(block) == len(requests)
            assert all(profile == opening.raw for profile in block[:: len(job)])
            return [block[i + 1 : i + len(job)] for i in range(0, len(block), len(job))]

        width = max(1, min(32, (count + 1) // 2, 128 // len(turns)))
        blocks = workers.map(trial, range(0, count, width))
        variants = [branch for block in blocks for branch in block]
        key = hashlib.sha256(line(job[0]))
        game = []
        for request, outputs in zip(turns, zip(*variants, strict=True), strict=True):
            key.update(line(request))
            game.append((key.digest(), Forecast(opening, request["turn"], next(rows), outputs)))
        results.append(game)
    assert next(rows, None) is None
    return results, stats


def events(path):
    with gzip.open(path, "rt", encoding="utf-8") as src:
        for wire in src:
            ((kind, data),) = json.loads(wire)["event"].items()
            xy = None
            if kind == "EffectInfo":
                xy, data = explosion(wire), {}
            yield kind, data, xy


def cuts(rows):
    """Publish one prior window at the next calculation. Empty differs from absent."""
    pending = prior = None

    def feed():
        nonlocal pending, prior
        for kind, data, xy in rows:
            if kind == "GameStateInfo":
                if data["game_state"] == "CalculatingResults":
                    assert pending is None, "previous window is still open"
                    pending = []
                elif data["game_state"] == "ExecutingResults" and pending is not None:
                    assert prior is None
                    prior, pending = tuple(pending), None
            if xy is not None:
                assert pending is not None, "out-of-window explosion"
                pending.append(xy)
            yield 0, kind, data

    key = hashlib.sha256()
    for index, request in pc.project(feed()):
        key.update(line(request))
        if "turn" in request:
            yield index, key.digest(), prior
            prior = None


class Choice(NamedTuple):
    pool: tuple
    possible: int
    forced: int
    survivor: int


def select(rank, origins, pool):
    possible = len({origins[n] for n in pool})
    best = pool[0] if pool else rank[0]
    return Choice(pool, possible, best if possible == 1 else rank[0], best)


def compare(pairs, mode):
    if mode == "bag":
        return sorted(pairs)
    if mode == "f64":
        return tuple(tuple(pc.as_u64(float(x)) for x in pair) for pair in pairs)
    return pairs


def walk(tokens, game, mode="raw"):
    """The current outputs are never compared to observations at this cut."""
    assert mode in ("raw", "bag", "f64", "drop", "weighted")
    previous = None
    for (_, key, prior), (expected, current) in zip(tokens, game, strict=True):
        assert key == expected, "public prefix changed"
        rank = current.opening.rank
        if previous is None:
            assert prior is None
            pool = rank
        else:
            assert prior is not None and previous.opening is current.opening
            if mode == "weighted":
                prior = previous.impacts[rank[0]]
            if mode != "drop":
                target = compare(prior, mode)
                pool = tuple(n for n in pool if compare(previous.impacts[n], mode) == target)
        yield select(rank, current.origins, pool)
        previous = current


BAD = ("100001.0", "100002.0")


def poison(row, impacts):
    kind, data, xy = row
    if kind == "FunctionInfo":
        data = dict(data, corrected_function="invalid-result")
    elif kind in ("FunctionFire", "FunctionPoints", "FunctionActive", "DestroyObstacle"):
        data = {}
    return kind, data, BAD if impacts and xy is not None else xy


def controls(rows, game, stats):
    tokens = list(cuts(rows))
    decisions = list(walk(tokens, game))
    assert list(cuts(poison(r, False) for r in rows)) == tokens
    damaged = [poison(r, True) for r in rows]
    fake = [
        ("EffectInfo", {}, BAD),
        ("GameStateInfo", {"game_state": "ExecutingResults"}, None),
        ("TurnCountInfo", {"turn_count": 0}, None),
        ("GameStateInfo", {"game_state": "CalculatingResults"}, None),
    ]
    for j, (at, _, prior) in enumerate(tokens):
        end = j + 1
        prefix = rows[: at + 1]
        short = list(cuts(prefix))
        assert short == tokens[:end]
        assert list(walk(short, game[:end])) == decisions[:end]
        replaced = list(cuts(prefix + fake))
        assert replaced[:-1] == short and replaced[-1][2] == (BAD,)
        corrupted = list(cuts(prefix + damaged[at + 1 :]))
        assert corrupted[:end] == short
        assert list(walk(corrupted, game))[:end] == decisions[:end]
        stats.update(
            physical_cut=1,
            replaced_suffix=1,
            poison_suffix=1,
            has_previous=prior is not None,
            prior_impacts=len(prior or ()),
        )
    for mode in ("bag", "f64", "weighted", "drop", "poison"):
        test = walk(cuts(damaged), game) if mode == "poison" else walk(tokens, game, mode)
        for (_, f), old, new in zip(game, decisions, test, strict=True):
            if mode in ("bag", "f64"):
                stats[mode + "_pool_changes"] += old.pool != new.pool
                continue
            assert new.forced == new.survivor == f.opening.weighted
            if mode == "poison":
                stats["poisoned_past_empty"] += not new.pool
            else:
                stats[mode + "_revert_to_baseline"] += f.messages[old.forced] != f.messages[new.forced]
    return tokens, decisions


def lock(files, predictions, matrix, workers):
    """Cut the input at each changed assignment and rerun in a separate process."""
    controls_run, digest, locked, reruns = Counter(), hashlib.sha256(), [], []
    for path, game in zip(files, predictions, strict=True):
        tokens, decisions = controls(list(events(path)), game, controls_run)
        for j, ((at, key, _), (_, f), choice) in enumerate(zip(tokens, game, decisions, strict=True)):
            a, b = choice.forced, choice.survivor
            outputs = len({f.messages[n] for n in choice.pool})
            decision = [choice.pool, choice.possible, outputs, a, b]
            digest.update(line([key.hex(), decision, f.messages[a], f.messages[b]]))
            locked.append((path, j, at, f, choice))
            changed = {a, b} - {f.opening.weighted}
            controls_run.update(
                changed_forced=a != f.opening.weighted,
                changed_survivor=b != f.opening.weighted,
                changed_either=bool(changed),
            )
            reruns.extend((path, at, n, game[: j + 1]) for n in sorted(changed))

    def rerun(item):
        path, at, n, prefix = item
        requests = [r for _, r in pc.project(islice(pc.read(path), at + 1))]
        requests[0] = {"trial": [requests[0]["open"], n]}
        rows = pc.invoke(matrix, "--predict", requests)
        assert rows[0] == prefix[0][1].opening.raw
        for wires, (_, f) in zip(rows[1:], prefix, strict=True):
            assert visible(wires) == f.messages[n]
        return len(prefix), sum(f.shots for _, f in prefix)

    for turns, shots in workers.map(rerun, reruns):
        controls_run.update(isolated_prefixes=1, isolated_turns=turns, isolated_shots=shots)
    return locked, controls_run, digest.hexdigest()


def arrivals(rows, at, shots):
    """Audit timestamps after locking. Predictions see file order, never this clock."""
    stats = Counter()
    start = next(i for i in range(at - 1, -1, -1) if rows[i][1] == "TurnCountInfo")
    by_id = defaultdict(list)
    for tick, kind, data in rows[start:at]:
        if kind == "EntityRemoved":
            by_id.pop(data["entity_id"], None)
        if kind == "FunctionInfo":
            by_id[data["owner_id"]].append((tick, data["function"]))
    cutoff = rows[at][0]
    for soldier, expression in shots:
        texts = by_id[soldier]
        last, text = texts[-1]
        assert text == expression
        if last < cutoff:
            stats["earlier_tick"] += 1
        elif last == cutoff:
            stats["same_tick"] += 1
        else:
            stats["later_tick"] += 1
            stats["later_with_earlier_copy"] += any(t < cutoff and v == expression for t, v in texts[:-1])
    return stats


def grade(baseline, locked):
    """Read grading windows only after all choices and reruns are complete."""
    jobs, cases, sample = [], [], Counter()
    timing = Counter()
    current, bounds = None, {}
    for path, j, at, f, choice in locked:
        if path != current:
            assert not bounds
            current = path
            history = list(pc.read(path))
            turns = {i: req["turn"]["shots"] for i, req in pc.project(history) if "turn" in req}
            bounds = {a: (i, b) for i, (a, b, _) in enumerate(pc.windows(history))}
            previous = None
            with gzip.open(path, "rt", encoding="utf-8") as src:
                lines = list(src)
        if previous is not None:
            assert previous < at and history[previous][0] < history[at][0]
            sample["earlier_execution_tick"] += 1
        if at not in bounds:
            sample["incomplete"] += 1
            continue
        index, end = bounds.pop(at)
        previous = end
        assert index == j
        if not f.shots:
            sample["empty"] += 1
            continue
        assert len(turns[at]) == f.shots
        timing.update(arrivals(history, at, turns[at]))
        sample.update(batches=1, shots=f.shots, branch_rows=len(f.trials))
        for pair in (f.baseline, [f.trials[choice.forced], f.trials[choice.survivor]]):
            jobs.append(dict(prediction=pair, observed=lines[at : end + 1]))
        cases.append((path, j, f, choice))
    assert not bounds
    scores = iter(pc.invoke(baseline, "--grade", jobs))
    basehash, pairhash = hashlib.sha256(), hashlib.sha256()
    transition, totals, games = defaultdict(Counter), Counter(), {}
    paired = {label: Counter(gained=0, lost=0) for label in ("forced", "survivor")}
    gains = defaultdict(Counter)
    labels = ("control", "weighted", *paired)
    for i, (path, j, f, choice) in enumerate(cases):
        base, history = next(scores), next(scores)
        basehash.update(line([path.name, j, base]))
        pairhash.update(line([i, base[1], *history]))
        assert all(kind and content == order for kind, content, order in (*base, *history))
        hits = {k: v[1] for k, v in zip(labels, (*base, *history), strict=True)}
        totals.update(hits)
        state = games.setdefault(path, dict.fromkeys(labels, True))
        for k in labels:
            state[k] &= hits[k]
        start = len(set(f.origins))
        transition[f"{start}->{choice.possible}"].update(batches=1, **hits)
        for label, n in zip(paired, (choice.forced, choice.survivor)):
            before, after = hits["weighted"], hits[label]
            w = f.opening.weighted
            if j == 0:
                assert n == w
            paired[label].update(
                gained=after and not before,
                lost=before and not after,
                changed_origins=f.origins[n] != f.origins[w],
                changed_outputs=f.messages[n] != f.messages[w],
            )
            if after and not before:
                gains[label][path] += 1
    assert next(scores, None) is None
    old = json.loads(pc.OUT.read_bytes())
    assert basehash.hexdigest() == old["verdict_sha256"], "§165 verdict mismatch"
    sample["games"] = len(games)
    all_hits = {k: sum(state[k] for state in games.values()) for k in labels}
    for label in ("control", "weighted"):
        recorded = old["scores"][label]
        assert (totals[label], all_hits[label]) == (recorded["content"], recorded["games"])
    for label in paired:
        paired[label].update(
            games_with_gains=len(gains[label]),
            max_gains=max(gains[label].values(), default=0),
            gained_games=sum(g[label] and not g["weighted"] for g in games.values()),
            lost_games=sum(g["weighted"] and not g[label] for g in games.values()),
        )
    assert timing["earlier_tick"] + timing["same_tick"] + timing["later_tick"] == sample["shots"]
    return dict(
        sample=sample,
        timing=timing,
        batches=totals,
        games=all_hits,
        paired=paired,
        transition=transition,
        baseline_verdict=basehash.hexdigest(),
        paired_verdict=pairhash.hexdigest(),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True, help="prefire --predict and --grade")
    parser.add_argument("--matrix", type=Path, help="trial predictor (defaults to --baseline)")
    parser.add_argument("--check", action="store_true", help="compare the complete anonymous summary")
    parser.add_argument(
        "--original-jobs",
        type=int,
        choices=(1, 2),
        help="also check changed forecasts against the Linux room and receiver",
    )
    parser.add_argument(
        "--groups", action="store_true", help="compare locked trials with identical shooter positions"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires Python assertions")
    if os.environ.get("LD_PRELOAD"):
        parser.error("run with the baseline host math library, without LD_PRELOAD")
    if os.environ.get("GW2_SETTLE_ORDER", "sample").strip() != "sample":
        parser.error("requires the sample settlement order, unset GW2_SETTLE_ORDER or use sample")
    baseline = args.baseline.resolve(strict=True)
    matrix = args.matrix.resolve(strict=True) if args.matrix else baseline
    files = snapshot()
    with ThreadPoolExecutor(2) as workers:
        predictions, blind = predict(files, baseline, matrix, workers)
        print("Fixed opening trials completed", dict(blind), file=sys.stderr, flush=True)
        locked, checks, digest = lock(files, predictions, matrix, workers)
    print("Decisions committed before grading", digest, file=sys.stderr, flush=True)
    result = grade(baseline, locked)
    result["sample"]["files"] = len(files)
    result.update(blind=blind, controls=checks, forecast_digest=digest)
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"

    if args.check and text != OUT.read_text(encoding="utf-8"):
        raise SystemExit(f"mismatch in {OUT.name}")
    if args.groups:
        from prefire_history_groups import inspect

        groups = inspect(locked)
        assert all(result["sample"][k] == n for k, n in groups["sample"].items() if k != "pool_rows")
        if args.check:
            expected = OUT.with_name("prefire_history_groups.json")
            if groups != json.loads(expected.read_bytes()):
                raise SystemExit(f"mismatch in {expected.name}")
        result["groups"] = groups
    if args.original_jobs:
        from prefire_history_native import posthoc

        native = posthoc(baseline, files, predictions, locked, digest, args.original_jobs)
        if args.check:
            expected = OUT.with_name("prefire_history_native.json")
            if native != json.loads(expected.read_bytes()):
                raise SystemExit(f"mismatch in {expected.name}")
        result["original"] = native
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
