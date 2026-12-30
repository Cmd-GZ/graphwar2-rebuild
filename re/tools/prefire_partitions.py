#!/usr/bin/env python3
"""Partition C-13 forecasts before opening their result windows.

A candidate is one fixed opening for an entire game. Compare the default
batch projection to the explosion-only filter and to all prior closed
windows. Grade only closed windows with at least one shot. A depleted
candidate pool stays empty. The choice falls back to the original rank.
"""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import gzip
import hashlib
from itertools import groupby
import json
from math import prod
from pathlib import Path
import sys

import prefire_history as history
import prefire_residuals as residuals
from prefire_history_groups import labels

OUT = history.OUT.with_name("prefire_partitions.json")


def content(wires, recorded=False):
    """Group adjacent kinds, ignoring order only within each block like compare_batch."""
    rows = residuals.project(wires, recorded)
    return tuple(
        (kind, tuple(sorted(items)))
        for kind, items in groupby(rows, key=lambda row: row[0])
    )


def feedback(wires):
    """Pause at each cut, exposing only the preceding closed result window."""
    pending = earlier = None
    for index, wire in enumerate(wires):
        state = json.loads(wire)["event"].get("GameStateInfo", {}).get("game_state")
        if state == "CalculatingResults":
            assert pending is None
            yield index, earlier
            earlier, pending = None, []
        if pending is not None:
            pending.append(wire)
            if state == "ExecutingResults":
                earlier, pending = content(pending, True), None


def support(opening):
    """Products of component counts are scores, not measured joint frequencies."""
    counts = [dict(options) for _, options, _ in opening.axes]
    return [
        prod(c[w] for c, w in zip(counts, bits, strict=True))
        for bits in opening.positions
    ]


def choose(outputs, pool, weights, default):
    """Choose the largest output class by mass. Break ties in existing rank order."""
    if not pool:
        return default
    sums = Counter()
    for n in pool:
        sums[outputs[n]] += 1 if weights is None else weights[n]
    return max(pool, key=lambda n: sums[outputs[n]])


@dataclass(frozen=True)
class Plan:
    outputs: tuple
    complete: tuple
    picks: dict
    sizes: tuple
    contrasts: dict


def decide(f, d, full):
    cols = tuple(content(t) for t in f.trials)
    rank = f.opening.rank
    weights = support(f.opening)
    assert sorted(weights, reverse=True) == [weights[i] for i in rank]
    pool = d.pool
    keep = set(pool)
    assert pool == tuple(i for i in rank if i in keep)
    picks = dict(
        weighted=f.opening.weighted,
        forced=d.forced,
        survivor=d.survivor,
        mass=choose(cols, pool, weights, rank[0]),
        count=choose(cols, pool, None, rank[0]),
        previous_full=full[0] if full else rank[0],
    )
    # Equal numbers of distinct predictions do not imply the same partition.
    parts = [
        labels(values[i] for i in pool)
        for values in (f.origins, f.impacts, cols, f.messages)
    ]
    sizes = tuple(len(set(ids)) for ids in parts)
    assert sizes[0] == d.possible
    contrasts = dict(
        origin=parts[0] != parts[2],
        impact=parts[1] != parts[2],
        predicted_messages=parts[3] != parts[2],
    )
    return Plan(cols, full, picks, sizes, contrasts)


def lock(locked):
    digest = hashlib.sha256()
    plans = {}
    for path, group in groupby(locked, key=lambda r: r[0]):
        prev = None
        with gzip.open(path, "rt", encoding="utf-8") as wires:
            for (_, j, at, f, d), (index, prior) in zip(
                group, feedback(wires), strict=True
            ):
                assert index == at
                if prev is None:
                    assert j == 0 and prior is None
                    full = f.opening.rank
                else:
                    assert prior is not None
                    full = tuple(n for n in prev.complete if prev.outputs[n] == prior)
                plan = decide(f, d, full)
                assert (path.name, j) not in plans
                plans[path.name, j] = prev = plan
                digest.update(
                    history.line(
                        [j, plan.outputs, d.pool, full, plan.sizes, plan.picks]
                    )
                )
    assert len(plans) == len(locked)
    return plans, digest.hexdigest()


