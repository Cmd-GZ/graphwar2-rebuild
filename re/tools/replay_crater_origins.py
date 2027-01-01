"""Which predicted craters still differ after a single receiver decode?

The input rank comes from the opening and the archived prediction. Keep
the whole-game posterior schedule separate. Never select a firing slot by
arrival order. Only anonymous row indices and bit differences are reported.
"""

import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
import io
import json
import os
from pathlib import Path

from ballistic_residuals import check
import replay_hole_routes as hr
from replay_hole_routes import br, hc, pc, ph, qt
import replay_joint_schedule as joint
from replay_schedule_codec import validate
from replay_confirmation_order import Slot


def load(args):
    files = hc.snapshot(args.snapshot)
    reference = json.loads(br.OUT.read_bytes())
    baseline = json.loads(joint.OUT.read_bytes())
    log, joined = qt.audit(files, args.json, args.queues)
    check(
        log == json.loads(qt.OUT.read_bytes()) and joined == args.joined.read_bytes(),
        "axis queue mismatch",
    )
    raw, votes = hr.reference_inputs(args, files, reference)
    rows, byfile = {}, defaultdict(list)
    for i, (name, b, origin, end, details) in enumerate(
        map(json.loads, joined.splitlines())
    ):
        key = name, b
        check(key not in rows, "duplicate window")
        rows[key] = i, origin, end, details
        byfile[name].append(key)
    check(list(rows) == list(votes) == list(raw), "vote alignment")
    data = args.schedules.read_bytes()
    check(
        sha256(data).hexdigest() == baseline["schedule_sha256"], "room schedule digest"
    )
    entries = list(map(json.loads, data.splitlines()))
    schedules = {tuple(k): tab for k, tab in entries}
    check(len(schedules) == len(entries), "duplicate schedule")
    check(
        joint.inventory(files, schedules, votes) == baseline["unscored"],
        "unscored slots",
    )
    return files, rows, byfile, schedules, votes, raw


def open_jobs(files, byfile, raw, binary):
    # Match every observed shooter to its initial position before querying the predictor.
    jobs, turns, expected = [], {}, {}
    for p in files:
        if p.name not in byfile:
            continue
        events = list(pc.read(p))
        windows = list(pc.windows(events))
        pos, mode = {}, None
        for _, kind, v in events[: windows[0][0]]:
            if kind == "PosInfo":
                pos[v["entity_id"]] = {f: v[f] for f in ("pos_x", "pos_y", "radius")}
            elif kind == "EntityRemoved":
                pos.pop(v["entity_id"], None)
            elif kind == "FunctionModeInfo":
                mode = v["function_mode"]
        ids = sorted(pos)
        expected[p.name] = [(i, hc.xy(pos[s])) for i, s in enumerate(ids, 1)]
        announced = {
            i: r["turn"]["shots"] for i, r in pc.project(events) if "turn" in r
        }
        jobs.append(
            {
                "open": [
                    pc.compact({"PosInfo": dict(pos[t], entity_id=k + 1)})
                    for k, t in enumerate(ids)
                ]
            }
        )
        for key in byfile[p.name]:
            a, b, z = windows[key[1]]
            shots = [v for _, k, v in events[a : b + 1] if k == "FunctionPoints"]
            owners = [v["owner_id"] for v in shots]
            check(
                announced.get(a)
                == [
                    [v["owner_id"], v["function"]]
                    for _, k, v in events[a : b + 1]
                    if k == "FunctionInfo"
                ]
                and [sid for sid, _ in announced[a]] == owners == raw[key]["owners"],
                "shot order or raw function mismatch",
            )
            assert all(
                (hc.word(shot["start_x"]), hc.word(shot["start_y"]))
                == hc.xy(pos[shot["owner_id"]])
                for shot in shots
            )
            cut = not any(k == "GameStateInfo" for _, k, v in events[b + 1 : z])
            assert not cut or z == len(events)
            check(
                mode in {"NormalFunction", "DiffEqFunction"},
                f"unsupported mode: {mode}",
            )
            turns[key] = mode, tuple(ids.index(owner) for owner in owners), cut
    assert list(turns) == list(raw)
    profiles = pc.invoke(binary, "--predict", jobs)
    check(list(expected) == list(byfile), "opening order")
    for wanted, profile in zip(expected.values(), profiles, strict=True):
        check(
            [(sid, tuple(axis[0] for axis in axes)) for sid, axes in profile] == wanted
            and all(type(sid) is int for sid, _ in profile),
            "opening id or axis mismatch",
        )
    openings = {
        name: ph.Opening(profile)
        for name, profile in zip(byfile, profiles, strict=True)
    }
    assert (
        len(openings) == 282 and sum(len(op.rank) for op in openings.values()) == 2745
    )
    return openings, turns


