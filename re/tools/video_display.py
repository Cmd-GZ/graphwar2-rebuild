#!/usr/bin/env python3
"""Check both Linux video export buttons with two synthetic display names.

Run the real dispatcher and screen lookup in guest memory. A display name is
only returned if queried. Getter success or failure is independent of it.
No live renderer or codec is used. --previous requires the old display guard.
"""

import argparse
from pathlib import Path
from struct import pack

from screenshot_lifetime import Control, equal
from screenshot_lookup import DisplayTrace
from video_image_lifetime import verify_original
from video_target_order import CASES, PRIOR, Startup, State
from video_view_failures import Buttons, Sample, cases, validate_reference


class Watch(DisplayTrace):
    def reset(self, *args, **kwargs):
        super().reset(*args, **kwargs)
        self.times = iter([(100, 0)])
        self.gate = []
        self.locations = []

    def record_site(self, name, pc):
        self.gate.append(name)
        self.locations.append((name, hex(pc)))

    def record(self, name, *args):
        if name in ("permission", "system", "viewport", "redraw", "instant"):
            self.gate.append(name)
        super().record(name, *args)


class Start(Watch, Startup):
    pass


class Failure(Watch, Buttons):
    pass


def guarded(case, original, failure):
    """The historical player exits before every screen and image operation."""
    summary = case.command == "save_summary"
    waiting = failure and not case.permit
    prefix = 3 + 2 * waiting if summary else 0
    events = []
    if case.panel:
        events += [("clear",), ("debug", "No viewport image")]
    events += [
        ("instant", (100, 0)),
        ("write", "0x15d0", 8, 103),
        ("write", "0x15d8", 4, 0),
    ]
    if case.panel:
        events.append(("enable",))
    events += [("write", "0x15c8", 4, 0), ("write", "0x1702", 1, 0)]
    if failure:
        return Sample(
            original.events[:prefix] + tuple(events),
            Control(None, int(waiting), (103, 0)),
            0,
            False,
            original.logs,
        )
    # Startup also records the backend borrow count with each event.
    tail = tuple(("W" if name == "write" else name, *args, 0) for name, *args in events)
    return (
        original[0][:prefix] + tail,
        State(0, int(summary), PRIOR, False, False),
    )


def check(probe, truth=None, previous=False, trace=False):
    failure = isinstance(probe, Failure)
    samples = list(cases()) if failure else CASES
    rows = {}
    for display in ("X11", "headless"):
        probe.display = display
        skip = previous and display == "headless"
        for i, case in enumerate(samples):
            key = (display, case)
            summary = case.command == "save_summary"
            if failure:
                row = probe.run(case)
                if probe.original:
                    validate_reference(case, row, probe.location)
            else:
                row = probe.run(case, i)
                if probe.original:
                    verify_original(case, row)
            expected = ["permission"] if summary else []
            if failure and not case.permit:
                expected.append("system")
            if previous:
                expected.extend(["display", "name", "equals"])
            if skip:
                expected.append("instant")
            else:
                expected.append("map")
                if not failure or case.failure != "screen":
                    expected.append("viewport")
                if not failure:
                    if summary:
                        expected.append("map")
                    expected.append("redraw")
            if trace:
                print(key, probe.gate, probe.locations, probe.control())
            equal(probe.gate, expected, ("gate", key))
            if truth is not None:
                baseline = truth[case]
                if skip:
                    baseline = guarded(case, baseline, failure)
                equal(row, baseline, key)
            if not skip:
                equal(row, rows.setdefault(case, row), key)
    equal(len(rows), 33 if failure else 9, "case count")
    return rows


def negative(probe):
    # Substitute the relocated singleton for each first map lookup. The
    # observer must reject it at entry before the engine call can run.
    m = probe.m
    for pc, i in ((0x3B1A0C, 0), (0x3B3AF1, 4)):

        def call(target):
            return b"\xe8" + pack("<i", target - (pc + 5))

        original = m.rd(pc, 5)
        equal(original, call(0x445370), "PlayScreen lookup")
        m.wr(pc, call(m.rq(0x9BC1A8)))
        m.uc.ctl_flush_tb()
        try:
            probe.run(CASES[i], i)
        except AssertionError as error:
            equal(
                error.args[0],
                ("unexpected original DisplayServer", hex(pc + 5)),
                "negative",
            )
            print("rejected", hex(pc))
        else:
            raise AssertionError(("accepted inserted display call", hex(pc)))
        finally:
            m.wr(pc, original)
            m.uc.ctl_flush_tb()
        verify_original(CASES[i], probe.run(CASES[i], i))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--negative", action="store_true")
    for role in ("previous", "player"):
        parser.add_argument("--" + role, type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    for cls in (Start, Failure):
        probe = cls()
        reference = check(probe, trace=args.trace)
        print("reference", cls.__name__, len(reference), "cases twice")
        if cls is Start and args.negative:
            negative(probe)
        for role in ("previous", "player"):
            for path in getattr(args, role):
                check(cls(path), reference, role == "previous", args.trace)
                print(role, path, cls.__name__, len(reference), "cases twice")


if __name__ == "__main__":
    main()
