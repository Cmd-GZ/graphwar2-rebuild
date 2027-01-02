#!/usr/bin/env python3
"""C-13. Compare *fixed whole-game* room and recorder math environments.

Keep all openings and both library choices throughout a replay. Freeze forecasts
before grading. The per-batch and per-game existential scores use hindsight.
They never replace the three raw axes or the locked history forecast.
"""

import argparse
import gzip
import hashlib
import json
import os
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import prefire_corpus as pc
import prefire_history as ph

OUT = Path(__file__).resolve().parents[1] / "fixtures/ballistic_residuals.json"
ROUTES = ("host_host", "steam_host", "host_steam", "steam_steam")
COORDS = {"EffectInfo.pos_x", "EffectInfo.pos_y", "FunctionPoints.end_x"}
EXPR = "FunctionInfo.corrected_function"


def check(ok, text):
    if not ok:
        raise ValueError(text)


def call(binary, action, requests, library):
    env = os.environ.copy()
    if library is not None:
        env["LD_PRELOAD"] = os.fspath(library)
    result = subprocess.run(
        [binary, action],
        env=env,
        input=b"".join(map(ph.line, requests)),
        stdout=subprocess.PIPE,
        check=True,
    )
    rows = [json.loads(row) for row in result.stdout.splitlines()]
    check(len(rows) == len(requests), f"{action}: incomplete result")
    return rows


def predict_pair(binary, lib, jobs):
    """One sender process per environment; one fresh receiver per pairing.

    Preserve decimal strings across the pipe. The split host control must
    match every ordinary in-process trial *before* opening any score window.
    """
    requests = []
    opens = {}
    turns = []
    for idx, (head, following, game, choice) in enumerate(jobs):
        opens[len(requests)] = game[0][1].opening.raw
        requests.append({"trial": [head, choice]})
        requests.extend(following)
        turns.extend((idx, f.messages[choice]) for _, f in game)

    def send(library):
        rows = call(binary, "--send-trial", requests, library)
        check(all(rows[index] == expected for index, expected in opens.items()), "altered profile")
        return [row for i, row in enumerate(rows) if i not in opens]

    host, steam = send(None), send(lib)
    check(len(host) == len(steam) == len(turns), "turn count")
    for a, b in zip(host, steam, strict=True):
        check((a["mode"], a["teams"]) == (b["mode"], b["teams"]), "different roster")

    grids = [
        call(binary, "--receive", packets, receiver)
        for receiver in (None, lib)
        for packets in (host, steam)
    ]
    blocks = [[] for _ in jobs]
    for (idx, ordinary), row in zip(turns, zip(*grids, strict=True), strict=True):
        check(ph.visible(row[0]) == ordinary, "split control differs from in-process prediction")
        blocks[idx].append(row)
    return blocks


def forecast(files, games, binary, lib, workers):
    groups, items, size = [], [], 0
    for path, game in zip(files, games, strict=True):
        if not game:
            continue
        (_, request), *turns = pc.project(pc.read(path))
        following = [r for _, r in turns]
        check(len(following) == len(game), "turn projection changed")
        for n in range(len(game[0][1].opening.rank)):
            if items and size + len(game) > 128:
                groups.append(items)
                items, size = [], 0
            items.append((request["open"], following, game, n))
            size += len(game)
    if items:
        groups.append(items)
    outputs = workers.map(lambda group: predict_pair(binary, lib, group), groups)
    trials = iter(branch for group in outputs for branch in group)
    digest, matrix = hashlib.sha256(), {}
    for path, game in zip(files, games, strict=True):
        if not game:
            continue
        branches = [next(trials) for _ in game[0][1].opening.rank]
        for j, ((prefix, _), rows) in enumerate(zip(game, zip(*branches, strict=True), strict=True)):
            matrix[path.name, j] = rows
            digest.update(ph.line([prefix.hex(), [[ph.visible(w) for w in row] for row in rows]]))
    check(next(trials, None) is None, "unexpected trial")
    return matrix, digest.hexdigest()


