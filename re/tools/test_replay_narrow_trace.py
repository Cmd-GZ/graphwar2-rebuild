"""Negative controls for the paired replay layout trace, without engine assets."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from replay_narrow_trace import normalize, outcome, run, traced


def example(base=1):
    """Construct the shortest pin control independently of the scene generator."""
    events = []
    ids = ["1", "2", "3"]

    def add(t, label, width=5, shown=False):
        events.append(
            [len(events), t, label, ids.copy(), 64, 64, width, 72, width, 72, shown]
        )

    for kind in "add outer inner bar outer inner outer added".split():
        add(0, kind)
    for delta, kind in zip(
        (0, 7, 9, 15, 26), ("first", "visit0", "exit", "visit1", "click")
    ):
        add(base + delta, kind)
    for width in (5, 56, 23, 56, 23, 56, 23):
        for kind in ("outer", "inner", "bar"):
            add(base + 26, kind, width, (width != 56) == (kind == "bar"))
    for kind in ("act", "outer", "inner", "inner"):
        add(base + 26, kind, 56, True)
    for i in range(8):
        add(base + 27 + i, f"resume{i}", 56, True)
    add(base + 34, "complete", 56, True)
    return events


class NarrowTrace(unittest.TestCase):
    def test_only_initial_frame_offset_is_free(self):
        def read(base):
            return normalize(example(base), 14, "pin")

        self.assertEqual(read(0), read(1))
        with self.assertRaises(ValueError):
            read(2)
        for index in (8, 10, 17, -3):
            with self.subTest(index=index), self.assertRaises(ValueError):
                events = example()
                events[index][1] += 1
                normalize(events, 14, "pin")

    def test_gaps_mixed_instances_and_unstable_recovery(self):
        for index, field, value in (
            (0, 0, False),
            (3, 1, 0.0),
            (6, 2, "inner"),
            (0, 3, ["1", "1", "3"]),
            (16, 3, ["2", "1", "3"]),
            (17, 6, 23),
            (18, 10, 1),
            (18, 10, True),
            (-5, 6, 23),
            (-2, 7, 0),
            (-1, 2, "limit"),
        ):
            with self.subTest(index=index, field=field), self.assertRaises(ValueError):
                events = example()
                events[index][field] = value
                normalize(events, 14, "pin")
        events = example()
        for bad in (events[:-1], events[:12] + events[13:], events + [events[-1]], []):
            with self.assertRaises(ValueError):
                normalize(bad, 14, "pin")

    def test_exit_status_stays_separate_from_trace_content(self):
        self.assertEqual(
            [outcome(i) for i in (None, -11, 8, 0, 11)],
            ["timeout", "signal 11", "guard", "exit 0", "exit 11"],
        )

    def test_missing_child_is_not_a_timeout(self):
        with tempfile.TemporaryDirectory() as work:
            for i, (error, expected) in enumerate(
                (
                    (OSError(), "launch failed"),
                    (subprocess.TimeoutExpired("child", 20), "timeout"),
                )
            ):
                root = Path(work)
                path = root / "stream.jsonl"
                with (
                    patch("subprocess.run", side_effect=error),
                    self.assertRaises(type(error)),
                ):
                    run(
                        root / str(i),
                        ["program"],
                        root / "visits.gd",
                        "restore",
                        path,
                        14,
                    )
                self.assertEqual(
                    path.with_suffix(".status").read_text(), expected + "\n"
                )

    def test_observation_boundary_precedes_mount(self):
        script = traced(64)
        self.assertLess(
            script.index('mark("add")'), script.index("root.add_child(main)")
        )
        self.assertEqual(script.count('mark("act")'), 1)
        with self.assertRaises(ValueError):
            traced(96)
