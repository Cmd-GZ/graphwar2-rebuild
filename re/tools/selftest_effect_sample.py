"""Replay two captured particle failures without accepting live errors.

The level rules test recorded five rejections and play flow recorded one.
Other ticks, reversed winding and translated positions are controlled inputs.
"""

import argparse
from copy import deepcopy
from itertools import permutations
from pathlib import Path
import json
import tempfile

import effect_scene as effects
from effect_area import free_step, polygon
from godot_pair import GAME, GODOT, REPO_ROOT
from rematch_polygons import DISTRIBUTED, engine_indices
import replay_polygons as observer
from self_audit_live import _polygon_errors, verify_selftest
from selftest_polygons import group_windows, rejected_rows, validate_capture

INPUTS = {
    "godot": effects.ENGINE,
    "library": "5a4991fd76320617444f632fba4c70fb9509f01de6c49ad3775a953636f41187",
    "server": "0fcd77ddb4aa4496d000639bb2c187cab960265c53a131194e1babfe9011e577",
}
CENTER = ["c026e5ca19789a86", "402dffec4835b840"]
VELOCITY = ["3f4a295009f7930c", "3f23b112b24cdde1"]
TIPS = {
    124: ["c026e5c69c7eff96", "402dffecf03ee05c"],
    125: ["c026e5c4de02321e", "402dffed4443746a"],
}
BASE = [3241657807, 1098065012, 3241580242, 1097652816]
WORDS = {
    124: [3241618997, 1097858920, *BASE],
    125: [3241618983, 1097858922, *BASE],
}


FLOW_INPUTS = {
    "godot": effects.ENGINE,
    "library": "bfbe3058cfb9543700388a215a0e90f9d70cace868edd7234300eb2c0df3c818",
    "server": "5c8fd935196cf55a0ad380e95836c9a1af34df5dc49c45326020768a5e7807f8",
}
FLOW_CENTER = ["c0333a15edc2fa04", "402dfde639bb3384"]
FLOW_TIP = ["c0333a155403a346", "402dfde1e8af13d8"]
FLOW_VELOCITY = ["3f42046c2a894175", "bf602fed76c18898"]
FLOW_WORDS = [3248083115, 1097854735, 3247982100, 1097910990, 3248184139, 1097798550]


def flow_observed(rows):
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "effect" and row["phase"] == 1
    assert (row["group"], row["particle"], row["ordinal"]) == (3258, 1, 2)
    assert (row["start"], row["tick"], row["birth"], row["duration"]) == (
        795,
        796,
        805,
        15,
    )
    assert (row["frame"], row["draw"], row["submission"]) == (8498, 14955, 66807)
    assert (row["center"], row["velocity"]) == (FLOW_CENTER, FLOW_VELOCITY)
    assert (row["tip"], row["words"]) == (FLOW_TIP, FLOW_WORDS)


def observed(rows):
    assert len(rows) == 5
    for i, row in enumerate(rows):
        tick = 124 if i < 3 else 125
        assert row["kind"] == "effect" and row["phase"] == 1
        assert (row["group"], row["particle"], row["ordinal"]) == (872, 22, 23)
        # 'birth' is the stored particle tick, not the first visible submission.
        assert (row["start"], row["tick"], row["birth"], row["duration"]) == (
            122,
            tick,
            132,
            15,
        )
        assert (row["frame"], row["draw"], row["submission"]) == (
            1465 + i,
            1165 + 2 * i,
            2034 + 67 * i,
        )
        assert (row["center"], row["velocity"]) == (CENTER, VELOCITY)
        assert (row["tip"], row["words"]) == (TIPS[tick], WORDS[tick])


def recorded(inputs, capture, log, report, flow):
    """Check the historical inputs and counters, without requiring the old build."""
    assert inputs == (FLOW_INPUTS if flow else INPUTS)
    expected_counts = (9640, 16015, 71457) if flow else (8624, 13937, 67742)
    assert (
        capture["frames"],
        capture["draws"],
        capture["submissions"],
    ) == expected_counts
    rows = validate_capture(capture, log, observer)
    (flow_observed if flow else observed)(rows)
    script = REPO_ROOT / "client/tools/selftest.gd"
    windows = group_windows(log, script)
    assert len(windows) == 34 and report["windows"] == windows
    assert report["rc"] == 0 and report["watched"] is True
    assert "coverage" not in report and "observer_error" not in report
    assert report["observed_rejects"] == rejected_rows(capture)
    assert report["rejected"] == [
        dict(
            kind="effect",
            submission=row["submission"],
            areas=[effects.signed_area(row["words"], move) for move in (False, True)],
        )
        for row in rows
    ]
    errors = _polygon_errors(log, script)
    if flow:
        assert errors == report["errors"]
    intervals = errors.pop("intervals")
    if not flow:
        # This earlier capture predates the interval counter.
        assert errors == report["errors"]
    assert errors["count"] == len(rows)
    group = "play_flow" if flow else "level_rules"
    assert intervals == [
        dict(
            previous_group_end="fire_fx" if flow else "audio",
            next_group_end=group,
            after_done=False,
            count=len(rows),
        )
    ]
    assert log.splitlines()[-2:] == [
        "SELFTEST 783 passed, 0 failed",
        "@@SELFTEST_DONE code=0",
    ]
    try:
        verify_selftest(log, script)
    except ValueError:
        pass
    else:
        raise AssertionError("strict selftest accepted a rejected triangle")
    [target] = [w for w in windows if w["name"] == group]
    assert [
        i for i, line in enumerate(log.splitlines(), 1) if effects.ERROR in line
    ] == ([65] if flow else list(range(46, 56, 2)))
    assert (target["begin"], target["end"]) == ((60, 69) if flow else (45, 61))
    return rows


