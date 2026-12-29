#!/usr/bin/env python3
"""Check room schedules, Rust frames and saved notifications as one projection.

Each candidate uses one opening and one directed pair of math libraries per
game. Keep all such candidates. The output is retrospective: exact activation,
execution bounds, removals and the pattern of repeats come from the replay.
"""

import argparse
from collections import Counter, defaultdict
from contextlib import redirect_stdout
from dataclasses import replace
from hashlib import sha256
import json
import os
import sys
import tempfile
from pathlib import Path
from struct import pack

import ballistic_residuals as br
from ballistic_residuals import check
import prefire_history as ph
import replay_confirmation_order as model
import replay_hole_routes as hr
import replay_queue_trace as qt
from replay_schedule_codec import WireCodec

OUT = hr.hc.FIX / "replay_joint_schedule.json"


def survivors(grids):
    """Compute the game-wide intersection, never stitching together winners."""
    counts = br.joint_counts(grids)
    keep = [
        (i, r)
        for i in range(len(grids[0]))
        for r in range(len(br.ROUTES))
        if all(grid[i][r] for grid in grids)
    ]
    check(
        keep and len(keep) == sum(counts.values()),
        "no consistent game opening and route",
    )
    return keep


def shape(pair):
    life, holes = pair
    return [[["life", i], t] for i, t in life] + [
        [["hole", i], t] for i, t, _, _ in holes
    ]


def select(rows, expected, keep, details):
    """The ordered identities and relative ticks are tested even for losers."""
    check(
        len(rows) == len(expected) and all(len(row) == len(br.ROUTES) for row in rows),
        "candidate count changed",
    )
    selected = rows[keep[0][0]][keep[0][1]]
    check(all(rows[i][r] == selected for i, r in keep), "different surviving schedules")
    wanted = [entry[:2] for entry in details]
    changed = 0
    for row in rows:
        for pair in row:
            check(shape(pair) == wanted, "room order, identity or relative tick")
            changed += pair[1] != selected[1]
    return selected, changed


def bind(origin, pair, details, stats):
    """Build new slots from the trial, importing only the observation times."""
    slots = []
    for ((tag, index), due, times, *extra), item in zip(
        details, pair[0] + pair[1], strict=True
    ):
        check([index, due] == item[:2], "slot not aligned")
        check(0 <= origin + due <= qt.MASK, "absolute tick overflow")
        if tag == "life":
            kind, key, raw = "L", index, None
        else:
            check(tag == "hole", "unknown event")
            kind, raw, key = "O", tuple(item[2]), tuple(item[3])
            initial = tuple(extra[1])
            check(key == tuple(extra[2]), "decoded center vs recorded explosion")
            for label, changed in (
                ("axis_vs_room", initial != raw),
                ("axis_vs_decoded", initial != key),
                ("room_vs_decoded", raw != key),
            ):
                stats[label] += changed
                stats[label + "_visible"] += changed and bool(times)
            stats["hole_after_cut"] += not times
        slots.append(
            (model.Slot(kind, key, origin + due, tuple(origin + t for t in times)), raw)
        )
    return slots


def align(log, rows, verdicts, games, reference):
    grids = defaultdict(list)
    for (name, _), (grid, _, _) in verdicts.items():
        grids[name].append(grid)
    kept = {name: survivors(group) for name, group in grids.items()}
    stats = Counter(games=len(kept))
    for candidates in kept.values():
        stats["openings"] += len(candidates)
        stats.update(br.ROUTES[r] for _, r in candidates)
    for route in br.ROUTES:
        check(
            stats[route] == reference["routes"][route]["successful_openings"],
            "whole-game verdicts",
        )
    result, pairs, digest = defaultdict(list), [], sha256()
    for name, j, origin, _, details in map(json.loads, log.splitlines()):
        key = (name, j)
        table = rows.pop(key)
        keep = kept[name]
        joint, different = select(table, verdicts[key][0], keep, details)
        digest.update(ph.line([key, keep, joint]))
        stats.update(
            keys=1,
            scored_pairs=len(table) * len(br.ROUTES),
            compatible_pairs=len(keep),
            queued_pairs=len(keep) if details else 0,
            different_centers=different,
            empty=not details,
        )
        if not details:
            continue
        bound = bind(origin, joint, details, stats)
        original = games[name][len(result[name])]
        w = replace(original, slots=[slot for slot, _ in bound])
        model.validate(w)
        check(w == original, "predicted slots differ from recorded projection")
        result[name].append(w)
        pairs.extend(bound)
        life, holes = joint
        stats.update(
            queued=1,
            life=len(life),
            holes=len(holes),
            mixed=bool(life and holes),
            life_ties=len({t for _, t in life}) != len(life),
        )
    check(
        len(rows) == reference["corpus"]["starts"] - len(verdicts), "unused schedules"
    )
    check(result == games, "missing or reordered windows")
    check(
        model.analyze(result) == json.loads(model.OUT.read_bytes()),
        "confirmation model",
    )
    stats["scheduled_files"] = len(result)
    return result, pairs, stats, digest.hexdigest()


