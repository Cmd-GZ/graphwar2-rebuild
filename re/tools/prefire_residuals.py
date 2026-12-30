#!/usr/bin/env python3
"""Read-only post-hoc diagnostic of unchanged multi-origin windows of §286."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import combinations, groupby, product
from pathlib import Path
import argparse
import gzip
import hashlib
import json
import math
import os
import sys

import prefire_corpus as pc
import prefire_history as ph

OUT = ph.OUT.with_name("prefire_residuals.json")


def freeze(binary):
    assert not os.getenv("LD_PRELOAD")
    assert os.getenv("GW2_SETTLE_ORDER", "sample").strip() == "sample"
    snapshot = ph.snapshot()
    expected = json.loads(ph.OUT.read_bytes())
    with ThreadPoolExecutor(2) as pool:
        games, blind = ph.predict(snapshot, binary, binary, pool)
        print("Trial predictions complete", dict(blind), file=sys.stderr, flush=True)
        locked, checks, digest = ph.lock(snapshot, games, binary, pool)
    assert digest == expected["forecast_digest"]
    assert dict(blind) == expected["blind"] and dict(checks) == expected["controls"]
    print("Locked", digest, file=sys.stderr, flush=True)
    return locked, digest


def relevant(row):
    _, _, _, f, decision = row
    return decision.possible > 1 and decision.possible == len(set(f.origins))


@dataclass(frozen=True)
class Window:
    game: str
    j: int
    f: ph.Forecast
    d: ph.Choice
    shots: tuple
    raw: tuple
    setup: tuple
    target: bool


def completed(rows, requests, spans):
    """Match completed calculations by start, allowing only an unfinished suffix."""
    assert len(requests) == len(rows) + 1 and "open" in requests[0][1]
    assert len(spans) <= len(rows) <= len(spans) + 1
    for j, ((_, n, at, f, _), (request_at, request)) in enumerate(
        zip(rows, requests[1:], strict=True)
    ):
        assert n == j and request_at == at
        shots = request["turn"]["shots"]
        assert len(shots) == f.shots
        if j < len(spans):
            start, end, _ = spans[j]
            assert at == start < end
            yield j, start, end, tuple(shots)


def windows(locked, *, all_games=False):
    for path, group in groupby(locked, lambda row: row[0]):
        rows = list(group)
        if not all_games and not any(map(relevant, rows)):
            continue
        history = list(pc.read(path))
        requests = list(pc.project(history))
        with gzip.open(path, "rt", encoding="utf-8") as src:
            raw = list(src)
        spans = list(pc.windows(history))
        for j, start, end, shots in completed(rows, requests, spans):
            _, _, _, f, choice = row = rows[j]
            if not f.shots:
                continue
            yield Window(
                path.name,
                j,
                f,
                choice,
                shots,
                tuple(raw[start : end + 1]),
                tuple(requests[0][1]["open"]),
                relevant(row),
            )


def score(binary, cases):
    jobs = []
    for w in cases:
        trials = w.f.trials
        assert trials
        for n in range(0, len(trials), 2):
            jobs.append(
                dict(
                    prediction=(trials[n], trials[min(n + 1, len(trials) - 1)]),
                    observed=w.raw,
                )
            )
    verdicts = iter(pc.grade(binary, jobs))
    compatible = {}
    for w in cases:
        scoring = []
        for n in range(0, len(w.f.trials), 2):
            pair = next(verdicts)
            if n + 1 == len(w.f.trials):
                assert pair[0] == pair[1]
            scoring.extend(pair)
        scores = scoring[: len(w.f.trials)]
        assert all(kind and content == order for kind, content, order in scores)
        compatible[w.game, w.j] = frozenset(
            i for i, (_, hit, _) in enumerate(scores) if hit
        )
    assert next(verdicts, None) is None
    return compatible


# Match replaydiff::Policy::default() and retain original scalar tokens.
SEEN = frozenset(
    "TurnInfo EndOfTurnInfo TurnCountInfo GameStateInfo FunctionInfo FunctionPoints "
    "FunctionActive EffectInfo LifeQueuedDeath QueueDestroyObstacle DestroyObstacle".split()
)
EFFECTS = frozenset("ExplosionEffect DeathEffect SparkEffect AshEffect".split())
HIDDEN = frozenset("LifeQueuedDeath QueueDestroyObstacle".split())
IGNORE = frozenset(
    "tick active_tick start_tick end_of_turn_tick current_tick effect_id".split()
)
DEC = json.JSONDecoder()


def fields(raw):
    assert raw[0] == "{" and raw[-1] == "}"
    at = 1
    while at < len(raw) - 1:
        key, sep = DEC.raw_decode(raw, at)
        assert raw[sep] == ":"
        _, end = DEC.raw_decode(raw, sep + 1)
        yield key, raw[sep + 1 : end]
        assert raw[end] in ",}"
        at = end + 1


def project(wires, recorded):
    out, last = [], None
    for wire in wires:
        if recorded:
            envelope = dict(fields(wire.strip()))
            event = envelope["event"]
        else:
            event = wire
        ((kind, body),) = fields(event)
        parts = tuple(fields(body))
        if recorded:
            # compare_batch folds adjacent retained events only within one tick.
            key = int(envelope["tick"]), kind, body
            if kind not in SEEN or key == last:
                continue
            if (
                kind == "EffectInfo"
                and json.loads(dict(parts)["effect_type"]) not in EFFECTS
            ):
                continue
            last = key
        elif kind in HIDDEN:
            continue
        if kind == "EffectInfo":
            kind += "/" + json.loads(dict(parts)["effect_type"])
        out.append((kind, tuple((k, None if k in IGNORE else v) for k, v in parts)))
    return out


def check_owners(wires, recorded, shots):
    """Only attribute an explosion after confirming the observed shot order."""
    actual = []
    for wire in wires:
        event = json.loads(wire)
        if recorded:
            event = event["event"]
        for key in ("FunctionPoints", "FunctionActive"):
            if key in event:
                actual.append((key, event[key]["owner_id"]))
        if event.get("EffectInfo", {}).get("effect_type") == "ExplosionEffect":
            actual.append(("ExplosionEffect", None))
    expected = [("FunctionPoints", sid) for sid, _ in shots]
    for sid, _ in shots:
        expected.extend([("FunctionActive", sid), ("ExplosionEffect", None)])
    assert actual == expected


def differences(w, n):
    ours = project(w.f.trials[n], False)
    theirs = project(w.raw, True)
    diffs = []
    occurrences = Counter()
    for (kind, predicted), (other, recorded) in zip(ours, theirs, strict=True):
        assert kind == other
        for (key, a), (field, b) in zip(predicted, recorded, strict=True):
            assert key == field
            if a != b:
                diffs.append((kind + "." + key, occurrences[kind], a, b))
        occurrences[kind] += 1
    return diffs


def profile(w):
    # Only opening data for the shooters announced in the prefix are needed.
    axes = dict(w.f.opening.raw)
    result = []
    for i, (sid, _) in enumerate(w.shots):
        for j, (received, options, choices) in enumerate(axes[sid]):
            if len(options) == 1:
                continue
            (alt,) = [word for word, _ in options if word != received]
            counts = dict(options)
            assert choices[0] == received
            result.append((2 * i + j, received, alt, counts[received], counts[alt]))
    return result


def by_origin(w, indices):
    return {w.f.origins[n] for n in indices}


def mode(w):
    return [
        obj["FunctionModeInfo"]["function_mode"]
        for obj in map(json.loads, w.setup)
        if "FunctionModeInfo" in obj
    ][-1]


def branches(w, wins):
    good = wins[w.game, w.j]
    return good, good.intersection(w.d.pool)


def pixel(a, b):
    return int(a * 1000 / 50 + 500), int(b * 1000 / 50 + 300)


def geometry(point):
    x, y = point
    probes = []
    for i in range(0, 32, 2):
        angle = i * math.pi * 0.0625
        dx, dy = math.cos(angle), math.sin(angle)
        for r in (0.25, 0.5, 1.0):
            probes.append(pixel(x + r * dx, y + r * dy))
    return tuple(probes), (int(x + x), int(y + y)), pixel(x, y)


def layout(rows):
    """Hold terrain fixed. Check whether the §11-levelgen predicates could split a profile."""
    stats = Counter()
    for _, batch in groupby(rows, lambda w: w.game):
        w = next(batch)
        radii = {}
        for event in map(json.loads, w.setup):
            if "PosInfo" in event:
                p = event["PosInfo"]
                radii[p["entity_id"]] = p["radius"]
            if "EntityRemoved" in event:
                radii.pop(event["EntityRemoved"]["entity_id"], None)
        assert set(radii) == set(w.f.opening.offset) and set(radii.values()) == {0.5}
        candidates = []
        stats.update(games=1, branches=len(w.f.opening.positions))
        for _, axes in w.f.opening.raw:
            pts = list(
                product(*[[ph.value(word) for word, _ in opts] for _, opts, _ in axes])
            )
            candidates.append(pts)
            if len(pts) == 1:
                continue
            radials, cells, centers = zip(*map(geometry, pts))
            stats.update(
                ambiguous_entities=1,
                placements=len(pts),
                probes=48 * len(pts),
                radial_splits=len(set(radials)) > 1,
                cell_splits=len(set(cells)) > 1,
                center_splits=len(set(centers)) > 1,
            )
        for a, b in combinations(candidates, 2):
            if len(a) == len(b) == 1:
                continue
            flags = set()
            for (x, y), (u, v) in product(a, b):
                dx, dy = x - u, y - v
                flags.add(math.sqrt(dx * dx + dy * dy) < 3.0)
            stats.update(
                pairs=1, pair_splits=len(flags) > 1, always_rejected=flags == {True}
            )
    return stats


def scope(rows, wins):
    c = Counter()
    for w in rows:
        f, d = w.f, w.d
        good, poolgood = branches(w, wins)
        num, num_pool = len(by_origin(w, good)), len(by_origin(w, poolgood))
        assert num == num_pool
        assert (
            f.messages[d.forced]
            == f.messages[d.survivor]
            == f.messages[f.opening.weighted]
        )
        assert (
            f.origins[d.forced]
            == f.origins[d.survivor]
            == f.origins[f.opening.weighted]
        )
        variant = len(set(f.messages)) > 1
        assert variant == (len(set(f.impacts)) > 1)
        assert by_origin(w, d.pool) == set(f.origins)
        assert not num or ((num == d.possible) != variant)
        c.update(
            batches=1,
            shots=f.shots,
            multishot=f.shots > 1,
            first=w.j == 0,
            branches=len(f.trials),
            pool_rows=len(d.pool),
            shot_origins=d.possible,
            variants=variant,
            full_pool=len(d.pool) == len(f.trials),
            forced_outside=d.forced not in d.pool,
            compatible_branches=len(good),
            compatible_pool=len(poolgood),
            compatible_origins=num,
            no_solution=num == 0,
            one_origin=num == 1,
            several_origins=num > 1,
            one_opening=len(good) == 1,
            several_openings=len(good) > 1,
            one_pool_entry=len(poolgood) == 1,
            several_pool_entries=len(poolgood) > 1,
            control=f.opening.control in good,
            forced=d.forced in good,
        )
    c["games"] = len({w.game for w in rows})
    return c


def consistency(errs, contexts, wins):
    stats = Counter()
    games = {w.game for w in errs}
    hist = Counter()
    for game, rows in groupby(contexts, lambda w: w.game):
        if game not in games:
            continue
        rows = list(rows)
        problems = [w for w in errs if w.game == game]
        assert problems
        common = frozenset.intersection(*(wins[game, w.j] for w in rows))
        valid = [w for w in rows if wins[game, w.j]]
        feasible = (
            frozenset.intersection(*(wins[game, w.j] for w in valid)) if valid else None
        )
        hist[len(common)] += 1
        if len(problems) > 1:
            shooters = {w.shots[differences(w, w.d.forced)[0][1]][0] for w in problems}
            stats.update(
                repeated_game_shooters=len(shooters),
                repeated_game_solutions=len(common),
            )
        stats.update(
            games=1,
            batches=len(rows),
            misses=len(problems),
            hit_all=bool(common),
            no_common=len(common) == 0,
            contradictions=feasible == frozenset(),
            no_local_solution=len(valid) < len(rows),
            multiple_misses=len(problems) > 1,
            hits_on_other_batches=sum(w.d.forced in wins[game, w.j] for w in rows),
            solutions=len(common),
        )
    return dict(counts=stats, openings_per_game=hist)


def deltas(errs):
    first, all_fields, ulps, shotsets = Counter(), Counter(), Counter(), Counter()
    for w in errs:
        changes = differences(w, w.d.forced)
        first[changes[0][0]] += 1
        shotsets[len({index for _, index, *_ in changes})] += 1
        for key, _, a, b in changes:
            all_fields[key] += 1
            if key.endswith((".pos_x", ".pos_y", ".end_x")):
                v, u = float(a), float(b)
                assert pc.as_u64(v) != pc.as_u64(u)
                bits_a, bits_b = pc.as_u64(v), pc.as_u64(u)
                assert (bits_a >> 63) == (bits_b >> 63)
                ulps[abs(bits_a - bits_b)] += 1
    return dict(
        first=first,
        all_fields=all_fields,
        different_shots_per_batch=shotsets,
        ulps=ulps,
    )


def recorded_values(wires, observed=False):
    data = [json.loads(wire) for wire in wires]
    if observed:
        data = [entry["event"] for entry in data]
    ((x, y),) = [
        (body["pos_x"], body["pos_y"])
        for entry in data
        if (body := entry.get("EffectInfo", {})).get("effect_type") == "ExplosionEffect"
    ]
    (last,) = [e["FunctionPoints"]["end_x"] for e in data if "FunctionPoints" in e]
    return tuple(pc.as_u64(v) for v in (x, y, last))


def math_fixture(unsolved):
    """Only link §65's original isolated sampler to an already diagnosed no-match."""
    (w,) = unsolved
    assert mode(w) == "DiffEqFunction" and len(w.shots) == 1
    fixture = json.loads((pc.ROOT / "fixtures/recording_math.json").read_bytes())
    (case,) = [
        c
        for c in fixture["original_probes"]
        if (c["file"], c["batch"]) == (w.game, w.j)
    ]
    observed = recorded_values(w.raw, True)
    hosts = {
        origin: recorded_values(w.f.trials[n]) for n, origin in enumerate(w.f.origins)
    }
    stats, starts = Counter(), defaultdict(set)
    for trial in case["trials"]:
        env = trial["sampler"]
        source = tuple(pc.as_u64(float.fromhex(v)) for v in trial["start"])
        starts[env].add(source)
        measured = tuple(
            pc.as_u64(float.fromhex(v))
            for v in trial["delivered"] + [trial["receivers"]["host"]["last"]]
        )
        assert measured == (hosts[source] if env == "host" else observed)
        assert (measured[:2] == observed[:2]) == trial["impact_match"]
        assert (measured[2] == observed[2]) == trial["receivers"]["host"]["end_match"]
        stats[env + "_origin_checks"] += 1
        stats[env + "_matches"] += measured == observed
    assert starts["host"] == starts["steam"] == set(hosts)
    return stats