def compare_capture(directory, flow=False):
    """Optional original observation, separate from the deterministic replay."""
    inputs, capture, report = (
        json.loads((directory / name).read_text())
        for name in ("inputs.json", "capture.json", "report.json")
    )
    log = (directory / "console.log").read_text()
    rows = recorded(inputs, capture, log, report, flow)
    for changed in (
        (dict(inputs, library=""), capture, log, report),
        (inputs, dict(capture, submissions=capture["submissions"] + 1), log, report),
        (inputs, capture, log, dict(report, watched=False)),
    ):
        try:
            recorded(*changed, flow)
        except AssertionError:
            continue
        raise AssertionError("altered provenance accepted")
    for field in ("tick", "frame", "velocity", "words", "particle"):
        changed = deepcopy(rows)
        index = 0 if flow else 2
        if field in ("velocity", "words"):
            changed[index][field][0] = 0
        else:
            changed[index][field] += 1
        try:
            (flow_observed if flow else observed)(changed)
        except AssertionError:
            continue
        raise AssertionError(f"changed {field} accepted")
    print(
        f"Recorded run: {len(rows)} matched rejections, eight altered observations rejected"
    )


def cases():
    center = tuple(observer.doubles(CENTER))
    velocity = observer.doubles(VELOCITY)
    point = center
    rows, expected = [], []
    for tick in range(123, 130):
        point = free_step(point, velocity)
        words = list(polygon(point, center))
        raw, shifted = (effects.signed_area(words, move) for move in (False, True))
        if tick in TIPS:
            assert point == tuple(observer.doubles(TIPS[tick])) and words == WORDS[tick]
        assert shifted > 0
        # Single-precision area in the engine's operation order. The first
        # control also has zero raw area but its translated determinant is smaller.
        if tick == 123:
            assert raw == 0 and 2 * shifted < 1e-5
        elif tick == 124:
            assert raw == 0 and 2 * shifted > 1e-5
        elif tick == 125:
            assert raw < 0 and 2 * shifted > 1e-5
        else:
            assert raw > 0
        reverse = words[:2] + words[4:] + words[2:4]
        assert effects.signed_area(reverse, False) == -raw
        assert effects.signed_area(reverse, True) == -shifted
        rows.extend([words, reverse])
        expected.extend([[0 if tick in TIPS else 3, 3], [0 if tick == 125 else 3, 3]])
        print("tick", tick, "raw, shifted", raw, shifted)
    return rows, expected


def flow_cases():
    """Only the first step and original order are from the captured submission."""
    center = tuple(observer.doubles(FLOW_CENTER))
    velocity = observer.doubles(FLOW_VELOCITY)
    point = center
    rows, expected = [], []
    for step in range(1, 6):
        point = free_step(point, velocity)
        words = list(polygon(point, center))
        if step == 1:
            assert point == tuple(observer.doubles(FLOW_TIP))
            assert words == FLOW_WORDS
            assert effects.signed_area(words, False) == 0.0
            assert effects.signed_area(words, True) == 6.891787052154541e-06
        for i, j, k in permutations(range(3)):
            order = (i, j, k)
            rows.append([v for r in order for v in words[2 * r : 2 * r + 2]])
            original_winding = j == (i + 1) % 3
            expected.append([0 if step == 1 and original_winding else 3, 3])
    return rows, expected


def replay(client, center_bits, tips, failures):
    center = tuple(observer.doubles(center_bits))
    samples = [(0.1, 0.1, 1)]
    for tip in map(observer.doubles, tips):
        dx, dy = (x - y for x, y in zip(tip, center, strict=True))
        assert (center[0] + dx, center[1] + dy) == tuple(tip)
        samples.append((dx, dy, 1))
    samples.append((0.5, 0.2, 1))
    frame = effects.Frame(center, samples, ["polygon"] * len(samples), failures)
    effects.compare(client, frame, False)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--client", type=Path, required=True, help="Linux debug project"
    )
    parser.add_argument(
        "--capture-dir", type=Path, help="also verify the matching private capture"
    )
    parser.add_argument(
        "--flow-capture-dir", type=Path, help="verify the separate play_flow capture"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("checks require Python assertions")
    observer.engine_only()
    if args.capture_dir:
        compare_capture(args.capture_dir)
    else:
        print("Level rules capture NOT RUN (no --capture-dir)")
    if args.flow_capture_dir:
        compare_capture(args.flow_capture_dir, flow=True)
    else:
        print("Play flow capture NOT RUN (no --flow-capture-dir)")
    rows, expected = cases()
    extra, indices_flow = flow_cases()
    rows.extend(extra)
    expected.extend(indices_flow)
    staging = REPO_ROOT / ".agent-work"
    staging.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=staging) as out:
        for exe, digest, version in [
            (GAME / "Graphwar.x86_64", DISTRIBUTED, "4.7"),
            (GODOT, effects.ENGINE, "4.7.2"),
        ]:
            indices = engine_indices(exe, digest, version, Path(out) / version, rows)
            assert indices == expected, (version, indices)
            print(
                version,
                len(rows),
                "original-coordinate and shifted index counts matched",
            )
    replay(args.client, CENTER, TIPS.values(), list(WORDS.values()))
    replay(args.client, FLOW_CENTER, [FLOW_TIP], [FLOW_WORDS])


if __name__ == "__main__":
    main()
