"""Post hoc C-13 checks. Re-run shots whose batch verdict changed in two
original images. Each shot is isolated with the initial obstacles and the
craters predicted by its own model. No original output goes back to prediction.
"""
import gc
import itertools
import json
import math
import struct

from recording_corpus import DEN, bits
from recording_endpoint_oracle import Oracle, exercise


def fields(events, index):
    """Recorded text, start, clipped endpoint and explosion, in shot order."""
    info = [e["FunctionInfo"] for e in events if "FunctionInfo" in e][index]
    points = [e["FunctionPoints"] for e in events if "FunctionPoints" in e][index]
    hit = [e["EffectInfo"] for e in events
           if e.get("EffectInfo", {}).get("effect_type") == "ExplosionEffect"][index]
    assert info["owner_id"] == points["owner_id"]
    return (info["corrected_function"], bits(points["start_x"]), bits(points["start_y"]),
            bits(points["end_x"]), bits(hit["pos_x"]), bits(hit["pos_y"]))


def generated(axis, vertical):
    """Recover test words from coordinates alone. Verify every supporting pair."""
    received, candidates, _ = axis
    v, = struct.unpack("<d", struct.pack("<Q", received))
    center = round(((v+14)/28 if vertical else (abs(v)-1)/23) * DEN)
    counts = dict(candidates)
    words = {}
    for k in range(max(0, center-128), min(DEN, center+129)):
        t = k / DEN
        value = (t+t)*14-14 if vertical else math.copysign(t*23+1, v)
        b = int.from_bytes(bits(value), "little")
        if b in counts:
            words[k << 11] = b
    assert all(list(words.values()).count(b) == n for b, n in counts.items())
    return words


def check_word_pairs(axes, right):
    x, y = [generated(axis, vertical) for vertical, axis in enumerate(axes)]
    for a, b in itertools.product(x, y):
        gc.collect()
        result = Oracle().place("support", int(right), [(a, b)])
        assert not result["gave_up"]
        ((tag, _, xb, yb, rb),) = result["events"]
        assert (tag, xb, yb, rb) == (26, x[a], y[b], 0x3fe0000000000000)
    return len(x) * len(y)


def challenge(key, request, verdicts, opening, turn, prior):
    file, i, owners, _, _ = key
    setup, profile = opening
    variants = [[json.loads(w) for w in wires] for wires in request["prediction"]]
    observed = [json.loads(line)["event"] for line in request["observed"]]
    # These are single-shooter changes even in the affected multi-shot batches.
    (j,) = [j for j in range(len(owners)) if fields(variants[0], j) != fields(variants[1], j)]
    sid, text = turn["shots"][j]
    assert sid == owners[j]
    axes = dict(profile)[sid]
    obstacles, team, mode = [], None, None
    for wire in setup:
        ((kind, v),) = json.loads(wire).items()
        if kind == "FunctionModeInfo":
            mode = v["function_mode"]
        elif kind == "TeamInfo" and v["entity_id"] == sid:
            team = v["team"]
        elif kind == "ClearObstacles":
            obstacles.clear()
        elif kind == "AddObstacle":
            obstacles.append((v["pos_x"], v["pos_y"], v["radius"]))
    assert team in ("Team1", "Team2") and mode in ("NormalFunction", "DiffEqFunction")
    coordinates = [struct.unpack("<dd", struct.pack("<QQ", *pair))
                   for pair in zip(axes[0][2], axes[1][2])]
    assert all((x > 0) == (team == "Team2") for x, _ in coordinates)
    expected = [fields(v, j) for v in variants]
    assert [f == fields(observed, j) for f in expected] == [v[1] for v in verdicts]
    holes = [[], []]
    for batch in prior:
        for targets, wires in zip(holes, batch):
            for wire in wires:
                hit = json.loads(wire).get("QueueDestroyObstacle")
                if hit:
                    targets.append((hit["pos_x"], hit["pos_y"], hit["radius"]))
    return (file, i, sid, text, axes, team, mode, coordinates, obstacles, holes, expected)


def run(case):
    file, i, _, text, _, _, mode, coordinates, obstacles, holes, expected = case
    points = []
    for (x, y), prior, want in zip(coordinates, holes, expected):
        gc.collect()
        row = exercise("prefire", x, text, y=y, ode=mode == "DiffEqFunction",
                       obstacles=obstacles, holes=prior)
        messages = [json.loads(line)["event"] for line in row["plain"].splitlines()[-3:]]
        actual = fields(messages, 0)
        assert actual == want, (file, i, [k for k, (a, b) in enumerate(zip(actual, want)) if a != b])
        points.append(row["path"][0])
    return file, i, points


def check_cases(cases, jobs):
    from concurrent.futures import ProcessPoolExecutor
    import multiprocessing
    words = {}
    for file, _, sid, _, axes, team, *_ in cases:
        if (file, sid) not in words:
            words[file, sid] = check_word_pairs(axes, team == "Team2")
    with ProcessPoolExecutor(max_workers=jobs, mp_context=multiprocessing.get_context("spawn")) as pool:
        for file, i, lengths in pool.map(run, cases):
            print(f"{file}/{i}: {lengths} sampled points", flush=True)
    print(len(words), "shooters,", sum(words.values()), "word pairs,", 2*len(cases), "native shots")