def score_file(binary, path, matrix, game):
    """Score each variant exactly once, preserving its index across turns."""
    if not game:
        return {}
    bounds = {start: (j, end) for j, (start, end, _) in enumerate(pc.windows(list(pc.read(path))))}
    with gzip.open(path, "rt", encoding="utf-8") as f:
        lines = list(f)
    requests = []
    slots = {}
    for j, at, model, choice in game:
        if at not in bounds:
            check(j == len(game) - 1, "incomplete non-final window")
            continue
        index, end = bounds.pop(at)
        check(index == j, "changed scoring key")
        if not model.shots:
            continue
        key = path.name, j
        start = len(requests)
        for row in matrix[key]:
            for pair in (row[:2], row[2:]):
                requests.append({"prediction": pair, "observed": lines[at : end + 1]})
        slots[key] = (start, len(requests), model, choice)
    check(not bounds, "unaccounted closed window")
    if not requests:
        return {}
    scores = pc.grade(binary, requests)
    result = {}
    for key, (start, stop, model, choice) in slots.items():
        variants = []
        for offset in range(start, stop, 2):
            verdicts = scores[offset] + scores[offset + 1]
            check(
                all(kind and same == order for kind, same, order in verdicts), "kind/order mismatch"
            )
            variants.append([same for _, same, _ in verdicts])
        check(len(variants) == len(model.trials), "trial count")
        result[key] = (variants, choice.forced, model.shots)
    return result


def run(binary, lib, jobs):
    files = ph.snapshot()
    with ThreadPoolExecutor(jobs) as workers:
        games, blind = ph.predict(files, binary, binary, workers)
        print("Ordinary trials complete", dict(blind), file=sys.stderr, flush=True)
        predictions, stamp = forecast(files, games, binary, lib, workers)
        print("Predictions locked", stamp, file=sys.stderr, flush=True)
        locked, controls, digest = ph.lock(files, games, binary, workers)
        print("History locked", digest, file=sys.stderr, flush=True)
        report = ph.grade(binary, locked)
        report["sample"]["files"] = len(files)
        report.update(blind=blind, controls=controls, forecast_digest=digest)
        check(json.loads(json.dumps(report)) == json.loads(ph.OUT.read_bytes()), "history mismatch")
        by_file = {p: [] for p in files}
        for path, j, at, model, choice in locked:
            by_file[path].append((j, at, model, choice))
        all_rows = {}
        for part in workers.map(lambda p: score_file(binary, p, predictions, by_file[p]), files):
            check(not all_rows.keys() & part.keys(), "duplicate prediction key")
            all_rows.update(part)
    check(len(predictions) == blind["turns"], "prediction count")
    return files, stamp, all_rows


AXES = {
    "fire": ("replay_attrib", "fire", "default"),
    "batch": ("replay_attrib", "batch", "default"),
    "batch_conv": ("batch_conv", "batch", "strict"),
}


def verified_dumps(paths, digests):
    """Read the three untouched dumps. Two axes can legitimately have identical bytes."""
    stats = [path.stat() for path in paths]
    check(
        len(stats) == len(AXES) == len({(st.st_dev, st.st_ino) for st in stats}),
        "require all three separate outputs",
    )
    for label, path in zip(AXES, paths, strict=True):
        data = path.read_bytes()
        check(hashlib.sha256(data).hexdigest() == digests[label], label + ": changed dump")
        yield label, list(map(json.loads, data.splitlines()))


def windows(files):
    keys, skipped, stats = {}, set(), Counter(files=len(files))
    for path in files:
        events = list(pc.read(path))
        starts = sum(
            k == "GameStateInfo" and v["game_state"] == "CalculatingResults" for _, k, v in events
        )
        bounds = list(pc.windows(events))
        stats.update(starts=starts, closed=len(bounds), incomplete=starts - len(bounds))
        if not bounds:
            skipped.add(path.name)
        for j, (at, end, _) in enumerate(bounds):
            owners = [v["owner_id"] for _, k, v in events[at : end + 1] if k == "FunctionPoints"]
            if owners:
                keys[path.name, j] = events[at][0], owners
                stats.update(batches=1, shots=len(owners))
            else:
                stats.update(empty=1)
    stats.update(no_window=len(skipped), games=len({name for name, _ in keys}))
    return keys, skipped, stats