def summarize(binary, locked):
    plans, digest = lock(locked)
    print("Partitions committed before scoring", digest, file=sys.stderr, flush=True)
    cases = list(residuals.windows(locked, all_games=True))
    compatible = residuals.score(binary, cases)
    assert len(cases) == len(compatible)
    sample = Counter(cuts=len(locked))
    totals = Counter()
    groups = defaultdict(Counter)
    compare = defaultdict(Counter)
    shapes = Counter()
    contrasts = Counter()
    pairs = Counter()
    games = defaultdict(set)
    outside = set()
    for w in cases:
        k = w.game, w.j
        plan = plans[k]
        matches = compatible[k]
        observed = content(w.raw, True)
        assert matches == {n for n, c in enumerate(plan.outputs) if c == observed}, (
            "projection differs from Rust grade"
        )
        impacts = tuple(xy for raw in w.raw if (xy := history.explosion(raw)))
        assert len(impacts) == len(w.shots)
        impact_matches = {n for n, xy in enumerate(w.f.impacts) if xy == impacts}
        pairs.update(
            outside_grade=len(impact_matches - matches),
            outside_impact=len(matches - impact_matches),
            changed_batches=matches != impact_matches,
            same_impact_grade_partition=labels(w.f.impacts) == labels(plan.outputs),
            both=len(impact_matches & matches),
            neither=len(plan.outputs) - len(impact_matches | matches),
        )
        pool = w.d.pool
        orig, imp, out, raw = plan.sizes
        sample.update(
            batches=1,
            shots=len(w.shots),
            rows=len(w.f.trials),
            prior_changed=plan.complete != pool,
        )
        contrasts.update(plan.contrasts)
        shapes[f"{orig}/{imp}/{out}/{raw}"] += 1
        if not pool:
            label = "empty"
        elif out > 1:
            label = "several_outputs"
        elif orig > 1:
            label = "one_output_many_origins"
        else:
            label = "one_output_one_origin"
        hits = {method: n in matches for method, n in plan.picks.items()}
        totals.update(hits)
        hit = hits["forced"]
        in_pool = bool(matches.intersection(pool))
        groups[label].update(
            batches=1,
            first=w.j == 0,
            forced=hit,
            wrong_first=not hit and w.j == 0,
            compatible=in_pool,
            weighted_removed=w.f.opening.weighted not in pool,
        )
        games[label].add(w.game)
        games["all"].add(w.game)
        if not hit:
            games[label + "_miss"].add(w.game)
            games["miss"].add(w.game)
            if not matches:
                outside.add(k)
        for name, n in plan.picks.items():
            compare[name].update(
                changed=n != w.d.forced,
                changed_output=plan.outputs[n] != plan.outputs[w.d.forced],
                gain=hits[name] and not hit,
                loss=not hits[name] and hit,
            )
    from prefire_math import CASE, TWO

    assert outside == {CASE, TWO}
    expected = json.loads(history.OUT.read_bytes())
    assert sample["rows"] == expected["sample"]["branch_rows"]
    assert all(sample[k] == expected["sample"][k] for k in ("batches", "shots"))
    assert all(
        totals[k] == expected["batches"][k] for k in ("weighted", "forced", "survivor")
    )
    return dict(
        sha256=digest,
        sample=sample,
        hits=totals,
        groups=groups,
        all_trials=pairs,
        partition_differences=contrasts,
        patterns=shapes,
        games={k: len(v) for k, v in games.items()},
        compared_to_forced=compare,
        no_trial=len(outside),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary", required=True, type=Path)
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("requires Python assertions")
    binary = args.binary.resolve(strict=True)
    locked, key = residuals.freeze(binary)
    result = summarize(binary, locked)
    result["forecast_digest"] = key
    text = json.dumps(result, sort_keys=True, indent=2) + "\n"
    if args.check and text != OUT.read_text(encoding="utf-8"):
        raise SystemExit(f"mismatch in {OUT.name}")
    print(text, end="")


if __name__ == "__main__":
    main()