def inventory(files, rows, scored):
    keys, counts = [], Counter()
    for path in files:
        events = list(hr.pc.read(path))
        starts = [i for i, req in hr.pc.project(events) if "turn" in req]
        closed = list(hr.pc.windows(events))
        check(
            [a for a, _, _ in closed] == starts[: len(closed)], "reordered calculation"
        )
        for j in range(len(starts)):
            key = path.name, j
            keys.append(key)
            if key in scored:
                check(j < len(closed), "incomplete window scored")
                continue
            table = rows[key]
            check(
                table and all(len(row) == len(br.ROUTES) for row in table),
                "unscored grid",
            )
            if j < len(closed):
                check(
                    all(pair == [[], []] for row in table for pair in row),
                    "nonempty skipped queue",
                )
                counts["empty"] += 1
            else:
                counts.update(
                    incomplete=1, incomplete_trials=len(table) * len(br.ROUTES)
                )
    check(keys == list(rows), "missing or reordered calculation")
    return counts


def reconstruct(args):
    files = hr.hc.snapshot(args.snapshot)
    reference = json.loads(br.OUT.read_bytes())
    summary, log = qt.audit(files, args.json, args.queues)
    check(
        summary == json.loads(qt.OUT.read_bytes()) and log == args.joined.read_bytes(),
        "wrong queue join",
    )
    data = args.schedules.read_bytes()
    entries = list(map(json.loads, data.splitlines()))
    tables = {tuple(key): table for key, table in entries}
    check(len(entries) == len(tables), "duplicate schedule")
    _, verdicts = hr.reference_inputs(args, files, reference)
    other = inventory(files, tables, verdicts)
    observed = model.load(args.snapshot, args.joined)
    games, pairs, counts, chosen = align(log, tables, verdicts, observed, reference)
    report = dict(
        schedule_sha256=sha256(data).hexdigest(),
        selection_sha256=chosen,
        unscored=other,
        counts=counts,
    )
    return games, pairs, report


def store_stream(destination, snapshot, payload, expected):
    """Publish a new private file only after all recorder checks pass."""
    check(
        not destination.resolve().is_relative_to(snapshot.resolve()),
        "snapshot is read-only",
    )
    check(
        payload and sha256(payload).hexdigest() == expected, "incomplete replay stream"
    )
    with tempfile.NamedTemporaryFile(dir=destination.parent) as temp:
        temp.write(payload)
        temp.flush()
        os.link(temp.name, destination)


def exercise(guest, path, games, codec, capture=None):
    totals = Counter()
    wires, saves = sha256(), sha256()
    for order, batch in guest.batches(games):
        guest.run(
            path, order, batch, totals, wires, saves, codec=codec, capture=capture
        )
    return dict(
        counts=totals, input_sha256=wires.hexdigest(), saves_sha256=saves.hexdigest()
    )


def check_plans(guest, games, codec, reference):
    """Cross-check bytes and effective contents before any guest starts."""
    baseline, rooms = sha256(), sha256()
    stats = Counter()
    for order, batch in guest.batches(games):
        for i, w in enumerate(batch):
            old = guest.packets(w, order, i == 0)
            new = guest.packets(w, order, i == 0, codec)
            check(old.keys() == new.keys(), "changed delivery ticks")
            stats["changed_windows"] += old != new
            for t in range(w.start - 1, w.end + 2):
                a, b = old.get(t, b""), new.get(t, b"")
                baseline.update(pack("<II", t, len(a)) + a)
                rooms.update(pack("<II", t, len(b)) + b)
                codec.check_remote(b, guest.frames(a))
                stats["changed_inputs"] += a != b
                stats["ticks"] += 1
    check(stats["ticks"] == reference["counts"]["ticks"], "wrong observation span")
    check(baseline.hexdigest() == reference["input_sha256"], "changed control")
    return dict(**stats, input_sha256=rooms.hexdigest())


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for key in ("snapshot", "joined", "variants", "schedules", "bins"):
        p.add_argument("--" + key, required=True, type=Path)
    for key in ("json", "queues"):
        p.add_argument(
            "--" + key,
            required=True,
            type=Path,
            nargs=3,
            metavar=("FIRE", "BATCH", "CONV"),
        )
    p.add_argument("--player", required=True, action="append", type=Path)
    p.add_argument(
        "--save-stream",
        type=Path,
        help="Write checked original recordings to a new local file",
    )
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--print", action="store_true")
    args = p.parse_args()
    if not __debug__ or os.environ.get("LD_PRELOAD"):
        p.error("run with assertions and unset LD_PRELOAD")
    if args.save_stream is not None:
        if not args.check or args.save_stream.exists() or args.save_stream.is_symlink():
            p.error("--save-stream requires --check and a new path")
        if args.save_stream.resolve().is_relative_to(args.snapshot.resolve()):
            p.error("snapshot is read-only")
    import replay_confirmation_guest as guest

    check(
        set(guest.player_elf_machines(args.player).values()) == {62},
        "need x86-64 players",
    )
    games, pairs, report = reconstruct(args)
    codec = WireCodec(args.bins / "hole_notices", pairs)
    ref = json.loads(guest.OUT.read_bytes())
    report["plans"] = check_plans(guest, games, codec, ref)
    expected = dict(
        counts=ref["counts"],
        input_sha256=report["plans"]["input_sha256"],
        saves_sha256=ref["saves_sha256"],
    )
    report["guest"] = expected
    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.check:
        check(text.encode() == OUT.read_bytes(), "changed schedule or witness")
    capture = bytearray() if args.save_stream is not None else None
    with redirect_stdout(sys.stderr):
        for path in [None, *args.player]:
            saves = capture if path is None else None
            check(
                exercise(guest, path, games, codec, saves) == expected,
                "changed calls, wires or saves",
            )
    if capture is not None:
        store_stream(args.save_stream, args.snapshot, capture, expected["saves_sha256"])
    print(text, end="")


if __name__ == "__main__":
    main()
