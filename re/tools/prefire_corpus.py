#!/usr/bin/env python3
"""C-13. Predict without captured results, then grade in a different process.

Only the frozen setup, public turn announcements, latest uncorrected text and
intervening removals are needed for this corpus. No wall clock enters stdin.
The prediction stream includes empty turns and a truncated final turn.
"""
import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import struct
import subprocess

from removal_replays import ROOT, read, windows

OUT = ROOT / "fixtures/prefire_corpus.json"
OPENING = {
    "SoldierInfo": ("soldier_id", "player_id"),
    "SkinGraphicsInfo": ("entity_id", "graphics_str"),
    "EntityRemoved": ("entity_id",),
    "FunctionModeInfo": ("function_mode",),
    "TeamInfo": ("entity_id", "team"),
    "RemoveTeam": ("entity_id",),
    "LifeInfo": ("entity_id", "alive"),
    "PosInfo": ("entity_id", "pos_x", "pos_y", "radius"),
    "TargetInfo": ("target_id",),
    "ClearObstacles": (),
    "AddObstacle": ("pos_x", "pos_y", "radius"),
    "TurnModeInfo": ("turn_mode",),
    "TurnCountInfo": ("turn_count",),
    "TurnLimitInfo": ("turn_limit",),
    "AxisModeInfo": ("axis_mode",),
    "TimeModeInfo": ("time_mode",),
}
UNSUPPORTED = OPENING.keys() - {"LifeInfo", "TurnCountInfo", "RemoveTeam", "EntityRemoved"}


def compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def project(events):
    """Yield (index, request) pairs in arrival order. Indices stay with the grader."""
    setup, turn, texts, removed = [], [], {}, []
    collecting = False
    for i, (_, kind, value) in enumerate(events):
        if setup is not None and kind in OPENING:
            setup.append(compact({kind: {field: value[field] for field in OPENING[kind]}}))
        elif kind == "EntityRemoved":
            removed.append(value["entity_id"])
        elif kind in UNSUPPORTED:
            raise ValueError(f"unsupported change after setup: {kind}")
        if kind == "TurnCountInfo":
            turn, texts, collecting = [], {}, True
        elif kind == "TurnInfo" and collecting:
            if value["soldier_id"]:
                turn.append(value["soldier_id"])
        elif kind == "EntityRemoved" and collecting:
            sid = value["entity_id"]
            turn = [s for s in turn if s != sid]
            texts.pop(sid, None)
        elif kind == "FunctionInfo" and collecting:
            texts[value["owner_id"]] = value["function"]
        elif kind == "GameStateInfo" and value["game_state"] == "CalculatingResults":
            if not collecting:
                raise ValueError("calculation without a turn")
            if setup is not None:
                yield i, {"open": setup}
                setup = None
            # A missing text is an error. An explicitly empty one is a valid input.
            yield i, {"turn": {"removed": removed, "shots": [[sid, texts[sid]] for sid in turn]}}
            collecting, removed = False, []


def invoke(binary, action, requests):
    wire = "".join(compact(req) + "\n" for req in requests).encode()
    output = subprocess.run([binary, action], input=wire, stdout=subprocess.PIPE, check=True)
    # JSONL is delimited by byte LF only. A valid expression may contain U+2028.
    return [json.loads(line) for line in output.stdout.splitlines()]


def grade(binary, requests):
    """Reject partial or malformed pairs before assigning trials to shots."""
    scores = invoke(binary, "--grade", requests)
    assert len(scores) == len(requests) > 0
    for pair in scores:
        assert isinstance(pair, list) and len(pair) == 2
        for row in pair:
            assert isinstance(row, list) and len(row) == 3
            assert all(type(flag) is bool for flag in row)
    return scores


def as_u64(value):
    return int.from_bytes(struct.pack("<d", value), "little")


def verify_profile(native, setup, profile, stats):
    positions = {}
    for wire in setup:
        ((kind, data),) = json.loads(wire).items()
        if kind == "PosInfo":
            positions[data["entity_id"]] = (data["pos_x"], data["pos_y"])
        elif kind == "EntityRemoved":
            positions.pop(data["entity_id"], None)
    assert [sid for sid, _ in profile] == sorted(positions)
    changed = set()
    unique = set()
    for sid, axes in profile:
        assert len(axes) == 2
        stats["entities"] += 1
        singleton = True
        for axis, (received, candidates, selected) in enumerate(axes):
            v = positions[sid][axis]
            assert received == as_u64(v)
            weights = native.preimages(v, bool(axis), check_position=True)
            assert candidates == [[as_u64(x), n] for x, n in weights] and candidates
            control = weights[0][0] if len(weights) == 1 else v
            winner = min(weights, key=lambda item: (-item[1], abs(item[0] - v), item[0]))[0]
            assert selected == [as_u64(control), as_u64(winner)]
            stats["axes"] += 1
            stats["words"] += sum(n for _, n in weights)
            if len(weights) > 1:
                singleton = False
                stats["ambiguous"] += 1
                stats["unequal_support"] += len({n for _, n in weights}) > 1
                stats["observed_absent"] += received not in {x for x, _ in candidates}
            if selected[0] != selected[1]:
                stats["changed"] += 1
                changed.add(sid)
        if singleton:
            unique.add(sid)
    return positions, changed, unique


