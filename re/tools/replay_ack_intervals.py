#!/usr/bin/env python3
"""Post hoc identification limits on ordered acknowledgements in complete windows."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from itertools import groupby
import json
from math import comb
from pathlib import Path

import replay_confirmation_order as source

ORDERS = source.ORDERS
MODES = ("first", "previous")


@dataclass(frozen=True)
class Bounds:
    slots: tuple
    lo: tuple
    hi: tuple

    def count(self):
        """Count sorted schedules without iterating over ticks or their product."""
        # A deadline group has a single arrival, even if it holds several entries.
        edges = [
            (lo, hi)
            for i, (s, lo, hi) in enumerate(zip(self.slots, self.lo, self.hi, strict=True))
            if not i or self.slots[i - 1].due != s.due
        ]
        ways = [1]
        for end, (lower, _) in enumerate(edges, 1):
            # Inclusion-exclusion over adjacent descents. Forcing the last
            # k-1 edges to descend restricts all k values to the intersection
            # (bounds are nondecreasing). Choose k values in descending order.
            total = 0
            for k in range(1, end + 1):
                width = edges[end - k][1] - lower + 1
                if width < k:
                    break
                term = ways[end - k] * comb(width, k)
                total += term if k % 2 else -term
            ways.append(total)
        return ways[-1]

    @property
    def ambiguous(self):
        return self.lo != self.hi

    @property
    def forced(self):
        return tuple(t < s.due for t, s in zip(self.hi, self.slots, strict=True))


def project(slots, order, times):
    """Walk only nonempty ticks, in subscription order, with a live pending set."""
    todo = set(range(len(slots)))
    actions = defaultdict(lambda: defaultdict(list))
    for i, (slot, arrival) in enumerate(zip(slots, times, strict=True)):
        actions[slot.due][slot.kind].append(i)
        actions[arrival]["T"].append(i)
    output = []
    for tick, todo_at in sorted(actions.items()):
        for tag in order:
            for i in todo_at[tag]:
                if tag == "T":
                    if i in todo:
                        continue
                else:
                    todo.remove(i)
                output.append((tick, slots[i].kind, slots[i].key))
    return output


def bounds(w, order, mode):
    """Exact coordinatewise minima and maxima for the fixed order, or None."""
    if w.cut or w.removals or not w.stream or not w.slots:
        raise ValueError("need a complete nonempty execution without removals")
    if order not in ORDERS or mode not in MODES:
        raise ValueError("unknown order or lower bound")
    source.validate(w)
    slots = tuple(sorted(w.slots, key=lambda s: s.due))
    lo, hi = [], []
    for due, batch in groupby(slots, key=lambda s: s.due):
        group = list(batch)
        # Prefix maximum enforces the single stream even across event kinds.
        low = lo[-1] if lo else w.start + 1
        if mode == "previous":
            low = max(low, due - 1)
        high = w.end
        for s in group:
            if len(s.times) == 2:
                low = max(low, s.times[1])
                high = min(high, s.times[1])
            else:
                high = min(high, due - int(order.index(s.kind) < order.index("T")))
        if low > high:
            return None
        lo.extend([low] * len(group))
        hi.extend([high] * len(group))
    for i in range(len(hi) - 2, -1, -1):
        hi[i] = min(hi[i], hi[i + 1])
    # All repeat times are fixed. Silent frames cannot affect visible order.
    if any(project(slots, order, v) != w.stream for v in (lo, hi)):
        return None
    return Bounds(slots, tuple(lo), tuple(hi))


def solve(games, mode):
    """Return all common orders and the selected order per file."""
    for name, group in games.items():
        windows = [w for w in group if w.stream and not w.cut and not w.removals]
        if not windows:
            continue
        common = {}
        for order in ORDERS:
            results = [bounds(w, order, mode) for w in windows]
            if all(results):
                common[order] = results
        if not common:
            raise ValueError("no joint order")
        chosen = min(common, key=lambda order: (order.index("T"), order))
        yield name, windows, common, chosen


def summary(games, mode):
    files, windows, acks, orders, kinds = (Counter() for _ in range(5))
    digest = sha256()
    for name, group, common, chosen in solve(games, mode):
        # Compare with the existing construction only after solving independently.
        assert common.keys() == source.choices(group)
        assert chosen == source.choose(group)
        # A cut or interrupted window could rule out an order that works
        # for all closed windows. Verify the corpus-specific intersection.
        if common.keys() != source.choices(games[name]):
            raise ValueError("other windows narrow the file order")
        orders[chosen] += 1
        selected = common[chosen]
        f_min = min(sum(sum(x.forced) for x in results) for results in common.values())
        assert sum(sum(x.forced) for x in selected) == f_min
        files.update(total=1, forced=f_min > 0, ambiguous=any(x.ambiguous for x in selected))
        for i, (w, b) in enumerate(zip(group, selected, strict=True)):
            others = [results[i] for results in common.values()]
            assert list(zip(b.hi, b.slots)) == source.schedule(w, chosen)
            any_amb = any(x.ambiguous for x in others)
            all_amb = all(x.ambiguous for x in others)
            any_forced = any(any(x.forced) for x in others)
            all_forced = all(any(x.forced) for x in others)
            either = len({x.lo for x in others} | {x.hi for x in others}) > 1
            windows.update(
                total=1,
                rows=len(w.stream),
                chosen_ambiguous=b.ambiguous,
                chosen_unique=not b.ambiguous,
                chosen_forced=any(b.forced),
                chosen_forced_ambiguous=any(b.forced) and b.ambiguous,
                ambiguous_every_order=all_amb,
                ambiguous_some_order=any_amb,
                unique_every_order=not any_amb,
                unique_across_orders=not either,
                forced_every_order=all_forced,
                forced_some_order=any_forced,
            )
            for j, s in enumerate(b.slots):
                variable = b.lo[j] != b.hi[j]
                forced = b.forced[j]
                acks.update(
                    total=1,
                    repeated=len(s.times) == 2,
                    chosen_variable=variable,
                    chosen_forced=forced,
                    chosen_forced_variable=forced and variable,
                    variable_every_order=all(x.lo[j] != x.hi[j] for x in others),
                    variable_some_order=any(x.lo[j] != x.hi[j] for x in others),
                    forced_every_order=all(x.forced[j] for x in others),
                    forced_some_order=any(x.forced[j] for x in others),
                )
                kinds[s.kind + ("_variable" if variable else "_fixed")] += 1
                kinds[s.kind + "_forced"] += forced
            digest.update((source.pc.compact([name, i, chosen, b.lo, b.hi]) + "\n").encode())
    return dict(
        files=files,
        windows=windows,
        acknowledgements=acks,
        orders=orders,
        kinds=kinds,
        endpoints_sha256=digest.hexdigest(),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--snapshot", required=True, type=Path)
    p.add_argument("--joined", required=True, type=Path)
    p.add_argument("--check", required=True, action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("need assertions")
    games = source.load(args.snapshot, args.joined)
    out = {mode: summary(games, mode) for mode in MODES}
    expected = Path(__file__).resolve().parents[1] / "fixtures/replay_ack_intervals.json"
    assert out == json.loads(expected.read_bytes())
    print(json.dumps(out, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
