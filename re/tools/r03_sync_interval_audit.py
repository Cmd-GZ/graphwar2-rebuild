#!/usr/bin/env python3
"""Verify §878 two-clock-sync write-interval non-identifiability and direct hooks (R03).

Demonstrates:
1. Exact paired counterexamples (and full catch-up equivalence family) where distinct
   client `TickRequest` write intervals (e.g. 373.916666 ms vs 142.444444 ms, or even
   a single write) yield bit-identical deferred room drains (`641 ms` apart) and
   bit-identical 7-event recordings (`ticks = [1, 8, 8, 50, 61, 61, 77]`, 200-byte gzip
   SHA-256 `6aede06ae5151effbc356167972d491cc39d230aae6c5fe16b1bf5cfbfdd31eb`).
2. Direct write-vs-drain observation (`WriteDrainObserver`): recording every client
   socket write `(step, logical_tick, write_ns)` alongside deferred room drains cleanly
   distinguishes competing schedules in new live runs, while explicitly refusing to
   infer a unique write interval from drain-only logs (guarding against misattributing
   §715's unlogged historical first scheduling).
3. Optional cross-check against native Linux `libgraphwarrust.so` and rebuilt players
   via `replay_tick_drains.run`.

Zero bare `assert`s; fully active under `python -O -B`.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys


TICK = 16_666_666
FIRST = 62 * TICK + 1
GAP = 641_000_000
SLOTS = 36
ASK_LEN = 20
TICKS_PER_REQUEST = 60
SAVED_SHA256 = "6aede06ae5151effbc356167972d491cc39d230aae6c5fe16b1bf5cfbfdd31eb"

# Exact five cases from §878 (sync_step, cut_bytes, payload_step, end_step).
CASES = (
    (14, 187, 84, 100),
    (60, 187, 84, 100),
    (14, 187, 83, 99),
    (14, 75, 82, 100),
    (60, 75, 82, 100),
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pump_schedule():
    pumps = [i * TICK + 1 for i in range(2, 14)]
    pumps.extend(FIRST + i * GAP // SLOTS for i in range(SLOTS + 1))
    return pumps


def simulate_catchup(sync_step, cut, payload_step, end_step):
    """Exact 60 Hz GraphwarTickHandler model matching §878's synthetic catch-up."""
    require(cut in (75, 187), f"unsupported cut {cut}")
    require(14 <= sync_step <= 62, f"sync_step {sync_step} outside catch-up window 14..62")
    require(63 <= payload_step < end_step <= 100, "invalid payload/end step range")

    step = 1
    logical = 1
    # Recorded ticks: Connecting@1, Setup@8, RoomName@8, WaitingForFunctions@50, fn1, fn2, EndingGame.
    stamps = [1]
    writes = []
    drains = []
    buffered = 0

    for now in pump_schedule():
        target_step = now // TICK
        frame_writes = []
        while step < target_step:
            step += 1
            logical = (logical + 1) & 0xFFFFFFFF
            emitted = (logical % TICKS_PER_REQUEST) == 0
            if step == 8:
                stamps.extend([logical, logical])
            elif step == sync_step:
                logical = 50
                stamps.append(logical)
            elif step == payload_step:
                if cut == 187:
                    logical = 61
                    stamps.extend([logical, logical])
                else:
                    stamps.append(logical)
            elif cut == 75 and step == 91:
                logical = 61
                stamps.append(logical)
            elif step == end_step:
                stamps.append(logical)
            if emitted:
                frame_writes.append((step, logical, now - FIRST))
        if frame_writes:
            require(len(set(frame_writes)) == 1, f"unexpected multi-write in pump: {frame_writes}")
            writes.append(frame_writes[0])
            buffered += ASK_LEN
        if now in (FIRST, FIRST + GAP):
            drains.append((now - FIRST, buffered))
            buffered = 0

    require(step == 100, f"expected final step 100, got {step}")
    require(len(stamps) == 7, f"expected 7 recorded events, got {len(stamps)}")
    write_interval_ns = (
        writes[1][2] - writes[0][2] if len(writes) == 2 else None
    )
    return {
        "case": [sync_step, cut, payload_step, end_step],
        "writes": [list(w) for w in writes],
        "write_interval_ns": write_interval_ns,
        "drains": [list(d) for d in drains],
        "drain_interval_ns": drains[1][0] - drains[0][0] if len(drains) == 2 else None,
        "stamps": stamps,
    }


def equivalence_family(target_stamps=(1, 8, 8, 50, 61, 61, 77), target_drains=((0, 20), (GAP, 20))):
    """Enumerate all (sync_step, payload_step, end_step) with cut=187 matching drains & stamps."""
    family = []
    for sync_step in range(14, 63):
        for payload_step in range(63, 85):
            end_step = payload_step + 16
            if end_step > 100:
                continue
            res = simulate_catchup(sync_step, 187, payload_step, end_step)
            if tuple(res["stamps"]) == target_stamps and tuple(tuple(d) for d in res["drains"]) == target_drains:
                family.append(res)
    return family


