#!/usr/bin/env python3
"""Compare zero-point controls from Linux 2.0.60 with frozen replay signatures.

Only in isolated room controls, optionally clear one sample length at return.
A missing points event alone never classifies a historical shot as empty.
"""

import argparse
from collections import Counter, defaultdict
from contextlib import redirect_stderr
import gc
import gzip
from io import StringIO
import json
import zlib

from unicorn.x86_const import UC_X86_REG_RSP

import client_function_oracle as cf
from linux_oracle import LinuxOracle, _require as check
from replay_corpus_pair import select
from replay_function_oracle import Client, OUT, projections
import replay_profile_chain as chain
from replay_reader_oracle import SNAPSHOT, require_snapshot
from room_cycle_oracle import Room, words
from shooter_immunity_oracle import OwnerTrace


def stages(rows):
    """Keep absent stages visible even on incomplete or synthetic turns."""
    seq = defaultdict(str)
    turn = -1
    for kind, event in rows:
        if kind == "TurnCountInfo":
            turn = event["turn_count"]
        if kind not in chain.STAGES:
            continue
        if kind == "FunctionInfo" and event["corrected_function"] is None:
            continue
        stage = chain.STAGES[kind]
        key = turn, event["soldier_id" if stage == "F" else "owner_id"]
        seq[key] += stage
    return seq


def room(ode, case):
    both = case in ("first", "second")
    forced = {"empty": 1, "first": 1, "second": 2}.get(case)
    g = Room(False, ode, False, 4.0, 0, omit_pos=case == "missing", both=both, seed=77)
    trace = OwnerTrace(g, {71: (-4.0, 0.0, 0.4), 74: (4.0, 4.0, 0.4)})
    sampled = []

    def after(uc, _):
        slot = uc.reg_read(UC_X86_REG_RSP) + 0xC0
        sampled.append(g.rq(slot))
        check(0 < sampled[-1] <= g.rq(slot - 16), "sampler return")
        if len(sampled) == forced:
            g.wq(slot, 0)

    g.trace(0x3C30C7, after)
    # The driver sends explicit sync acknowledgements if the room is waiting.
    if both:
        for cid, pid in ((11, 70), (12, 73)):
            g.client_request(cid, 34, g.string("0") + words(pid))
            g.client_request(cid, 32, words(pid))
        g.finish_cycle(12)
    else:
        g.turn_cycle(False, "x/" if case == "one" else "0")
    trace.finish()
    rows = [next(iter(e.items())) for s in g.steps for e in s["stream"]]
    groups = stages(rows)
    check(len(groups) == 1 + both, "shot count")
    seq = {sid: s for (_, sid), s in groups.items()}
    check(sorted(seq) == ([71, 74] if both else [71]), "room owners")
    states = [v["game_state"] for k, v in rows if k == "GameStateInfo"]
    check((chain.SYNC in states) == (case != "missing"), "sync phase")
    check(
        any(s["after"]["sync"] for s in g.steps) == (case != "missing"), "sync waiters"
    )
    blasts = sum(
        k == "EffectInfo" and v["effect_type"] == "ExplosionEffect" for k, v in rows
    )
    check(blasts == list(seq.values()).count("FIPA"), "end explosions")
    check(sum(k == "FunctionsCalculated" for k, _ in rows) == (case in ("one", "full")))
    shots = next((s["after"]["shots"] for s in g.steps if s["after"]["shots"]), [])
    check(len(g.configs) == 1)
    if case == "missing":
        check(
            not sampled
            and not trace.paths
            and not shots
            and seq == {71: "FI" if ode else "F"}
        )
        return
    check(sampled == ([1] if case == "one" else [3094] * len(seq)), "original lengths")
    lengths = sampled.copy()
    if forced:
        lengths[forced - 1] = 0
    check([p["length"] for p in trace.paths] == lengths, "length at shooter comparison")
    check(
        [s[1:3] for s in shots if s[0] == "path"]
        == [[p["owner"], p["length"]] for p in trace.paths]
    )
    check(sorted(p["owner"] for p in trace.paths) == sorted(seq))
    for path in trace.paths:
        owner, n = path["owner"], path["length"]
        got = [c for c in path["comparisons"] if c[1] == owner]
        site, successor = ("0x3c4452", "0x3c4640") if n else ("0x3c3e81", "0x3c3e30")
        check(got == [[site, owner, successor]], "shooter exemption")
        check(seq[owner] == ("FIPA" if n else "FIA"), "control sequence")


def receiver_controls():
    """The Linux receiving client can publish FIA without an empty server shot."""
    for side, inverted in ((1, -1.1), (2, -0.9)):
        client = cf.Functions(None)
        for end, n in ((-1.0, 1), (inverted, 0), (None, None)):
            packets = [
                cf.team(side),
                cf.frame("FunctionFire", soldier_id=cf.SID),
                cf.info("0", "0"),
            ]
            if end is not None:
                packets.append(cf.points(end=end))
            packets.append(cf.active(10))
            got = client.run("clip", packets, [])
            check(got["stores"] == ([] if n is None else [[cf.SID, n]]))
            (record,) = got["records"]
            pts = record["points"]
            check(record["id"] == cf.SID and record["active"] == 10)
            check((pts is None) if n is None else (pts is not None and pts[0] == n))
            seq = stages([next(iter(e.items())) for e in got["events"]])
            check(seq == {(-1, cf.SID): "FIPA" if n else "FIA"})
    print(
        "Both client directions: equal endpoints store 1. Inverted endpoints store 0. Omitted endpoints store None. The last two emit FIA."
    )


