#!/usr/bin/env python3
"""C-13. Check raw computation boundaries independently of the three projected scores.

Only exact frozen files and the three *unmodified* axis dumps are accepted.
Read records in file order, including zero-shot windows and an open final one.
No time ordering, event deduplication or recovery from a truncated input.
"""

import argparse
from collections import Counter
import json
from pathlib import Path

import ballistic_residuals as br
from bit_exact_attrib import require_snapshot
from removal_replays import read

C, S, X, E = "CalculatingResults", "SynchronizingResults", "ExecutingResults", "EndingGame"
FIRE, ASH = "FunctionFire", "EntityEffectInfo"


def check(ok, why):
    if not ok:
        raise ValueError(why)


def state(event):
    return event[2]["game_state"] if event[1] == "GameStateInfo" else None


def field(rows, kind, key):
    return [v[key] for _, k, v in rows if k == kind]


def windows(events):
    turn = start = None
    for i, e in enumerate(events):
        if e[1] == "TurnCountInfo":
            check(start is None, "turn inside unfinished window")
            turn = i
        if state(e) == C:
            check(start is None and turn is not None, "orphan or repeated calculation")
            start = i
        if state(e) == X:
            check(start is not None, "execution without calculation")
            yield turn, start, i + 1, True
            start = turn = None
    if start is not None:
        yield turn, start, len(events), False


def classify(events, turn, at, end, closed):
    before = events[turn:at]
    batch = events[at:end]
    tick = batch[0][0]
    turns = [sid for sid in field(before, "TurnInfo", "soldier_id") if sid]
    submitted = field(before, FIRE, "soldier_id")
    missing = field(batch, FIRE, "soldier_id")
    removed = set(field(before, "EntityRemoved", "entity_id"))
    roster = [sid for sid in turns if sid not in removed]
    owners = field(batch, "FunctionPoints", "owner_id")
    check(
        len(turns) == len(set(turns)) and len(submitted) == len(set(submitted)), "repeated soldier"
    )
    check(owners == roster == field(batch, "FunctionInfo", "owner_id"), "roster or shot order")
    check(
        field(batch, "FunctionActive", "owner_id") == (owners if closed else []), "activation order"
    )
    check(set(submitted) <= set(turns), "unknown submitter")
    check(missing == [sid for sid in roster if sid not in submitted], "pending order")
    retired = set(submitted) & removed
    for sid in retired:
        submit = next(
            i for i, (_, k, v) in enumerate(before) if k == FIRE and v["soldier_id"] == sid
        )
        remove = next(
            i for i, (_, k, v) in enumerate(before) if k == "EntityRemoved" and v["entity_id"] == sid
        )
        check(submit < remove, "submitted after removal")
    (due,) = field(before, "EndOfTurnInfo", "end_of_turn_tick")
    (timer,) = field(before, "EndOfTurnInfo", "time_mode")
    check((timer, due > 0) in (("TimerInf", False), ("Timer1m", True)), "timer mode")
    check(bool(missing) == (timer == "Timer1m" and tick >= due), "deadline edge")
    seq = [k + ("/" + v["effect_type"] if k == "EffectInfo" else "") for _, k, v in batch]
    states = [s for e in batch if (s := state(e)) is not None]
    family = "regular"
    if not closed:
        check(
            end == len(events) and len(owners) == 1 and states == [C, S] and state(batch[-1]) == S,
            "cut",
        )
        check(
            seq == ["GameStateInfo", "FunctionInfo", "FunctionPoints", "GameStateInfo"],
            "cut payload",
        )
        family = "cut"
    elif not owners:
        check(states == [C, X] and len(batch) == 2 and len(turns) == 1 and not submitted, "empty")
        check(
            any(
                t == tick and k == "EntityRemoved" and v["entity_id"] == turns[0]
                for t, k, v in before
            ),
            "last shooter",
        )
        tail = events[end:]
        check(
            len(tail) in (2, 3, 4) and all(t == tick for t, _, _ in events[at:]), "empty tail time"
        )
        check(
            all(k == "RemoveTeam" for _, k, _ in tail[:-2])
            and tail[-2][1] == "TurnCountInfo"
            and state(tail[-1]) == E,
            "empty tail",
        )
        family = "empty"
    else:
        check(states == [C, S, X], "closed state order")
    if missing:
        check(
            family == "regular" and seq[1 : 1 + len(missing)] == [FIRE] * len(missing),
            "late fire position",
        )
        check(all(t == tick for t, k, _ in batch if k == FIRE), "late fire tick")
        family = "pending"
    if ASH in seq:
        check(family == "regular" and seq.count(ASH) == 4, "unexpected entity effect")
        ids = field(batch, ASH, "entity_id")
        skinned = {
            v["entity_id"]
            for t, k, v in before
            if k == "SkinGraphicsInfo" and t == tick and v["graphics_str"].startswith("bot_")
        }
        check(ids[:2] == ids[2:] and len(set(ids)) == 2 and set(ids) <= skinned, "ash pairing")
        start = next(i + 1 for i, e in enumerate(batch) if state(e) == S)
        check(
            seq[start : start + 4] == [ASH] * 4
            and all(
                t == tick and k == ASH and v["effect_type"] == "AshEffect"
                for t, k, v in batch[start : start + 4]
            ),
            "ash position",
        )
        family = "ash"
    return family, owners, seq, tick - due if missing else None, len(missing), len(retired)