def verify_input(events, start, stop, positions, shots, predictions, stats):
    """Post hoc comparisons. Nothing in this function is passed to --predict."""
    window = events[start:stop+1]
    points = [v for _, k, v in window if k == "FunctionPoints"]
    info = [[v["owner_id"], v["function"]] for _, k, v in window if k == "FunctionInfo"]
    assert info == shots and [p["owner_id"] for p in points] == [sid for sid, _ in shots]
    assert len(predictions) == 2
    for p, (sid, _) in zip(points, shots):
        assert tuple(map(as_u64, positions[sid])) == (as_u64(p["start_x"]), as_u64(p["start_y"]))
    for label, wires in zip(('control', 'weighted'), predictions):
        messages = [json.loads(wire) for wire in wires]
        forecast = [m["FunctionPoints"] for m in messages if "FunctionPoints" in m]
        stats[f"{label}_starts"] += sum(
            (as_u64(a["start_x"]), as_u64(a["start_y"])) == (as_u64(b["start_x"]), as_u64(b["start_y"]))
            for a, b in zip(forecast, points) if a["owner_id"] == b["owner_id"]
        )
    if not shots:
        assert not any(predictions)
        stats["empty"] += 1
        return
    stats["batches"] += 1
    stats["shots"] += len(shots)
    stats["empty_text"] += sum(not text for _, text in shots)
    stats["multishot"] += len(shots) > 1
    stats["unsorted"] += shots != sorted(shots)
    stats["late_fire"] += sum(k == "FunctionFire" for _, k, _ in window)


def analyze(binary, old_json, original_jobs=0):
    from recording_corpus import Native, checked_files, keyed

    files = checked_files()
    # Project the complete corpus before inspecting any scores.
    jobs = [(file, i, req) for file in files for i, req in project(read(file))]
    rows = invoke(binary, "--predict", (req for _, _, req in jobs))
    assert len(rows) == len(jobs)
    native = Native()
    stats = Counter(files=len(files))
    axes = Counter()
    requests, keys, inputs = [], [], []
    bounds = {}
    for (path, start, req), row in zip(jobs, rows):
        if "open" in req:
            assert not bounds, "omitted a complete window"
            stats["openings"] += 1
            opening = (req["open"], row)
            positions, changed, unique = verify_profile(native, req["open"], row, axes)
            events = list(read(path))
            with gzip.open(path, "rt", encoding="utf-8") as src:
                lines = list(src)
            bounds = {a: (i, b) for i, (a, b, _) in enumerate(windows(events))}
            continue
        stats["predicted"] += 1
        shots = req["turn"]["shots"]
        if start not in bounds:
            stats["incomplete"] += 1
            stats["incomplete_shots"] += len(shots)
            continue
        i, stop = bounds.pop(start)
        verify_input(events, start, stop, positions, shots, row, stats)
        if not shots:
            continue
        owners = [sid for sid, _ in shots]
        requests.append({"prediction": row, "observed": lines[start:stop+1]})
        keys.append((path.name, i, owners, bool(changed.intersection(owners)), unique.issuperset(owners)))
        inputs.append((opening, req["turn"]))
    assert not bounds
    scores = grade(binary, requests)
    assert len(scores) == len(keys)
    legacy = keyed(old_json, lambda r: (r["file"], r["batch"]))
    digest = hashlib.sha256()
    totals = {key: Counter() for key in ("control", "weighted")}
    games, gains, cases, prior = {}, Counter(), [], {}
    for index, (key, pair) in enumerate(zip(keys, scores)):
        file, i, owners, changed, unique = key
        before = legacy.pop((file, i))
        assert owners == before["owners"]
        old = before["recording"]["placement"]
        assert pair[0] == [old[k] for k in ("kind_seq_ok", "content_ok", "order_ok")]
        stats["changed_shooter_batches"] += changed
        stats["unique_shooter_batches"] += unique
        stats["gained"] += pair[1][1] and not pair[0][1]
        stats["lost"] += pair[0][1] and not pair[1][1]
        if pair[0][1] != pair[1][1]:
            assert changed
            gains[file] += pair[1][1]
            if original_jobs:
                from prefire_native import challenge
                cases.append(challenge(key, requests[index], pair, *inputs[index], prior.get(file, ())))
        if original_jobs:
            prior.setdefault(file, []).append(requests[index]["prediction"])
        all_match = games.setdefault(file, [True, True])
        for j, outcome in enumerate(pair):
            all_match[j] &= outcome[1]
        for outcome, counts in zip(pair, totals.values()):
            kind, content, order = outcome
            assert order <= content <= kind
            counts.update(kind=kind, content=content, order=order,
                          unique=unique and content, changed=changed and content)
        digest.update((compact([file, i, pair]) + "\n").encode())
    assert not legacy
    stats["games"] = len(games)
    stats["most_gains_in_one_game"] = max(gains.values(), default=0)
    stats["gained_games"] = sum(not a and b for a, b in games.values())
    stats["lost_games"] = sum(a and not b for a, b in games.values())
    for j, counts in enumerate(totals.values()):
        counts["games"] = sum(v[j] for v in games.values())
    if original_jobs:
        from prefire_native import check_cases
        check_cases(cases, original_jobs)
    return dict(corpus=stats, initial_coordinates=axes, scores=totals, verdict_sha256=digest.hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="compiled prefire example")
    parser.add_argument("--json", type=Path, required=True, help="replay_attrib fire/default --recording")
    parser.add_argument("--original-jobs", type=int, choices=range(1, 9), default=0,
                        help="also re-run all changed verdicts in the original room and recorder")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires Python assertions")
    summary = analyze(args.binary.resolve(), args.json, args.original_jobs)
    content = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    if args.write:
        OUT.write_text(content)
    elif args.check and OUT.read_text() != content:
        raise SystemExit(f"mismatch in {OUT.name}\n{content}")
    print(content, end="")


if __name__ == "__main__":
    main()