def dropped_event(rows, pool):
    # The same FIA subsequence can arise by losing P, even for a non-empty path.
    i = next(i for i, (k, _) in enumerate(rows) if k == "FunctionPoints")
    changed = rows[:i] + rows[i + 1 :]
    check("FIA" in stages(changed).values(), "loss control")
    try:
        chain.inspect(changed, pool)
    except AssertionError as exc:
        check(str(exc) == "repeated or out-of-order shot stage")
    else:
        raise AssertionError("missing points record accepted as a complete chain")


def projected(client, file, rows, fixture, stats):
    """Compare the re-read client vectors with the recorded fixture, by event index."""
    items = projections(SNAPSHOT / file)
    sizes = []
    for expected, (team, mode, info, point, owner, end) in zip(
        fixture, items, strict=True
    ):
        data, ctrl = client.sample(team[1], mode[1], info[1], point[1], owner, end)
        n, remainder = divmod(len(data), 16)
        check(
            not remainder
            and expected
            == [team[0], mode[0], info[0], point[0], n, zlib.crc32(data), ctrl],
            "projection",
        )
        kind, payload = rows[point[0]]
        check(kind == "FunctionPoints" and payload["owner_id"] == owner)
        corrected = rows[info[0]][1]["corrected_function"]
        check(corrected is not None and rows[info[0]][1]["owner_id"] == owner)
        if corrected == "":
            stats["blank", n] += 1
        check(n >= 1, "empty receiver projection")
        check((payload["start_x"] == payload["end_x"]) == (n == 1), "endpoint equality")

        if n == 1:
            following = next(
                (
                    k
                    for k, v in rows[point[0] + 1 :]
                    if k == "TurnCountInfo"
                    or (k == "FunctionActive" and v["owner_id"] == owner)
                ),
                None,
            )
            check(following == "FunctionActive", "singleton activation")
            stats[rows[mode[0]][1]["function_mode"]] += 1
        sizes.append(n)
    check(len(sizes) == sum(k == "FunctionPoints" for k, _ in rows))
    stats["files"] += int(bool(sizes))
    stats["single_files"] += int(1 in sizes)
    return sizes


def corpus():
    with redirect_stderr(StringIO()):
        require_snapshot(SNAPSHOT)
    fixture = OUT.read_text().splitlines()
    ref = {r["replay"]: r["paths"] for r in map(json.loads, fixture)}
    check(len(fixture) == len(ref) == 401)
    vm = LinuxOracle()
    pool = {
        vm.rd(vm.rq(p), vm.rq(p + 8)).decode() for p in range(0x959CD8, 0x959D78, 16)
    }
    check(len(pool) == 10)
    client = Client()
    checked = False
    totals, stats, signatures = Counter(), Counter(), Counter()
    sizes = []
    for row, blob in select(True):
        rows = []
        for line in gzip.decompress(blob).splitlines():
            (item,) = json.loads(line)["event"].items()
            rows.append(item)
        check(len(rows) == row["count"], "row count")
        signatures.update(stages(rows).values())
        result = chain.inspect(rows, pool)
        totals.update(result)
        if not checked and not result["incomplete"] and result["active_turns"]:
            dropped_event(rows, pool)
            checked = True
        name = row["replay"]
        sizes.extend(projected(client, name, rows, ref.pop(name), stats))
    check(not ref and checked)
    check(signatures == {"FIPA": 1290, "FIP": 1, "F": 11}, "frozen signatures")
    check(
        [
            totals[k]
            for k in (
                "files",
                "events",
                "removed_once",
                "removed_twice",
                "eof_fire",
                "eof_drafts",
                "disconnected",
                "eof_sync",
            )
        ]
        == [401, 103183, 4, 3, 2, 1, 1, 1]
    )
    check(
        stats
        == {
            "files": 283,
            "single_files": 28,
            "NormalFunction": 43,
            "DiffEqFunction": 14,
            ("blank", 3451): 1,
            ("blank", 3788): 1,
        }
    )
    check(
        (len(sizes), min(sizes), max(sizes), sum(sizes), sizes.count(1))
        == (1291, 1, 20001, 8069269, 57)
    )
    print(
        "401 files, 103183 rows. FIPA 1290, FIP 1 (EOF at sync), F 11 (7 removals, 3 EOF, 1 disconnect)."
    )
    print(
        "283 files with 1291 point events. Linux projections: 8069269 points, range 1..20001."
    )
    print(
        "28 files with 57 activated singletons (43 Normal, 14 DiffEq). Two blank corrections: 3451 and 3788 points."
    )
    print(
        "No FIA in the frozen data. Dropping P also produces FIA, so absence alone is inconclusive."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        parser.error("original probes require Python assertions")
    corpus()
    receiver_controls()
    for ode in (False, True):
        for case in ("missing", "one", "full", "empty", "first", "second"):
            room(ode, case)
            gc.collect()
    print(
        "12 Linux room controls, 6 forced empty paths. Empty: FIA. Missing position: F or FI. Non-empty: FIPA."
    )
    print(
        "F fire, I corrected info, P points, A active. Natural reachability remains unknown."
    )


if __name__ == "__main__":
    main()
