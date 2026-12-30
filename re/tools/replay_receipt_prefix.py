"""Compare the same full windows on fresh and reused recorders, then play both.

Only synthetic frames from replay_joint_schedule and replay_ack_extremes.
A missing Setup changes some playback offsets even with identical payloads.
"""

import argparse
from collections import Counter
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess

import replay_ack_intervals as iv
import replay_receipt_playback as play
from replay_receipt_playback import check

FIX = play.FIX
OUT = FIX / "replay_receipt_prefix.json"


def contrast(before, after, start, initial):
    """Compare every saved row and the clock deltas implied by the leading row."""
    left = gzip.decompress(before).splitlines(keepends=True)
    right = gzip.decompress(after).splitlines(keepends=True)
    setup = [start - 1, ["state", "Setup"]]
    check(
        right and play.source(right[0]) == setup, "fresh recording must start in Setup"
    )
    if initial:
        check(before == after, "first recording differs")
        return "setup", 0
    check(left and left == right[1:], "unexpected change beyond the first row")
    tick, event = play.source(left[0])
    if event[0] == "life":
        check(tick == start - 1 and event[2] is True, "missing initial live entity")
        return "alive", 0
    check(
        tick == start and event == ["state", "ExecutingResults"], "bad first checkpoint"
    )
    return "executing", start - 1


def pair_windows(games, reused, fresh):
    from replay_confirmation_guest import batches, excerpt

    # The previous experiment grouped by common subscription order and reused
    # its client for up to 20 windows. The new trial starts over for each one.
    sequence = ((w, j) for _, batch in batches(games) for j, w in enumerate(batch))
    indexed = {}
    for (w, j), record in zip(sequence, reused, strict=True):
        check(id(w) not in indexed, "duplicate execution window")
        indexed[id(w)] = j == 0, record

    totals, keys = Counter(), sha256()
    filtered = (w for _, group, _, _ in iv.solve(games, "first") for w in group)
    for w, (n, new, b) in zip(filtered, fresh, strict=True):
        first, (k, old, a) = indexed.pop(id(w))
        head, extra = contrast(old, new, w.start, first)
        check(excerpt(new) == w.raw, "wrong frozen window")
        for mode in ("step", "seek"):
            check(a[mode] == b[mode], "changed death stamp")
        totals[head] += 1
        totals["extra_ticks"] += extra
        totals["max_extra"] = max(totals["max_extra"], extra)
        keys.update(play.encoded([n, k, head, extra]) + b"\n")
    check(len(indexed) == len(reused) - len(fresh), "incomplete pairing")
    return dict(counts=dict(totals), indices_sha256=keys.hexdigest())


def decode(reader, path, expected):
    frames = path.read_bytes()
    blobs = play.unpack(frames, expected)
    result = subprocess.run(
        [reader.resolve()], input=frames, capture_output=True, timeout=300, check=True
    )
    check(not result.stderr, "reader reported an error")
    return play.compare(blobs, result.stdout, expected)


def exercise(args):
    from player_machine import player_elf_machines

    check(
        set(player_elf_machines(args.player).values()) == {62},
        "need distinct x86-64 libraries",
    )

    def inputs():
        return [sha256(p.read_bytes()).digest() for p in (args.reader, *args.player)]

    start = inputs()
    old = json.loads((FIX / "replay_joint_schedule.json").read_bytes())["guest"]
    expected = json.loads((FIX / "replay_ack_extremes.json").read_bytes())["witnesses"]
    counts = expected["counts"]
    current = dict(
        saves_sha256=expected["sha256"],
        counts=dict(
            windows=counts["windows"], gzips=counts["windows"], rows=counts["rows"]
        ),
    )
    reused, previous = decode(args.reader, args.reused, old)
    fresh, report = decode(args.reader, args.fresh, current)
    data = iv.source.load(args.snapshot, args.joined)
    report["pairs"] = pair_windows(data, reused, fresh)
    previous["guest"] = play.guests(reused, args.player, args.jobs)
    check(
        play.encoded(previous) == play.encoded(json.loads(play.OUT.read_bytes())),
        "changed continuous recordings",
    )
    report["guest"] = play.guests(fresh, args.player, args.jobs)
    check(inputs() == start, "library or reader changed")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("snapshot", "joined", "reader", "reused", "fresh"):
        p.add_argument("--" + key, type=Path, required=True)
    p.add_argument("--player", type=Path, action="append", required=True)
    p.add_argument("--jobs", type=int, choices=range(1, 17), default=4)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--print", action="store_true")
    args = p.parse_args()
    if not __debug__ or os.environ.get("LD_PRELOAD"):
        p.error("run with assertions and unset LD_PRELOAD")
    text = json.dumps(exercise(args), sort_keys=True, indent=2) + "\n"
    if args.check:
        check(
            text.encode() == OUT.read_bytes(), "different recorder prefix or playback"
        )
    print(text, end="")


if __name__ == "__main__":
    main()
