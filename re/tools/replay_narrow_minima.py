"""Check the small replay layout around the minimum-width threshold.

Keep both visits to the replay list and the existing cutoff at 14 signals. In one
process read only the layout, in another also query container minima. Use
synthetic replays and change the temporary scene, never the saved project.
"""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess

from godot_pair import isolated_home, pair
import replay_rows_scene as rows


# (separation override, outer minimum width) -> number of signals, final width, visible, pinned
CASES = {
    (0, 0): (15, 56, True, True),
    (3, 0): (3, 53, True, False),
    (5, 0): (15, 59, True, True),
    (0, 53): (9, 56, False, False),
    (0, 54): (2, 54, False, False),
    (3, 53): (3, 53, True, False),
    (3, 54): (2, 54, False, False),
}

SETUP = """    var gap = int(OS.get_environment("GW2_GAP"))
    var minimum = int(OS.get_environment("GW2_MINIMUM"))
    if gap > 0:
        extra.add_theme_constant_override("separation", gap)
    if minimum > 0:
        outer.custom_minimum_size.x = minimum
"""
MEASURE = """    var measures = []
    for b in [outer, extra, top, toggle] + extra.get_children():
        var m = b.get_combined_minimum_size()
        measures.append([b.size.x, b.size.y, m.x, m.y])
"""


def script(measure):
    text = rows.NARROW_VISITS
    extra = "measures" if measure else "[]"
    for old, new in (
        ("    outer.resized.connect", SETUP + "    outer.resized.connect"),
        (
            "    for i in 3:\n        await process_frame\n        resumed.append",
            "    for i in 8:\n        await process_frame\n        resumed.append",
        ),
        (
            "    return [tag, outer.size.x",
            (MEASURE if measure else "") + "    return [tag, outer.size.x",
        ),
        (
            "view_pad.visible, extra.force_show]",
            'view_pad.visible, extra.force_show, extra.get_theme_constant("separation"), '
            + extra
            + ", Engine.get_process_frames()]",
        ),
    ):
        if text.count(old) != 1:
            raise ValueError(("layout script changed", old))
        text = text.replace(old, new)
    return text


def check(events, frames, case, measure):
    """Check geometry and signal order independently of the paired equality."""
    gap, minimum = case
    gap = gap or 4
    natural = 4 * 11 + 3 * gap
    count, width, visible, pinned = CASES[case]
    assert len(events) == count and len(frames) == 8, (case, len(events), len(frames))
    first = events[0][-1]
    assert type(first) is int and first > 0
    assert all(t[-1] == first for t in events), "events crossed a frame"
    assert all(f[-1] == first + i + 1 for i, f in enumerate(frames)), "resume order"
    assert all(f[:-1] == frames[0][:-1] for f in frames), "unstable playback"
    assert frames[0][:4] == ["frame", width, 72, visible] and frames[0][11] is pinned
    for i, item in enumerate(events + frames):
        (
            label,
            x,
            y,
            shown,
            bar_h,
            root_x,
            root_y,
            top_h,
            disabled,
            pad,
            view_pad,
            forced,
            sep,
            dims,
            _,
        ) = item
        assert (root_x, root_y, bar_h, top_h, sep) == (64, 64, 40, 40, gap)
        assert forced is (pinned and i >= 14), (case, i, forced)
        fits = y - x / 1.66667 >= top_h
        assert disabled is fits and pad is fits and view_pad is (forced and not fits)
        if measure:
            outer, bar, top, toggle, *buttons = dims
            assert outer[:2] == [x, y] and outer[2] == max(
                minimum, natural if shown else 5
            )
            assert bar == [natural, 40, natural, 40], (case, bar)
            assert top[1::2] == toggle[1::2] == [40, 40]
            assert len(buttons) == 4 and [b[2] for b in buttons] == [11] * 4
            assert bar[2] == sum(b[2] for b in buttons) + (len(buttons) - 1) * sep
        else:
            assert not dims
        if i >= count:
            assert label == "frame"
        elif label == "visibility":
            assert i and events[i - 1][:4] == ["size", x, y, not shown], item
            assert shown is (forced or fits), item
        else:
            assert label == "size"
            assert y == (0 if minimum and i == 0 else 72)
            if y and shown != fits and not forced:
                assert i + 1 < count and events[i + 1][0] == "visibility", item
            if shown:
                assert x == natural, (case, x, natural)
            else:
                assert x == (minimum or (5 if i == 0 else 23)), (case, x)
    if pinned:
        assert [v[0] for v in events[:14]] == ["size", "visibility"] * 7
    assert visible is (pinned or 72 - width / 1.66667 >= 40)
    return [[s[:-1] for s in group] for group in (events, frames)]


def negative(events, frames, case):
    """Corrupt one input at a time before any reference/player comparison."""
    for name, index, path in (
        ("combined width", 0, (13, 0, 2)),
        ("button minimum", 0, (13, 4, 2)),
        ("separation", 0, (12,)),
        ("forced too soon", 0, (11,)),
        ("pad visibility", 0, (9,)),
        ("first resumed frame", 1, (-1,)),
    ):
        pair = deepcopy([events, frames])
        target = pair[index][0]
        for part in path[:-1]:
            target = target[part]
        key = path[-1]
        old = target[key]
        target[key] = not old if type(old) is bool else old + 1
        try:
            check(*pair, case, True)
        except AssertionError:
            continue
        raise ValueError((case, name))


def sample(home, program, script_path, case, measure, dev, controls):
    go = home / "go"
    env = dict(
        isolated_home(home),
        GW2_GO=str(go),
        GW2_CASES=str(home.parent / "cases"),
        GW2_REPLACE="",
        GW2_NARROW_METHOD="pin",
        GW2_GAP=str(case[0]),
        GW2_MINIMUM=str(case[1]),
    )
    go.touch()
    proc = subprocess.run(
        rows.command(program, script_path),
        cwd=home,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=20,
    )
    if proc.returncode or "ERROR:" in proc.stdout or "panicked at" in proc.stdout:
        raise RuntimeError((home.name, proc.returncode, proc.stdout[-720:]))
    ((pages, events, frames),) = [
        json.loads(v[7:]) for v in proc.stdout.splitlines() if v.startswith("NARROW ")
    ]
    visits = rows.check(pages, [], False, dev=dev, ui_only=True)
    data = check(events, frames, case, measure)
    if measure and controls:
        negative(events, frames, case)
    return visits, data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--dev", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    os.umask(0o077)
    with pair(args.client.resolve(), snapshot_client=True) as (work, orig, new):
        rows.setup(work / "cases")
        path = work / "minima.gd"
        for case in CASES:
            control = None
            for measure in (False, True):
                path.write_text(script(measure))
                samples = []
                for name, prog in (("original", orig), ("rebuilt", new)):
                    home = work / f"{name}-{case[0]}-{case[1]}-{int(measure)}"
                    samples.append(
                        sample(
                            home,
                            prog,
                            path,
                            case,
                            measure,
                            args.dev and name == "rebuilt",
                            args.negative and name == "original",
                        )
                    )
                assert samples[0] == samples[1], (
                    case,
                    measure,
                    "paired layout mismatch",
                )
                visits, groups = samples[0]
                plain = visits, [[r[:-1] for r in g] for g in groups]
                if measure:
                    assert plain == control, (case, "measurement changed layout")
                else:
                    control = plain
            print(case, len(groups[0]), "signals, final", groups[1][-1][:4], flush=True)
        if args.negative:
            print(len(CASES), "original layouts each rejected 6 mutations")


if __name__ == "__main__":
    main()
