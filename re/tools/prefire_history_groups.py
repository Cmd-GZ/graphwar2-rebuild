"""Partition locked C-13 predictions without scoring them or changing a choice."""

from collections import Counter, defaultdict
from itertools import groupby
import json
import math

import prefire_corpus as corpus


def pixel(body):
    """Match to_pixel and the circle radius conversion for finite in-range inputs."""
    x, y, radius = (float(body[k]) for k in ("pos_x", "pos_y", "radius"))
    scaled = x * 1000 / 50 + 500, y * 1000 / 50 + 300, radius * 1000 / 50
    assert all(math.isfinite(v) and -(2**31) <= v < 2**31 for v in scaled)
    return tuple(map(int, scaled))


def parts(wires):
    """Keep decimal spelling and record order. Only the pixel projection parses numbers."""
    queued, pixels, deaths = [], [], []
    for raw in wires:
        ((name, data),) = json.loads(raw, parse_float=str).items()
        if name == "QueueDestroyObstacle":
            queued.append(raw)
            pixels.append((data["tick"], pixel(data)))
        elif name == "LifeQueuedDeath":
            deaths.append((data["tick"], data["entity_id"]))
    return tuple(queued), tuple(pixels), tuple(deaths)


def labels(values):
    """Convert equality classes to small IDs local to a turn, without hashing away differences."""
    classes = {}
    return [classes.setdefault(key, len(classes)) for key in values]


def compare(out, indices, partition, now, earlier, has_prior):
    groups = defaultdict(list)
    for i in indices:
        groups[partition[i]].append(i)
    splits = set()
    any_group = False
    for members in groups.values():
        if len(members) < 2:
            continue
        any_group = True
        out.update(comparable=1, with_history=has_prior, rows=len(members))
        for when, data in (("current", now), ("earlier", earlier)):
            for key, values in data.items():
                if any(values[i] != values[members[0]] for i in members[1:]):
                    splits.add(f"{when}_{key}")
                    out[f"{when}_{key}_groups"] += 1
    if any_group:
        out["batches"] += 1
    for key in splits:
        out[f"{key}_batches"] += 1
    return len(groups)


def inspect(locked):
    """Use window completeness only to report the same sample as grade()."""
    counts, modes = Counter(), defaultdict(Counter)
    for path, rows in groupby(locked, key=lambda row: row[0]):
        valid = {a for a, _, _ in corpus.windows(list(corpus.read(path)))}
        prior = {}
        for _, j, at, forecast, choice in rows:
            if at not in valid:
                counts["incomplete"] += 1
                continue
            valid.remove(at)
            rank = forecast.opening.rank
            zero = [0] * len(rank)
            queues, pixels, deaths = zip(*(parts(row) for row in forecast.messages), strict=True)
            now = dict(
                origin=labels(forecast.origins),
                full=labels(forecast.messages),
                impact=labels(forecast.impacts),
                queue=labels(queues),
                pixels=labels(pixels),
                deaths=labels(deaths),
            )
            if forecast.shots:
                counts.update(
                    batches=1, shots=forecast.shots, branch_rows=len(rank), pool_rows=len(choice.pool)
                )
                for name, indices in (("all", rank), ("pool", choice.pool)):
                    compare(modes[name], indices, zero, now, prior, j > 0)
                    n = compare(modes[name + "_fixed"], indices, now["origin"], now, prior, j > 0)
                    if name == "pool":
                        assert n == choice.possible
                fixed = labels(zip(prior.get("origin", zero), now["origin"], strict=True))
                compare(modes["prefix_fixed"], rank, fixed, now, prior, j > 0)
            else:
                counts["empty"] += 1
            prior = {
                k: labels(zip(prior.get(k, zero), current, strict=True)) for k, current in now.items()
            }
        assert not valid
    return dict(sample=counts, groups=dict(modes))
