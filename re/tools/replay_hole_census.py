#!/usr/bin/env python3
"""C-13. Audit the last-blocker score and its full recorded explosion projection.

Raw JSONL does not contain every predicted QueueDestroyObstacle. Reconstruct
only the explosion fields, and count delayed DestroyObstacle separately.
Four-route verdicts concern content, not the delayed queue or delivery ticks.
"""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path

import ballistic_residuals as br
import bit_exact_attrib as ba
import prefire_corpus as pc
import prefire_history as ph
from ballistic_residuals import check

FIX = pc.ROOT / "fixtures"
FIELDS = {"EffectInfo.pos_x": 0, "EffectInfo.pos_y": 1}
# Both replay_attrib and batch_conv stop logging field differences at 16.
DIFF_LIMIT = 16


def snapshot(root):
    guard = json.loads((FIX / "guardrails.json").read_bytes())["corpus"]
    check(all(p.is_file() and not p.is_symlink() for p in root.iterdir()), "non-file in snapshot")
    files, names, digest, count = ba.corpus_scan(root)
    check(
        (len(files), names, digest, count)
        == (guard["count"], guard["names_sha256"], guard["digest_sha256"], guard["replays"]),
        "snapshot changed",
    )
    return [root / name for name in sorted(files) if name.isdigit()]


def read_axes(files, paths, reference):
    keys, skipped, stats = br.windows(files)
    check(stats == reference["corpus"], "calculation windows changed")
    fields = (
        "diffs",
        "blocked",
        "obs_destroy",
        "content_ok",
        "owners",
        "our_destroy_in_window",
        "obs_destroy_in_window",
    )
    baseline = None
    for label, records in br.verified_dumps(paths, reference["axes_sha256"]):
        br.read_axis(records, keys, skipped)
        rows = {(r["file"], r["batch"]): {k: r[k] for k in fields} for r in records if "batch" in r}
        if baseline is None:
            baseline = rows
        else:
            check(rows == baseline, f"{label} fields differ")
    return baseline


def forecasts(raw, entries, reference):
    """Rebuild both digests before using a single opening or window verdict."""
    scores, games = {}, defaultdict(list)
    score_hash, joint_hash = sha256(), sha256()
    for (name, j), (rows, forced, shots) in entries:
        key = name, j
        check(type(j) is int and key in raw and key not in scores, "unexpected or duplicate verdict")
        check(type(shots) is int and shots == len(raw[key]["owners"]), "shot count")
        check(type(forced) is int and 0 <= forced < len(rows), "unknown forced choice")
        games[name].append(rows)
        score_hash.update(ph.line([name, j, forced, shots, rows]))
        scores[key] = (sum(row[0] for row in rows), len(rows), rows[forced][0])
    check(list(raw) == list(scores), "missing or reordered verdict")
    joint = {}
    for name, game in games.items():
        common = br.joint_counts(game)
        check(any(common.values()), "no common opening and route")
        joint_hash.update(ph.line([name, list(common.values())]))
        joint[name] = [r for r in br.ROUTES if common[r]]
    check(score_hash.hexdigest() == reference["verdict_sha256"], "opening verdict mismatch")
    check(joint_hash.hexdigest() == reference["joint_sha256"], "whole-game mismatch")
    return scores, joint


def word(x):
    value = float(x)
    check(math.isfinite(value), "non-finite position")
    return pc.as_u64(value)


def xy(data):
    return word(data["pos_x"]), word(data["pos_y"])


def pair(coords):
    x, y = coords
    return word(x), word(y)


def explosions(events, owners, diffs):
    """Match each logged difference by field and observed bits across *all* effects."""
    points, starts, active = [], [], []
    fields = defaultdict(list)
    for i, (_, kind, event) in enumerate(events):
        if kind == "FunctionActive":
            active.append(event["owner_id"])
        if kind != "EffectInfo":
            continue
        point = xy(event)
        slot = None
        if event["effect_type"] == "ExplosionEffect":
            check(i > 0 and events[i - 1][1] == "FunctionActive", "missing activation")
            slot = len(points)
            points.append(point)
            starts.append(event["start_tick"])
        for n, bits in enumerate(point):
            fields[n, bits].append(slot)
    check(active == owners and len(points) == len(owners), "shot order or count changed")
    check(len(set(points)) == len(points), "ambiguous explosion point")
    check(len(diffs) < DIFF_LIMIT, "differences may be truncated")
    predicted = list(map(list, points))
    for diff in diffs:
        if diff["path"] not in FIELDS:
            continue
        check(diff["kind"] == "EffectInfo", "wrong difference kind")
        n = FIELDS[diff["path"]]
        before, after = word(diff["observed"]), word(diff["ours"])
        hits = fields[n, before]
        check(len(hits) == 1 and hits[0] is not None, "ambiguous or unrelated effect field")
        slot = hits[0]
        check(predicted[slot][n] == before != after, "repeated or unchanged field")
        predicted[slot][n] = after
    return points, starts, list(map(tuple, predicted))


