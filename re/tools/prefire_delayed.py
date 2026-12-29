#!/usr/bin/env python3
"""Freeze manager tick outputs before comparing them with original replay tails.

A strict difference is between two observation layers, not a verdict on the
cause. In particular, the recorder can also observe a later room confirmation.
"""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import struct

from bit_exact_attrib import check_corpus
from prefire_corpus import compact, invoke, project
from removal_replays import ROOT, read, windows

MASK = (1 << 32) - 1
KINDS = ("LifeInfo", "DestroyObstacle")
CONTEXT = ("EntityRemoved", "ClearObstacles", "AddObstacle")
BRANCHES = ("control", "weighted")
BASELINE = ROOT / "fixtures/prefire_delayed.json"


def checked(snapshot):
    guard = json.loads((ROOT / "fixtures/guardrails.json").read_text())
    if check_corpus(guard, snapshot):
        raise ValueError("missing or changed replay snapshot")
    return sorted(p for p in snapshot.iterdir() if p.name.isdigit())


def requests(files):
    for path in files:
        events = list(read(path))
        ordinal = 0
        for start, req in project(events):
            # Also check setup. The first calculation emits open and turn.
            if (start, req) not in list(project(events[: start + 1]))[-2:]:
                raise ValueError("request depends on future records")
            if "open" in req:
                yield None, req
            else:
                # The predictor never receives this identity or any clock.
                yield (path.name, ordinal, start, events[start][0]), req
                ordinal += 1


def digest(value):
    return sha256(compact(value).encode()).hexdigest()


def indexed(files):
    """Bind every turn to its opening and all inputs consumed in this game."""
    prefix = None
    for key, req in requests(files):
        if key is None:
            prefix = sha256()
        if prefix is None:
            raise ValueError("turn without opening")
        prefix.update((compact(req) + "\n").encode())
        yield key, req, prefix.hexdigest()


def sealed(key, prefix, pair):
    if not isinstance(pair, dict) or set(pair) != set(BRANCHES):
        raise ValueError("incomplete or unknown branch")
    # Detect a stale or edited sidecar. Archive the whole-file SHA separately.
    return dict(key=key, request=prefix, pair=pair, digest=digest([key, prefix, pair]))


def encoded(rows):
    return "".join(compact(row) + "\n" for row in rows).encode()


def write(path, rows):
    data = encoded(rows)
    with open(path, "xb", opener=lambda p, f: os.open(p, f, 0o600)) as dst:
        dst.write(data)
    print(f"{path.name} {len(rows)} rows SHA256 {sha256(data).hexdigest()}")


def freeze(files, binary, output, control=None):
    jobs = list(indexed(files))
    projected = [req for _, req, _ in jobs]
    frozen = invoke(binary, "--predict-delayed", projected)
    if control:
        before = invoke(control, "--predict", projected)
        after = [
            row if key is None else [p["wires"] for p in row]
            for (key, _, _), row in zip(jobs, frozen, strict=True)
        ]
        if before != after or before != invoke(binary, "--predict", projected):
            raise ValueError("ordinary prefire output changed")
        print(
            "Unmodified/modified/delayed prefire common rows", len(after), digest(after)
        )
    rows = [
        sealed(key, prefix, dict(zip(BRANCHES, pair, strict=True)))
        for (key, _, prefix), pair in zip(jobs, frozen, strict=True)
        if key is not None
    ]
    write(output, rows)


def load(files, path, expected=None):
    data = path.read_bytes()
    if expected is not None and sha256(data).hexdigest() != expected["predictions_sha256"]:
        raise ValueError("predictions differ from frozen run")
    lines = data.splitlines(keepends=True)
    jobs = (item for item in indexed(files) if item[0] is not None)
    frozen = {}
    for (key, req, prefix), raw in zip(jobs, lines, strict=True):
        pair = json.loads(raw)["pair"]
        bound = sealed(key, prefix, pair)
        if key in frozen or raw != (compact(bound) + "\n").encode():
            raise ValueError("prediction key, input prefix or result mismatch")
        frozen[key] = req["turn"]["shots"], pair
    return frozen


