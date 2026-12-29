#!/usr/bin/env python3
"""Paired synthetic TCP deliveries with unchanged order and frozen event projections."""

import argparse
from collections import defaultdict
from contextlib import redirect_stdout
from dataclasses import dataclass
import gc
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
from struct import pack
import sys

import replay_ack_intervals as iv
import replay_confirmation_guest as guest


def samples(games):
    pool = defaultdict(list)
    for _, ws, common, order in iv.solve(games, "previous"):
        for j, w in enumerate(ws):
            b = common[order][j]
            wide = iv.bounds(w, order, "first")
            if len({s.kind for s in w.slots}) != 2:
                continue
            if b.ambiguous and len(w.stream) > len(w.slots):
                pool["mixed_repeat"].append((w, order))
            if wide.ambiguous and not b.ambiguous:
                pool["earlier_only"].append((w, order))
            if all(results[j].ambiguous for results in common.values()):
                pool["all_orders"].append((w, order))
    for label, entries in sorted(pool.items()):
        w, order = min(entries, key=lambda e: e[0].end - e[0].start)
        b = iv.bounds(w, order, "first" if label == "earlier_only" else "previous")
        assert b.ambiguous and len(b.slots) in (2, 3)
        yield label, w, order, b


def packets(w, slots, times):
    """Keep each setup, queue frame, confirmation and save byte identical."""
    plan = defaultdict(bytes)
    t0 = w.start - 1
    plan[t0] = guest.frame("NewConnection", connection_id=90) + guest.matrix.START
    plan[t0] += guest.frame("TickReply", current_tick=t0)
    for slot in w.slots:
        if slot.kind == "L":
            plan[t0] += guest.frame("LifeInfo", entity_id=slot.key, alive=True)
        plan[w.start] += guest.packet(slot, True)
    plan[w.start] += guest.EXEC
    assert w.start < min(times) <= max(times) <= w.end and tuple(sorted(times)) == times
    for slot, t in zip(slots, times, strict=True):
        plan[t] += guest.packet(slot, False)
    plan[w.end + 1] = guest.matrix.END
    return plan


def snapshot(m, life, obs):
    alive, stamp, pending_l = guest.matrix.state(m, life)
    pending_o = guest.pending(m, obs)
    return alive, stamp, pending_l, pending_o


def expected_state(slots, calls, start, t):
    alive = {s.key: 1 for s in slots if s.kind == "L"}
    stamp = {}
    deaths, holes = defaultdict(list), defaultdict(list)
    for s in slots:
        if not start <= t < s.due:
            continue
        if s.kind == "L":
            deaths[s.due].append(s.key)
        else:
            holes[s.due].append(pack("<QQd", *s.key, 0.5))
    for seen, k, key in calls:
        if k == "L" and seen <= t:
            alive[key], stamp[key] = 0, seen
    return alive, stamp, deaths, holes


@dataclass
class Result:
    steps: list
    saved: bytes
    calls: list


def trial(path, w, order, b, times, plan, expected):
    gc.collect()
    with redirect_stdout(sys.stderr):
        m, rec, life = guest.matrix.connect(path, guest.SEED[order])
        saved, counts = guest.files(m, path, rec)
    obs = m.managers[12] if path else m.registry[11][3] + 24
    taps = guest.Taps(m, path, life, obs)
    if not path:
        guest.persistent(m)
        m.invoke_sparse = m.invoke
    start_map = guest.subscriber_maps(m)[0]
    seen, steps = [], []
    for t in range(w.start - 1, w.end + 2):
        taps.order.clear()
        buf = plan.get(t, b"")
        row = m.step_wire(buf, None) if path else m.step(data=buf)
        assert row["tick"] == t and row["connected"] and row["id"] == 90
        assert row["remote"] == guest.frames(buf)
        assert row["game"] == (1 if t < w.start else 5 if t <= w.end else 6)
        assert "".join(taps.order) == order and m.rq(rec - 8) == 0
        for event in row["events"]:
            ((kind, value),) = event.items()
            if kind == "DestroyObstacle" or (kind == "LifeInfo" and not value["alive"]):
                seen.append((t, *iv.source.project(kind, value)))
        state = snapshot(m, life, obs)
        assert state == expected_state(b.slots, expected, w.start, t)
        steps.append((t, row["game"], row["events"], row["writes"], m.rq(rec + 16), state))
    assert guest.subscriber_maps(m)[0] == start_map
    assert len(saved) == len(counts) == 1 and counts[0] == len(
        gzip.decompress(saved[0]).splitlines()
    )
    assert seen == expected
    keys, wanted = set(), []
    for t, k, key in seen:
        wanted.append((t, k, key, "T" if (k, key) in keys else k))
        keys.add((k, key))
    assert taps.calls == wanted
    if not path:
        silent = [
            (t, s.kind, s.key if s.kind == "L" else None)
            for s, t in zip(b.slots, times, strict=True)
            if (t, s.kind, s.key, "T") not in wanted
        ]
        assert taps.silent == silent
    return Result(steps, saved[0], taps.calls)