def classify(row, window, delayed, at_end, last_tick, stats):
    seen = defaultdict(list)
    check(all(t <= u for (t, _), (u, _) in zip(delayed, delayed[1:])), "delivery order")
    for tick, point in delayed:
        seen[point].append(tick)
    check([p for _, p in delayed] == list(map(pair, row["obs_destroy"])), "observation mismatch")
    check(row["obs_destroy_in_window"] == row["our_destroy_in_window"] == 0, "early hole")
    points, starts, predicted = explosions(window, row["owners"], row["diffs"])
    stats["position_diffs"] += sum(d["path"] in FIELDS for d in row["diffs"])
    if row["blocked"] is None:
        check(not seen, "observed hole without blocker")
        return None
    blocked = pair(row["blocked"])
    check(predicted.count(blocked) == 1, "missing or ambiguous predicted blocker")
    if not seen:
        check(len(points) == 1 and at_end and last_tick < starts[0], "unexplained absent hole")
        return "cut", 0, 0, starts[0] - last_tick
    check(seen.keys() <= set(points), "hole without matching explosion")
    order = [points.index(p) for p in seen]
    check(predicted.index(blocked) == max(order), "last blocker differs from shot order")
    # Match bit_exact_attrib's historical repr-based membership test too.
    hit = tuple(map(repr, row["blocked"])) in {tuple(map(repr, p)) for p in row["obs_destroy"]}
    check(hit == (blocked in seen), "repr and bit comparison differ")
    stats["last_blocker_hits"] += hit
    stats["observed_batches"] += 1
    stats["first_order_differs"] += order != sorted(order)
    stats["last_blocker_not_last_shot"] += max(order) != len(points) - 1
    for p, i in zip(seen, order, strict=True):
        times = seen[p]
        check(len(times) <= 2, "third delivery")
        dt = times[0] - starts[i]
        check(dt in (0, -1), "unexpected first delivery")
        stats["at_explosion" if dt == 0 else "one_tick_early"] += 1
        if len(times) == 2:
            lag = times[1] - times[0]
            stats["repeat_same_tick" if not lag else "repeat_later"] += 1
            stats["max_repeat_lag"] = max(stats["max_repeat_lag"], lag)
    missed = sum(predicted[i] != points[i] for i in order)
    stats["observed_points"] += len(order)
    stats["matching_points"] += len(order) - missed
    stats["all_points_match"] += missed == 0
    status = "last_miss" if blocked not in seen else "earlier_miss" if missed else "all_match"
    check((blocked in seen) == (predicted[max(order)] == points[max(order)]), "cross-hit")
    check(not (missed and row["content_ok"]), "mismatch in a content hit")
    return status, len(seen), missed, 0


def summarize(files, raw, votes, joint):
    stats, groups, names = Counter(), defaultdict(Counter), defaultdict(set)
    stamp, tails = sha256(), []
    used = set()
    for path in files:
        events = list(pc.read(path))
        state = None
        for _, kind, data in events:
            if kind == "GameStateInfo":
                state = data["game_state"]
            elif kind == "DestroyObstacle":
                check(state == "ExecutingResults" and data["radius"] == 0.5, "unusual delivery")
                stats["destroy_rows"] += 1
            elif kind == "QueueDestroyObstacle":
                raise ValueError("queue is visible")
        for j, (a, end, z) in enumerate(pc.windows(events)):
            key = path.name, j
            delayed = [(t, xy(v)) for t, k, v in events[end + 1 : z] if k == "DestroyObstacle"]
            if key not in raw:
                check(not delayed, "hole in empty window")
                continue
            used.add(key)
            row = raw[key]
            outcome = classify(
                row,
                events[a : end + 1],
                delayed,
                z == len(events),
                max(t for t, _, _ in events[end:z]),
                stats,
            )
            if outcome is None:
                continue
            status, count, missed, delta = outcome
            if delta:
                tails.append(delta)
            total, n, forced = votes[key]
            routes = joint[path.name]
            stamp.update(ph.line([*key, outcome, delayed, total, n, forced, routes]))
            names[status].add(path.name)
            groups[status].update(
                batches=1,
                shots=len(row["owners"]),
                points=count,
                points_missed=missed,
                rows=len(delayed),
                multi_shot=len(row["owners"]) > 1,
                raw_content=row["content_ok"],
                history_content=forced,
                all_host_openings=total == n,
                some_host_openings=0 < total < n,
                all_four_fixed_routes=len(routes) == 4,
            )
    check(used == raw.keys(), "unprocessed windows")
    check(sum(c["rows"] for c in groups.values()) == stats["destroy_rows"], "unassigned hole")
    for label, group in groups.items():
        group["files"] = len(names[label])
    return dict(stats=stats, groups=groups, tail_leads=sorted(tails), keyed_sha256=stamp.hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument(
        "--json", required=True, nargs=3, type=Path, metavar=("FIRE", "BATCH", "CONV")
    )
    parser.add_argument("--variants", required=True, type=Path, help="private ordered verdict JSONL")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", type=Path, nargs="?", const=FIX / "replay_hole_census.json")
    mode.add_argument("--print", action="store_true")
    args = parser.parse_args()
    reference = json.loads(br.OUT.read_bytes())
    files = snapshot(args.snapshot)
    raw = read_axes(files, args.json, reference)
    with args.variants.open("rb") as src:
        votes, joint = forecasts(raw, map(json.loads, src), reference)
    report = summarize(files, raw, votes, joint)
    check(snapshot(args.snapshot) == files, "snapshot changed during census")
    for axis, guard in json.loads((FIX / "guardrails.json").read_bytes())["axes"].items():
        check(
            report["stats"]["observed_batches"] == guard["destroy_checked"]
            and report["stats"]["last_blocker_hits"] == guard["destroy_ok"],
            f"{axis} raw score",
        )
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.check:
        check(args.check.read_bytes() == text.encode(), "hole census changed")
    print(text, end="")


if __name__ == "__main__":
    main()