def decode(items, binary):
    # Serialize and decode raw axis bits as both queued and immediate notifications.
    replies = pc.invoke(
        binary, "--frames", [{"O": [*point, tick]} for point, tick in items]
    )
    out, seen = [], {}
    for (point, tick), pair in zip(items, replies, strict=True):
        bits = []
        for queued, (wire, decoded) in zip((True, False), pair, strict=True):
            check(
                type(wire) is list
                and all(type(b) is int and 0 <= b < 256 for b in wire),
                "not a byte sequence",
            )
            payload = bytes(wire)
            check(
                int.from_bytes(payload[:2], "big") == len(payload) - 2, "frame length"
            )
            source = json.loads(
                payload[2:],
                object_pairs_hook=qt.unique_object,
                parse_int=lambda t: -0.0 if t == "-0" else int(t),
            )
            slot = Slot("O", tuple(point), tick, ())
            validate(source, slot, point, queued)
            kind = "QueueDestroyObstacle" if queued else "DestroyObstacle"
            target = hc.xy(decoded[kind])
            validate(decoded, slot, target, queued)
            bits.append(target)
        check(bits[0] == bits[1], "queued and immediate decoding differ")
        check(seen.setdefault(tuple(point), bits[0]) == bits[0], "unstable receiver")
        out.append(bits[0])
    return out


def summary_vote(rows, byfile, schedules, votes):
    digest = sha256()
    whole, counts = {}, Counter()
    for n, keys in byfile.items():
        valid = joint.survivors([votes[key][0] for key in keys])
        whole[n] = valid
        counts["openings"] += len(valid)
        for key in keys:
            entry = schedules[key]
            sample, different = joint.select(entry, votes[key][0], valid, rows[key][-1])
            digest.update(ph.line([key, valid, sample]))
            counts["scored_pairs"] += len(entry) * len(br.ROUTES)
            counts["different_centers"] += different
    ref = json.loads((hc.FIX / "replay_joint_schedule.json").read_bytes())
    assert digest.hexdigest() == ref["selection_sha256"]
    assert all(v == ref["counts"][k] for k, v in counts.items())
    print("joint", dict(counts), "selection", digest.hexdigest())
    return whole


def delta(before, after):
    """Unsigned IEEE 754 bit patterns subtracted as integers, in input order."""
    return tuple(b - a for a, b in zip(before, after, strict=True))


def fmt(d):
    return ",".join(f"{a:+d}" for a in d)


def query_geometry(files, rows, byfile, raw, bins):
    openings, turns = open_jobs(files, byfile, raw, bins / "prefire")
    jobs = [
        (d[4], origin + d[1])
        for _, origin, _, ds in rows.values()
        for d in ds
        if d[0][0] == "hole"
    ]
    assert len(jobs) == 349
    check(
        sha256(b"".join(ph.line(op.raw) for op in openings.values())).hexdigest()
        == "537faf9a033b6b58bbbfb1acb4210ca01616b30e199f9a3336da6c0b9b920a6e",
        "opening candidates changed",
    )
    decoded = decode(jobs, bins / "hole_notices")
    check(
        sha256(
            b"".join(ph.line(x) for x in zip(jobs, decoded, strict=True))
        ).hexdigest()
        == "a8170f884e7c5da8da452a192d01cd9e40ac83cac9633d4b1ced537206f1713b",
        "receiver receipts changed",
    )
    return openings, turns, decoded


