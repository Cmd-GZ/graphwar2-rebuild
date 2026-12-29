#!/usr/bin/env python3
"""C-13. Compare unprojected predicted queues to first recorded deliveries.

These drivers already know FunctionActive.active_tick A. Only the schedule
relative to T = A - 60 is tested. The recording contains effects and delayed
notifications, not the original queue. Keep duplicate rows and missing tails.
"""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path

import ballistic_residuals as br
from ballistic_residuals import check
import prefire_corpus as pc
import prefire_history as ph
import removal_replays as rr
import replay_hole_census as hc

OUT = pc.ROOT / "fixtures/replay_queue_trace.json"
MASK = (1 << 32) - 1


def unique_object(pairs):
    obj = dict(pairs)
    check(len(pairs) == len(obj), "duplicate queue field")
    return obj


def unpack(messages):
    deaths, holes = [], []
    check(type(messages) is list, "missing schedule")
    for message in messages:
        check(type(message) is str, "missing wire string")
        packet = json.loads(
            message,
            object_pairs_hook=unique_object,
            parse_int=lambda word: -0.0 if word == "-0" else int(word),
        )
        check(type(packet) is dict and len(packet) == 1, "queue envelope")
        ((kind, data),) = packet.items()
        check(type(data) is dict, "queue payload")
        tick = data.get("tick")
        check(type(tick) is int and 0 <= tick <= MASK, "bad due tick")
        if kind == "LifeQueuedDeath":
            check(not holes and data.keys() == {"entity_id", "tick"}, "death block")
            entity = data["entity_id"]
            check(type(entity) is int and 0 <= entity <= MASK, "bad target")
            deaths.append([entity, tick])
        else:
            check(kind == "QueueDestroyObstacle", "unexpected message")
            check(data.keys() == {"pos_x", "pos_y", "radius", "tick"}, "hole fields")
            check(all(type(v) in (int, float) for v in data.values()), "hole payload")
            check(data["radius"] == 0.5, "hole radius")
            holes.append((hc.xy(data), tick))
    return deaths, holes


def trace_rows(paths):
    stats = [p.stat() for p in paths]
    check(
        len(stats) == len({(s.st_dev, s.st_ino) for s in stats}) == 3,
        "distinct traces required",
    )
    body = None
    for path, axis in zip(paths, br.AXES.values(), strict=True):
        header, data = path.read_bytes().split(b"\n", 1)
        check(json.loads(header) == list(axis), "wrong queue axis")
        check(
            data.endswith(b"\n") and (body is None or data == body),
            "queue axes disagree",
        )
        body = data
    return body


def aligned_rows(files, axes, traces):
    ref = json.loads(br.OUT.read_bytes())
    keys, skipped, stats = br.windows(files)
    check(stats == ref["corpus"], "window inventory")
    rows = None
    for _, records in br.verified_dumps(axes, ref["axes_sha256"]):
        br.read_axis(records, keys, skipped)
        fields = ("tick", "owners", "queued_deaths", "blocked", "diffs", "obs_destroy")
        current = [{f: r[f] for f in fields} for r in records if "batch" in r]
        check(rows is None or current == rows, "different axis projection")
        rows = current
    body = trace_rows(traces)
    aligned = {}
    for key, row, line in zip(keys, rows, body.splitlines(), strict=True):
        name, j, tick, packets = json.loads(line)
        check(type(j) is int and type(tick) is int and (name, j) == key, "wrong batch")
        check(tick == row["tick"], "wrong calculation tick")
        deaths, holes = unpack(packets)
        check(deaths == row["queued_deaths"], "missing or reordered death")
        last = hc.pair(row["blocked"]) if row["blocked"] is not None else None
        check((holes[-1][0] if holes else None) == last, "last blocker")
        aligned[key] = row, deaths, holes
    return aligned, sha256(body).hexdigest()