def inventory(paths):
    stats = Counter()
    laps = Counter()
    inputs = Counter()
    raw, excluded = {}, set()
    for path in paths:
        events = list(read(path))
        opened = set()
        for j, (turn, at, end, closed) in enumerate(windows(events)):
            family, owners, seq, lag, n, retired = classify(events, turn, at, end, closed)
            (timer,) = field(events[turn:at], "EndOfTurnInfo", "time_mode")
            inputs[family, timer, n, retired] += 1
            opened.add(family)
            stats[family] += 1
            stats["submitted_removed"] += retired
            if n:
                laps[lag] += 1
                stats["late_fires"] += n
            if owners and closed:
                raw[path.name, j] = (events[at][0], owners, seq, family)
                stats["shots"] += len(owners)
        if not opened:
            states = [state(e) for e in events if state(e)]
            last = states[-1] if states else "no_state"
            stats[last] += 1
            pre_fires = field(events, FIRE, "soldier_id")
            check(len(pre_fires) <= 1, "multiple early fires")
            stats["pre_fires"] += len(pre_fires)
            stats["no_events"] += not events
            check(not field(events, "FunctionPoints", "owner_id"), "point without start")
        if not opened or "cut" in opened:
            check(not opened or opened == {"cut"}, "cut file shape")
            excluded.add(path.name)
        if opened == {"empty"}:
            stats["empty_only"] += 1
    check(
        inputs
        == {
            ("regular", "TimerInf", 0, 0): 771,
            ("regular", "Timer1m", 0, 0): 288,
            ("regular", "Timer1m", 0, 1): 7,
            ("pending", "Timer1m", 1, 0): 11,
            ("pending", "Timer1m", 2, 0): 2,
            ("empty", "Timer1m", 0, 0): 8,
            ("ash", "TimerInf", 0, 0): 1,
            ("cut", "TimerInf", 0, 0): 1,
        },
        "submission and timer partition",
    )
    check(laps == {0: 4, 1: 1, 5: 4, 8: 2, 11: 1, 21: 1}, "deadline deltas")
    check(
        stats
        == dict(
            regular=1066,
            pending=13,
            ash=1,
            empty=8,
            cut=1,
            late_fires=15,
            submitted_removed=7,
            shots=1290,
            WaitingForFunctions=93,
            Disconnected=17,
            no_state=4,
            no_events=2,
            pre_fires=3,
            empty_only=4,
        ),
        "inventory",
    )
    check(
        (len(paths), len(raw), len(excluded), len({key[0] for key in raw})) == (401, 1080, 115, 282),
        "window counts",
    )
    print("windows", dict(stats), "deadline deltas", dict(sorted(laps.items())))
    return raw, excluded


def compare(label, rows, raw, excluded):
    expected = {key: (tick, owners) for key, (tick, owners, _, _) in raw.items()}
    verdict = br.read_axis(rows, expected, excluded)
    split = Counter()
    for row in rows:
        if "error" in row:
            continue
        key = row["file"], row["batch"]
        _, _, seq, kind = raw[key]
        projected = [tag for tag in seq if tag not in (FIRE, ASH)]
        check(row["our_kinds"] == row["obs_kinds"] == projected, "changed projected sequence")
        check((seq == projected) == (kind == "regular"), "unaccounted raw exclusion")
        split[kind, not verdict[key]] += 1
    check(
        split
        == {
            ("regular", True): 642,
            ("regular", False): 424,
            ("pending", True): 9,
            ("pending", False): 4,
            ("ash", True): 1,
        },
        "axis partition",
    )
    print(
        label,
        "raw same 1066/1080, projected same 1080/1080, content hits: regular 642/1066, pending 9/13, ash 1/1",
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--snapshot", type=Path, required=True)
    ap.add_argument(
        "--json", type=Path, nargs=3, metavar=("FIRE", "BATCH", "BATCH_CONV"), required=True
    )
    args = ap.parse_args()
    require_snapshot(args.snapshot)
    paths = sorted(p for p in args.snapshot.iterdir() if p.name.isdigit())
    raw, excluded = inventory(paths)
    digests = json.loads(br.OUT.read_bytes())["axes_sha256"]
    for label, records in br.verified_dumps(args.json, digests):
        compare(label, records, raw, excluded)


if __name__ == "__main__":
    main()
