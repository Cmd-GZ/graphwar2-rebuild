#!/usr/bin/env python3
"""Audit queued deaths against raw effects and the later life/removal stream.

The frozen recorder omits LifeQueuedDeath. In each execution window look up
each death effect by its exact position among entities present at calculation.
Reject ambiguous joins. Count delayed LifeInfo separately, keeping evidence of
any gap. This does not filter rows for the three existing baseline scores.
"""
import argparse
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import struct

import bit_exact_attrib as attrib

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "fixtures/removal_replays.tsv"
EFFECTS = {"DeathEffect", "AshEffect", "SparkEffect"}


def read(path):
    with gzip.open(path, mode="rt", encoding="utf-8") as src:
        for line in src:
            record = json.loads(line)
            ((kind, data),) = record["event"].items()
            yield record["tick"], kind, data


def windows(events):
    """Yield [start, executing] and the exclusive end of its delayed tail."""
    start = end = None
    for i, (_, kind, data) in enumerate(events):
        if kind != "GameStateInfo":
            continue
        if data["game_state"] == "CalculatingResults":
            if end is not None:
                yield start, end, i
            start, end = i, None
        elif data["game_state"] == "ExecutingResults" and start is not None and end is None:
            end = i
    if end is not None:
        yield start, end, len(events)


def point(data):
    return struct.pack("<dd", data["pos_x"], data["pos_y"])


def visible_deaths(events, positions, key):
    effects = {}
    for _, kind, data in events:
        if kind != "EffectInfo" or data["effect_type"] not in EFFECTS:
            continue
        xy = point(data)
        matches = [entity for entity, pos in positions.items() if pos == xy]
        if len(matches) != 1 or matches[0] in effects:
            raise ValueError(f"{key}: effect {data['effect_id']} has ambiguous attribution {matches}")
        effects[matches[0]] = data
    return effects


def check_prediction(key, row, axis, tick, schedule, observed):
    queued = row["queued_deaths"]
    if len(queued) != len(schedule) or dict(queued) != schedule:
        raise ValueError(f"{key} {axis}: queued {queued}, recorded {schedule}")
    if row["tick"] != tick or set(row["obs_deaths"]) != set(observed):
        raise ValueError(f"{key} {axis}: observation window does not match")
    if set(row["killed"]) != set(schedule):
        raise ValueError(f"{key} {axis}: predicted hit IDs disagree")
    return len(row["killed"]) - len(schedule)


def scan(snapshot, predictions):
    counts = Counter()
    gaps = []
    for path in sorted(snapshot.iterdir()):
        if not path.name.isdecimal():
            continue
        events = list(read(path))
        counts["replays"] += 1
        cursor = 0
        positions = {}
        for index, (start, end, stop) in enumerate(windows(events)):
            key = path.name, index
            for _, kind, data in events[cursor:start]:
                if kind == "PosInfo":
                    positions[data["entity_id"]] = point(data)
                elif kind == "EntityRemoved":
                    positions.pop(data["entity_id"], None)
            cursor = start
            window = events[start:end+1]
            if not any(k == "FunctionPoints" for _, k, _ in window):
                counts["empty_windows"] += 1
                continue
            counts["batches"] += 1
            tick = events[start][0]
            effects = visible_deaths(window, positions, key)
            schedule = {i: e["start_tick"] for i, e in effects.items()}
            observed, removed = defaultdict(list), {}
            for t, kind, data in events[end+1:stop]:
                if kind == "LifeInfo" and not data["alive"]:
                    observed[data["entity_id"]].append(t)
                elif kind == "EntityRemoved":
                    removed.setdefault(data["entity_id"], t)
            if observed.keys() - schedule.keys():
                raise ValueError(f"{key}: death without an associated effect")
            for axis, rows in predictions.items():
                extra = check_prediction(key, rows.pop(key), axis, tick, schedule, observed)
                counts[f"{axis}_repeated_hits"] += extra
                counts[f"{axis}_repeat_batches"] += bool(extra)
            counts["gap_batches"] += schedule.keys() != observed.keys()
            for entity, due in sorted(schedule.items()):
                effect = effects[entity]
                counts[effect["effect_type"]] += 1
                if entity in observed:
                    if observed[entity][0] != due:
                        raise ValueError(f"{key}: {entity} first life transition is off schedule")
                    counts["observed"] += 1
                    counts["repeated_life"] += len(observed[entity]) - 1
                    continue
                gone = removed.get(entity)
                if gone is not None and gone < due:
                    why = "removed_before_due"
                elif stop == len(events) and events[-1][0] < due:
                    why = "record_ends_before_due"
                else:
                    raise ValueError(f"{key}: {entity} has no transition at tick {due}")
                counts[why] += 1
                gaps.append((*key, entity, effect["effect_type"], effect["effect_id"],
                             tick, due, gone if gone is not None else "-", events[-1][0], why))
    for axis, rows in predictions.items():
        if rows:
            raise ValueError(f"{axis}: {len(rows)} unaccounted batches")
    return counts, gaps


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--json", nargs=3, required=True, metavar=("FIRE", "BATCH", "BATCH_CONV"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    baseline = json.loads((ROOT / "fixtures/guardrails.json").read_text(encoding="utf-8"))
    if attrib.check_corpus(baseline, args.snapshot):
        raise SystemExit("unexpected snapshot")
    predictions = {}
    for name, source in zip(("fire", "batch", "batch_conv"), args.json):
        rows = attrib.load(source)
        predictions[name] = {(row["file"], row["batch"]): row for row in rows}
        if len(rows) != len(predictions[name]):
            raise SystemExit(f"{source}: duplicate batch")
    stats, gaps = scan(args.snapshot, predictions)
    summary = json.dumps(stats, sort_keys=True)
    print(summary)
    text = "# " + summary + "\n"
    text += "file\tbatch\tentity\teffect\teffect_id\tcalculation\tdue\tremoved\tlast_tick\treason\n"
    text += "".join("\t".join(map(str, gap)) + "\n" for gap in gaps)
    if args.write:
        OUT.write_text(text, encoding="utf-8")
    elif OUT.read_text(encoding="utf-8") != text:
        raise SystemExit(f"{OUT.name}: drift in scheduled deaths or delayed observations")


if __name__ == "__main__":
    main()
