#!/usr/bin/env python3
"""C-13. Re-run fixed room trials, then pump the client clock for local holes.

The activation tick is only a reference for the grader. Each new client receives
relative schedules only, no setup, confirmations, recorded events or outcomes.
The all-turn intersection tests compatibility after the fact, not prediction.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

import ballistic_residuals as br
from ballistic_residuals import check
import prefire_corpus as pc
import prefire_history as ph
import replay_hole_census as hc
import replay_queue_trace as qt

OUT = hc.FIX / "replay_hole_routes.json"


def packets(wires):
    for wire in wires:
        body = json.loads(
            wire,
            object_pairs_hook=qt.unique_object,
            parse_int=lambda n: -0.0 if n == "-0" else int(n),
        )
        ((kind, fields),) = body.items()
        yield kind, fields, wire


def queue_block(entries):
    return [wire for k, _, wire in entries if k in ("LifeQueuedDeath", "QueueDestroyObstacle")]


def schedule(packet, owners):
    """Bind room slots by exact raw f64 pairs before any receiver rounding."""
    check(packet.keys() == {"mode", "teams", "wires"}, "unexpected room fields")
    check([sid for sid, _ in packet["teams"]] == owners, "changed room owners")
    entries = list(packets(packet["wires"]))
    window = [(0, k, v) for k, v, _ in entries]
    check(
        all(v["active_tick"] == 60 for _, k, v in window if k == "FunctionActive"),
        "room clock not relative",
    )
    points, starts, _ = hc.explosions(window, owners, [])
    both = queue_block(entries)
    deaths, holes = qt.unpack(both)
    check(all(t >= 60 for _, t in deaths), "early death")
    wires = both[len(deaths):]
    slots = [points.index(point) for point, _ in holes]
    check(slots == sorted(set(slots)), "ambiguous or reordered queue")
    raw = []
    for i, (point, due) in zip(slots, holes, strict=True):
        check(60 <= due and starts[i] - due in (0, 1), "queue clock")
        raw.append((i, due, point))
    return wires, raw, deaths, both


def deliver(queues, notices, recorded, owners):
    """Derive tick order from the room, check it against actual recorder callbacks."""
    entries = list(packets(recorded))
    check(queue_block(entries) == queues[3], "changed queue in ballistic projection")
    events = [(0, k, v) for k, v, _ in entries]
    points, starts, _ = hc.explosions(events, owners, [])
    holes = []
    for (slot, due, point), line in zip(
        sorted(queues[1], key=lambda q: q[1]), notices, strict=True
    ):
        data = json.loads(line, object_pairs_hook=qt.unique_object)
        check(
            data.keys() == {"tick", "event"}
            and type(data["tick"]) is int
            and data["tick"] == due,
            "recorder tick",
        )
        ((kind, body),) = data["event"].items()
        check(
            kind == "DestroyObstacle"
            and body.keys() == {"pos_x", "pos_y", "radius"}
            and body["radius"] == 0.5
            and all(type(x) in (float, int) for x in body.values()),
            "recorder fields",
        )
        holes.append((slot, due, point, hc.xy(body)))
    return points, starts, holes


def room_order(queues, deliveries):
    """Restore insertion order without guessing which of two deliveries came first."""
    delivered = sorted(deliveries, key=lambda e: e[0])
    check([h[:3] for h in delivered] == queues[1], "changed room slot, tick or center")
    return queues[2], delivered


def forecast_group(jobs, bins, steam):
    """Use the two fixed senders and two fixed receivers in §726 column order."""
    requests, profiles, turns = [], {}, []
    for setup, index, profile, following in jobs:
        profiles[len(requests)] = profile
        requests.append({"trial": [setup, index]})
        requests.extend(following)
        turns.extend([sid for sid, _ in x["turn"]["shots"]] for x in following)

    def send(lib):
        replies = br.call(bins / "prefire", "--send-trial", requests, lib)
        check(all(replies[i] == p for i, p in profiles.items()), "opening profile")
        room = [row for i, row in enumerate(replies) if i not in profiles]
        return room, [schedule(r, t) for r, t in zip(room, turns, strict=True)]

    sources = [send(lib) for lib in (None, steam)]
    check(
        all(
            (a["mode"], a["teams"]) == (b["mode"], b["teams"])
            for a, b in zip(sources[0][0], sources[1][0], strict=True)
        ),
        "roster changed",
    )

    def receive(source, lib):
        room, queues = source
        records = br.call(bins / "prefire", "--receive", room, lib)
        outputs = br.call(bins / "hole_notices", "--receive", [q[0] for q in queues], lib)
        results = []
        for q, out, row, t in zip(queues, outputs, records, turns, strict=True):
            observed = deliver(q, out, row, t)
            results.append((ph.visible(row), out, observed, room_order(q, observed[2])))
        return results

    columns = [receive(s, lib) for lib in (None, steam) for s in sources]
    return list(zip(*columns, strict=True))


def forecast(files, bins, steam, jobs, reference):
    # The one-shot open profiles give the complete mixed-radix index range.
    plans = {p.name: [r for _, r in pc.project(pc.read(p))] for p in files}
    plans = {k: rs for k, rs in plans.items() if rs}
    profiles = br.call(bins / "prefire", "--predict", [x[0] for x in plans.values()], None)
    groups, group, span, order = [], [], 0, []
    for (name, (setup, *turns)), profile in zip(plans.items(), profiles, strict=True):
        key = sha256(ph.line(setup))
        prefixes = []
        for turn in turns:
            key.update(ph.line(turn))
            prefixes.append(key.hexdigest())
        n = len(ph.Opening(profile).rank)
        order.append((name, prefixes, n))
        for index in range(n):
            if group and span + len(turns) > 128:
                groups.append(group)
                group, span = [], 0
            group.append((setup["open"], index, profile, turns))
            span += len(turns)
    if group:
        groups.append(group)
    outputs, digest, trace, schedules = {}, sha256(), sha256(), {}
    with ThreadPoolExecutor(jobs) as pool:
        groups = pool.map(lambda g: forecast_group(g, bins, steam), groups)
        rows = (row for group in groups for row in group)
        for name, prefixes, n in order:
            trials = [[next(rows) for _ in prefixes] for _ in range(n)]
            for j, (prefix, batch) in enumerate(
                zip(prefixes, zip(*trials, strict=True), strict=True)
            ):
                for hasher, part in ((digest, 0), (trace, 1)):
                    hasher.update(
                        ph.line([prefix, [[col[part] for col in row] for row in batch]])
                    )
                outputs[name, j] = [[col[2] for col in row] for row in batch]
                schedules[name, j] = [[col[3] for col in row] for row in batch]
        check(next(rows, None) is None, "unassigned output")
    check(digest.hexdigest() == reference["forecast_sha256"], "different four-route forecasts")
    print(
        "Forecasts locked", digest.hexdigest(), trace.hexdigest(), file=sys.stderr, flush=True
    )
    return outputs, trace.hexdigest(), schedules


def observe(row, window, tail):
    """Map each first observation to its own exact explosion, never the closest time."""
    active = {v["active_tick"] for _, k, v in window if k == "FunctionActive"}
    check(len(active) == 1, "ambiguous activation")
    origin = active.pop() - 60

    def relative(t):
        check(type(t) is int and 0 <= t <= qt.MASK, "bad observed clock")
        return (t - origin) & qt.MASK

    points, starts, _ = hc.explosions(window, row["owners"], [])
    closed = any(k == "GameStateInfo" for _, k, _ in tail)
    stop = None if closed else relative((tail or window)[-1][0])
    first = {}
    for t, k, v in tail:
        if k == "DestroyObstacle":
            check(v["radius"] == 0.5, "observed radius")
            point = hc.xy(v)
            first.setdefault(points.index(point), (relative(t), point))
    return (
        points,
        list(map(relative, starts)),
        [(i, *entry) for i, entry in first.items()],
        stop,
    )


def compare(observed, prediction):
    points, starts, first, stop = observed
    decoded, times, notices = prediction
    # Keep every predicted future notice. Do not compare an uncaptured suffix.
    visible = [n for n in notices if stop is None or n[1] <= stop]
    shape = [(i, t) for i, t, _ in first] == [(i, t) for i, t, _, _ in visible]
    projected = [(i, t, received) for i, t, _, received in visible]
    raw = [(i, t, room) for i, t, room, _ in visible]
    return dict(
        slots_ticks=shape,
        first=first == projected,
        raw=first == raw,
        explosions=decoded == points and starts == times,
        unseen=len(notices) - len(visible),
        received=len(visible),
        changed=sum(room != received for _, _, room, received in visible),
    )


def original_queues(files, axes, queues):
    """Read all predicted raw centers, including earlier blockers in multi-shot turns."""
    summary, log = qt.audit(files, axes, queues)
    check(summary == json.loads(qt.OUT.read_bytes()), "changed three-axis schedule")
    index = {}
    for name, j, _, _, details in map(json.loads, log.splitlines()):
        holes = [
            (d[0][1], d[1], tuple(d[4]), tuple(d[5]) if d[2] else None)
            for d in details
            if d[0][0] == "hole"
        ]
        index[name, j] = sorted(holes, key=lambda x: x[1])
    return index


def classify_centers(fixed, queues, groups):
    """Only inspect openings that already passed every scored turn of the game."""
    valid = [
        (i, r)
        for i, row in enumerate(fixed[0])
        for r in range(len(row))
        if all(batch[i][r] for batch in fixed)
    ]
    for initial, grid in queues:
        candidates = {tuple(grid[i][r][2]) for i, r in valid}
        check(len(candidates) == 1, "different queues among compatible full-game trials")
        notices = candidates.pop()
        changes = set()
        for (slot, due, old, observed), (i, t, room, received) in zip(
            initial, notices, strict=True
        ):
            check((slot, due) == (i, t), "schedule differs from raw control")
            if observed is None:
                groups["past_cut"] += 1
                continue
            check(received == observed, "changed center in a compatible trial")
            if old == room:
                kind = "same" if room == observed else "receiver"
            elif old == observed:
                # The room changed the center but decoding undid that change.
                kind = "restored"
            else:
                kind = "room" if room == observed else "both"
            groups[kind + "_points"] += 1
            changes.add(kind)
        if changes:
            changed = changes - {"same"}
            label = "mixed" if len(changed) > 1 else next(iter(changed), "same")
            groups[label + "_batches"] += 1


def grade(files, forecasts, raw, verdicts, initial):
    """Index each verdict by file, ordinal, fixed trial, then directed route."""
    routes = {r: Counter() for r in br.ROUTES}
    summary, combined, shifts = Counter(), Counter(), Counter()
    stamp = sha256()
    used = []
    for path in files:
        events = list(pc.read(path))
        opened = [
            (a, [sid for sid, _ in req["turn"]["shots"]])
            for a, req in pc.project(events)
            if "turn" in req
        ]
        outputs = [forecasts.pop((path.name, j)) for j in range(len(opened))]
        fixed, original, raw_trials, queues = [], [], [], []
        group = Counter()
        for j, (a, b, z) in enumerate(pc.windows(events)):
            key = path.name, j
            at, owners = opened[j]
            check(
                a == at and owners == raw.get(key, {}).get("owners", []), "replay shooter order"
            )
            if key not in raw:
                check(
                    all(result == ([], [], []) for row in outputs[j] for result in row),
                    "nonempty prediction for empty turn",
                )
                continue
            used.append(key)
            row = raw[key]
            score_grid, _, shots = verdicts[key]
            check(shots == len(row["owners"]), "owner count")
            original.append(score_grid)
            sensitive = len(set(zip(*score_grid, strict=True))) > 1
            window, tail = events[a : b + 1], events[b + 1 : z]
            observed = observe(row, window, tail)
            _, starts, first, stop = observed
            check(stop is None or z == len(events), "non-final cutoff")
            result = hc.classify(
                row,
                window,
                [(t, hc.xy(v)) for t, k, v in tail if k == "DestroyObstacle"],
                z == len(events),
                events[z - 1][0],
                Counter(),
            )
            missed = 0 if result is None else result[2]
            group.update(
                batches=1,
                shots=shots,
                visible_batches=bool(first),
                first=len(first),
                mismatched_batches=bool(missed),
                missed=missed,
                in_mismatches=len(first) if missed else 0,
                cutoffs=stop is not None,
                early=sum(t + 1 == starts[i] for i, t, _ in first),
                crossed=[i for i, _, _ in first] != sorted(i for i, _, _ in first),
                sensitive=sensitive,
                sensitive_first=len(first) if sensitive else 0,
                no_host=not any(v[0] for v in score_grid),
            )
            tests, base = [], []
            unseen = set()
            for trial, scores in zip(outputs[j], score_grid, strict=True):
                checks, direct = [], []
                for label, ok, candidate in zip(br.ROUTES, scores, trial, strict=True):
                    report = compare(observed, candidate)
                    if ok:
                        unseen.add(report["unseen"])
                    matched = ok and report["first"] and report["explosions"]
                    checks.append(matched)
                    direct.append(ok and report["raw"] and report["explosions"])
                    routes[label].update(
                        trials=1,
                        compatible=ok,
                        checked=matched,
                        first=report["first"],
                        shape=report["slots_ticks"],
                        after_cut=report["unseen"],
                        recorded=report["received"],
                        changed=report["changed"],
                        missed_first=ok and not report["first"],
                        missed_shape=ok and not report["slots_ticks"],
                        missed_explosions=ok and not report["explosions"],
                        missed_raw=ok and not report["raw"],
                        sensitive_queues=sensitive and bool(candidate[2]),
                    )
                tests.append(checks)
                base.append(direct)
            check(len(unseen) == 1, "different post-cut counts across plausible trials")
            group.update(post_cut=unseen.pop())
            stamp.update(ph.line([key, observed, tests, base]))
            fixed.append(tests)
            queues.append((initial.pop(key), outputs[j]))
            raw_trials.append(base)
        if not fixed:
            continue
        summary.update(group)
        candidate = br.joint_counts(fixed)
        if any(candidate.values()):
            classify_centers(fixed, queues, shifts)
        control = br.joint_counts(original)
        unrounded = br.joint_counts(raw_trials)
        for name, count in candidate.items():
            routes[name].update(
                games=bool(count),
                openings=count,
                reduced=count < control[name],
                raw_games=bool(unrounded[name]),
                raw_openings=unrounded[name],
            )
        all_pairs, any_pair = all(candidate.values()), any(candidate.values())
        combined.update(
            games=1,
            all_pairs=all_pairs,
            any_pair=any_pair,
            host_receiver=bool(candidate["host_host"] or candidate["steam_host"]),
            unchanged=candidate == control,
            any_raw=any(unrounded.values()),
            mismatched_games=bool(group["missed"]),
            mismatches_all_pairs=all_pairs and bool(group["missed"]),
            visible_games=bool(group["visible_batches"]),
            no_host_games=bool(group["no_host"]),
            no_host_game_first=group["first"] if group["no_host"] else 0,
            no_host_explained=bool(group["no_host"]) and any_pair,
            no_host_first_explained=group["first"] if group["no_host"] and any_pair else 0,
        )
    check(
        not forecasts and not initial and used == list(raw) == list(verdicts),
        "incomplete score grid",
    )
    return dict(
        sample=summary,
        fixed=combined,
        routes=routes,
        shifts=shifts,
        verdict_sha256=stamp.hexdigest(),
    )


def reference_inputs(args, files, reference):
    raw = hc.read_axes(files, args.json, reference)
    entries = list(map(json.loads, args.variants.read_bytes().splitlines()))
    votes, joint = hc.forecasts(raw, entries, reference)
    census = hc.summarize(files, raw, votes, joint)
    check(
        census == json.loads((hc.FIX / "replay_hole_census.json").read_bytes()),
        "hole census changed",
    )
    return raw, {tuple(k): v for k, v in entries}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--bins", required=True, type=Path)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--libm231", required=True, type=Path)
    parser.add_argument("--jobs", type=int, choices=range(1, 17), default=2)
    parser.add_argument(
        "--json", required=True, type=Path, nargs=3, metavar=("FIRE", "BATCH", "CONV")
    )
    parser.add_argument(
        "--queues", required=True, type=Path, nargs=3, metavar=("FIRE", "BATCH", "CONV")
    )
    parser.add_argument("--variants", required=True, type=Path)
    parser.add_argument(
        "--joint-output", type=Path, help="save private room schedules after --check"
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--print", action="store_true")
    args = parser.parse_args()
    if args.joint_output and not args.check:
        parser.error("--joint-output requires --check")
    if (
        not __debug__
        or os.environ.get("LD_PRELOAD")
        or os.environ.get("GW2_SETTLE_ORDER", "sample") != "sample"
    ):
        parser.error("enable assertions, use sample order, and unset LD_PRELOAD")

    root = args.bins.resolve(strict=True)
    steam = args.libm231.resolve(strict=True)
    host = Path("/usr/lib/libm.so.6").resolve(strict=True)
    check(not any(c.isspace() or c == ":" for c in str(steam)), "invalid library path")
    reference = json.loads(br.OUT.read_bytes())

    def identity():
        hashes = {
            key: sha256(p.read_bytes()).hexdigest()
            for key, p in (("host", host), ("steam", steam))
        }
        check(hashes == reference["libm_sha256"], "library mismatch")
        return [sha256((root / n).read_bytes()).digest() for n in ("prefire", "hole_notices")]

    before = identity()
    files = hc.snapshot(args.snapshot)
    outputs, stamp, schedules = forecast(files, root, steam, args.jobs, reference)
    raw, verdicts = reference_inputs(args, files, reference)
    initial = original_queues(files, args.json, args.queues)
    report = grade(files, outputs, raw, verdicts, initial)
    report.update(notices_sha256=stamp, forecast_sha256=reference["forecast_sha256"])
    check(identity() == before and hc.snapshot(args.snapshot) == files, "changed inputs")
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.check:
        check(text.encode() == OUT.read_bytes(), "fixed-route hole results changed")
    if args.joint_output:
        br.write_verdicts(args.joint_output, schedules)
    print(text, end="")


if __name__ == "__main__":
    main()
