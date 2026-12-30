#!/usr/bin/env python3
"""Follow mouse input through FireButton, the two subscribers and a second participant."""

import argparse
import gc
import json
from pathlib import Path

from godot_pair import REPO_ROOT, ROOT, pair
from input_room_live import run_scene
from input_room_long import check_history, frame, info, launch, read_trace
from input_room_oracle import InputRoom, words
from linux_oracle import jsonl

OUT = ROOT / "fixtures/input_pointer_room.jsonl"
# Reception order in the fixed room. U and V update x and x+1. F requests a shot.
# The first nonzero hold releases outside the button before any other submission.
CASES = [
    ("tap", 0, True, "U"),
    ("quick_out", 0, False, ""),
    ("hold_out", 1, False, "UFUF"),
    ("hold", 1, True, "UFUUF"),
    ("two", 2, True, "UFUFU"),
    ("two_out", 2, False, "UFUF"),
    ("third", 3, True, "UFUFU"),
    ("long", 8, True, "UFUFU"),
    ("long_out", 8, False, "UFUF"),
    ("tap_again", 0, True, "U"),
    ("change", 2, False, "UFVVF"),
    ("follow_up", 2, True, "VFVFV"),
]


def rows(lines, key):
    return [json.loads(s[len(key) + 1 :]) for s in lines if s.startswith(key + " ")]


def gestures(lines, soldier=None):
    hosted = soldier is not None
    if hosted:
        packets = {
            "U": info(soldier, "x"),
            "V": info(soldier, "x+1"),
            "F": frame("FunctionFire", soldier_id=soldier),
        }
    else:
        packets = {
            "U": frame("FunctionUpdateRequest", player_id=70, function="x"),
            "V": frame("FunctionUpdateRequest", player_id=70, function="x+1"),
            "F": frame("FunctionFireRequest", player_id=70),
        }

    assert rows(lines, "READY") == [[True, False, "", "fire", 1]]
    assert rows(lines, "TYPED") == [["x", True, True, [packets["U"]]]]
    events = rows(lines, "POINTER")
    for spec, actual in zip(CASES, events, strict=True):
        name, frames, inside, order = spec
        signals = [["button_down", 0]]
        if inside:
            signals.append(["pressed", frames])
        signals.append(["button_up", frames])
        if hosted:
            # Only the first request while pending broadcasts a shot.
            order = "UFU" if name == "hold_out" else order.replace("F", "")
        text = "x+1" if name in ("change", "follow_up") else "x"
        expected = [name, signals, False, text, False, False, [packets[c] for c in order]]
        assert actual == expected, (expected, actual)
    return events


def challenge(lines, soldier):
    """Move the release one frame, change its hit test, or lose one real packet."""
    trials = 0
    for index, line in enumerate(lines):
        if not line.startswith("POINTER "):
            continue
        name, signals, held, text, focus, editing, packets = json.loads(line[8:])
        wrong_frame = signals[:-1] + [["button_up", signals[-1][1] + 1]]
        wrong_hit = [signals[0], signals[-1]]
        if len(signals) == 2:
            wrong_hit.insert(1, ["pressed", signals[-1][1]])
        cases = [(wrong_frame, packets), (wrong_hit, packets)]
        cases.extend((signals, packets[:i] + packets[i + 1 :]) for i in range(len(packets)))
        for changed, stream in cases:
            broken = lines.copy()
            broken[index] = "POINTER " + json.dumps(
                [name, changed, held, text, focus, editing, stream]
            )
            try:
                gestures(broken, soldier)
            except AssertionError:
                trials += 1
            else:
                raise AssertionError(f"{name}: accepted a corrupted trace")
    return trials


def fixed(lines):
    (waiting,) = rows(lines, "SAMPLE")
    assert waiting == [
        "waiting",
        True,
        True,
        True,
        True,
        "",
        " + 0.000 ",
        [frame("FunctionUpdateRequest", player_id=70, function="")],
    ]
    return gestures(lines)


def hosted(proc, negative):
    if proc.returncode:
        raise ValueError(proc.stdout[-1200:])
    samples, (local, remote) = read_trace(proc.stdout, True)
    initial, final = samples
    assert local != remote and min(local, remote) > 0
    assert initial[0] == "initial" and initial[7] == "WaitingForFunctions"
    assert info(local, "") in initial[6]
    events = gestures(proc.stdout.splitlines(), local)
    assert final[:3] == ["calculated", 0, "x+1"] and final[7] == "SynchronizingResults"
    offset, packets, _, view = final[5:]
    assert packets[:2] == [info(remote, "x-x"), frame("FunctionFire", soldier_id=remote)]
    corrected = "x+1" + offset.removesuffix(" ")
    local_info = info(local, "x+1", corrected)
    assert len(packets) == 4 and local_info in packets[2:]
    (other,) = [p for p in packets[2:] if p != local_info]
    other_text = json.loads(other)["FunctionInfo"]["corrected_function"]
    assert other_text.startswith("x-x") and other == info(remote, "x-x", other_text)
    check_history(view, corrected, "local")
    check_history(view, other_text, "remote")
    return events, challenge(proc.stdout.splitlines(), local) if negative else 0


def cutoffs(events):
    """Start a fresh room and replay just the five packets of the controlled edit."""
    (change,) = [e[-1] for e in events if e[0] == "change"]
    for cut, text in ((2, "x"), (3, "x+1")):
        orders = set()
        for seed in (1, 77):
            gc.collect()
            room = InputRoom(False, False, 1.0, 0.0, 100, both=True, seed=seed)
            orders.add(tuple(room.initial["pending"]))
            for payload in change[:cut]:
                room.receive(payload)
            assert room.steps[-1]["after"]["pending"] == [74]
            room.client_request(12, 34, room.string("x-x") + words(73))
            room.client_request(12, 32, words(73))
            last = room.steps[-1]
            assert last["after"]["phase"] == 4
            final = [e["FunctionInfo"] for e in last["stream"] if "FunctionInfo" in e]
            assert len(final) == 2 and {e["owner_id"]: e["function"] for e in final} == {
                71: text,
                74: "x-x",
            }
            room.ignored(change[cut:])
            fires = [
                e["FunctionFire"]["soldier_id"]
                for step in room.steps
                for e in step["stream"]
                if "FunctionFire" in e
            ]
            assert fires == [71, 74] and len(room.configs) == 1
            yield dict(
                name=f"pointer_{cut}",
                right=False,
                ode=False,
                wall=1.0,
                height=0.0,
                start=100,
                both=True,
                seed=seed,
                initial=room.initial,
                steps=room.steps,
            )
            del room
        assert orders == {(71, 74), (74, 71)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true", help="store the four original room schedules")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--negative", action="store_true", help="alter actual signals and payloads")
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, original, client):
        for reference, program, side in [(True, original, "reference"), (False, client, "rebuild")]:
            lines = run_scene(work, program, reference, "pointer")
            requests = fixed(lines)
            notices, trials = hosted(launch(work, program, side, True, "pointer"), args.negative)
            if args.negative:
                print(
                    f"{side}: rejected {challenge(lines, None)} request and {trials} host mutations"
                )
            if reference:
                captured = requests
            else:
                assert requests == captured
            print(
                f"{side}: {len(requests)} gestures, {sum(len(e[-1]) for e in requests)} requests, "
                f"{sum(len(e[-1]) for e in notices)} broadcasts in the hosted game"
            )
    jsonl(OUT, list(cutoffs(captured)), args.write)


if __name__ == "__main__":
    main()
