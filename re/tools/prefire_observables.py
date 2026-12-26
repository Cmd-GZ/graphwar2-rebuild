#!/usr/bin/env python3
"""Check extra coordinate observations for C-13 without selecting a branch.

The predictor sees one opening per file, no turns. Count later measurements
only after an execution and only when another calculation actually arrives.
"""

import argparse
from collections import Counter, defaultdict
import gzip
from itertools import islice, product
import json
from pathlib import Path
import struct

import prefire_corpus as pc
from prefire_history import snapshot, value
from prefire_positions import encode
from recording_corpus import Native

OUT = pc.ROOT / "fixtures/prefire_observables.json"


def fields(data, start=False):
    return (data["start_x"], data["start_y"]) if start else (data["pos_x"], data["pos_y"])


def templates(native):
    result = []
    for tag, kind, args in (
        (26, "PosInfo", dict(entity_id=17, pos_x=2.25, pos_y=-3.75, radius=0.5)),
        (37, "FunctionPoints", dict(owner_id=17, start_x=2.25, start_y=-3.75, end_x=8.0)),
        (
            44,
            "EffectInfo",
            dict(effect_id=17, pos_x=2.25, pos_y=-3.75, effect_type="DeathEffect", start_tick=8),
        ),
    ):
        event = native.client.decode_event(pc.compact({kind: args}).encode(), tag)
        assert tuple(event[1:3]) == (pc.as_u64(2.25), pc.as_u64(-3.75))
        event[1] = pc.as_u64(2.5)
        control = native.client.decode_event(encode(native, event), tag)
        assert tuple(control[1:3]) == (pc.as_u64(2.5), pc.as_u64(-3.75))
        result.append((tag, kind, event))
    return result


def codec(native, forms, pair, expected, count):
    """Vary just the two coordinates. Keep the type and IDs fixed."""
    options = list(product(*([word for word, _ in choices] for _, choices, _ in pair)))
    for tag, kind, event in forms:
        sent, restored = set(), set()
        for xy in options:
            event[1], event[2] = xy
            wire = encode(native, event)
            sent.add(wire)
            received = native.client.decode_event(wire, tag)
            assert tuple(received[1:3]) == tuple(r[0] for r in pair)
            raw = encode(native, received)
            restored.add(raw)
            assert fields(json.loads(raw, parse_float=str)[kind], tag == 37) == expected
        assert len(sent) == len(options) and len(restored) == 1
        count[kind] += len(sent)


def prefix(stream, stop, count):
    live = defaultdict(list)
    coordinates = set()
    for line in islice(stream, stop):
        row = json.loads(line, parse_float=str)
        ((kind, data),) = row["event"].items()
        count["prefix_events"] += 1
        if kind == "PosInfo":
            live[data["entity_id"]].append((row["tick"], fields(data)))
        elif kind == "EntityRemoved":
            live.pop(data["entity_id"], None)
        if kind in ("PosInfo", "AddObstacle", "EffectInfo"):
            if kind == "EffectInfo":
                assert data["effect_type"] == "DeathEffect"
            coordinates.update(pc.as_u64(float(x)) for x in fields(data))
    return live, coordinates


def preceding(stream, positions, ambiguous, count):
    pending = None
    for line in stream:
        ((kind, data),) = json.loads(line, parse_float=str)["event"].items()
        if kind == "GameStateInfo" and data["game_state"] == "CalculatingResults":
            if pending is not None:
                assert pending["closed"] == 1
                count.update(pending)
            pending = Counter()
            continue
        assert pending is not None
        if kind == "GameStateInfo" and data["game_state"] == "ExecutingResults":
            pending["closed"] += 1
        if kind == "PosInfo":
            pending["position"] += 1
        if kind == "FunctionPoints":
            owner = data["owner_id"]
            pending["shots"] += 1
            pending["ambiguous_shots"] += owner in ambiguous
            pending["other_starts"] += fields(data, True) != positions[owner]
        if kind == "EffectInfo" and data["effect_type"] in {
            "DeathEffect",
            "AshEffect",
            "SparkEffect",
        }:
            hits = {sid for sid, xy in positions.items() if fields(data) == xy}
            pending["effects"] += 1
            pending["ambiguous_effects"] += bool(hits & ambiguous)
            pending["other_effects"] += not hits
    # The final turn is not available before any subsequent calculation.


def observe(binary):
    jobs = []
    for path in snapshot():
        first = next(pc.project(pc.read(path)), None)
        if first is not None:
            jobs.append((path, *first))
    assert len(jobs) == 287 and all(set(req) == {"open"} for _, _, req in jobs)
    profiles = pc.invoke(binary, "--predict", (req for _, _, req in jobs))
    native = Native()
    forms = templates(native)
    opened, sent, prior = Counter(openings=len(jobs)), Counter(), Counter(position=0)
    for (path, stop, _), profile in zip(jobs, profiles, strict=True):
        with gzip.open(path, "rt", encoding="utf-8") as src:
            live, coordinates = prefix(src, stop, opened)
            final = {sid: history[-1][1] for sid, history in live.items()}
            assert set(final) == set(dict(profile))
            ambiguous = set()
            for sid, pair in profile:
                if all(len(options) == 1 for _, options, _ in pair):
                    continue
                ambiguous.add(sid)
                opened["ambiguous_entities"] += 1
                times = {t for t, xy in live[sid] if xy == final[sid]}
                opened["multiple_ticks"] += len(times) > 1
                changed = [xy for _, xy in live[sid] if xy != final[sid]]
                opened["other_positions"] += bool(changed)
                assert all(x != final[sid][0] and y != final[sid][1] for x, y in changed)
                for received, options, _ in pair:
                    if len(options) == 1:
                        continue
                    (other,) = [word for word, _ in options if word != received]
                    assert abs(received - other) == 1 and other not in coordinates
                    assert struct.pack("<f", value(other)) == struct.pack("<f", value(received))
                    opened["ambiguous_axes"] += 1
                codec(native, forms, pair, final[sid], sent)
            preceding(src, final, ambiguous, prior)
    assert opened["ambiguous_axes"] == 282 and prior["closed"] == 802
    assert prior["position"] == prior["other_starts"] == prior["other_effects"] == 0
    return dict(prefix=opened, codec=sent, prior=prior)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable Python assertions")
    body = json.dumps(observe(args.binary.resolve(strict=True)), indent=2, sort_keys=True) + "\n"
    if args.check:
        assert body == OUT.read_text(encoding="utf-8")
    print(body, end="")


if __name__ == "__main__":
    main()