def axis_audit(target, wins):
    """For each ambiguous shooter component, test which values keep the match intact."""
    counts = defaultdict(Counter)
    needed = Counter()
    fixed = {}
    for w in target:
        good = by_origin(w, wins[w.game, w.j])
        base = w.f.origins[w.d.forced]
        if good:
            # Detect interactions that would make marginal counts misleading.
            assert math.prod(len(set(col)) for col in zip(*good, strict=True)) == len(
                good
            )
        must_change = []
        for k, received, alt, r_count, o_count in profile(w):
            key = f"{'xy'[k % 2]} {r_count}/{o_count}"
            assert base[k] == (received if r_count >= o_count else alt)
            values = {p[k] for p in good}
            if not values:
                counts[key]["no_match"] += 1
            elif len(values) == 2:
                assert values == {received, alt}
                counts[key]["free"] += 1
            else:
                counts[key]["agrees" if base[k] in values else "disagrees"] += 1
                if base[k] not in values:
                    must_change.append(k)
                s_key = (w.game, w.shots[k // 2][0], k % 2)
                assert fixed.setdefault(s_key, values) == values
        if not good:
            continue
        if w.d.forced in wins[w.game, w.j]:
            assert not must_change
            continue
        assert must_change
        diff_indices = {i for _, i, *_ in differences(w, w.d.forced)}
        assert {k // 2 for k in must_change} == diff_indices
        needed["".join("xy"[k % 2] for k in must_change)] += 1
    return dict(
        support=dict(counts), changed_axes=needed, constrained_components=len(fixed)
    )


def rationale(errs, contexts, wins):
    """No refit. Establish whether prefix observations discriminated between the remaining trials."""
    stats = Counter()
    for w in errs:
        earlier = [s for s in contexts if s.game == w.game and s.j < w.j]
        (which,) = {i for _, i, *_ in differences(w, w.d.forced)}
        sid = w.shots[which][0]
        related = [s for s in earlier if any(t == sid for t, _ in s.shots)]
        assert all(len({s.f.messages[n] for n in w.d.pool}) == 1 for s in earlier)
        assert all(set(w.d.pool).issubset(wins[s.game, s.j]) for s in earlier)
        assert all(len({s.f.origins[n] for n in w.d.pool}) > 1 for s in related)
        stats.update(
            no_earlier_turn=w.j == 0,
            earlier_but_no_shot=w.j > 0 and not related,
            earlier_shot=bool(related),
            earlier_shots=len(related),
            prior_batches=len(earlier),
            unchanged_pool=len(w.d.pool) == len(w.f.trials),
        )
    return stats


def diagnose(binary, locked, digest, expected):
    # Freeze all variants too. §286's standard digest includes the two selected outputs.
    assert digest == json.loads(ph.OUT.read_bytes())["forecast_digest"]
    full = hashlib.sha256()
    for _, j, _, forecast, choice in locked:
        full.update(ph.line([j, choice, forecast.origins, forecast.messages]))
    if expected is not None:
        assert full.hexdigest() == expected["all_trials_digest"]
    print("All trials locked", full.hexdigest(), file=sys.stderr, flush=True)
    contexts = list(windows(locked))
    target = [w for w in contexts if w.target]
    wins = score(binary, target)
    errs = [w for w in target if w.d.forced not in wins[w.game, w.j]]
    affected = {w.game for w in errs}
    contexts = [w for w in contexts if w.game in affected]
    wins.update(score(binary, [w for w in contexts if not w.target]))
    assert len(target) == 120 and len(errs) == 25
    # Cross-check the ordered scalar comparator against the Rust grade on every
    # distinct predicted output, including compatible and incompatible alternatives.
    comparisons = 0
    for w in target:
        check_owners(w.raw, True, w.shots)
        known = {}
        for n, messages in enumerate(w.f.messages):
            if messages not in known:
                check_owners(w.f.trials[n], False, w.shots)
                known[messages] = not differences(w, n)
                comparisons += 1
            assert known[messages] == (n in wins[w.game, w.j])
        assert len(set(zip(w.f.origins, w.f.messages))) == w.d.possible
        impacts = tuple(pair for raw in w.raw if (pair := ph.explosion(raw)))
        observed = {n for n, xy in enumerate(w.f.impacts) if xy == impacts}
        assert observed == wins[w.game, w.j]
    unsolved = [w for w in errs if not wins[w.game, w.j]]
    transitions = defaultdict(Counter)
    modes = defaultdict(Counter)
    for w in target:
        good = wins[w.game, w.j]
        key = f"{w.d.possible} / {len(set(w.f.messages))} / {len(by_origin(w, good))}"
        transitions[key].update(
            batches=1,
            control=int(w.f.opening.control in good),
            selected=int(w.d.forced in good),
        )
        modes[mode(w)].update(batches=1, selected=w.d.forced in good, no_match=not good)
    return dict(
        forecast_digest=digest,
        all_trials_digest=full.hexdigest(),
        compared_outputs=comparisons,
        target=scope(target, wins),
        errors=scope(errs, wins),
        groups=dict(transitions),
        modes=dict(modes),
        consistency=consistency(errs, contexts, wins),
        field_differences=deltas(errs),
        unsolved_fields=deltas(unsolved),
        fixture=math_fixture(unsolved),
        opening_support=axis_audit(target, wins),
        prior=rationale(errs, contexts, wins),
        target_layout=layout(target),
        error_layout=layout(errs),
        overlap=dict(
            control_only=sum(w.f.opening.control in wins[w.game, w.j] for w in errs),
            weighted_only=sum(
                w.d.forced in wins[w.game, w.j]
                and w.f.opening.control not in wins[w.game, w.j]
                for w in target
            ),
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument(
        "--check", action="store_true", help="compare to the frozen aggregate"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires Python assertions")
    binary = args.binary.resolve(strict=True)
    locked, digest = freeze(binary)
    expected = json.loads(OUT.read_bytes()) if args.check else None
    output = diagnose(binary, locked, digest, expected)
    body = json.dumps(output, indent=2, sort_keys=True) + "\n"
    if args.check:
        assert body == OUT.read_text(encoding="utf-8"), "aggregate mismatch"
    sys.stdout.write(body)


if __name__ == "__main__":
    main()