def visible_scores(routes, grid, holes):
    """For each opening, retain the full ordered vector, including misses."""
    target = [d[5] for d in holes]
    result = []
    for alternatives, votes in zip(routes, grid, strict=True):
        (_, base), *_ = alternatives
        for (_, points), vote in zip(alternatives, votes, strict=True):
            check(points == base, "math route changed a crater")
            if vote:
                check(
                    [pt[3] for pt in points] == target,
                    "winning vote disagrees with received centers",
                )
        result.append(
            tuple(row[3] == truth for row, truth in zip(base, target, strict=True))
        )
    return result


def selection_history(keys, rows, schedules, votes):
    """Compare the adaptive archived choice with freezing its first index."""
    initial = votes[keys[0]][1]
    choices = set()
    eligible = set(range(len(votes[keys[0]][0])))
    previous = []
    conflict = None
    for key in keys:
        grid, forced, _ = votes[key]
        choices.add(forced)
        i, _, _, parts = rows[key]
        holes = [d for d in parts if d[0][0] == "hole"]
        scores = visible_scores(schedules[key], grid, holes)
        if not holes or not holes[-1][2]:
            check(
                not holes or (len(holes) == 1 and not holes[0][2]), "mixed truncation"
            )
            continue
        check(all(h[2] for h in holes), "missing notification")
        possible = {j for j, s in enumerate(scores) if s == scores[forced]}
        eligible &= possible
        if not eligible and conflict is None:
            # A two-window witness suffices in this corpus. A higher-order
            # contradiction would need a different explanation.
            before, old = next((j, m) for j, m in previous if m.isdisjoint(possible))
            conflict = (before, i, sorted(old), sorted(possible))
        previous.append((i, possible))
    return initial, len(choices), conflict


def check_history(byfile, rows, schedules, votes):
    usage, counts = Counter(), Counter()
    witnesses = []
    gain, all_missed, other = [], [], []
    for keys in byfile.values():
        initial, n, conflict = selection_history(keys, rows, schedules, votes)
        usage[n] += 1
        if conflict:
            witnesses.append(conflict)
        for key in keys:
            grid, forced, _ = votes[key]
            counts.update(first=int(grid[initial][0]), forced=int(grid[forced][0]))
            i, _, _, parts = rows[key]
            holes = [p for p in parts if p[0][0] == "hole"]
            if not holes or not holes[-1][2]:
                continue
            dst = [h[5] for h in holes]

            def received(j):
                return [p[3] for p in schedules[key][j][0][1]]

            old = received(initial)
            current = received(forced)
            counts["first_last"] += old[-1] == dst[-1]
            counts["first_all"] += old == dst
            if current != dst:
                all_missed.append(i)
            elif not grid[forced][0]:
                other.append(i)
            whole_change = int(current == dst) - int(old == dst)
            last_change = int(current[-1] == dst[-1]) - int(old[-1] == dst[-1])
            check(
                whole_change == last_change and whole_change >= 0,
                "different first-index contrast",
            )
            if whole_change:
                gain.append(i)
    print(
        "Used per game",
        dict(usage),
        "first choice vs forced",
        dict(counts),
        "gains",
        gain,
    )
    print("No fixed opening reproduces these point verdicts", witnesses)
    check(usage == {1: 270, 2: 12}, "adaptive choice count")
    check(
        counts == dict(first=1032, forced=1054, first_last=276, first_all=275), counts
    )
    check(gain == [986, 1000, 1011, *range(1066, 1075)], gain)
    check(
        all_missed == [80, 178, 227, 941, 972, 1042, 1064] and other == [30, 1041],
        (all_missed, other),
    )
    check(witnesses == [(972, 986, [1, 3], [0, 2]), (1064, 1066, [0], [1])], witnesses)


