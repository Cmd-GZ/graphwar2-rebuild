#!/usr/bin/env python3
"""Measure adjacent replay state notices in file order, never network latency.

Each complete synchronization window contributes one sample, even when multiple
soldiers fire. Keep equal ticks and exclude direct executions and a truncated
tail from all quantiles. These checks target the frozen corpus only.
"""

import argparse
from collections import Counter, defaultdict
from pathlib import Path

from removal_replays import ROOT, attrib, read

SNAPSHOT = ROOT.parent / ".reference/replays/gw2-replays-snapshot/replays"
WAIT, CALC, SYNC, EXEC = (
    "WaitingForFunctions",
    "CalculatingResults",
    "SynchronizingResults",
    "ExecutingResults",
)
SEQ, SIM = "SequentialTurns", "SimultaneousTurns"
MODES = {
    "TurnModeInfo": "turn_mode",
    "FunctionModeInfo": "function_mode",
    "TimeModeInfo": "time_mode",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def stats(samples):
    """Count, range and nearest-rank percentiles, ordered by increasing rank."""
    v = sorted(samples)
    n = len(v)
    require(n > 0, "empty sample")
    percentiles = [v[(p * n - 1) // 100] for p in (50, 90, 95)]
    return n, v[0], *percentiles, v[-1]


def groups_for(modes, timer, counts):
    turn = modes["TurnModeInfo"]
    func = modes["FunctionModeInfo"]
    clock = modes["TimeModeInfo"]
    require(turn in (SEQ, SIM) and func in ("NormalFunction", "DiffEqFunction"), "mode")
    require(timer is not None, "missing deadline")
    infinite = clock == "TimerInf"
    # Event 49 from the recorder has a coarser label than mode event 48.
    require(
        timer["time_mode"] == ("TimerInf" if infinite else "Timer1m"), "timer label"
    )
    require((timer["end_of_turn_tick"] == 0) == infinite, "deadline value")
    counts["mode_deadline_mismatch"] += timer["time_mode"] != clock
    counts["deadline " + clock] += 1
    return "all", turn, func, clock, turn + (" infinite" if infinite else " finite")


def scan(rows, groups, counts):
    counts["files"] += 1
    counts["rows"] += len(rows)
    back = sum(a[0] > b[0] for a, b in zip(rows, rows[1:]))
    counts["backward_edges"] += back
    counts["backward_files"] += bool(back)
    modes, samples = {}, []
    state = calc = sync = timer = None
    turn = -1
    calcs = syncs = 0
    points, active, keys = [], [], ()
    for i, (tick, kind, data) in enumerate(rows):
        if calc is not None:
            require(rows[i - 1][0] <= tick, "tick reversal inside calculation")
        if kind in MODES:
            require(calc is None, "mode changed during calculation")
            modes[kind] = data[MODES[kind]]
        elif kind == "TurnCountInfo":
            require(calc is None and data["turn_count"] == turn + 1, "turn boundary")
            turn += 1
            timer = None
        elif kind == "EndOfTurnInfo":
            require(calc is None, "deadline changed during calculation")
            timer = data
        elif kind == "FunctionPoints":
            require(state == CALC, "points outside calculation")
            points.append(data["owner_id"])
        elif kind == "FunctionActive":
            require(state == SYNC, "activation outside synchronization")
            active.append((tick, data["owner_id"], data["active_tick"]))
        elif kind == "FunctionsCalculated":
            raise ValueError("acknowledgement is now present")
        if kind != "GameStateInfo":
            continue
        old, state = state, data["game_state"]
        if state == CALC:
            require(
                old == WAIT and turn == calcs and len(modes) == 3, "calculation start"
            )
            keys = groups_for(modes, timer, counts)
            calcs += 1
            calc, points, active = i, [], []
        elif state == SYNC:
            require(old == CALC, "synchronization without calculation")
            require(
                points and len(set(points)) == len(points),
                "missing or duplicate points",
            )
            sync = i
            syncs += 1
        elif state == EXEC and old == CALC:
            require(
                i == calc + 1 and rows[calc][0] == tick, "unexpected direct execution"
            )
            counts["direct"] += 1
            calc = None
        elif state == EXEC:
            require(old == SYNC, "execution without synchronization")
            require([a[1] for a in active] == points, "activation order")
            scheduled = active[0][2]
            require(all(a[2] == scheduled for a in active), "activation ticks disagree")
            require(scheduled >= 60, "activation tick may wrap")
            delta = tick - rows[sync][0]
            for key in keys:
                groups[key].append(delta)
            if not back:
                groups["monotone files"].append(delta)
            samples.append(delta)
            counts["points"] += len(points)
            counts["calc_sync_same"] += rows[calc][0] == rows[sync][0]
            counts["sync_exec_same"] += delta == 0
            counts["first_active_exec_same"] += active[0][0] == tick
            counts["six_ticks"] += delta == 6
            # See docs/14-turn.md. The two timestamps use different clocks.
            counts["exec_before_A_minus_60"] += tick < scheduled - 60
            calc = sync = None
        else:
            require(calc is None, "unpaired synchronization or calculation")
            require(not calcs or state not in ("Connecting", "Setup"), "second game")
    if calc is not None:
        require(
            state == SYNC and sync == len(rows) - 1 and len(points) == 1,
            "unexpected cutoff",
        )
        counts["eof_sync"] += 1
    counts["calc"] += calcs
    counts["calc_files"] += bool(calcs)
    counts["sync"] += syncs
    counts["sync_files"] += bool(syncs)
    if samples:
        groups["one P50 per file"].append(stats(samples)[2])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--snapshot", type=Path, default=SNAPSHOT)
    path = parser.parse_args().snapshot
    attrib.require_snapshot(path)
    groups, counts = defaultdict(list), Counter()
    for f in sorted(path.iterdir()):
        if f.name.isdecimal():
            scan(list(read(f)), groups, counts)
    print(dict(sorted(counts.items())))
    observed = {k: stats(v) for k, v in groups.items()}
    print("Window ticks: count, min, p50, p90, p95, max")
    for k in sorted(observed):
        print(k, observed[k])
    require(
        dict(counts)
        == {
            "mode_deadline_mismatch": 201,
            "deadline TimerInf": 773,
            "deadline Timer1m": 115,
            "deadline Timer2m": 183,
            "deadline Timer3m": 9,
            "deadline Timer30s": 9,
            "files": 401,
            "rows": 103183,
            "backward_edges": 8,
            "backward_files": 7,
            "calc": 1089,
            "calc_files": 287,
            "direct": 8,
            "sync": 1081,
            "sync_files": 283,
            "eof_sync": 1,
            "points": 1290,
            "six_ticks": 472,
            "calc_sync_same": 947,
            "sync_exec_same": 0,
            "first_active_exec_same": 1061,
            "exec_before_A_minus_60": 159,
        },
        "record totals changed",
    )
    require(
        observed
        == {
            "all": (1080, 1, 6, 43, 53, 131),
            "monotone files": (1060, 1, 6, 42, 52, 131),
            "one P50 per file": (282, 2, 7, 46, 54, 88),
            "SequentialTurns": (946, 1, 6, 40, 50, 85),
            "SimultaneousTurns": (134, 2, 32, 58, 71, 131),
            "SequentialTurns infinite": (729, 1, 6, 7, 7, 60),
            "SequentialTurns finite": (217, 19, 37, 58, 64, 85),
            "SimultaneousTurns infinite": (43, 2, 25, 34, 63, 86),
            "SimultaneousTurns finite": (91, 4, 37, 61, 71, 131),
            "DiffEqFunction": (515, 1, 6, 37, 44, 68),
            "NormalFunction": (565, 2, 6, 49, 58, 131),
            "Timer1m": (111, 19, 40, 60, 69, 85),
            "Timer2m": (180, 4, 36, 55, 60, 73),
            "Timer30s": (9, 35, 61, 131, 131, 131),
            "Timer3m": (8, 19, 26, 57, 57, 57),
            "TimerInf": (772, 1, 6, 7, 12, 86),
        },
        "tick distributions changed",
    )


if __name__ == "__main__":
    main()
