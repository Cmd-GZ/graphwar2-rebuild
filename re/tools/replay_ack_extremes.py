"""Exercise the earliest and latest schedules of the complete, no-removal corpus.

Use the file-wide order, deadlines and visible repeats found after recording.
Advance every tick in a fresh client per trial. This is not a prediction.
"""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import redirect_stderr
from hashlib import sha256
import json
import os
from pathlib import Path
from struct import pack

import replay_ack_intervals as iv
import replay_ack_pair as pair
from replay_ack_counts import verify_summary
from replay_joint_schedule import store_stream


def cases(games):
    for name, group, common, order in iv.solve(games, "first"):
        assert set(common) == iv.source.choices(games[name])
        assert order == iv.source.choose(games[name])
        for w, wide in zip(group, common[order], strict=True):
            narrow = iv.bounds(w, order, "previous")
            assert narrow and wide.slots == narrow.slots and wide.hi == narrow.hi
            assert all(
                lo <= t <= hi
                for lo, t, hi in zip(wide.lo, narrow.lo, wide.hi, strict=True)
            )
            yield w, order, wide, narrow.lo


def differences(bound, times):
    counts = Counter()
    for slot, latest, t in zip(bound.slots, bound.hi, times, strict=True):
        if t != latest:
            assert t < latest and len(slot.times) == 1
            counts[slot.kind] += 1
            counts["max"] = max(counts["max"], latest - t)
    return counts


def verify(job):
    paths, (w, order, b, near) = job
    base = pair.packets(w, b.slots, b.hi)
    assert base == pair.guest.packets(w, order, True)
    inputs = b"".join(base[t] for t in sorted(base))
    rows = Counter(windows=1, slots=len(b.slots), rows=len(w.stream))
    for label, times in (("previous", near), ("first", b.lo)):
        counts = differences(b, times)
        if counts:
            rows.update(
                {
                    label: 1,
                    label + "_ticks": w.end - w.start + 3,
                    label + "_L": counts["L"],
                    label + "_O": counts["O"],
                    label + "_max": counts["max"],
                }
            )
    first = None
    for times in dict.fromkeys((b.hi, near, b.lo)):
        plan = pair.packets(w, b.slots, times)
        assert (plan == base) == (times == b.hi)
        assert b"".join(plan[t] for t in sorted(plan)) == inputs
        assert iv.project(b.slots, order, times) == w.stream
        for path in (None, *paths):
            actual = pair.trial(path, w, order, b, times, plan, w.stream)
            if first is None:
                first = actual
                assert pair.guest.excerpt(first.saved) == w.raw
            else:
                assert actual == first, ("different trial", order, path, times == b.hi)
        rows.update(trials=1, ticks=len(first.steps))
    return rows, first.saved


def run(job):
    # Lower level image readers announce their addresses on every load.
    with open(os.devnull, "w") as sink, redirect_stderr(sink):
        return verify(job)


def all_trials(games, paths, jobs):
    stream = bytearray()
    totals = Counter()
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        work = ((paths, case) for case in cases(games))
        for counts, saved in pool.map(run, work):
            for label in ("previous_max", "first_max"):
                totals[label] = max(totals[label], counts.pop(label, 0))
            totals.update(counts)
            stream.extend(pack("<I", len(saved)) + saved)
            if totals["windows"] % 25 == 0:
                print(
                    "windows",
                    totals["windows"],
                    "trials per library",
                    totals["trials"],
                    flush=True,
                )
    return dict(counts=dict(totals), sha256=sha256(stream).hexdigest()), stream


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--joined", type=Path, required=True)
    p.add_argument("--player", type=Path, action="append", required=True)
    p.add_argument("--jobs", type=int, default=1)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument(
        "--save-stream",
        type=Path,
        help="new file for the verified original recordings, one per complete window",
    )
    args = p.parse_args()
    if args.save_stream is not None:
        if args.save_stream.exists() or args.save_stream.is_symlink():
            p.error("--save-stream requires a new path")
        if args.save_stream.resolve().is_relative_to(args.snapshot.resolve()):
            p.error("snapshot is read-only")
    if not __debug__ or os.environ.get("LD_PRELOAD"):
        p.error("run with assertions and unset LD_PRELOAD")
    if args.jobs < 1:
        p.error("need at least one worker")
    assert set(pair.guest.player_elf_machines(args.player).values()) == {62}
    games = iv.source.load(args.snapshot, args.joined)
    result, stream = all_trials(games, args.player, args.jobs)
    print(
        "libraries: original +",
        len(args.player),
        "players. Trials and ticks per library.",
    )
    print(json.dumps(result, sort_keys=True), flush=True)
    verify_summary(result, "witnesses")
    if args.save_stream is not None:
        store_stream(args.save_stream, args.snapshot, stream, result["sha256"])


if __name__ == "__main__":
    main()
