#!/usr/bin/env python3
"""Record first-room subscription numbers from the paired Linux scenes.

Export only assignment order, subscription labels and the first connection ID.
All events and both saves must also satisfy the existing paired-turn fixture.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from id_lifetime_evidence import SUBS
from linux_oracle import _require as check

GROUPS = ("client_new", "recorder_new", "resubscribe")
CASES = [(case, target) for case in (1, 2) for target in ("original", "rebuilt")]


def check_profiles(profiles):
    check(len(profiles) == len(CASES), "first-room sample count")
    check(
        all(type(p["case"]) is int for p in profiles)
        and [(p["case"], p["target"]) for p in profiles] == CASES,
        "first-room samples",
    )
    for p in profiles:
        ids, labels = p["ids"], p["labels"]
        check(set(p) == {"case", "target", "ids", "labels"}, "unexpected fields")
        check(
            set(labels) == set(GROUPS)
            and set(ids) == set(GROUPS) | {"server", "backend", "accept"},
            "groups",
        )
        first = 1
        groups = ("backend", "server", *GROUPS, "accept")
        for role, n in zip(groups, (19, 88, 69, 32, 19, 1), strict=True):
            check(
                len(ids[role]) == n
                and all(type(i) is int for i in ids[role])
                and ids[role] == list(range(first, first + n)),
                ("outside this first-room order", role),
            )
            first += n
        for role, key in zip(GROUPS, ("client", "recorder", "resub"), strict=True):
            values = labels[role]
            check(len(values) == len(ids[role]), "missing subscription")
            if key == "resub":
                values = sorted(values)
            raw = json.dumps(values, separators=(",", ":")).encode()
            check(sha256(raw).hexdigest() == SUBS[key], ("different event names", key))
    return profiles


def load_profiles(path):
    return check_profiles([json.loads(line) for line in path.read_bytes().splitlines()])


def observe(result, case, target):
    trace = result["trace"]
    events = sorted(trace["allocs"], key=lambda a: a["before"])
    check(
        [a["before"] for a in events] == list(range(1, trace["counter_final"])),
        "allocation gap",
    )
    life = trace["lifecycle"]
    nums, labels = {}, {}
    for group in GROUPS:
        enter, leave = (
            min(
                e["seq"] for e in life if e["kind"] == group + s and e["role"] == "main"
            )
            for s in ("_enter", "_leave")
        )
        rows = [
            a
            for a in events
            if a["cat"] == "event_sub"
            and a["role"] == "main"
            and enter < a["seq"] < leave
        ]
        nums[group] = [a["before"] for a in rows]
        labels[group] = [a["detail"]["event"] for a in rows]
    host = [a for a in events if a["role"] == "server#1"]
    nums["server"] = [a["before"] for a in host if a["cat"] == "event_sub"]
    nums["backend"] = [a["before"] for a in events if a["cat"] == "backend_sub"]
    nums["accept"] = [a["before"] for a in host if a["cat"] == "tcp_accept"]
    for group in GROUPS:
        ticks = [
            i
            for i, v in zip(nums[group], labels[group], strict=True)
            if v == "tick_event"
        ]
        print(case, target, group, len(nums[group]), "tick", ticks, flush=True)
    return dict(case=case, target=target, ids=nums, labels=labels)


def main():
    from paired_turn_scene import OUT, pair, play, summarize

    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument(
        "--client",
        type=Path,
        required=True,
        help="debug Godot client with ID observations",
    )
    ap.add_argument("--output", type=Path, required=True, help="new local JSONL file")
    args = ap.parse_args()
    if not __debug__ or args.output.exists():
        ap.error("requires assertions and a fresh output file")
    history = [json.loads(line) for line in OUT.read_bytes().splitlines()]
    check([x["case"] for x in history] == [1, 2], "paired reference")
    profiles = []
    with pair(args.client, snapshot_client=True) as (stage, _, client):
        for case, target in CASES:
            result = play(stage, client[-1], target, case, False)
            row, clocks = summarize(result, case)
            check(
                row == history[case - 1], (case, target, "paired room mismatch", clocks)
            )
            profiles.append(observe(result, case, target))
    check_profiles(profiles)
    with args.output.open("x") as out:
        for item in profiles:
            print(json.dumps(item, separators=(",", ":")), file=out)
    check(load_profiles(args.output) == profiles, "subscription round trip")
    print("PASS both rooms in each of the four runs")


if __name__ == "__main__":
    main()
