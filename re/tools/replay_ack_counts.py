"""Count complete-window confirmation schedules by intervals and by local tick execution."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from math import prod
from pathlib import Path

import replay_ack_intervals as iv
from replay_confirmation_order import check, load, prefix


def verify_summary(actual, section):
    fixture = Path(__file__).resolve().parents[1] / "fixtures/replay_ack_extremes.json"
    expected = json.loads(fixture.read_bytes())[section]
    # Keep zero-valued keys and distinguish JSON booleans from counts.
    check(
        json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True),
        f"{section} differed from the frozen corpus",
    )


def audit(games):
    totals = Counter()
    untied = []
    digest = sha256()
    for name, group, common, selected in iv.solve(games, "first"):
        check(set(common) == iv.source.choices(games[name]), "unexpected file order")
        check(selected == iv.source.choose(games[name]), "unexpected order selection")
        totals["files"] += 1
        for i, w in enumerate(group):
            obs = prefix.observations(w)
            tied = len({s.due for s in w.slots}) != len(w.slots)
            totals.update(windows=1, tied_windows=tied)
            for order in iv.ORDERS:
                for mode in iv.MODES:
                    got = iv.bounds(w, order, mode)
                    previous = mode == "previous"
                    minimum, actual = prefix.tally(w, obs, order, previous=previous)
                    n = got.count() if got else 0
                    check(n == actual, ("independent count", order, mode, n, actual))
                    totals.update(comparisons=1)
                    digest.update(
                        (json.dumps([name, i, order, mode, n]) + "\n").encode()
                    )
                    if not got:
                        check(
                            order not in common and not n and minimum is None,
                            "file feasibility",
                        )
                        continue
                    check(
                        n > 0
                        and minimum == sum(got.forced)
                        and (n > 1) == got.ambiguous,
                        ("earliest count", n, minimum),
                    )
                    widths = [
                        hi - lo + 1 for lo, hi in zip(got.lo, got.hi, strict=True)
                    ]
                    grouped = {
                        s.due: width for s, width in zip(got.slots, widths, strict=True)
                    }
                    check(
                        n <= prod(grouped.values()) <= prod(widths), "invalid product"
                    )
                    if previous:
                        # A flexible group is [d-1,d]. After intersecting bounds
                        # fixed groups cannot overlap it in the wrong direction.
                        check(
                            all(1 <= width <= 2 for width in widths)
                            and n == prod(grouped.values())
                            and all(
                                a.due == b.due or hi <= lo
                                for a, b, hi, lo in zip(
                                    got.slots, got.slots[1:], got.hi, got.lo[1:]
                                )
                            ),
                            "unexpected dependence",
                        )
                    if order != selected:
                        continue
                    expand = (
                        prefix.tally(w, obs, order, ties=False, previous=previous)[1]
                        if tied
                        else n
                    )
                    check(expand >= n, "untying reduced the number of solutions")
                    totals[mode + "_ambiguous"] += n > 1
                    totals[mode + "_max"] = max(totals[mode + "_max"], n)
                    totals[mode + "_loose"] += n != expand
                    totals[mode + "_naive"] += n != prod(widths)
                    totals[mode + "_coupled"] += n != prod(grouped.values())
                    if previous and n != expand:
                        untied.append(
                            dict(
                                slots=len(widths),
                                groups=len(grouped),
                                free=sum(x == 2 for x in widths),
                                tied=n,
                                split=expand,
                            )
                        )
    return dict(
        counts=dict(totals), previous_if_split=untied, sha256=digest.hexdigest()
    )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--joined", type=Path, required=True)
    p.add_argument("--check", action="store_true", required=True)
    args = p.parse_args()
    data = load(args.snapshot, args.joined)
    result = audit(data)
    print(json.dumps(result, sort_keys=True))
    verify_summary(result, "schedules")


if __name__ == "__main__":
    main()
