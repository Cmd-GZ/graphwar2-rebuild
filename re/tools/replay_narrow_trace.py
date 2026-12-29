#!/usr/bin/env python3
"""Follow the replay layout across both lobby visits in a private paired run.

Keep node identities only within a single process. Write each signal before
waiting for another frame. Preserve the plain restore and pin controls.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from godot_pair import REPO_ROOT, isolated_home, pair
import replay_rows_scene as rows

EARLY = """    record_file = FileAccess.open(OS.get_environment("GW2_LAYOUT"), FileAccess.WRITE)
    var row_plane = main.find_child("PlayMainHBox", true, false).get_node("PlaneContainer")
    var game_plane = row_plane.get_node("GamePlane/PlaneContainer")
    var bar = row_plane.get_node("ExtraOptionsVBox/ExtraOptionsHBox")
    tracked = [row_plane, game_plane, bar]
    row_plane.resized.connect(mark.bind("outer"))
    game_plane.resized.connect(mark.bind("inner"))
    bar.visibility_changed.connect(mark.bind("bar"))
    process_frame.connect(mark.bind("first"), CONNECT_ONE_SHOT)
    mark("add")
"""

TRACE = """
var tracked = []
var record_file
var sequence = 0

func mark(label):
    if sequence > 512:
        return
    var ids = []
    for n in tracked:
        ids.append(str(n.get_instance_id()))
    if sequence == 512:
        label = "limit"
    var row = [sequence, Engine.get_process_frames(), label, ids,
               root.size.x, root.size.y, tracked[0].size.x, tracked[0].size.y,
               tracked[1].size.x, tracked[1].size.y, tracked[2].visible]
    record_file.store_line(JSON.stringify(row))
    record_file.flush()
    sequence += 1
    if label == "limit":
        quit(8)
