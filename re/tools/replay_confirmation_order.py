#!/usr/bin/env python3
"""Joint confirmation constraints for the frozen death and crater projection.

This is a post hoc witness. Use the recorded centers and the measured arrival
of every visible repeat. Reconstruct neither room wires nor transport times.
One fixed Tick order per file. Require one ordered stream, even across kinds.
"""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import gzip
from hashlib import sha256
from itertools import permutations
import json
from pathlib import Path

from ballistic_residuals import check
import prefire_corpus as pc
import replay_hole_census as hc
import replay_confirmation_prefix as prefix
import replay_queue_trace as trace

OUT = Path(__file__).resolve().parents[1] / "fixtures/replay_confirmation_order.json"
ORDERS = tuple("".join(p) for p in permutations("LOT"))
# Choose transport first where possible. Otherwise prefer the fewest callbacks
# before transport. This tie-breaker supplies witnesses, not fitted probabilities.
PREFERENCE = tuple(sorted(ORDERS, key=lambda s: (s.index("T"), s)))


@dataclass(frozen=True)
class Slot:
    kind: str
    key: int | tuple
    due: int
    times: tuple


@dataclass
class Window:
    start: int
    end: int
    cut: bool
    removals: list
    slots: list
    stream: list
    raw: list


def project(kind, data):
    if kind == "LifeInfo":
        check(data["alive"] is False, "unexpected revival")
        return "L", data["entity_id"]
    if kind == "DestroyObstacle":
        check(data["radius"] == 0.5, "unexpected radius")
        return "O", hc.xy(data)
    raise ValueError("not a delayed event")


def load(root, joined):
    data = joined.read_bytes()
    ref = json.loads(trace.OUT.read_bytes())
    check(sha256(data).hexdigest() == ref["joined_sha256"], "unverified queue join")
    pending = {}
    for name, ordinal, origin, last, details in map(json.loads, data.splitlines()):
        key = name, ordinal
        check(key not in pending, "duplicate joined window")
        pending[key] = origin, last, details
    check(len(pending) == ref["counts"]["batches"], "wrong joined count")
    files = hc.snapshot(root)
    games = defaultdict(list)
    for path in files:
        lines = gzip.decompress(path.read_bytes()).splitlines(keepends=True)
        events = list(pc.read(path))
        check(len(lines) == len(events), "raw line count")
        for j, (a, b, c) in enumerate(pc.windows(events)):
            activations = {v["active_tick"] for _, k, v in events[a:b] if k == "FunctionActive"}
            if not activations:
                continue
            origin, last, details = pending.pop((path.name, j))
            check(activations == {origin + 60}, "bad activation")
            check(last == (events[c - 1][0] - origin) & trace.MASK, "tail mismatch")
            # Limit the model to execution, even when the only delivery is at its end.
            stop = next((i for i in range(b + 1, c) if events[i][1] == "GameStateInfo"), c)
            check(stop < c or c == len(events), "missing exit")
            raw, stream, removals = [], [], []
            for i in range(b + 1, stop):
                t, k, v = events[i]
                if k == "EntityRemoved":
                    removals.append((t, v["entity_id"]))
                elif k in ("DestroyObstacle", "LifeInfo"):
                    stream.append((t, *project(k, v)))
                    raw.append(lines[i])
            if not details:
                check(not stream, "events without a queue")
                continue
            start, end = events[b][0], events[stop - 1 if stop == c else stop][0]
            check(start <= end, "non-monotone envelope")
            slots = []
            for (tag, identity), due, times, *extra in details:
                if tag == "life":
                    kind, key = "L", identity
                else:
                    check(tag == "hole", "unknown slot")
                    # The second center is the recorded explosion, including the seven
                    # cut windows without a visible crater. Never score this as a hit.
                    kind, key = "O", tuple(extra[2])
                slots.append(Slot(kind, key, origin + due, tuple(origin + x for x in times)))
            w = Window(start, end, stop == c, removals, slots, stream, raw)
            validate(w)
            games[path.name].append(w)
    check(not pending, "unconsumed joined windows")
    check(files == hc.snapshot(root), "snapshot changed")
    return games


