#!/usr/bin/env python3
"""Check C-13 history changes in two original Linux images after locking.

Replay individual shots on the opening terrain with each fixed assignment's
own predicted earlier craters. The room runs with synthetic peers. Physical
cutoffs and the lock precede both the grade and all native checks.
"""

from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import gc
import gzip
import hashlib
from itertools import islice
import json
import multiprocessing
import struct
import sys
from typing import NamedTuple

import prefire_corpus as pc
import prefire_history as ph
import prefire_native as pn
from recording_endpoint_oracle import Destination, Source, frame, team


def circle(data):
    return data["pos_x"], data["pos_y"], data["radius"]


def craters(events):
    return tuple(circle(m["QueueDestroyObstacle"]) for m in events if "QueueDestroyObstacle" in m)


def terrain(setup):
    obstacles, teams = [], {}
    mode = None
    for wire in setup:
        ((kind, data),) = json.loads(wire).items()
        if kind == "FunctionModeInfo":
            mode = data["function_mode"]
        elif kind == "TeamInfo":
            teams[data["entity_id"]] = data["team"]
        elif kind in ("RemoveTeam", "EntityRemoved"):
            teams.pop(data["entity_id"], None)
        elif kind == "ClearObstacles":
            obstacles.clear()
        elif kind == "AddObstacle":
            obstacles.append(circle(data))
    assert mode in ("NormalFunction", "DiffEqFunction")
    return mode, teams, tuple(obstacles)


class Shot(NamedTuple):
    origin: tuple
    text: str
    mode: str
    obstacles: tuple
    holes: tuple


def exercise(shot):
    """Like recording_endpoint_oracle.exercise, retaining native queued craters."""
    gc.collect()
    x, y = map(ph.value, shot.origin)
    right = x > 0
    sid = 74 if right else 71
    room = Source(right, shot.mode == "DiffEqFunction", 0.0, 5.0, 100)
    for tag, circles in ((40, shot.obstacles), (41, shot.holes)):
        for c in circles:
            room.step(tag, struct.pack("<ddd", *c))
    path = room.submit(12 if right else 11, sid, x, y, shot.text)
    queued = craters(m for step in room.steps for m in step["stream"])
    sent = list(map(json.loads, room.packets))
    assert sent[0]["FunctionInfo"]["function"] == shot.text
    assert pn.fields(sent, 0)[1:3] == tuple(struct.pack("<Q", v) for v in shot.origin)
    packets = [
        frame("GameStateInfo", game_state="Setup"),
        frame("SoldierInfo", soldier_id=sid, player_id=sid - 1),
        team(2 if right else 1, sid),
        frame("FunctionModeInfo", function_mode=shot.mode),
    ]
    packets.extend(len(body).to_bytes(2, "big") + body for body in room.packets)
    receiver = Destination()
    for addr in (0x5041B0, 0x3E2830, 0x3C2530, 0x456810, 0x3D4FA0, 0x3D5740):
        assert addr not in receiver.hook_funcs
    _, plain, _ = receiver.receive(packets)
    lines = plain.rstrip("\n").split("\n")[-3:]
    recorded = [json.loads(s)["event"] for s in lines]
    assert recorded[0]["FunctionInfo"]["function"] == shot.text
    return pn.fields(recorded, 0), queued, path


def changes(files, predictions, locked):
    changed = []
    for path, j, at, f, choice in locked:
        old, new = f.opening.weighted, choice.forced
        assert f.messages[new] == f.messages[choice.survivor]
        assert f.origins[new] == f.origins[choice.survivor]
        if f.messages[old] == f.messages[new] and f.origins[old] == f.origins[new]:
            continue
        assert choice.possible == 1 and new == choice.survivor
        # Re-project from an actual prefix with no current result or future turn.
        index = files.index(path)
        turns = [r for _, r in pc.project(islice(pc.read(path), at + 1))]
        group = [g for _, g in predictions[index][: j + 1]]
        assert len(turns) == j + 2 and group[-1] is f
        changed.append((index, j, at, turns, group, old, new))
    return changed


def replay_cases(changed):
    """Construct a closed list solely from projected inputs and fixed trials."""
    planned = {}
    targets = []
    supports = {}
    for serial, j, at, requests, group, old, new in changed:
        mode, teams, obstacles = terrain(requests[0]["open"])
        f = group[j]
        assert old == f.opening.weighted
        assert any(t.impacts[old] != t.impacts[new] for t in group[:j])
        targets.append((serial, j, at, f, old, new))
        for n in (old, new):
            holes = ()
            for i, t in enumerate(group):
                messages = list(map(json.loads, t.messages[n]))
                queued = craters(messages)
                shots = requests[i + 1]["turn"]["shots"]
                assert len(shots) == t.shots
                batch = []
                for k, (sid, text) in enumerate(shots):
                    origin = t.origins[n][2 * k : 2 * k + 2]
                    assert teams[sid] in ("Team1", "Team2")
                    right = teams[sid] == "Team2"
                    assert (ph.value(origin[0]) > 0) == right
                    axes = dict(f.opening.raw)[sid]
                    assert all(bit in dict(axis[1]) for bit, axis in zip(origin, axes, strict=True))
                    supports[serial, sid] = (axes, right)
                    info = [m["FunctionInfo"] for m in messages if "FunctionInfo" in m][k]
                    assert (info["owner_id"], info["function"]) == (sid, text)
                    batch.append((Shot(origin, text, mode, obstacles, holes), pn.fields(messages, k)))
                key = serial, i, n
                assert planned.setdefault(key, (batch, queued)) == (batch, queued)
                # Every shot in this batch used the same pre-batch obstacle mask.
                holes += queued
    return planned, targets, supports