def axis_inputs(records, expected, no_window):
    """Verify the ordered input inventory independently of forecast quality."""
    table, skipped = {}, set()
    previous = ""
    for row in records:
        name = row["file"]
        check(type(name) is str and name >= previous, "unordered input files")
        previous = name
        if "error" in row:
            check(row.keys() == {"file", "error"} and name not in skipped, "unexpected issue")
            if name in no_window:
                check(row["error"] == "没有结算批", "wrong reason for exclusion")
            else:
                check(
                    name in {"MANIFEST.tsv", "SHA256SUMS"}
                    and type(row["error"]) is str and row["error"].startswith("第 1 行: json:"),
                    "unexpected file error",
                )
            skipped.add(name)
            continue
        j = row["batch"]
        key = (name, j)
        check(type(j) is int and key in expected and key not in table, "unexpected or duplicate key")
        check(
            type(row["tick"]) is int
            and type(row["shots"]) is int
            and all(type(o) is int for o in row["owners"]),
            "non-integer shot header",
        )
        tick, owners = expected[key]
        check(
            (row["tick"], row["owners"], row["shots"]) == (tick, owners, len(owners)),
            "input identity",
        )
        table[key] = row
    check(skipped == no_window | {"MANIFEST.tsv", "SHA256SUMS"}, "missing metadata or exclusion")
    check(list(table) == list(expected), "missing or reordered keys")
    return table


def read_axis(records, expected, no_window):
    import r03_counter_audit as counter_audit

    table = {}
    for key, row in axis_inputs(records, expected, no_window).items():
        check(row["kind_seq_ok"] is True and row["counter_ok"] is True, "kinds or counter differ")
        if "counter_diag" in row:
            counter_audit.validate_counter_diag(
                row["counter_diag"], row["counter_ok"], require_ok=True
            )
        check(
            all(
                type(row[k]) is int and row[k] == 0
                for k in ("invalid", "missing", "extra", "collapsed")
            ),
            "partial row",
        )
        check(isinstance(row["diffs"], list), "missing details")
        paths = frozenset(d["path"] for d in row["diffs"])
        check(paths <= COORDS | {EXPR}, "unclassified discrepancy")
        check(row["content_ok"] is row["order_ok"] is (not paths), "verdict disagrees with details")
        table[key] = paths
    return table