def validate(w):
    by_key = defaultdict(list)
    for tick, kind, key in w.stream:
        by_key[kind, key].append(tick)
    owners = {}
    check(len({(s.kind, s.key) for s in w.slots}) == len(w.slots), "ambiguous queue")
    for s in w.slots:
        check(w.start < s.due <= trace.MASK, "deadline out of range")
        check(s.kind in ("L", "O"), "slot type")
        check(owners.setdefault(s.due, s.kind) == s.kind, "mixed host tie")
        check(s.times == tuple(by_key.pop((s.kind, s.key), ())), "missing or changed receipt")
        removed = s.kind == "L" and any(eid == s.key and t < s.due for t, eid in w.removals)
        if not s.times:
            check(not (removed and s.due > w.end), "unobserved removal across cut")
            check(removed or (w.cut and w.end < s.due), "silent slot without cut or removal")
            continue
        check(not removed and len(s.times) <= 2, "unexpected extra delivery")
        check(s.times[0] == s.due <= s.times[-1] <= w.end, "wrong primary or repeat time")
    check(not by_key, "delivery without a slot")


def schedule(w, order, *, early=True, constant=None):
    """Find a witness or reject. Only visible slots need confirmations.

    If a slot repeats, its second timestamp fixes the transport step. Otherwise
    use its latest silent step: deadline minus one when locally dequeued first,
    deadline when transport runs first. These upper bounds are nondecreasing
    by due tick (homogeneous ties). Thus moving a silent confirmation up to its
    bound cannot pass a later visible one or alter the visible stream.
    """
    prev, when = w.start, {}
    host = sorted((s for s in w.slots if s.times), key=lambda s: s.due)
    rows = []
    plan = []
    tcp = order.index("T")
    for i, s in enumerate(host):
        local = order.index(s.kind)
        upper = s.due - int(local < tcp)
        t = s.times[1] if len(s.times) == 2 else upper
        if constant is not None:
            t = s.due + constant
        if (
            not w.start < t <= w.end
            or t < prev
            or t < s.due - int(early)
            or when.setdefault(s.due, t) != t
        ):
            return None
        prev = t
        plan.append((t, s))
        rows.append((s.due, local, i, s.kind, s.key))
        if t > upper:
            rows.append((t, tcp, i, s.kind, s.key))
    emitted = [(t, k, key) for t, _, _, k, key in sorted(rows)]
    return plan if emitted == w.stream else None


def feasible(w, early=True):
    return {order for order in ORDERS if schedule(w, order, early=early) is not None}


def common_delay(w):
    delays = {s.times[1] - s.due for s in w.slots if len(s.times) == 2}
    # A repeat fixes the only possible common delay. For all singles try
    # zero too, in case the first due tick immediately follows setup.
    if len(delays) > 1:
        return set()
    return {
        order
        for order in ORDERS
        if any(schedule(w, order, constant=d) is not None for d in (delays or (-1, 0)))
    }


def choices(windows):
    return set(ORDERS).intersection(*(feasible(w) for w in windows))


def choose(windows):
    options = choices(windows)
    check(options, "no common Tick order in file")
    return next(order for order in PREFERENCE if order in options)


def label(orders):
    return "/".join(sorted(orders)) or "none"


def lower_bound(windows, order):
    """Number of confirmations that must precede the slot in local ticks.

    A silent receipt in L/T or O/T order cannot arrive on the due tick.
    The latest receipt construction attains the bound when all are received.
    """
    return sum(
        len(s.times) == 1 and order.index(s.kind) < order.index("T")
        for w in windows
        for s in w.slots
    )


