#!/usr/bin/env python3
"""Check a sufficient clock-correction schedule for each archived tick inversion.

This reconstructs two records per case on a fresh client. It does not recover
the historical arrival schedule: the replay does not store TickReply.
"""

import argparse
import gc
import gzip
import json
from collections import Counter
from pathlib import Path

from bit_exact_attrib import require_snapshot
from player_machine import player_elf_machines
from replay_reader_oracle import SNAPSHOT
from replay_tick_stream import ASK, Visitor, frame


def pairs(root):
    require_snapshot(root)
    states = Counter()
    events = Counter()
    total = 0
    cases = []
    files = set()
    for path in sorted(root.iterdir()):
        if not path.name.isdecimal():
            continue
        rows = [json.loads(line) for line in gzip.decompress(path.read_bytes()).splitlines()]
        total += len(rows)
        state = None
        for a, b in zip(rows, rows[1:]):
            before = state
            (x,) = a["event"]
            (y,) = b["event"]
            if x == "GameStateInfo":
                state = a["event"][x]["game_state"]
            if a["tick"] > b["tick"]:
                assert before is not None
                cases.append((before, a, b))
                states[state] += 1
                events[(x, y)] += 1
                files.add(path.name)
        assert not any("TickReply" in r["event"] for r in rows)
    assert len(files) == 7 and total == 103183
    assert states == {"WaitingForFunctions": 6, "Setup": 2}
    assert events == {
        ("FunctionInfo", "FunctionInfo"): 5,
        ("SoldierInfo", "SoldierInfo"): 1,
        ("EntityEffectInfo", "NameInfo"): 1,
        ("GameStateInfo", "FunctionInfo"): 1,
    }
    print(total, "events", len(files), "files with decreases", len(cases), "pairs", states, events)
    return cases


def packet(row):
    ((kind, fields),) = row["event"].items()
    return frame(kind, **fields)


def schedule(path, case, mode):
    prior, a, b = case
    hi, lo = a["tick"], b["tick"]
    start = hi // 60 * 60
    assert 0 < start <= lo < hi < start + 59
    guest = Visitor(path)
    # Establish an earlier synchronized tick. On the next tick the
    # client's own timer should send a request for a fresh sample.
    reply = frame("TickReply", current_tick=lo)
    first, second = packet(a), packet(b)
    _, opened, sent = guest.poll(5, frame("NewConnection", connection_id=96))
    assert not opened and sent == ASK + frame("NewPlayerRequest", connection_id=96)
    _, saved, sent = guest.poll(
        6, frame("TickReply", current_tick=start - 1) + frame("GameStateInfo", game_state=prior)
    )
    assert not sent and saved == [(start - 1, {"GameStateInfo": {"game_state": prior}})]
    assert guest.poll(7, b"") == ([], [], ASK)
    t = 7 + hi - start
    # Normally finish all earlier ticks before making the first record available.
    # The catch-up control presents it at the first iteration of a longer poll.
    if mode != "catch_up" and t > 8:
        assert guest.poll(t - 1, b"") == ([], [], b"")
    batches = {
        "split": (first, reply + second),
        "absent": (first, second),
        "joined": (first + reply + second, b""),
        "trailing": (first, second + reply),
        "leading": (reply + first + second, b""),
        "catch_up": (first, reply + second),
    }
    result = []
    for i, data in enumerate(batches[mode], t):
        _, added, out = guest.poll(i, data)
        assert not out
        if i == t and mode == "catch_up":
            assert [v for _, v, _, _ in guest.writes] == list(range(start + 1, hi + 1))
        result.extend(added)
    assert [e for _, e in result] == [a["event"], b["event"]]
    assert guest.recorded(1) == result
    ticks = tuple(t for t, _ in result)
    # In one pair A changes ExecutingResults to WaitingForFunctions.
    # Moving the correction ahead of A in that case suppresses it.
    leading = hi if prior == "ExecutingResults" else lo
    expected = {
        "split": (hi, lo),
        "absent": (hi, hi + 1),
        "joined": (lo, lo),
        "trailing": (hi, lo),
        "leading": (leading, leading),
        "catch_up": (start + 1, lo),
    }
    assert ticks == expected[mode], (mode, ticks, expected[mode])
    return ticks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--snapshot", type=Path, default=SNAPSHOT)
    parser.add_argument("--player", type=Path, action="append", required=True)
    args = parser.parse_args()
    if not __debug__ or set(player_elf_machines(args.player).values()) != {62}:
        parser.error("use assertions and distinct x86-64 Linux players")
    archive = pairs(args.snapshot)
    reference = {}
    for path in [None, *args.player]:
        for index, case in enumerate(archive):
            for mode in ("split", "absent", "joined", "trailing", "leading", "catch_up"):
                data = schedule(path, case, mode)
                if path is None:
                    reference[index, mode] = data
                else:
                    assert reference[index, mode] == data
                gc.collect()
        print("checked", path.name if path else "original", len(reference), "schedules", flush=True)
    print("pairs", "split", "absent", "joined", "trailing", "leading", "catch_up")
    for i in range(len(archive)):
        print(i + 1, *(data for (index, _), data in reference.items() if index == i))


if __name__ == "__main__":
    main()