"""


def traced(after=14):
    if type(after) is not int or after not in (14, 32, 64):
        raise ValueError("unsupported cutoff")
    text = rows.NARROW_VISITS
    for old, new in (
        (
            "    root.add_child(main)",
            EARLY + '    root.add_child(main)\n    mark("added")',
        ),
        (
            '        press("replay")',
            '        mark("visit" + str(visit))\n        press("replay")',
        ),
        (
            '                press("exit_replay_lobby")',
            '                mark("exit")\n                press("exit_replay_lobby")',
        ),
        ("    box.get_child(1)", '    mark("click")\n    box.get_child(1)'),
        (
            "    for i in 3:\n        await process_frame\n        resumed.append",
            '    for i in 8:\n        await process_frame\n        mark("resume" + str(i))\n        resumed.append',
        ),
        (
            "    if signals_seen.size() == 14:",
            f'    if signals_seen.size() == {after}:\n        mark("act")',
        ),
        ('    print("NARROW "', '    mark("complete")\n    print("NARROW "'),
    ):
        if text.count(old) != 1:
            raise ValueError(f"changed scene anchor {old!r}")
        text = text.replace(old, new)
    if text.count("48") != 2:
        raise ValueError("changed recovery guard")
    return text.replace("48", "96") + TRACE


def normalize(capture, after, method):
    """Check the order and local object identities before erasing process-specific IDs."""
    if (
        type(after) is not int
        or after not in (14, 32, 64)
        or method not in ("restore", "pin")
    ):
        raise ValueError("unknown control")
    n = 0
    ids = None
    normalized = []
    for record in capture:
        if not isinstance(record, list) or len(record) != 11:
            raise ValueError("bad layout row")
        i, tick, name, keys, *values = record
        if type(i) is not int or i != n or type(tick) is not int or tick < 0:
            raise ValueError("missing or reordered layout signal")
        if (
            not isinstance(keys, list)
            or len(keys) != 3
            or not all(
                isinstance(k, str) and k.isdecimal() and str(int(k)) == k and k != "0"
                for k in keys
            )
            or len(set(keys)) != 3
        ):
            raise ValueError("invalid layout identities")
        if ids is not None and ids != keys:
            raise ValueError("layout node changed")
        if type(values[-1]) is not bool or not all(
            type(v) in (float, int) and 0 <= v <= 4096 for v in values[:-1]
        ):
            raise ValueError("bad layout state")
        ids = keys
        normalized.append((tick, name, *values))
        n += 1
    before = [
        "add",
        "outer",
        "inner",
        "bar",
        "outer",
        "inner",
        "outer",
        "added",
        "first",
        "visit0",
        "exit",
        "visit1",
        "click",
    ]
    middle = ["outer", "inner", "bar"] * (after // 2)
    rest = {
        ("pin", 14): "oii",
        ("pin", 32): "b",
        ("pin", 64): "b",
        ("restore", 14): "oiboboibobi",
        ("restore", 32): "oioboibobi",
        ("restore", 64): "oioboibobi",
    }[method, after]
    tail = [{"o": "outer", "i": "inner", "b": "bar"}[c] for c in rest]
    expected = (
        before
        + middle
        + ["act"]
        + tail
        + [f"resume{i}" for i in range(8)]
        + ["complete"]
    )
    if [r[1] for r in normalized] != expected:
        raise ValueError("incomplete or shifted layout sequence")
    # The first awaited process_frame can be frame 0 or 1. Retain its index
    # in the raw trace and compare everything after mounting relative to it.
    first = normalized[8][0]
    if first not in (0, 1) or any(r[0] != 0 for r in normalized[:8]):
        raise ValueError("unexpected scene startup")
    normalized[8:] = [(t - first, *rest) for t, *rest in normalized[8:]]
    if [r[0] for r in normalized[8:]] != (
        [0, 7, 9, 15]
        + [26] * (2 + len(middle) + len(tail))
        + list(range(27, 35))
        + [34]
    ):
        raise ValueError("signals crossed a process frame")
    for j in range(after // 2):
        a = len(before) + 3 * j
        outer, inner, bar = normalized[a : a + 3]
        w = 5 if j == 0 else 56 if j % 2 else 23
        if not (
            all(r[2:6] == (64, 64, w, 72) for r in (outer, inner, bar))
            and inner[6] == bar[6] == w
            and outer[-1] == inner[-1] == (w == 56)
            and bar[-1] != outer[-1]
        ):
            raise ValueError("container and bar disagree")
    final = (
        (64, 64, 56, 72, 56, 72, True)
        if method == "pin"
        else (1600, 900, 1061, 813, 1061, 728, True)
    )
    if any(r[2:] != final for r in normalized[-9:]):
        raise ValueError("layout did not settle")
    return normalized


def outcome(rc):
    if rc is None:
        return "timeout"
    if rc < 0:
        return f"signal {-rc}"
    if rc == 8:
        return "guard"
    return f"exit {rc}"


def run(home, program, script, method, path, after, *, dev=False):
    go = home / "go"
    env = dict(
        isolated_home(home),
        GW2_GO=str(go),
        GW2_CASES=str(home.parent / "cases"),
        GW2_REPLACE="",
        GW2_NARROW_METHOD=method,
        GW2_LAYOUT=str(path),
    )
    go.touch()
    status = "launch failed"
    try:
        proc = subprocess.run(
            rows.command(program, script),
            cwd=home,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=20,
        )
        rc = proc.returncode
        status = outcome(rc)
    except subprocess.TimeoutExpired:
        status = outcome(None)
        raise
    finally:
        path.with_suffix(".status").write_text(status + "\n")
    if rc or "ERROR:" in proc.stdout or "panicked at" in proc.stdout:
        raise RuntimeError(f"{home.name}: {outcome(rc)} {proc.stdout[-720:]}")
    ((pages, signals, frames),) = [
        json.loads(v[7:]) for v in proc.stdout.splitlines() if v.startswith("NARROW ")
    ]
    visits = rows.check(pages, [], False, dev=dev, ui_only=True)
    captured = [json.loads(s) for s in path.read_text().splitlines()]
    timeline = normalize(captured, after, method)
    print(home.name, "first awaited frame", captured[8][1], flush=True)
    click = next(i for i, r in enumerate(timeline) if r[1] == "click")
    reported = [
        (r[1], r[4], r[5], r[-1]) for r in timeline[click:] if r[1] in ("outer", "bar")
    ]
    if reported != [
        ({"size": "outer", "visibility": "bar"}[s[0]], *s[1:4]) for s in signals
    ]:
        raise ValueError("observer and signal log diverged")
    if len(frames) != 8 or any(f != frames[0] for f in frames):
        raise ValueError("unstable playback controls")
    if [s[:5] for s in signals[:14]] != rows.initial_signals():
        raise ValueError("initial signal mismatch")
    return timeline, visits, signals, frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, required=True)
    parser.add_argument("--dev", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    os.umask(0o077)
    with pair(args.client.resolve(), snapshot_client=True) as (work, original, rebuilt):
        out = Path(
            tempfile.mkdtemp(prefix="c26-layout-", dir=REPO_ROOT / ".agent-work")
        )
        print("Private traces", out, flush=True)
        script = work / "visits.gd"
        rows.setup(work / "cases")
        for method in ("restore", "pin"):
            script.write_text(rows.NARROW_VISITS)
            controls = []
            for key, program in (("original", original), ("rebuilt", rebuilt)):
                controls.append(
                    rows.narrow_visits(
                        work / f"{key}-{method}-plain",
                        program,
                        script,
                        method,
                        dev=key == "rebuilt" and args.dev,
                    )
                )
            if controls[0] != controls[1]:
                raise ValueError("untraced controls differ")
            for after in (14, 32, 64):
                script.write_text(traced(after))
                pair_results = []
                for key, program in (("original", original), ("rebuilt", rebuilt)):
                    label = f"{key}-{method}-{after}"
                    path = out / (label + ".jsonl")
                    pair_results.append(
                        run(
                            work / label,
                            program,
                            script,
                            method,
                            path,
                            after,
                            dev=key == "rebuilt" and args.dev,
                        )
                    )
                if pair_results[0] != pair_results[1]:
                    raise ValueError("original and rebuild differ")
                t, v, s, f = pair_results[0]
                if after == 14 and (v, s, f[:3]) != controls[0]:
                    raise ValueError("trace changed original result")
                print(
                    method,
                    after,
                    "rows",
                    len(t),
                    "visits",
                    len(v),
                    "signals",
                    len(s),
                    "stable frames",
                    len(f),
                    flush=True,
                )
        print("PASS two plain and six traced layout pairs")


if __name__ == "__main__":
    main()