def verify(games, path):
    results, summary = [], {}
    for label, w, order, b in samples(games):
        base = None
        original = packets(w, b.slots, b.hi)
        assert original == guest.packets(w, order, True)
        variants = [("base", b.hi)]
        for i, s in enumerate(b.slots):
            if b.lo[i] == b.hi[i]:
                continue
            assert len(s.times) == 1
            # Move just one frame across a single tick, then cross the guard.
            for delta, suffix in [(-1, "silent"), (1, "extra")]:
                times = list(b.hi)
                times[i] += delta
                assert delta > 0 or times[i] >= b.lo[i]
                variants.append((s.kind + "_" + suffix, tuple(times)))
        if label == "mixed_repeat":
            assert b.slots[0].times == (b.slots[0].due, b.slots[0].due + 1)
            variants.append(("drop_repeat", (b.hi[0] - 1,) + b.hi[1:]))
        assert len(variants) == len(set(k for k, _ in variants)) >= 5
        summary[label] = stats = dict(
            order=order,
            ticks_per_trial=w.end - w.start + 3,
            due=[[s.kind, s.due - w.start] for s in b.slots],
            trials={},
        )
        for tag, times in variants:
            plan = packets(w, b.slots, times)
            assert b"".join(original[t] for t in sorted(original)) == b"".join(
                plan[t] for t in sorted(plan)
            )
            assert sum(abs(x - y) for x, y in zip(times, b.hi, strict=True)) == int(tag != "base")
            expected = iv.project(b.slots, order, times)
            out = trial(path, w, order, b, times, plan, expected)
            if tag == "base":
                base = out
            raw = guest.excerpt(out.saved)
            if tag == "base" or tag.endswith("_silent"):
                assert expected == w.stream and out == base and raw == w.raw
            else:
                assert len(raw) == len(expected) == len(w.raw) + (-1 if tag == "drop_repeat" else 1)
                assert expected != w.stream and out.saved != base.saved and raw != w.raw
                if tag == "drop_repeat" or (tag == "L_extra" and order.startswith("T")):
                    assert out.steps[-1][-1][1] != base.steps[-1][-1][1]
            results.append(out)
            stats["trials"][tag] = dict(
                offsets=[t - s.due for t, s in zip(times, b.slots, strict=True)],
                rows=len(raw),
                save_sha256=sha256(out.saved).hexdigest(),
            )
    assert len(summary) == 3 and len(results) == 16
    return results, summary


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--snapshot", required=True, type=Path)
    p.add_argument("--joined", required=True, type=Path)
    p.add_argument("--player", required=True, type=Path, action="append")
    p.add_argument("--check", required=True, action="store_true")
    args = p.parse_args()
    if not __debug__ or os.environ.get("LD_PRELOAD"):
        p.error("run with assertions and unset LD_PRELOAD")
    assert set(guest.player_elf_machines(args.player).values()) == {62}
    games = iv.source.load(args.snapshot, args.joined)
    ref, data = verify(games, None)
    expected = Path(__file__).resolve().parents[1] / "fixtures/replay_ack_pair.json"
    assert data == json.loads(expected.read_bytes())
    print(
        "reference passed",
        len(ref),
        "trials",
        sum(len(r.steps) for r in ref),
        "ticks",
        file=sys.stderr,
    )
    for i, path in enumerate(args.player):
        assert verify(games, path) == (ref, data)
        print("player", i + 1, "passed", file=sys.stderr)
    print(json.dumps(data, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