def identify_origin(op, axis, dst, whole, seen, o, pair):
    # Distinguish observed choices of this shooter from choices elsewhere.
    groups = defaultdict(set)
    for k in op.rank:
        groups[o(k)].add(pair(k))
    assert all(len(g) == 1 for g in groups.values())
    compatible = {o(k) for k in op.rank if pair(k)[1] == dst}
    axis_origins = {o(k) for k in op.rank if pair(k)[0] == axis}
    whole_origins = {o(k) for k, r in whole}
    assert len(compatible) == 1 and compatible == whole_origins
    (selected,) = compatible
    assert selected != seen
    return selected, len(groups), axis_origins


def score_window(summaries, points, holes, all_misses, i):
    """The last slot is the last blocking shot, not the latest arrival."""
    check(len(points) == len(holes), "partial visible window")
    for kind in points[-1]:
        count = summaries[kind]
        complete = all(d[kind] for d in points)
        count["last"] += points[-1][kind]
        count["all"] += complete
        count["full"] += complete and all(len(h[2]) == 1 for h in holes)
        if not points[-1][kind]:
            all_misses[kind].append(i)


def project(rows, byfile, schedules, votes, openings, turns, axis_decode, fixed):
    summaries, residual, earlier = defaultdict(Counter), [], []
    cut_stats, change, used = Counter(), Counter(), set()
    all_misses = defaultdict(list)
    forced_fails = []
    for name, keys in byfile.items():
        op = openings[name]
        whole = fixed[name]
        prior_shots = Counter()
        earlier_holes = Counter()
        nprev = 0
        for key in keys:
            i, origin, end, ds = rows[key]
            mode, shooters, cut = turns[key]
            grid, forced, shots = votes[key]
            assert shots == len(shooters) and len(grid) == len(op.rank)
            table = schedules[key]
            holes = [h for h in ds if h[0][0] == "hole"]
            points = []
            for p, ((_, slot), due, times, start, axis, dst) in enumerate(holes):
                axis, dst = tuple(axis), tuple(dst)
                decoded = next(axis_decode)
                if not times:
                    assert cut and end < due and len(holes) == 1
                    cut_stats["unseen"] += 1
                    continue
                assert not cut and due == times[0]
                shooter = shooters[slot]
                a = 2 * shooter
                seen = tuple(v[0] for v in op.axes[a : a + 2])

                def o(k):
                    return op.positions[k][a : a + 2]

                def pair(k, r=0):
                    s, t, pt, recv = table[k][r][1][p]
                    assert (s, t) == (slot, due)
                    return tuple(pt), tuple(recv)

                room, recv = pair(*whole[0])
                assert recv == dst
                assert all(pair(k, r) == pair(k) for k in op.rank for r in range(4))
                decisions = dict(
                    raw=axis,
                    decode=decoded,
                    control=pair(op.control)[1],
                    weighted=pair(op.weighted)[1],
                    forced=pair(forced)[1],
                    fixed=recv,
                )
                score = {k: v == dst for k, v in decisions.items()}
                for label, correct in score.items():
                    summaries[label]["point"] += correct
                points.append(score)
                if score["raw"]:
                    assert decoded == axis
                if score["decode"]:
                    assert room == axis
                    continue
                used.add(name)
                assert not score["raw"] and room != axis
                selected, starts, axis_origins = identify_origin(
                    op, axis, dst, whole, seen, o, pair
                )
                same_shooter = prior_shots[shooter]
                copies = [t - due for t in times]
                data = dict(
                    row=i,
                    first_row=rows[keys[0]][0],
                    batch=key[1],
                    mode="N" if mode == "NormalFunction" else "D",
                    shots=shots,
                    slot=slot,
                    holes=len(holes),
                    life=len(ds) - len(holes),
                    due="/".join(str(h[1]) for h in holes),
                    copies="/".join(map(str, copies)),
                    lead=start - due,
                    cut=int(cut),
                    prior_holes=nprev,
                    prior_shots=same_shooter,
                    prior_blocked=earlier_holes[shooter],
                    trials=len(op.rank),
                    joint=len(whole) // 4,
                    starts=starts,
                    delta_start=fmt(delta(seen, selected)),
                    axis_starts="|".join(
                        fmt(delta(seen, x)) for x in sorted(axis_origins)
                    )
                    or "-",
                    delta_room=fmt(delta(axis, room)),
                    delta_receiver=fmt(delta(room, dst)),
                    delta_axis_receiver=fmt(delta(axis, decoded)),
                    CWF="".join(
                        str(int(score[k])) for k in ("control", "weighted", "forced")
                    ),
                    forced_content=int(grid[forced][0]),
                )
                assert len(whole) % 4 == 0
                assert len(whole) == 4 * len({k for k, r in whole})
                assert all(tuple(row) in ((True,) * 4, (False,) * 4) for row in grid)
                if p == len(holes) - 1:
                    residual.append(data)
                else:
                    earlier.append(data)
            if points:
                score_window(summaries, points, holes, all_misses, i)
                if not grid[forced][0]:
                    forced_fails.append(i)
                change[points[-1]["decode"], points[-1]["forced"]] += 1
                cut_stats["visible"] += 1
            prior_shots.update(shooters)
            earlier_holes.update(shooters[h[0][1]] for h in holes)
            nprev += len(holes)
    assert next(axis_decode, None) is None
    report_scores(
        summaries,
        cut_stats,
        change,
        all_misses,
        forced_fails,
        residual,
        earlier,
        len(used),
    )
    return residual, earlier