def analyze(games):
    counts = Counter()
    closed_counts = Counter()
    order_sets = defaultdict(Counter)
    digest = sha256()
    for name, windows in games.items():
        visible = [w for w in windows if w.stream]
        if visible:
            order_sets["files"][label(choices(visible))] += 1
        chosen = choose(windows)
        selected = []
        closed = []
        for w in windows:
            counts.update(windows=1, cut=w.cut, interleaved=bool(w.removals))
            if w.stream:
                order_sets["visible"][label(feasible(w))] += 1
            if w.stream and not w.cut and not w.removals:
                closed.append(w)
                order_sets["closed_no_early"][label(feasible(w, False))] += 1
                order_sets["closed_constant_delay"][label(common_delay(w))] += 1
                order_sets["closed"][label(feasible(w))] += 1
            plan = schedule(w, chosen)
            check(plan is not None, "invalid selected order")
            count = Counter(s.due for t, s in plan)
            counts.update(
                slots=len(w.slots),
                visible=len(plan),
                tied_groups=sum(k > 1 for k in count.values()),
                multi=len(plan) > 1,
                mixed=len({s.kind for _, s in plan}) == 2,
                repeated=any(len(s.times) == 2 for _, s in plan),
                rows=len(w.stream),
                groups=len({t for t, _ in plan}),
            )
            selected.append([[s.kind, s.key, s.due, t] for t, s in plan])
            for t, s in plan:
                counts[f"{s.kind}_ack"] += 1
                counts[f"{s.kind}_repeat"] += len(s.times) == 2
                counts[f"{s.kind}_silent_previous"] += t < s.due
            for (t, a), (u, b) in zip(plan, plan[1:]):
                if t == u and a.due != b.due:
                    counts["same_arrival_distinct_due"] += 1
                    counts["same_arrival_mixed"] += a.kind != b.kind
        if closed:
            required = min(lower_bound(closed, o) for o in choices(closed))
            separate = sum(min(lower_bound([w], o) for o in feasible(w)) for w in closed)
            actual = sum(t < s.due for w in closed for t, s in schedule(w, choose(closed)))
            check(required == actual, "unattained lower bound")
            closed_counts.update(
                files=1,
                windows=len(closed),
                rows=sum(len(w.stream) for w in closed),
                min_early_per_file=required,
                min_early_per_window=separate,
                files_requiring_early=required > 0,
            )
            order_sets["closed_files_no_early"][
                label(set(ORDERS).intersection(*(feasible(w, False) for w in closed)))
            ] += 1
        digest.update((pc.compact([name, chosen, selected]) + "\n").encode())
    report = dict(
        counts=counts, closed=closed_counts, orders=order_sets, plan_sha256=digest.hexdigest()
    )
    report["prefix"] = cross_check(games, report)
    return report


def cross_check(games, report):
    """Verify every order without treating the known repeat tick as an input."""
    stats = Counter()
    closed_stats = Counter()
    for windows in games.values():
        joint = dict.fromkeys(ORDERS, 0)
        has_closed = False
        for w in windows:
            obs = prefix.observations(w)
            costs = {o: prefix.bound(w, obs, o) for o in ORDERS}
            valid = {o for o in ORDERS if costs[o] is not None}
            on_time = {o for o in ORDERS if costs[o] == 0}
            uniform = {o for o in ORDERS if prefix.uniform(w, obs, o)}
            check(valid == feasible(w), "prefix order disagreement")
            check(on_time == feasible(w, False), "early receipt disagreement")
            check(uniform == common_delay(w), "constant offset disagreement")
            check(all(costs[o] == lower_bound([w], o) for o in valid), "wrong minimum")
            stats["order_mode_checks"] += 3 * len(costs)
            if len(obs[0]) != len({d for d, _, _ in obs[0]}):
                separate = {o: prefix.bound(w, obs, o, ties=False) for o in ORDERS}
                stats["split_delta"] += costs != separate
                stats["tied"] += 1
            if not w.stream or w.cut or w.removals:
                continue
            has_closed = True
            closed_stats["windows"] += 1
            closed_stats["rows"] += len(w.stream)
            closed_stats["min_early_per_window"] += min(costs[o] for o in valid)
            joint = {o: v + costs[o] for o, v in joint.items() if o in valid}
            stats["no_single_delay"] += not uniform
            stats["no_nonnegative"] += not on_time
        if has_closed:
            check(joint, "no common order in the prefix model")
            minimum = min(joint.values())
            closed_stats["files"] += 1
            closed_stats["files_requiring_early"] += minimum > 0
            closed_stats["min_early_per_file"] += minimum
    check(dict(closed_stats) == report["closed"], "joint prefix mismatch")
    return dict(stats)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--joined", type=Path, required=True)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--print", action="store_true")
    args = p.parse_args()
    games = load(args.snapshot, args.joined)
    text = json.dumps(analyze(games), sort_keys=True, indent=2) + "\n"
    if args.check:
        check(text.encode() == OUT.read_bytes(), "confirmation constraints changed")
    print(text, end="")


if __name__ == "__main__":
    main()