class WriteDrainObserver:
    """Distinguish direct write-hook observations from drain-only observations."""

    @staticmethod
    def assess(drains, stamps, direct_writes=None):
        """Return identifiability verdict; never infer write interval from drains alone."""
        require(len(drains) >= 1, "at least one room drain required")
        drain_dt = (
            drains[1][0] - drains[0][0]
            if len(drains) >= 2 and drains[0][1] == ASK_LEN and drains[1][1] == ASK_LEN
            else None
        )
        if direct_writes is None:
            # Drain-only mode (matches §715 historical failure: [frame 30, 2117ms] & [frame 66, 2758ms]).
            family = equivalence_family(tuple(stamps), tuple((int(t), int(n)) for t, n in drains))
            distinct_intervals = sorted({r["write_interval_ns"] for r in family if r["write_interval_ns"] is not None})
            return {
                "mode": "drain_only",
                "identifiable": False,
                "drain_interval_ns": drain_dt,
                "observed_write_interval_ns": None,
                "competing_write_intervals_ns": distinct_intervals,
                "competing_schedule_count": len(family),
            }
        require(isinstance(direct_writes, list), "direct_writes must be a list")
        if len(direct_writes) == 2:
            dt = direct_writes[1][2] - direct_writes[0][2]
            require(dt >= 0, "non-monotonic direct write timestamps")
        else:
            dt = None
        return {
            "mode": "direct_write_and_drain",
            "identifiable": True,
            "drain_interval_ns": drain_dt,
            "observed_write_interval_ns": dt,
            "write_count": len(direct_writes),
            "writes": direct_writes,
        }


def verify_model():
    results = [simulate_catchup(*c) for c in CASES]
    a, b, c, d, e = results
    # Paired counterexample 1: identical drains & identical stamps, completely different write intervals.
    require(a["drains"] == b["drains"] == [[0, 20], [GAP, 20]], "pair A/B drains must match")
    require(a["stamps"] == b["stamps"] == [1, 8, 8, 50, 61, 61, 77], "pair A/B stamps must match")
    require(a["write_interval_ns"] == 373_916_666, f"unexpected A write interval: {a}")
    require(b["write_interval_ns"] == 142_444_444, f"unexpected B write interval: {b}")
    require(a["write_interval_ns"] != b["write_interval_ns"], "A/B must differ in write interval")
    # Paired counterexample 2: identical stamps with only ONE write (second drain empty).
    require(c["stamps"] == a["stamps"] and c["drains"] == [[0, 20], [GAP, 0]], "case C mismatch")
    require(len(c["writes"]) == 1 and c["write_interval_ns"] is None, "case C must have 1 write")
    # Paired counterexample 3: 75-byte cut distinguishes sync_step via first function tick (118 vs 72).
    require(d["drains"] == e["drains"] == [[0, 20], [GAP, 20]], "pair D/E drains must match")
    require(d["stamps"] == [1, 8, 8, 50, 118, 61, 70], f"case D stamps: {d['stamps']}")
    require(e["stamps"] == [1, 8, 8, 50, 72, 61, 70], f"case E stamps: {e['stamps']}")

    # Equivalence family and WriteDrainObserver checks.
    family = equivalence_family()
    intervals = sorted({r["write_interval_ns"] for r in family})
    require(len(family) >= 2 and len(intervals) >= 2, "expected multiple competing schedules")
    require(373_916_666 in intervals and 142_444_444 in intervals, "canonical intervals missing")

    obs_drain_only = WriteDrainObserver.assess(a["drains"], a["stamps"], direct_writes=None)
    require(obs_drain_only["identifiable"] is False, "drain-only must be non-identifiable")
    require(obs_drain_only["observed_write_interval_ns"] is None, "drain-only must not infer dt_write")

    obs_a = WriteDrainObserver.assess(a["drains"], a["stamps"], direct_writes=a["writes"])
    obs_b = WriteDrainObserver.assess(b["drains"], b["stamps"], direct_writes=b["writes"])
    require(obs_a["identifiable"] and obs_b["identifiable"], "direct hook must identify both")
    require(
        obs_a["observed_write_interval_ns"] == 373_916_666
        and obs_b["observed_write_interval_ns"] == 142_444_444,
        "direct hook failed to separate A and B",
    )
    return {
        "cases": results,
        "equivalence_family_size": len(family),
        "distinct_write_intervals_ns": intervals,
        "drain_only_assessment": obs_drain_only,
        "direct_hook_a": obs_a,
        "direct_hook_b": obs_b,
    }


def cross_check_native(ref_dir, players):
    """Run replay_tick_drains against native Linux reference and players, comparing to model."""
    tools_dir = str(Path(__file__).resolve().parent)
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import linux_oracle
    import replay_tick_drains as rtd
    from replay_tick_stream import room, stream

    ref = Path(ref_dir)
    linux_oracle.REF_DIR = ref
    linux_oracle.emu.SO = str(ref / "game/libgraphwarrust.so")
    data = stream(room(None))
    checked = []
    for path in [None, *players]:
        label = "original" if path is None else path.name
        case_rows = []
        for case in CASES:
            model = simulate_catchup(*case)
            blob, drains, sent, _, stamps = rtd.run(path, data, *case)
            require([list(w) for w in sent] == model["writes"], f"{label} {case}: writes mismatch")
            require(
                [[t, len(b)] for t, b in drains] == model["drains"],
                f"{label} {case}: drains mismatch",
            )
            require(stamps == model["stamps"], f"{label} {case}: stamps mismatch")
            digest = sha256(blob).hexdigest()
            if case[1] == 187:
                require(len(blob) == 200 and digest == SAVED_SHA256, f"{label} {case}: gzip mismatch")
            case_rows.append({"case": list(case), "gzip_bytes": len(blob), "gzip_sha256": digest})
        checked.append({"library": label, "cases": case_rows})
    return checked


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ref", type=Path, help="path to read-only .reference directory")
    ap.add_argument("--player", type=Path, action="append", default=[])
    args = ap.parse_args(argv)
    report = {"model": verify_model()}
    if args.ref:
        report["native_crosscheck"] = cross_check_native(args.ref, args.player)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