def report_scores(
    summaries, cut_stats, change, all_misses, forced_fails, residual, earlier, used
):
    print("cut/visible", dict(cut_stats), "residual files", used)
    for k, v in summaries.items():
        print(k, dict(v))
    print("changes decode=>forced", dict(change))
    print(
        "last forced misses",
        all_misses["forced"],
        "content misses in visible",
        forced_fails,
    )
    assert cut_stats == {"visible": 294, "unseen": 7}
    expected = {
        "raw": (237, 207, 194, 97),
        "decode": (312, 267, 264, 133),
        "control": (319, 272, 271, 138),
        "weighted": (323, 276, 275, 139),
        "forced": (335, 288, 287, 143),
        "fixed": (342, 294, 294, 148),
    }
    assert {
        k: tuple(s[f] for f in ("point", "last", "all", "full"))
        for k, s in summaries.items()
    } == expected
    assert change == {
        (True, True): 266,
        (False, True): 22,
        (False, False): 5,
        (True, False): 1,
    }
    assert all_misses["forced"] == [178, 227, 941, 972, 1042, 1064]
    assert [r["row"] for r in earlier] == [60, 80, 198]
    assert len(residual) == 27 and len({r["first_row"] for r in residual}) == 14
    assert all(r["CWF"][-1] == str(r["forced_content"]) for r in residual + earlier)
    assert all(not r["prior_shots"] for r in residual if r["CWF"] == "000")
    assert Counter(r["CWF"] for r in residual) == {
        "111": 5,
        "011": 5,
        "001": 12,
        "000": 5,
    }
    for field in ("mode", "shots", "holes", "starts", "CWF", "delta_start"):
        print(field, dict(Counter(r[field] for r in residual)))
    print("other residual", [r["row"] for r in earlier])
    print(
        "by branch",
        {
            label: [r["row"] for r in residual if r["CWF"] == label]
            for label in ("111", "011", "001", "000")
        },
    )
    print(
        "counts",
        dict(
            files=len({r["first_row"] for r in residual}),
            mixed=sum(bool(r["life"]) for r in residual),
            not_last_shot=sum(r["slot"] + 1 != r["shots"] for r in residual),
            room_only=sum(r["delta_receiver"] == "+0,+0" for r in residual),
            decoded_shift=sum(r["delta_axis_receiver"] != "+0,+0" for r in residual),
            same_tick_repeat=sum(r["copies"] == "0/0" for r in residual),
            later_repeat=sum(r["copies"] not in ("0", "0/0") for r in residual),
            lead=sum(r["lead"] for r in residual),
            cut=sum(r["cut"] for r in residual),
        ),
    )


def evaluate(files, rows, byfile, schedules, votes, raw, bins):
    openings, turns, decoded = query_geometry(files, rows, byfile, raw, bins)
    fixed = summary_vote(rows, byfile, schedules, votes)
    check_history(byfile, rows, schedules, votes)
    controls(rows, schedules, votes, openings, turns)
    return project(
        rows, byfile, schedules, votes, openings, turns, iter(decoded), fixed
    )