def raw_axes(files, bins, work, jobs):
    keys, skipped, stats = windows(files)
    guard = json.loads((pc.ROOT / "fixtures/guardrails.json").read_bytes())["axes"]
    digests, raw = {}, None
    for axis, (name, drive, policy) in AXES.items():
        out = work / f"{axis}.jsonl"
        command = [
            bins / name,
            "--dir",
            ph.SNAPSHOT,
            "--drive",
            drive,
            "--policy",
            policy,
            "--json",
            out,
        ]
        subprocess.run(command, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        data = out.read_bytes()
        digests[axis] = hashlib.sha256(data).hexdigest()
        vals = read_axis(map(json.loads, data.splitlines()), keys, skipped)
        count = sum(not paths for paths in vals.values())
        check(
            (len(vals), count) == (guard[axis]["batches"], guard[axis]["content_ok"]), "axis drift"
        )
        if raw is None:
            raw = vals
        else:
            check(
                {k: bool(v) for k, v in vals.items()} == {k: bool(v) for k, v in raw.items()},
                "verdict drift",
            )
    command = [bins / "placement_envelope", "--dir", ph.SNAPSHOT, "--jobs", str(jobs)]
    out = subprocess.run(command, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
    return raw, stats, digests, list(map(json.loads, out.stdout.splitlines()))


def joint_counts(batches):
    """Intersect trial numbers first. Never splice per-window successes."""
    check(batches, "empty game")
    n = len(batches[0])
    check(n and all(len(b) == n for b in batches), "inconsistent trial count")
    counts = Counter()
    for trial in zip(*batches, strict=True):
        for name, column in zip(ROUTES, zip(*trial, strict=True), strict=True):
            check(all(type(flag) is bool for flag in column), "expected boolean")
            counts[name] += all(column)
    return counts


def period(name):
    # A filename bucket, not evidence of a particular host, OS or build.
    dt = datetime.fromtimestamp(int(name), timezone.utc)
    check(dt.year == 2026, "unexpected snapshot year")
    for label, months in [("Jun-Jul", (6, 7)), ("Aug", (8,)), ("Oct-Nov", (10, 11))]:
        if dt.month in months:
            return label
    raise ValueError("unexpected snapshot month")


def summarize(files, raw, envelope, verdicts):
    check(list(raw) == list(verdicts), "forecast key mismatch")
    check(raw, "no scored windows")
    groups = {path.name: [] for path in files}
    for name, j in raw:
        groups[name].append(j)
    periods = {period(name): Counter() for name in groups}
    for name in groups:
        periods[period(name)].update(files=1)
    buckets, fields, forced = Counter(), Counter(), Counter()
    cases = {k: Counter() for k in ROUTES}
    combined, sizes = Counter(), Counter()
    sensitive = Counter()
    forward_flip = hashlib.sha256()
    score_digest, match_digest = hashlib.sha256(), hashlib.sha256()
    for e, (name, indices) in zip(envelope, ((k, v) for k, v in groups.items() if v), strict=True):
        check(e["file"] == name and e["batch"] == indices, "envelope file or batch mismatch")
        parts = [verdicts[name, j] for j in indices]
        n = e["variants"]
        check(type(n) is int and all(len(a) == n for a, _, _ in parts), "inconsistent envelope size")
        check(e["shots"] == sum(x[2] for x in parts), "envelope shot count")
        sizes.update(
            games=1, assignments=n, branch_batches=n * len(parts), branch_shots=n * e["shots"]
        )
        joint = joint_counts([rows for rows, _, _ in parts])
        h = joint["host_host"]
        check(
            all(type(c) is int for c in e["joint"]) and e["joint"] == [h, h],
            "host joint differs from placement envelope",
        )
        for route, count in joint.items():
            cases[route].update(games=(count > 0), successful_openings=count)
        combined.update(
            host_host_and_steam_host=bool(h and joint["steam_host"]),
            host_host_only_over_steam_host=bool(h and not joint["steam_host"]),
            steam_host_only_over_host_host=bool(not h and joint["steam_host"]),
            neither_host_receiver=not (h or joint["steam_host"]),
            any_fixed_pair=any(joint.values()),
            all_fixed_pairs=all(joint.values()),
        )
        match_digest.update(ph.line([name, list(joint.values())]))
        for j, (rows, choice, shots), counts in zip(indices, parts, e["counts"], strict=True):
            key = name, j
            score_digest.update(ph.line([name, j, choice, shots, rows]))
            check(len(rows) == n and type(choice) is int and 0 <= choice < n, "unknown opening")
            route_scores = [sum(col) for col in zip(*rows, strict=True)]
            if len(set(zip(*rows, strict=True))) > 1:
                # In this corpus every trial in an affected window agrees on
                # which pairs work. Mixed subsets still count in joint_counts.
                check(all(c in (0, n) for c in route_scores), "sensitivity depends on opening")
                successes = [r for r, c in zip(ROUTES, route_scores, strict=True) if c]
                sensitive[" + ".join(successes)] += 1
            for route, col in zip(ROUTES, zip(*rows, strict=True), strict=True):
                cases[route].update(batches=any(col), successful_batch_trials=sum(col))
            total = sum(r[0] for r in rows)
            check(
                all(type(c) is int for c in counts) and counts == [total, total],
                "host batch differs from placement envelope",
            )
            paths = raw[key]
            miss = bool(paths)
            periods[period(name)].update(batches=1, missed=miss)
            suffix = "hit" if rows[choice][0] else "miss"
            forced[("miss_" if miss else "hit_") + suffix] += 1
            if not miss:
                if suffix == "miss":
                    forward_flip.update(ph.line([name, j]))
                continue
            label = "none" if total == 0 else "all" if total == n else "some"
            buckets[label] += 1
            if n == 1 and total:
                sizes["misses_with_only_one_opening"] += 1
            if total:
                check(h > 0, "per-window successes cannot be combined into one game")
            fields.update(
                coordinate_only=EXPR not in paths,
                expression_only=paths == {EXPR},
                expression_and_coordinate=EXPR in paths and bool(paths & COORDS),
                expression_with_host_joint=EXPR in paths and h > 0,
            )
    return dict(
        sample=sizes,
        raw_miss_by_host_opening=buckets,
        raw_miss_fields=fields,
        raw_to_history_forced=forced,
        raw_hit_to_forced_miss_sha256=forward_flip.hexdigest(),
        sensitive_batches_by_successful_route=sensitive,
        routes=cases,
        whole_games=combined,
        filename_utc=periods,
        verdict_sha256=score_digest.hexdigest(),
        joint_sha256=match_digest.hexdigest(),
    )


def write_verdicts(path, results):
    """Private input for additional projections. Never overwrite a prior run."""
    with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as out:
        for key, scores in results.items():
            out.write(ph.line([key, scores]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bins", required=True, type=Path, help="directory of release examples")
    parser.add_argument("--libm231", required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=4, choices=range(1, 17))
    parser.add_argument("--check", action="store_true", help="compare against the archived summary")
    parser.add_argument(
        "--variant-output", type=Path, help="save private ordered verdicts after --check"
    )
    args = parser.parse_args()
    if args.variant_output is not None and not args.check:
        parser.error("--variant-output requires --check")
    if (
        not __debug__
        or os.environ.get("LD_PRELOAD")
        or os.environ.get("GW2_SETTLE_ORDER", "sample") != "sample"
    ):
        parser.error("enable assertions, use sample order, and unset LD_PRELOAD")

    from tempfile import TemporaryDirectory

    from math_function_native import STEAM_LIBM_SHA
    from prefire_math import HOST_SHA

    lib = args.libm231.resolve(strict=True)
    check(not any(c.isspace() or c == ":" for c in str(lib)), "invalid loader path")
    host = Path("/usr/lib/libm.so.6").resolve(strict=True)
    check(hashlib.sha256(host.read_bytes()).hexdigest() == HOST_SHA, "unexpected host library")
    check(hashlib.sha256(lib.read_bytes()).hexdigest() == STEAM_LIBM_SHA, "unexpected Steam library")
    bins = args.bins.resolve(strict=True)
    names = ("prefire", "placement_envelope", "replay_attrib", "batch_conv")

    def identity():
        return [hashlib.sha256((bins / n).read_bytes()).hexdigest() for n in names]

    before = identity()
    files, stamp, results = run(bins / "prefire", lib, args.jobs)
    with TemporaryDirectory(prefix="gw2-axes-") as work:
        raw, stats, hashes, envelope = raw_axes(files, bins, Path(work), args.jobs)
    check(ph.snapshot() == files and identity() == before, "inputs changed")
    summary = summarize(files, raw, envelope, results)
    check(
        sum(summary["raw_to_history_forced"][key] for key in ("hit_hit", "miss_hit"))
        == json.loads(ph.OUT.read_bytes())["batches"]["forced"],
        "history score changed",
    )
    summary.update(
        corpus=stats,
        axes_sha256=hashes,
        forecast_sha256=stamp,
        libm_sha256=dict(host=HOST_SHA, steam=STEAM_LIBM_SHA),
    )
    text = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    if args.check:
        check(text == OUT.read_text(encoding="utf-8"), "compatibility summary differs")
        if args.variant_output is not None:
            write_verdicts(args.variant_output, results)
    print(text, end="")


if __name__ == "__main__":
    main()
