"""Inputs and ordered trace checks for the ordinary-room layout callback."""

import json
from itertools import product
from typing import NamedTuple

from campaign_layout_lifetime import normalized
from linux_oracle import ROOT
from linux_oracle import _require as check


class Observation(NamedTuple):
    vote: int
    events: list
    order: list
    lookups: list
    reads: list
    counts: list | None
    cross: int | None
    deallocs: int


def cases(quick):
    for ln in (ROOT / "fixtures/level_balance.jsonl").read_text().splitlines():
        r = json.loads(ln)
        # The remaining entries concern the separate custom retry loop.
        if "accept" in r:
            check(sorted(r["roster"]) == sorted(r["soldiers"]), "fixture roster")
            yield dict(
                name=r["name"],
                kind="fixture",
                soldiers=r["roster"],
                teams={int(k): v for k, v in r["teams"].items()},
                paths={int(k): v for k, v in r["paths"].items()},
                fixture=r,
            )
        else:
            check("decisions" in r and "reject" in r, ("unknown fixture", r["name"]))
    # An extra assigned or unassigned entity can contribute a path row.
    if not quick:
        for roster in ([1, 2], [2, 1]):
            for roles in product((0, 1, None), repeat=3):
                teams = {i: t for i, t in enumerate(roles, 1) if t is not None}
                for rows in product((None, [], [1], [2, 1, 2]), repeat=3):
                    paths = {i: p for i, p in enumerate(rows, 1) if p is not None}
                    yield dict(
                        name=(roster, roles, rows),
                        kind="rows",
                        soldiers=roster,
                        teams=teams,
                        paths=paths,
                    )
    # Hits around the ends of complete 16-wide groups, in the tail or absent.
    for n in (2, 7, 8, 14, 15, 16, 17, 18, 29, 30, 31, 32, 33, 47, 48, 49):
        for i in sorted({0, 1, n // 2, n - 2, n - 1}):
            for hit in ("both", "enemy", "ally"):
                graph = {}
                for sid in (1, 2):
                    row = [37] * n
                    if hit != "ally":
                        row[i] = 3 - sid
                    if hit != "enemy":
                        row[(i + 1) % n] = sid
                    graph[sid] = row
                yield dict(
                    name=f"scan-{n}-{i}-{hit}",
                    kind="scan",
                    soldiers=[1, 2],
                    teams={1: 0, 2: 1},
                    paths=graph,
                )


def verify(row, obs, previous, original):
    name = row["name"]
    paths, teams, roster = (row[k] for k in ("paths", "teams", "soldiers"))
    check(sorted(obs.order) == sorted(paths), (name, "keys"))
    own = [[s for s in roster if teams.get(s) == t] for t in (0, 1)]
    # Each read is identified by phase (enemy=1, own=0), row key and u32 offset.
    words = []
    packed = set()

    def reaches(cross, sid, target):
        data = paths[sid]
        hit = target in data
        n = data.index(target) + 1 if hit else len(data)
        if previous:
            # The old scan handles complete groups of 16 then a scalar tail.
            end = min(len(data) // 16, (n + 15) // 16) * 16
            if end:
                packed.add((cross, sid))
            n = max(n, end)
        words.extend((cross, sid, i) for i in range(n))
        return hit

    visited = []
    cross = True
    for sid in obs.order:
        visited.append(sid)
        if sid in teams and not all(
            reaches(1, sid, enemy) for enemy in own[1 - teams[sid]]
        ):
            cross = False
            break
    counts = None
    lookups = []
    if len(own[0]) == len(own[1]):
        counts = [
            sum(reaches(0, s, t) for s in ids if s in paths for t in ids) for ids in own
        ]
        if paths:
            lookups = own[0] + own[1]
    balanced = counts is None or abs(counts[0] - counts[1]) <= max(counts) // 100
    check(obs.vote == int(cross and balanced), (name, "vote", obs.vote))
    if original:
        check(obs.cross == int(cross), (name, "cross", obs.cross))
    check(obs.counts == counts, (name, "counts", obs.counts, counts))
    events = [("weak", 3), ("weak", 4), ("paths", 1), ("sRc", 2), ("s", 1), ("tRc", 2)]
    for sid in roster + visited:
        events.extend([("t", 1), ("team", sid), ("t", 0)])
    events.extend([("tRc", 1), ("s", 0), ("sRc", 1), ("weak", 3), ("weak", 2)])
    check(obs.events == events, (name, "borrow", obs.events[:24]))
    check(obs.lookups == lookups, (name, "lookups", obs.lookups))
    check(
        {(phase, k) for phase, k, _, w in obs.reads if w > 1} == packed, (name, "width")
    )
    actual = normalized(obs.reads)
    if actual != tuple(words):
        i = next(
            (i for i, (a, b) in enumerate(zip(actual, words)) if a != b),
            min(len(actual), len(words)),
        )
        raise AssertionError(
            (
                name,
                "reads",
                len(actual),
                len(words),
                i,
                actual[i : i + 3],
                words[i : i + 3],
            )
        )
    if "fixture" in row:
        r = row["fixture"]
        check(
            (obs.vote, cross, counts, lookups, visited)
            == (r["accept"], r["cross"], r["counts"], r["lookups"], r["rows"]),
            (name, "fixture"),
        )
    return cross, actual


def reject(reason, fn, *args):
    try:
        fn(*args)
    except AssertionError as e:
        check(e.args[0][1] == reason, (reason, "unrelated failure", e))
    else:
        raise AssertionError(("accepted mutation", reason))


def negative(row, obs, previous, original):
    if row["name"] == "self_missing":
        reject(
            "counts",
            verify,
            row,
            obs._replace(counts=obs.counts[::-1]),
            previous,
            original,
        )
    if row["name"] != "scan-16-0-both":
        return
    mutations = {
        "vote": obs._replace(vote=obs.vote ^ 1),
        "borrow": obs._replace(events=obs.events[1:]),
        "keys": obs._replace(order=obs.order[1:]),
        "lookups": obs._replace(lookups=obs.lookups[::-1]),
        "reads": obs._replace(reads=obs.reads[:-1]),
    }
    if original:
        mutations["cross"] = obs._replace(cross=obs.cross ^ 1)
    for label, bad in mutations.items():
        reject(label, verify, row, bad, previous, original)
    reject("width", verify, row, obs, not previous, original)
    print("rejected", *mutations, "width counts handoff")