def controls(rows, schedules, votes, openings, turns):
    keys = list(rows)

    def opening(i):
        return openings[keys[i][0]]

    def same_except(i, a, b, component):
        assert {
            k
            for k, (u, v) in enumerate(
                zip(opening(i).positions[a], opening(i).positions[b], strict=True)
            )
            if u != v
        } == {component}
        return opening(i).positions[b][component] - opening(i).positions[a][component]

    def detail(i):
        return [h for h in rows[keys[i]][-1] if h[0][0] == "hole"][-1]

    def pred(i, n):
        s, t, point, recv = schedules[keys[i]][n][0][1][-1]
        assert [s, t] == [detail(i)[0][1], detail(i)[1]]
        return tuple(point), tuple(recv)

    def good(i, n):
        return pred(i, n)[1] == tuple(detail(i)[5])

    def verdict(i, n):
        return votes[keys[i]][0][n][0]

    # Only the shooter's x changes. The higher-support start loses.
    op = opening(941)
    assert keys[941][1] == 0 and len(turns[keys[941]][1]) == 1
    x = 2 * turns[keys[941]][1][0]
    assert len(op.rank) == 2 and same_except(941, 0, 1, x) == 1
    assert op.weighted == op.control == votes[keys[941]][1] == 0
    v, options, _ = op.axes[x]
    assert [(w - v, n) for w, n in options] == [(0, 2), (1, 1)]
    assert detail(941)[1:4] == [220, [220], 220]
    assert good(941, 1) and not good(941, 0)
    assert verdict(941, 1) and not verdict(941, 0)
    assert pred(941, 0)[0] == tuple(detail(941)[4])
    assert delta(pred(941, 0)[0], pred(941, 1)[0]) == (-8, -800)
    assert delta(pred(941, 0)[1], pred(941, 1)[1]) == (-8, -801)
    print(
        "PASS 941: only shooter x +1; support 2:1, relative tick 220, received delta -8,-801"
    )

    # A different first emission can make the previous two closed windows
    # indistinguishable. Check full prior schedule equality, not just holes.
    assert len({keys[i][0] for i in (1040, 1041, 1042)}) == 1
    assert [keys[i][1] for i in (1040, 1041, 1042)] == [0, 1, 2]
    x = 2 * turns[keys[1042]][1][0]
    assert x == 2 * turns[keys[1041]][1][0]
    op = opening(1042)
    assert len(op.rank) == 256 and (op.control, op.weighted, votes[keys[1042]][1]) == (
        25,
        17,
        17,
    )
    a, b = 17, 25
    assert same_except(1042, a, b, x) == 1 and good(1042, b) and not good(1042, a)
    assert (
        verdict(1040, a)
        and verdict(1040, b)
        and not verdict(1041, a)
        and not verdict(1041, b)
    )
    assert all(schedules[keys[i]][a] == schedules[keys[i]][b] for i in (1040, 1041))
    assert delta(detail(1042)[4], detail(1042)[5]) == (1, -1)
    assert delta(detail(1042)[5], pred(1042, 17)[1]) == (-5, -1)
    prior = [k for k in range(256) if verdict(1040, k) and verdict(1041, k)]
    assert len(prior) == 128
    pairs = []
    for i in (1040, 1041):
        _, _, end, parts = rows[keys[i]]
        check(
            all(
                times and due == times[0] and times[-1] <= end
                for _, due, times, *_ in parts
            ),
            "unobserved history in control",
        )
    for r in range(len(br.ROUTES)):
        prev = {
            k for k in range(256) if all(votes[keys[i]][0][k][r] for i in (1040, 1041))
        }
        check(prev == set(prior), "route changes prefix")
        for k in prev:
            check(
                votes[keys[1042]][0][k][r] != votes[keys[1042]][0][k ^ 8][r],
                "missing fork",
            )
    for k in prior:
        other = k ^ 8
        assert other in prior
        if k > other:
            continue
        assert same_except(1042, k, other, x) == 1
        assert all(
            schedules[keys[i]][k] == schedules[keys[i]][other] for i in (1040, 1041)
        )
        assert good(1041, k) and good(1041, other)
        assert pred(1042, k) == pred(1042, 17) and pred(1042, other) == pred(1042, 25)
        assert not verdict(1042, k) and verdict(1042, other)
        pairs.append((k, other))
    assert pairs[0] == (64, 72) and len(pairs) == 64
    print(
        "PASS 1042: 64 prior-matching pairs fork, first pair 64/72. Control and weighted 25/17 both miss 1041 content."
    )

    # Remove just the earlier disambiguating vote. This tests the archived
    # host-content intersection, not a rerun of the explosion-only selector.
    assert list(keys[i][1] for i in (1064, 1065, 1066)) == [0, 1, 2]
    assert len({keys[i][0] for i in (1064, 1065, 1066)}) == 1
    assert len(opening(1064).rank) == 2
    assert [tuple(verdict(i, k) for k in (0, 1)) for i in (1064, 1065, 1066)] == [
        (False, True),
        (True, True),
        (False, True),
    ]
    assert [votes[keys[i]][1] for i in (1064, 1065, 1066)] == [0, 1, 1]
    assert detail(1064)[1:4] == [104, [104], 105]
    assert good(1066, 1) and not good(1066, 0)
    assert opening(1066).weighted == 0
    print(
        "PASS 1066: host prefix {1}, omit 1064 => {0,1}. Weighted loses, forced wins."
    )
    # The latest first notice is not necessarily the last firing slot.
    for i, a, b in ((1068, 158, 134), (1071, 111, 99)):
        holes = [h for h in rows[keys[i]][-1] if h[0][0] == "hole"]
        assert [(h[0][1], h[1], h[2][0]) for h in holes] == [(0, a, a), (1, b, b)]
        assert holes[0][4] == holes[0][5] and holes[1][4] != holes[1][5]
    print(
        "PASS 1068/1071: replacing last blocker by latest hole would hide two raw misses."
    )


