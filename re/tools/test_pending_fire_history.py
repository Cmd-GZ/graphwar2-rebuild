"""Negative controls for pending-fire dispatch, borrow checks, and direct calls."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pending_fire_history import check_directory, detached, original_route, verify


class PendingFireTest(TestCase):
    def test_release_alone_does_not_identify_the_dispatch(self):
        self.assertEqual(original_route("l53a"), "report")
        self.assertEqual(original_route("l53b"), "inline")
        self.assertEqual(original_route("m53b"), "report")
        self.assertEqual(original_route("w53b"), "inline")

    def test_wrong_order_or_missing_queue_invocation_fails(self):
        class Trace:
            img = type("Img", (), {"tag": "a60"})

            def run(self):
                return self.trace

        r = Trace()
        for bad in (
            "IgcLXNbBQAeEudUD",
            "IgcXLNbBQAeEuUdD",
            "IgcXRLNbBAeEuUdD",
            "IgcXRLNbBQAeEuDU",
        ):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "a60"):
                r.trace = bad
                verify(r, "report", False)

    def test_direct_call_must_use_the_same_enqueue_function(self):
        class Body:
            busy = False
            add = 22

            def run(self, direct):
                return "LNbBQAeE"

        with self.assertRaisesRegex(ValueError, "queue target"):
            detached(Body(), 100, False, [11] * 19, ())

    def test_missing_directory_is_not_a_passing_pair(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "source").mkdir()
            (folder / "source/Cargo.toml").touch()
            with self.assertRaisesRegex(ValueError, "missing Android product"):
                check_directory("plain", folder)
