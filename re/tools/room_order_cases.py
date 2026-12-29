#!/usr/bin/env python3
"""Reconstruct noncanonical Linux observations without changing the fixture gates."""

import argparse
from itertools import product
import json
from pathlib import Path
import re
from bot_replay_order import digest
from id_lifetime_analysis import require
from id_lifetime_evidence import MAPPED, load_ledger

FIX = Path(__file__).resolve().parents[1] / "fixtures"


def observations():
    return json.loads((FIX / "room_order_cases.json").read_bytes())


def check_turn(commands, events, *, case=2):
    """Rotate only the last three records in a fixture-matching first room."""
    require(type(case) is int and case in (1, 2), "unknown paired case")
    expected = json.loads((FIX / "paired_turn_truth.jsonl").read_text().splitlines()[case - 1])
    room = expected["rooms"][0]
    require(expected["case"] == case and room["room"] == 1, "wrong paired turn")
    # Case 1 was observed on the rebuild. The older case 2 was on the original.
    seen = observations()["turn_case1_rebuilt" if case == 1 else "turn"]
    total = 168 if case == 1 else 170
    for key, records, count in (("commands", commands, 11), ("sha256", events, total)):
        require(len(records) == count and digest(records) == room[key], f"unexpected base {key}")
        candidate = records[:-3] + records[-2:] + [records[-3]]
        require(digest(candidate) == seen[key] != room[key], f"wrong rotated {key}")
        print(f"case {case} {key}: moving index {count - 3} to {count - 1} reproduces {seen[key]}")


def baseline(run_id="g4c_seedB_1shot_bot3"):
    rows = load_ledger(FIX / "id_lifetime_ledger.jsonl", archived=True)
    (run,) = (r for r in rows if (r["run_id"], r["target"]) == (run_id, "original"))
    # Preserve the independent server event IDs in the ledger. The contiguous
    # subscription blocks are a hypothesis checked against each baseline digest.
    order = [("backend_sub", "main")] * run["backend_sub_count"]
    upper = []
    for role in ("server#1", "server#2"):
        server = run["per_server"][role]
        order += [("event_sub", role)] * server["event_sub"]
        order += [("event_sub", "main")] * (69 + 32 + 19)
        tail = sorted((i, cat) for key, cat in MAPPED.items() for i in server[key])
        require(tail[0] == (len(order) + 1, "tcp_accept"), "unexpected connection")
        upper.append(tail[0][0])
        for i, cat in tail:
            require(i == len(order) + 1, "unexpected ID gap")
            order.append((cat, role))
    return order, upper


def schedule(order, upper, accept):
    moved = order.copy()
    for end, actual in zip(upper, accept, strict=True):
        require(end - 19 <= actual <= end, "outside resubscribe interval")
        moved.insert(actual - 1, moved.pop(end - 1))
    return [[i, cat, role] for i, (cat, role) in enumerate(moved, 1)]


def check_opening():
    data = observations()
    check_order(*data["opening"], (0, 3))
    check_order(*data["opening_third"], (11, 0), case=3)
    check_allocation_pair(data["paired_allocations"], opening=False)
    check_allocation_pair(data["opening_allocation_pair"], opening=True)
    # This capture retained only the first 219 characters of each output line.
    check_order(*data["opening_first_room_prefixes"], (4, 0), prefix=219)


def matching_schedules(order, upper, observed):
    windows = [range(i - 19, i + 1) for i in upper]
    return [ids for ids in product(*windows) if digest(schedule(order, upper, ids)) == observed]


def check_allocation_pair(record, *, opening):
    # Only the summaries survived. These positions are model predictions.
    if opening:
        fixture, case, final = "bot_opening_truth.jsonl", 1, 461
        order, upper = baseline()
        original, rebuilt = (228, 449), (228, 444)
    else:
        fixture, case, final = "paired_turn_truth.jsonl", 2, 460
        order, upper = baseline("g4c_paired_1turn")
        original, rebuilt = (228, 450), (209, 450)
    ref = json.loads((FIX / fixture).read_text().splitlines()[case - 1])
    require(tuple(upper) == original and ref["case"] == record["case"] == case and
            ref["allocations"]["final"] == len(order) + 1 == final and
            ref["allocations"]["sha256"] == record["original"], "paired baseline mismatch")
    for side, position in (("original", original), ("rebuilt", rebuilt)):
        matches = matching_schedules(order, upper, record[side])
        require(matches == [position], f"{side} schedule mismatch")
        print(f"{fixture} {side}: model match {matches} of 400 {record[side]}")


def check_order(first, error, delta, prefix=None, *, case=1):
    if prefix is not None:
        require(len(first) == len(error) == prefix, "incomplete output prefixes")
    a, b, observed = re.fullmatch(
        rf"{case} .+ next soldier 451 reference accept ids \[(\d+), (\d+)\] "
        r"reference allocation digest ([0-9a-f]{64}) deaths in replay .+",
        first,
    ).groups()
    truth = (FIX / "bot_opening_truth.jsonl").read_text()
    ref = json.loads(truth.splitlines()[case - 1])
    original = ref["allocations"]["sha256"]
    order, upper = baseline()
    if case == 3:
        # No hit effect. Keep both room sizes and use the effects recorded for this shot.
        role = "server#1"
        for field, key in (("hit", "hit"), ("explosion", "expl"), ("removal", "rm_death")):
            for n in ref["allocations"][field]:
                require(order[n - 1][1] == role and order[n - 1][0].startswith("effect_"),
                        "expected first-room effect")
                order[n - 1] = MAPPED[key], role
    require(
        ref["case"] == case
        and ref["allocations"]["final"] == len(order) + 1 == 461
        and digest(schedule(order, upper, upper)) == original != observed,
        "baseline mismatch",
    )
    matches = matching_schedules(order, upper, observed)
    expected = tuple(end - advance for end, advance in zip(upper, delta, strict=True))
    require(matches == [(int(a), int(b))] == [expected], "unexpected matches")
    # A simulated first difference. No assumptions about the unseen suffix of the capture.
    lines = truth.splitlines(keepends=True)
    lines[case - 1] = lines[case - 1].replace(original, observed, 1)
    model = "".join(lines)
    pos = next(i for i, (x, y) in enumerate(zip(truth, model)) if x != y)
    win = slice(pos - 44, pos + 56)
    report = (
        f"ValueError: observations differ from the reference on row {case} at offset {pos}: "
        f"expected {truth[win]!r}, observed {model[win]!r}"
    )
    require(error == report[:prefix], "wrong mismatch window")
    print(f"baseline {upper} {original}\nmodel match {matches} of 400 {observed} offset {pos}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", required=True, help="check the observed openings and the paired-turn model"
    )
    parser.parse_args()
    check_opening()