FIELDS = ("corrected_function", "start_x", "start_y", "end_x", "pos_x", "pos_y")


def grade(binary, targets):
    """Open the result windows only after all native inputs are fixed."""
    files = ph.snapshot()
    stats, deltas, requests, expected = Counter(), Counter(), [], []
    games = set()
    for file, j, at, f, old, new in targets:
        path = files[file]
        start, end, _ = list(pc.windows(list(pc.read(path))))[j]
        assert start == at
        with gzip.open(path, "rt", encoding="utf-8") as src:
            lines = list(islice(src, start, end + 1))
        captured = [json.loads(line)["event"] for line in lines]
        pair = [f.trials[n] for n in (old, new)]
        changed = f.messages[old] != f.messages[new]
        if changed:
            games.add(file)
        stats.update(
            changed_origins=f.origins[old] != f.origins[new],
            changed_outputs=changed,
            changed_batch_shots=f.shots if changed else 0,
            target_shots=f.shots,
            multishot=f.shots > 1,
        )
        requests.append(dict(prediction=pair, observed=lines))
        expected.append(changed)
        left, right = [list(map(json.loads, wires)) for wires in pair]
        mismatch = 0
        for k in range(f.shots):
            before, after = pn.fields(left, k), pn.fields(right, k)
            different = before != after
            mismatch += different
            stats["changed_shots"] += different
            stats["changed_shot_origins"] += (
                f.origins[old][2 * k : 2 * k + 2] != f.origins[new][2 * k : 2 * k + 2]
            )
            assert after == pn.fields(captured, k)
            deltas.update(key for key, a, b in zip(FIELDS, before, after, strict=True) if a != b)
        assert bool(mismatch) == changed
    scores = pc.invoke(binary, "--grade", requests)
    for changed, (before, after) in zip(expected, scores, strict=True):
        assert after == [True, True, True] and before == [True, not changed, not changed]
        stats.update(gained=not before[1] and after[1], lost=before[1] and not after[1])
    stats["games_with_gains"] = len(games)
    ref = json.loads(ph.OUT.read_bytes())["paired"]
    for name in ("forced", "survivor"):
        for key in ("changed_origins", "changed_outputs", "games_with_gains", "gained", "lost"):
            assert stats[key] == ref[name][key], (key, stats[key], ref[name][key])
    return stats, deltas


def pack(circles):
    return sorted(struct.pack("<ddd", *c) for c in circles)


def verify(planned, targets, supports, jobs):
    stats = Counter(shooters=len(supports), fixed_batches=len(planned))
    for axes, right in supports.values():
        stats["support_pairs"] += pn.check_word_pairs(axes, right)
    targets_by_key = {(file, j, n) for file, j, _, _, a, b in targets for n in (a, b)}
    unique = {ph.line(s): s for batch, _ in planned.values() for s, _ in batch}
    print("Native shot inputs", len(unique), file=sys.stderr, flush=True)
    rows, digest = {}, hashlib.sha256()
    with ProcessPoolExecutor(jobs, mp_context=multiprocessing.get_context("spawn")) as pool:
        for i, (wire, result) in enumerate(
            zip(unique, pool.map(exercise, unique.values()), strict=True), 1
        ):
            rows[wire] = result
            fields, queue, path = result
            digest.update(wire)
            digest.update(ph.line([fields[0], [b.hex() for b in fields[1:]], queue, path]))
            stats.update(native_shots=1, native_points=path[0], native_queued=len(queue))
            if i % 10 == 0:
                print("Finished", i, "native shots", file=sys.stderr, flush=True)
    for key, (batch, queued) in planned.items():
        holes = []
        for s, expected in batch:
            actual, made, _ = rows[ph.line(s)]
            mismatches = [k for k, a, b in zip(FIELDS, actual, expected, strict=True) if a != b]
            assert not mismatches, (key, mismatches)
            holes.extend(made)
            stats["fixed_shots"] += 1
            if key in targets_by_key:
                stats.update(
                    target_checks=1, target_with_holes=bool(s.holes), target_prior_holes=len(s.holes)
                )
        # Crater geometry and multiplicity, independent of simultaneous-shot order.
        assert pack(holes) == pack(queued), ("craters", key)
        stats["fixed_craters"] += len(holes)
    return stats, digest.hexdigest()


def posthoc(binary, files, predictions, locked, digest, jobs=2):
    assert digest == json.loads(ph.OUT.read_bytes())["forecast_digest"]
    planned, targets, supports = replay_cases(changes(files, predictions, locked))
    verdicts, deltas = grade(binary, targets)
    checks, native_hash = verify(planned, targets, supports, jobs)
    return dict(verdicts=verdicts, differences=deltas, native=checks, digest=native_hash)