def event_key(kind, body):
    # Preserve signed zero, field widths, radius and the alive bit explicitly.
    if kind == "LifeInfo":
        if (
            set(body) != {"entity_id", "alive"}
            or type(body["entity_id"]) is not int
            or not 0 <= body["entity_id"] <= MASK
            or body["alive"] is not False
        ):
            raise ValueError(f"unexpected delayed life record {body}")
        return kind, body["entity_id"], body["alive"]
    if kind != "DestroyObstacle" or set(body) != {"pos_x", "pos_y", "radius"}:
        raise ValueError(f"unexpected delayed event {kind} {body}")
    if any(type(n) not in (int, float) or not math.isfinite(n) for n in body.values()):
        raise ValueError("invalid obstacle field")
    return kind, *(
        struct.pack(">d", body[k]).hex() for k in ("pos_x", "pos_y", "radius")
    )


def event_wire(wire):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate delayed field")
        return obj

    ((kind, body),) = json.loads(
        wire, object_pairs_hook=unique, parse_int=lambda n: -0.0 if n == "-0" else int(n)
    ).items()
    return event_key(kind, body)


def observed(events, a, b, stop):
    # Do not assign inter-turn state changes to a shot. Keep them as context.
    leave = next(
        (i for i in range(b + 1, stop) if events[i][1] == "GameStateInfo"), stop
    )
    if leave == stop and stop < len(events):
        raise ValueError(f"missing exit before next calculation at {stop}")
    if leave < stop and events[leave][2]["game_state"] not in (
        "WaitingForFunctions",
        "EndingGame",
    ):
        raise ValueError("unexpected execution exit")
    data = dict(
        exec_index=b,
        exit_index=leave if leave < stop else None,
        exit_state=events[leave][2]["game_state"] if leave < stop else None,
        last_tick=events[stop - 1][0],
        context=[],
        observed=[],
    )
    for index in range(a, stop):
        tick, kind, body = events[index]
        if type(tick) is not int or not 0 <= tick <= MASK:
            raise ValueError("invalid replay tick")
        if kind == "LifeInfo" and type(body["alive"]) is not bool:
            raise ValueError("invalid alive flag")
        if kind in CONTEXT or (kind == "LifeInfo" and body["alive"]):
            stage = (
                "before" if index <= b else "after" if index >= leave else "executing"
            )
            data["context"].append((stage, index, tick, kind, body))
        elif kind in KINDS:
            if not b < index < leave:
                raise ValueError(f"unattributed delayed event at index {index}")
            data["observed"].append((index, tick, event_key(kind, body)))
    return data


def predict_stream(prediction, origin):
    raw, receiver = [], []
    end = prediction["end"]
    if type(end) is not int or not 1 <= end <= MASK:
        raise ValueError("missing or invalid deadline")
    previous = 0
    for t, wire, view in prediction["events"]:
        if type(t) is not int or not 1 <= t <= end or t < previous:
            raise ValueError("unordered or out-of-range tick")
        previous = t
        absolute = (t + origin) & MASK
        raw.append((absolute, event_wire(wire)))
        receiver.append((absolute, event_wire(view)))
        if raw[-1][1][0] != receiver[-1][1][0] or (
            raw[-1][1][0] == "LifeInfo" and raw[-1] != receiver[-1]
        ):
            raise ValueError("incompatible delayed views")
    return raw, receiver


def compare(expected, recorded):
    # Counts explain differences. Strict comparison also requires total order.
    forecast = Counter(expected)
    actual = Counter(recorded)
    return dict(
        exact=expected == recorded,
        expected_only=list((forecast - actual).elements()),
        observed_only=list((actual - forecast).elements()),
        order_only=forecast == actual and expected != recorded,
    )


def classify(expected, recorded, closed, context):
    result = compare(expected, recorded)
    result["status"] = (
        "truncated"
        if not closed
        else "interleaved"
        if context
        else "empty"
        if not expected and not recorded
        else "match"
        if result["exact"]
        else "different"
    )
    return result


def first_notifications(recorded):
    # Diagnostic only. Never use this stream for the strict comparison.
    first, repeats, seen = [], [], {}
    for index, tick, payload in recorded:
        if payload not in seen:
            first.append((tick, payload))
            seen[payload] = (index, tick)
        else:
            repeats.append((index, tick, payload, *seen[payload]))
    return first, repeats


