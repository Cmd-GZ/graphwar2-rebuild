"""Independent, tick-by-tick check of how many early receipts are necessary.

Reconstruct pending entries from their deadlines and the removal stream.
No receipt timestamps or proposed schedules are used in this computation.
"""

from collections import defaultdict


def observations(w):
    # Only scheduling, removal and the end of execution determine observability here.
    # Neither Slot.times nor schedule() contributes to this check.
    pending = defaultdict(list)
    for s in w.slots:
        pending[s.due].append((s.kind, s.key))
    removed = defaultdict(set)
    for tick, key in w.removals:
        removed[tick].add(key)
    host = []
    erased = set()
    for t in sorted(pending.keys() | removed.keys()):
        if t > w.end:
            break
        for tag, key in pending[t]:
            if tag == "O" or key not in erased:
                host.append((t, tag, key))
        if not removed[t].isdisjoint(key for tag, key in pending[t] if tag == "L"):
            raise ValueError("cannot order removal and death in the same tick")
        erased.update(removed[t])
    local, target = defaultdict(list), defaultdict(list)
    for rows, dest in ((host, local), (w.stream, target)):
        for t, k, key in rows:
            dest[t].append((k, key))
    if any(not w.start < tick <= w.end for tick in target):
        raise ValueError("delivery outside the execution window")
    return tuple(host), local, target


def bound(w, obs, order, *, ties=True):
    """Minimum early receipts, or None if the stream is impossible in this order."""
    return tally(w, obs, order, ties=ties)[0]


def tally(w, obs, order, *, ties=True, previous=False):
    """Minimum early count and number of all schedules, independent of Slot.times."""
    host, local, target = obs
    n = len(host)
    front, back = order.split("T")
    # State is how many of the server's confirmations have been consumed.
    # Each history has exactly one predecessor prefix at the preceding tick.
    # Count all paths, even if they do not attain the smallest cost.
    costs = {0: 0}
    ways = {0: 1}
    for t in range(w.start + 1, w.end + 1):
        after = {}
        counts = defaultdict(int)
        rows = target.get(t, ())
        due = local.get(t, ())
        before = [row for label in front for row in due if row[0] == label]
        end = [row for label in back for row in due if row[0] == label]
        visible = len(rows) - len(before) - len(end)
        if (
            visible < 0
            or list(rows[: len(before)]) != before
            or list(rows[len(before) + visible :]) != end
        ):
            return None, 0
        fragment = rows[len(before) : len(before) + visible]
        for i, cost in costs.items():
            used = 0
            if visible == 0:
                after[i] = min(after.get(i, n + 1), cost)
                counts[i] += ways[i]
            for j in range(i, n):
                d, k, key = host[j]
                if previous and t < d - 1:
                    break
                if d < t or (d == t and k in front):
                    if used >= visible or (k, key) != fragment[used]:
                        break
                    used += 1
                cost += t < d
                if used == visible and (not ties or j + 1 == n or host[j + 1][0] != d):
                    after[j + 1] = min(after.get(j + 1, n + 1), cost)
                    counts[j + 1] += ways[i]
        if not after:
            return None, 0
        costs, ways = after, counts
    return costs.get(n), ways.get(n, 0)


def uniform(w, obs, order):
    host, _, _ = obs
    if not host:
        return not w.stream
    position = {k: i for i, k in enumerate(order)}
    for delta in range(w.start + 1 - host[0][0], w.end - host[-1][0] + 1):
        events = []
        for i, (d, k, key) in enumerate(host):
            events.append((d, position[k], i, k, key))
            if delta > 0 or (delta == 0 and position[k] < position["T"]):
                events.append((d + delta, position["T"], i, k, key))
        if [(t, x, y) for t, _, _, x, y in sorted(events)] == w.stream:
            return True
    return False