def compare(key, batch, window, tail, positions, final, counts):
    row, deaths, holes = batch
    active = {v["active_tick"] for _, k, v in window if k == "FunctionActive"}
    check(len(active) == 1, "ambiguous activation")
    origin = (active.pop() - 60) & MASK

    def relative(t):
        return (t - origin) & MASK

    counts.update(
        batches=1,
        with_queues=bool(deaths or holes),
        with_both=bool(deaths and holes),
        with_deaths=bool(deaths),
        with_holes=bool(holes),
        origin_at_calculation=window[0][0] == origin,
        origin_at_execution=window[-1][0] == origin,
        origin_at_execution_if_queued=bool(deaths or holes) and window[-1][0] == origin,
    )
    observed, starts, predicted = hc.explosions(window, row["owners"], row["diffs"])
    check(len(set(predicted)) == len(predicted), "ambiguous predicted explosion")
    slots = [predicted.index(xy) for xy, _ in holes]
    check(slots == sorted(set(slots)), "repeated or reordered blocker")
    effects = rr.visible_deaths(window, positions, key)
    check(deaths == [[i, e["start_tick"]] for i, e in effects.items()], "effect schedule")

    # Join each side to its own explosion by bit pattern, then across sides by
    # firing slot. Do not use the arrival time or proximity to select a slot.
    delivered, removed, seen = defaultdict(list), {}, []
    for t, kind, v in tail:
        if kind == "DestroyObstacle":
            check(v["radius"] == 0.5, "recorded radius")
            point = hc.xy(v)
            seen.append(point)
            delivered["hole", observed.index(point)].append(relative(t))
        elif kind == "LifeInfo" and not v["alive"]:
            delivered["life", v["entity_id"]].append(relative(t))
        elif kind == "EntityRemoved":
            removed.setdefault(v["entity_id"], relative(t))
    check(seen == list(map(hc.pair, row["obs_destroy"])), "wrong hole stream")
    last = relative((tail or window)[-1][0])
    cut = final and not any(k == "GameStateInfo" for _, k, _ in tail)
    scheduled, details = {}, []
    for entity, t in deaths:
        tag, due = ("life", entity), relative(t)
        times = delivered.get(tag, [])
        if times:
            scheduled[tag] = due
            counts.update(death_first=1, death_repeated=len(times) - 1)
        elif removed.get(entity, due) < due:
            counts["death_removed"] += 1
        else:
            check(cut and last < due, "missing death")
            counts["death_cut"] += 1
        details.append([tag, due, times, removed.get(entity)])
    misses = 0
    for slot, (point, t) in zip(slots, holes, strict=True):
        tag, due = ("hole", slot), relative(t)
        times = delivered.get(tag, [])
        lead = relative(starts[slot]) - due
        check(lead in (0, 1), "unexpected explosion offset")
        if times:
            scheduled[tag] = due
            different = point != observed[slot]
            misses += different
            counts.update(
                hole_first=1,
                hole_repeated=len(times) - 1,
                hole_mismatch=different,
                hole_match=not different,
                hole_rows_mismatched=len(times) if different else 0,
                hole_before_explosion=lead,
            )
        else:
            check(cut and len(observed) == 1 and last < due, "missing hole")
            counts["hole_cut"] += 1
        details.append([tag, due, times, relative(starts[slot]), point, observed[slot]])
    counts.update(
        first_deliveries=len(scheduled),
        with_first=bool(scheduled),
        with_both_first=len({kind for kind, _ in scheduled}) == 2,
        combined_order_changed=list(scheduled) != list(delivered),
        scheduled_deaths=len(deaths),
        scheduled_holes=len(holes),
        hole_batches_seen=bool(seen),
        hole_batches_mismatched=bool(misses),
        hole_batches_matching=bool(seen) and not misses,
        hole_order_changed=bool(seen) and slots != [i for k, i in delivered if k == "hole"],
        hole_ties=len({t for _, t in holes}) < len(holes),
        death_ties=len({t for _, t in deaths}) < len(deaths),
        mixed_ties=bool({t for _, t in holes} & {t for _, t in deaths}),
    )
    check(
        list(delivered) == sorted(scheduled, key=scheduled.get),
        "unexpected first delivery order",
    )
    for tag, times in delivered.items():
        check(
            times[0] == scheduled[tag] and times == sorted(times),
            "first delivery offset",
        )
    return [*key, origin, last, details]


def audit(files, axes, traces):
    rows, digest = aligned_rows(files, axes, traces)
    counts, log = Counter(), bytearray()
    for path in files:
        events = list(pc.read(path))
        previous, positions = 0, {}
        for j, (start, end, stop) in enumerate(pc.windows(events)):
            for _, kind, v in events[previous:start]:
                if kind == "PosInfo":
                    positions[v["entity_id"]] = rr.point(v)
                elif kind == "EntityRemoved":
                    positions.pop(v["entity_id"], None)
            previous = start
            key = path.name, j
            if key not in rows:
                continue
            result = compare(
                key,
                rows.pop(key),
                events[start : end + 1],
                events[end + 1 : stop],
                positions,
                stop == len(events),
                counts,
            )
            log.extend(ph.line(result))
    check(not rows, "unconsumed queue rows")
    return dict(queue_sha256=digest, joined_sha256=sha256(log).hexdigest(), counts=counts), log


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--snapshot", type=Path, required=True)
    for flag in ("--json", "--queues"):
        parser.add_argument(
            flag, nargs=3, type=Path, required=True, metavar=("FIRE", "BATCH", "CONV")
        )
    parser.add_argument("--details", type=Path, help="private diagnostic JSONL, new file only")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--print", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    files = hc.snapshot(args.snapshot)
    result, log = audit(files, args.json, args.queues)
    check(hc.snapshot(args.snapshot) == files, "snapshot changed")
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.check:
        check(text.encode() == OUT.read_bytes(), "queue trace changed")
    if args.details:
        with open(
            args.details, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)
        ) as dst:
            dst.write(log)
    print(text, end="")


if __name__ == "__main__":
    main()