def summarize(row, prediction, stats):
    each = [(tick, payload) for _, tick, payload in row["observed"]]
    first, repeats = first_notifications(row["observed"])
    closed = row["exit_state"] is not None
    context = [c for c in row["context"] if c[0] != "after"]
    raw, receiver = predict_stream(prediction, row["origin"])
    # The room computes its unsigned max *after* wrapping each end tick.
    # Translating a schedule made at zero is not generally legal over wrap.
    if row["origin"] + prediction["end"] > MASK:
        raise ValueError("cannot translate a deadline across u32 wrap")
    output = dict(raw=raw, receiver=receiver, repeats=repeats)
    for channel, kind in (
        ("joint", None),
        ("death", "LifeInfo"),
        ("hole", "DestroyObstacle"),
    ):

        def only(items):
            return [item for item in items if kind is None or item[1][0] == kind]

        actual = only(each)
        expected = only(receiver)
        result = classify(expected, actual, closed, context)
        result["raw_exact"] = only(raw) == actual
        result["first"] = compare(expected, only(first))
        output[channel] = result
        counts = stats[channel]
        counts["status_" + result["status"]] += 1
        if result["status"] in ("match", "different"):
            counts.update(
                closed_material=1,
                raw_matches=only(raw) == actual,
                first_matches=result["first"]["exact"],
                first_tick_order_matches=[t for t, _ in expected]
                == [t for t, _ in only(first)],
            )
        counts.update(
            predicted=len(expected),
            observed=len(actual),
            first=len(only(first)),
            raw_different=only(raw) != actual,
            different=expected != actual,
            predicted_only=len(result["expected_only"]),
            observed_only=len(result["observed_only"]),
            order_only=result["order_only"],
            first_different=not result["first"]["exact"],
            first_order_only=result["first"]["order_only"],
        )
    return output


def execution_origin(window, shots):
    # These recorded outputs are visible only to the grader. A shared clock
    # alone does not prove it belongs to the requested batch or shooters.
    active = [v for _, k, v in window if k == "FunctionActive"]
    owners = [owner for owner, _ in shots]
    points = [v["owner_id"] for _, k, v in window if k == "FunctionPoints"]
    functions = [
        [v["owner_id"], v["function"]] for _, k, v in window if k == "FunctionInfo"
    ]
    if (
        points != owners
        or functions != shots
        or [v["owner_id"] for v in active] != owners
    ):
        raise ValueError("shot order or submitted text differs")
    if not shots:
        return None
    ticks = [v["active_tick"] for v in active]
    if (
        any(type(t) is not int or not 0 <= t <= MASK for t in ticks)
        or len(set(ticks)) != 1
    ):
        raise ValueError("missing or ambiguous time origin")
    # Conditioned on A, not a prediction of the room or envelope clock.
    return (ticks[0] - 60) & MASK


def queue_comparison(rows, details):
    """Join graded rows to the *other* drivers. Never consult queues to predict."""
    counts = Counter()
    material = (r for r in rows if r["scope"] == "nonempty")
    half = struct.pack(">d", 0.5).hex()

    def hole(xy):
        return "DestroyObstacle", *(f"{word:016x}" for word in xy), half

    def order(seq):
        return [(t, e[0], e[1] if e[0] == "LifeInfo" else None) for t, e in seq]

    for row, (file, j, origin, _, entries) in zip(material, details, strict=True):
        if list(row["key"][:2]) != [file, j] or origin != row["origin"]:
            raise ValueError("different calculation or activation")
        queued, visible = [], []
        for (kind, slot), due, times, *rest in entries:
            if kind == "life":
                forecast = actual = ("LifeInfo", slot, False)
            elif kind == "hole":
                _, predicted, recorded = rest
                forecast, actual = hole(predicted), hole(recorded)
            else:
                raise ValueError("unexpected schedule kind")
            queued.append((origin + due, forecast))
            visible.extend((origin + t, actual) for t in times)
        observed = [(t, e) for _, t, e in row["observed"]]
        if Counter(visible) != Counter(observed):
            raise ValueError("delivery ticks, payloads or multiplicity differ")
        queued.sort(key=lambda item: item[0])
        counts["windows"] += 1
        branches = [row[name] for name in BRANCHES]
        for name, branch in zip(BRANCHES, branches, strict=True):
            if order(queued) != order(branch["raw"]) or order(queued) != order(branch["receiver"]):
                raise ValueError("deadline, death target or event kind differs")
            counts[name + "_changed_queue"] += queued != branch["raw"]
        eligible = [b["joint"]["status"] in ("match", "different") for b in branches]
        if eligible[0] != eligible[1]:
            raise ValueError("different scoring windows")
        if not eligible[0]:
            continue
        first, repeated = first_notifications(row["observed"])
        if order(queued) != order(first):
            raise ValueError("first delivery shape differs")
        counts["scored"] += 1
        counts["with_repeats"] += bool(repeated)
        counts["queue_first"] += queued == first
        for name, branch in zip(BRANCHES, branches, strict=True):
            counts[name + "_raw_first"] += branch["raw"] == first
        for label, channel, target in (
            ("raw", "raw", observed),
            ("receiver", "receiver", observed),
            ("receiver_first", "receiver", first),
        ):
            a, b = (branch[channel] == target for branch in branches)
            counts[label + "_both"] += a and b
            counts[label + "_control_only"] += a and not b
            counts[label + "_weighted_only"] += b and not a
            counts[label + "_neither"] += not a and not b
    return counts