def tabulate(rows):
    buf = io.StringIO()
    table = csv.DictWriter(
        buf, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n"
    )
    table.writeheader()
    table.writerows(rows)
    return buf.getvalue().encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--details", action="store_true", help="Print the anonymous rows"
    )
    for key in ("snapshot", "bins", "variants", "schedules", "joined"):
        parser.add_argument("--" + key, type=Path, required=True)
    for key in ("json", "queues"):
        parser.add_argument(
            "--" + key,
            type=Path,
            required=True,
            nargs=3,
            metavar=("FIRE", "BATCH", "CONV"),
        )
    args = parser.parse_args()
    if (
        not __debug__
        or os.environ.get("LD_PRELOAD")
        or os.environ.get("GW2_SETTLE_ORDER", "sample") != "sample"
    ):
        parser.error("requires assertions, sample order and no LD_PRELOAD")
    binaries = [args.bins / name for name in ("prefire", "hole_notices")]
    inputs = [
        *binaries,
        *args.json,
        *args.queues,
        args.variants,
        args.schedules,
        args.joined,
    ]

    def stamps():
        return [sha256(p.read_bytes()).hexdigest() for p in inputs]

    before = stamps()
    datasets = load(args)
    residual, earlier = evaluate(*datasets, args.bins)
    check(
        hc.snapshot(args.snapshot) == datasets[0] and before == stamps(),
        "changed input",
    )
    for label, records, digest in (
        (
            "last",
            residual,
            "e44f8d06908946f094b9500b80689f100caec30bcc16ce161a03e87b5d9f8a1f",
        ),
        (
            "earlier",
            earlier,
            "fee30a8c62fc70b26a5a3fe41dfbb309f106e1160788d0f4efcf9c8cd17b6c5d",
        ),
    ):
        content = tabulate(records)
        check(sha256(content).hexdigest() == digest, label + " anonymous rows changed")
        if args.details:
            print(content.decode(), end="")
        print("PASS", label, len(records), digest)


if __name__ == "__main__":
    main()
