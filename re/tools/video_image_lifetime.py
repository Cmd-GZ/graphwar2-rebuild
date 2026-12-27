#!/usr/bin/env python3
"""Compare Linux replay export from button press to final Image unreference.

The dispatcher, nested video startup, target logic and handle lifetimes execute
in Unicorn. Supply Godot objects, permissions, the clock module and a synthetic
writer. No display, replay files or encoder. The probe never hooks on_start_video.
--previous requires two Image queries and early release. --intermediate expects
one query and early release. --player expects one query and late release.
"""

import argparse
from pathlib import Path

from video_target_order import CASES, IMAGE_RELEASE, RELEASE, Startup, validate_reference
from screenshot_lifetime import equal


def verify_original(case, observed):
    events, state = observed
    position = 3 if case.command == "save_summary" else 0
    startup = (
        ("viewport", 0),
        ("texture", 0),
        ("image", 0),
        ("release", 2, 0),
        ("get_size", 0),
    )
    equal(events[position : position + len(startup)], startup, "view chain")
    equal(events[-2:], (RELEASE, IMAGE_RELEASE), "release order")
    # Only strip the already validated getter calls and Image release. The
    # remaining target, clock, controller and writer events have their own oracle.
    controls = events[:position] + events[position + len(startup) : -1]
    validate_reference(case, (controls, state))


def expected(role, observed):
    if role == "player":
        return observed
    events, state = observed
    earlier = list(events[:-1])
    i = earlier.index(("get_size", 0))
    equal(earlier[i + 1][0], "new", "writer follows size")
    earlier.insert(i + 2, IMAGE_RELEASE)
    if role == "previous":
        earlier[i : i + 1] = [("get_width", 0), ("get_height", 0)]
    else:
        equal(role, "intermediate", "history variant")
    return tuple(earlier), state


def check(role, probe, reference=None):
    rows = {}
    for i, case in enumerate(CASES):
        observation = rows[case] = probe.run(case, i)
        if reference is None:
            verify_original(case, observation)
        else:
            equal(observation, expected(role, reference[case]), (role, case))
    differences = sum(
        reference is not None and sample != reference[key]
        for key, sample in rows.items()
    )
    equal(
        differences,
        len(CASES) if role in ("previous", "intermediate") else 0,
        "difference count",
    )
    print(role, len(rows), "button paths,", differences, "differences from reference")
    return rows


def negatives(probe):
    # Only mutate the in-memory guest. The final drop is common to both
    # commands. The borrow releases use different instructions.
    for site, before, index, reason in (
        (0x3B4350, "e8 8b 8f 06 00", 0, "release order"),
        (0x3B4350, "e8 8b 8f 06 00", 5, "release order"),
        (0x3B4346, "49 89 44 24 10", 0, "backend borrowed on release"),
        (0x3B409B, "49 ff 44 24 10", 5, "backend borrowed on release"),
    ):
        m, code, case = probe.m, bytes.fromhex(before), CASES[index]
        equal(m.rd(site, len(code)), code, "control site")
        m.wr(site, b"\x90" * len(code))
        m.uc.ctl_flush_tb()
        try:
            verify_original(case, probe.run(case, index))
        except AssertionError as exc:
            equal(exc.args[0][0], reason, "control rejection")
        else:
            raise AssertionError(("accepted mutation", site, case))
        finally:
            m.wr(site, code)
            m.uc.ctl_flush_tb()
        print("rejected", case.command, hex(site), reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--negative", action="store_true")
    for role in ("previous", "intermediate", "player"):
        parser.add_argument("--" + role, type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    probe = Startup(verbose=args.trace)
    reference = check("reference", probe)
    if args.negative:
        negatives(probe)
    for role in ("previous", "intermediate", "player"):
        for path in getattr(args, role):
            check(role, Startup(path, args.trace), reference)


if __name__ == "__main__":
    main()