def check_queues(rows, path, expected):
    baseline = json.loads((ROOT / "fixtures/replay_queue_trace.json").read_bytes())
    data = path.read_bytes()
    if sha256(data).hexdigest() != baseline["joined_sha256"]:
        raise ValueError("queue details differ from frozen run")
    counts = queue_comparison(rows, map(json.loads, data.splitlines()))
    if dict(counts) != expected:
        raise ValueError("queue comparison differs from frozen run")
    print("Queue comparison", json.dumps(counts, sort_keys=True))


def grade(files, frozen, output, expected=None, queues=None):
    rows, stats = [], {name: defaultdict(Counter) for name in BRANCHES}
    for path in files:
        events = list(read(path))
        bounds = {a: (b, x) for a, b, x in windows(events)}
        calculations = [
            i
            for i, (_, k, v) in enumerate(events)
            if k == "GameStateInfo" and v["game_state"] == "CalculatingResults"
        ]
        for ordinal, start in enumerate(calculations):
            key = (path.name, ordinal, start, events[start][0])
            shots, pair = frozen.pop(key)
            row = dict(key=key, owners=[owner for owner, _ in shots])
            rows.append(row)
            if start not in bounds:
                if ordinal + 1 != len(calculations):
                    raise ValueError(f"missing execution within file: {key}")
                row["scope"] = "no_execution"
                continue
            b, stop = bounds.pop(start)
            row.update(observed(events, start, b, stop))
            origin = execution_origin(events[start:b], shots)
            if origin is None:
                if row["observed"] or any(
                    p != {"wires": [], "end": None, "events": []} for p in pair.values()
                ):
                    raise ValueError("nonempty events in empty window")
                row["scope"] = "no_shots"
                continue
            row["origin"] = origin
            row["scope"] = "nonempty"
            for name in BRANCHES:
                row[name] = summarize(row, pair[name], stats[name])
        if bounds:
            raise ValueError(f"unaccounted execution windows in {path.name}")
    if frozen:
        raise ValueError(f"unscored predictions: {len(frozen)}")
    scopes = dict(Counter(row["scope"] for row in rows))
    if expected is not None:
        if sha256(encoded(rows)).hexdigest() != expected["report_sha256"]:
            raise ValueError("private scores differ from frozen run")
        actual = json.dumps({"scopes": scopes, "counts": stats}, sort_keys=True)
        if actual != json.dumps(expected["summary"], sort_keys=True):
            raise ValueError("score summary differs from frozen run")
        if queues is not None:
            check_queues(rows, queues, expected["queue_comparison"])
    write(output, rows)
    print("Scopes", scopes)
    print(json.dumps(stats, indent=2, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--predictions", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--binary", type=Path)
    mode.add_argument("--grade", type=Path)
    parser.add_argument("--control", type=Path)
    parser.add_argument(
        "--check", action="store_true",
        help="require archived predictions, output bytes and summary before writing --grade",
    )
    parser.add_argument(
        "--queue-details", type=Path, help="also compare replay_queue_trace --details",
    )
    args = parser.parse_args()
    if args.queue_details and not args.check:
        parser.error("--queue-details requires --grade and --check")
    if args.check and args.grade is None:
        parser.error("--check requires --grade")
    if args.control and not args.binary:
        parser.error("--control requires --binary")
    files = checked(args.snapshot)
    if args.binary:
        freeze(files, args.binary, args.predictions, args.control)
    else:
        expected = json.loads(BASELINE.read_bytes()) if args.check else None
        frozen = load(files, args.predictions, expected)
        grade(files, frozen, args.grade, expected, args.queue_details)
        print("Checked frozen run" if args.check else "Exploratory scores, baseline not checked")


if __name__ == "__main__":
    main()
