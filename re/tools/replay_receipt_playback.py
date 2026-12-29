#!/usr/bin/env python3
"""Compare advancing and skipping on the same controlled recorder output.

The stream contains only the synthetic receipts checked by replay_joint_schedule.
The Rust observer samples dispatched events. The guest observer checks clocks,
queues, commits and cursors on each playback boundary, using fresh sessions.
"""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import redirect_stdout
import gzip
from hashlib import sha256
import io
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys

FIX = Path(__file__).resolve().parents[1] / "fixtures"
OUT = FIX / "replay_receipt_playback.json"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "duplicate key")
    return result


def encoded(data):
    return json.dumps(
        data, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode()


def unpack(frames, expected):
    offset, blobs = 0, []
    while offset < len(frames):
        check(len(frames) - offset >= 4, "truncated header")
        (size,) = struct.unpack_from("<I", frames, offset)
        offset += 4
        check(0 < size <= min(1 << 20, len(frames) - offset), "bad frame length")
        blobs.append(frames[offset : offset + size])
        offset += size
    check(
        len(blobs) == expected["counts"]["windows"] == expected["counts"]["gzips"] > 0,
        "incomplete recorder output",
    )
    check(
        sha256(frames).hexdigest() == expected["saves_sha256"],
        "different recorder stream",
    )
    return blobs


def bits(x):
    check(type(x) in (int, float) and math.isfinite(x), "expected a finite coordinate")
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def source(line):
    row = json.loads(line, object_pairs_hook=unique)
    check(set(row) == {"tick", "event"} and type(row["tick"]) is int, "unexpected row")
    ((tag, info),) = row["event"].items()
    if tag == "GameStateInfo":
        check(set(info) == {"game_state"}, "bad state")
        data = ["state", info["game_state"]]
    elif tag == "DestroyObstacle":
        keys = ("pos_x", "pos_y", "radius")
        check(set(info) == set(keys), "bad crater")
        data = ["hole", *(bits(info[k]) for k in keys)]
    else:
        entity = info["entity_id"]
        check(type(entity) is int and 0 <= entity < 2**32, "bad entity")
        if tag == "LifeInfo":
            check(
                set(info) == {"entity_id", "alive"} and type(info["alive"]) is bool,
                "bad life",
            )
            data = ["life", entity, info["alive"]]
        else:
            check(
                tag == "EntityRemoved" and set(info) == {"entity_id"},
                "unexpected event",
            )
            data = ["remove", entity]
    return [row["tick"], data]


def project(rows, counts, first, n):
    """Derive both callback clocks from the serialized rows alone."""
    times, labels = zip(*rows)
    begin = labels.index(["state", "ExecutingResults"])
    tick = times[begin]
    check(
        0 < tick < times[-1] <= 1_000_000
        and times[-2] < times[-1]
        and all(a <= b for a, b in zip(times, times[1:])),
        "invalid saved range",
    )
    check(labels[-1] == ["state", "EndingGame"], "missing synthetic end")
    counts["windows"] += 1
    counts["rows"] += len(rows)
    counts["max_start"] = max(counts["max_start"], tick)
    counts["prefix_ticks"] += tick - times[0] if begin else tick
    counts["run_ticks"] += times[-1] - tick
    counts["start_notices"] += times[begin + 1 :].count(tick)
    counts["bare"] += begin == 0
    counts["setup"] += labels[0] == ["state", "Setup"]
    counts["life_first"] += labels[0][0] == "life"
    step, seek = [], []
    last, deaths, holes = {}, set(), set()
    different_hole = False
    for i, (at, label) in enumerate(rows[:-1]):
        if i < begin:
            check(
                at == tick - 1
                and (
                    label[0] == "life"
                    and label[2] is True
                    or i == 0
                    and label == ["state", "Setup"]
                ),
                "invalid prefix",
            )
            counts["alive"] += label[0] == "life"
        elif i == begin:
            continue
        elif label[0] == "hole":
            counts["holes"] += 1
            different = at != times[i - 1]
            counts["hole_clock_changed"] += different
            different_hole |= different
            key = (at, *label[1:])
            counts["same_tick_repeated_holes"] += key in holes
            holes.add(key)
        elif label[0] == "remove":
            counts["removes"] += 1
            counts["removed_stamp"] += label[1] in last
            last.pop(label[1], None)
        else:
            check(
                label[0] == "life" and label[2] is False, "unexpected row in execution"
            )
            entity = label[1]
            counts["deaths"] += 1
            counts["same_tick_repeated_deaths"] += (at, entity) in deaths
            deaths.add((at, entity))
            # Jump dispatches a row before advancing the clock to that row.
            prev = times[i - 1]
            step.append(at)
            seek.append(prev)
            last[entity] = (at, prev)
            counts["death_changed"] += at != prev
            if at != prev:
                first.setdefault("stamp", [n, i, entity, at, prev])
                counts["max_stamp_gap"] = max(counts["max_stamp_gap"], at - prev)
    counts["repeated_deaths"] += len(step) - len({entity for _, entity in deaths})
    counts["stamp_windows"] += step != seek
    counts["hole_clock_windows"] += different_hole
    counts["either_clock_windows"] += different_hole or step != seek
    counts["windows_with_death"] += bool(step)
    counts["windows_with_hole"] += bool(holes)
    counts["retained"] += len(last)
    counts["retained_changed"] += sum(a != b for a, b in last.values())
    counts["retained_windows_changed"] += any(a != b for a, b in last.values())
    return dict(decoded=rows, step=step, seek=seek)


def compare(blobs, results, expected):
    lines = results.splitlines()
    check(len(lines) == len(blobs), "reader skipped or duplicated a recording")
    counts, first, windows = Counter(), {}, []
    for n, (blob, line) in enumerate(zip(blobs, lines), 1):
        rows = [source(s) for s in gzip.decompress(blob).splitlines()]
        prediction = project(rows, counts, first, n)
        # JSON equality here must distinguish False, 0 and 0.0.
        got = json.loads(line, object_pairs_hook=unique)
        check(
            encoded(got) == encoded(prediction),
            f"different decoded values or delivery times at {n}",
        )
        windows.append((n, blob, prediction))
    check(
        counts["holes"] + counts["deaths"] == expected["counts"]["rows"],
        "lost payloads",
    )
    report = dict(
        input_sha256=expected["saves_sha256"],
        projection_sha256=sha256(results).hexdigest(),
        counts=counts,
        first=first,
    )
    return windows, report


def guest(path, batch):
    from linux_oracle import REF_DIR, SHA256, emu
    from replay_receipt_guest import trial

    image = REF_DIR / "game/libgraphwarrust.so"
    check(sha256(image.read_bytes()).hexdigest() == SHA256, "wrong reference library")
    emu.SO = str(image)
    with redirect_stdout(io.StringIO()):
        return list(trial(path, batch))


def summarize(samples, windows, players):
    order = list(range(1, len(windows) + 1))
    check(set(samples) == {None, *players}, "missing library")
    for path, rows in samples.items():
        check(sorted(rows) == order, "missing recording")
        for n, _, projection in windows:
            records = rows[n]
            times = [time for time, _ in projection["decoded"]]
            begin = next(
                t
                for t, x in projection["decoded"]
                if x == ["state", "ExecutingResults"]
            )
            check(
                [count for count, _ in records] == [5 + times[-1] - begin, 5],
                f"incomplete playback at {n}",
            )
            check(
                records == samples[None][n],
                f"machine mismatch at recording {n} ({path})",
            )
    pairs = [(n, samples[None][n]) for n in order]
    return dict(
        snapshots_step=sum(pair[0][0] for _, pair in pairs),
        snapshots_seek=sum(pair[1][0] for _, pair in pairs),
        traces_sha256=sha256(encoded(pairs)).hexdigest(),
    )


def guests(windows, players, jobs):
    """Interleave long and short openings. No state is shared between playbacks."""

    def cost(item):
        rows = item[2]["decoded"]
        start = 0 if rows[0][1] == ["state", "ExecutingResults"] else rows[0][0]
        return rows[-1][0] - start

    ordered = sorted(windows, key=cost, reverse=True)
    groups = (len(windows) + 9) // 10
    samples = {path: {} for path in [None, *players]}
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        tasks = {
            pool.submit(guest, path, ordered[i::groups]): path
            for i in range(groups)
            for path in samples
        }
        try:
            for done, task in enumerate(as_completed(tasks), 1):
                results = samples[tasks[task]]
                for n, pair in task.result():
                    check(n not in results, "duplicate guest record")
                    results[n] = pair
                if done % 10 == 0 or done == len(tasks):
                    print(f"playback batches {done}/{len(tasks)}", file=sys.stderr)
        finally:
            for task in tasks:
                task.cancel()
    return summarize(samples, windows, players)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument(
        "--reader",
        type=Path,
        required=True,
        help="release example replay_receipt_playback",
    )
    p.add_argument(
        "--stream",
        type=Path,
        required=True,
        help="replay_joint_schedule --save-stream output",
    )
    p.add_argument("--player", type=Path, action="append", required=True)
    p.add_argument("--jobs", type=int, choices=range(1, 17), default=4)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--print", action="store_true")
    args = p.parse_args()
    if not __debug__ or os.environ.get("LD_PRELOAD"):
        p.error("run with assertions and unset LD_PRELOAD")
    from player_machine import player_elf_machines

    def libraries():
        return [
            sha256(path.read_bytes()).digest() for path in [args.reader, *args.player]
        ]

    fingerprints = libraries()
    machines = player_elf_machines(args.player)
    check(set(machines.values()) == {62}, "need distinct x86-64 players")
    expected = json.loads((FIX / "replay_joint_schedule.json").read_bytes())["guest"]
    frames = args.stream.read_bytes()
    blobs = unpack(frames, expected)
    run = subprocess.run(
        [args.reader.resolve()],
        input=frames,
        capture_output=True,
        check=True,
        timeout=300,
    )
    check(not run.stderr, "reader reported an error")
    windows, report = compare(blobs, run.stdout, expected)
    if args.check:
        baseline = json.loads(OUT.read_bytes())
        del baseline["guest"]
        check(encoded(report) == encoded(baseline), "different offline observations")
    report["guest"] = guests(windows, args.player, args.jobs)
    check(
        libraries() == fingerprints,
        "reader or player library changed during playback",
    )
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.check:
        check(text.encode() == OUT.read_bytes(), "different guest traces")
    print(text, end="")


if __name__ == "__main__":
    main()
