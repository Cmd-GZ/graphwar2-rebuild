"""Check release order, module lifetime and ordered u32 reads of layout path rows."""

from collections import Counter
from typing import NamedTuple

from campaign_layout_edges import MULTI
from campaign_setup_order import BOTS
from linux_oracle import _require as check


class Lifetime(NamedTuple):
    releases: tuple
    weak: tuple
    reads: tuple


def consumes(row):
    """The loop over owned target IDs only runs when the leftmost key exists."""
    if row.key[0] not in (6, 17):
        return False
    source = min(row.targets, key=lambda n: row.inputs["coords"][n][0])
    return source in row.inputs["paths"]


def weak(row, count, old=False):
    if not row.expected.summary["calls"]:
        return ()
    cursor = row.expected.order.index("C")
    after = int(row.key[0] in MULTI and not consumes(row))
    end = (3, cursor + 1, 0) if old else (3, len(row.expected.order), count - after)
    return ((4, cursor, 0), end)


def scalar(row, wide=False):
    """Expected membership scans, including repetitions under the same key."""
    graph = row.inputs["paths"]
    seen = Counter()
    if row.key[0] in BOTS:
        bots = [n for n, owner in row.roster if owner == row.owners[1]]
    out = []
    for query, key in enumerate(row.expected.summary["lookups"]):
        ids = graph.get(key, ())
        goals = row.targets
        if row.key[0] in BOTS:
            goals = [bots[seen[key]]]
            seen[key] += 1
        for goal in goals:
            n = ids.index(goal) + 1 if goal in ids else len(ids)
            if wide and len(ids) >= 16:
                n = max(16, n)
            out.extend((query, key, i) for i in range(n))
            if goal not in ids:
                break
    return tuple(out)


def normalized(reads):
    # A single vector load can arrive as two adjacent callbacks.
    return tuple((q, k, j) for q, k, i, n in reads for j in range(i, i + n))


def baseline(row, actual):
    """Check the measured Linux trace against the branch and data it consumed."""
    releases, writes, reads = actual
    k = row.key[0]
    check(writes == weak(row, len(releases)), (row.key, "Weak", writes))
    check(
        normalized(reads) == scalar(row) and all(w == 1 for *_, w in reads),
        (row.key, "short circuit"),
    )
    names = [n for n, _, _ in releases]
    check(names.count("targets") == int(k in MULTI), (row.key, "target vector", names))
    if k in MULTI:
        check(
            names[0 if consumes(row) else -1] == "targets",
            (row.key, "release order", names),
        )
    paths = row.inputs["paths"]
    table = bool(paths and writes)
    check(names.count("table") == int(table), (row.key, "table", names))
    rows = {n for n, ids in paths.items() if ids} if table else set()
    check({n for n in names if isinstance(n, int)} == rows, (row.key, "released rows"))
    for name, cursor, value in releases:
        expected = 3 if name == "targets" and not consumes(row) else 4
        check(value == expected, (row.key, "Weak on release", name, value))
        if name not in ("human", "bot"):
            check(cursor == len(row.expected.order), (row.key, "early release", cursor))
        if isinstance(name, int):
            check(
                names.index(name) < names.index("table"), (row.key, "row after table")
            )


def verify(row, ref, actual, previous=False):
    releases, writes, reads = ref
    if previous:
        # 02e2853b dropped the statement temporary at the solver return.
        # No loop consumed its target vector. Project that control from the
        # original events, preserving every individual row and roster release.
        if consumes(row):
            releases = (*releases[1:], releases[0])
        releases = tuple((name, when, 3) for name, when, _ in releases)
        writes = weak(row, len(releases), True)
    check(actual.releases == releases, (row.key, "releases", actual.releases, releases))
    check(actual.weak == writes, (row.key, "weak", actual.weak, writes))
    if previous and any(len(v) >= 16 for v in row.inputs["paths"].values()):
        check(
            normalized(actual.reads) == scalar(row, True),
            (row.key, "wide indices", actual.reads[:8]),
        )
        check(any(w > 1 for *_, w in actual.reads), (row.key, "expected packed reads"))
    else:
        check(actual.reads == reads, (row.key, "reads", actual.reads[:8], reads[:8]))


def negative(row, ref):
    reject = []
    check(consumes(row) and ref.reads and len(ref.releases) > 1, row.key)
    for field, bad in (
        ("releases", (*ref.releases[1:], ref.releases[0])),
        ("releases", ((ref.releases[0][0], ref.releases[0][1], 3), *ref.releases[1:])),
        ("weak", weak(row, len(ref.releases), True)),
        ("reads", ref.reads[1:]),
        ("reads", ref.reads + ref.reads[:1]),
    ):
        try:
            verify(row, ref, ref._replace(**{field: bad}))
        except AssertionError as e:
            check(e.args[0][:2] == (row.key, field), e)
            reject.append(field)
        else:
            raise AssertionError((row.key, "accepted", field))
    print("rejected lifetime controls", *reject)
