"""Controls distinguishing equivalent mode values from equivalent request traces."""

from unittest import TestCase
from setup_modes_arm import inlined
from setup_modes_history import STEPS, expected, pins, GS, TM, MM
from roster_arm import compare


class SetupModes(TestCase):
    def test_closed_cycles(self):
        for k, n in (("axis", 4), ("time", 6), ("function", 2), ("turn", 2)):
            x = 0
            seen = []
            for _ in range(n):
                seen.append(x)
                x = STEPS[k][x]
            self.assertEqual(x, 0)
            self.assertEqual(sorted(seen), list(range(n)))
        self.assertEqual(STEPS["axis"], (3, 0, 1, 2))
        self.assertEqual(STEPS["time"], (1, 2, 3, 4, 5, 0))

    def test_shared_loan_distinguishes_tables(self):
        for k in ("axis", "time"):
            for mode, suffix in (
                ("candidate", "read =M fail"),
                ("lookup", "read fail"),
                ("baseline", "fail"),
            ):
                self.assertEqual(
                    expected(k, mode, 1, "shared", False),
                    ("phase get " + suffix).split(),
                )
        self.assertEqual(
            expected("function", "candidate", 1, "shared", False),
            ["phase", "get", "fail"],
        )

    def test_publication_order_and_lock(self):
        for k in ("axis", "function", "time", "turn"):
            self.assertEqual(expected(k, "candidate", 7, None, True), ["phase"])
            self.assertEqual(
                expected(k, "candidate", 1, "queue", False)[-2:], ["write", "fail"]
            )
        self.assertNotIn("write", expected("axis", "after", 1, "queue", False))
        for p in range(8):
            self.assertEqual(
                expected("lock", "candidate", p, None, True),
                ["write", ">Q", "publish", "<Q"],
            )
            self.assertEqual(expected("lock", "same", p, None, True), ["read"])

    def test_turn_locks_and_queue_have_distinct_sites(self):
        self.assertEqual(
            expected("turn", "candidate", 1, "getter", False),
            "phase get +T fail".split(),
        )
        self.assertEqual(
            expected("turn", "candidate", 1, "setter", False),
            "phase get +T read -T >T fail".split(),
        )
        self.assertEqual(pins("turn", "original")[-1], (TM, 161, 26))
        self.assertEqual(
            inlined("turn", "original"),
            [(GS.decode(), 415, 113), (GS.decode(), 416, 91), (GS.decode(), 417, 30)],
        )
        self.assertEqual(inlined("function", "original")[-1], (MM.decode(), 97, 26))
        self.assertEqual(pins("axis", "early")[0], (GS, 385, 113))

    def test_bindings_require_same_aliases_and_location_order(self):
        key = ("mode",)
        before = ([1, 2], [(0, 5, key), (1, 5, key)], [(4, 1), (12, 0)])
        after = ([1, 2], [(0, 9, key), (1, 9, key)], before[2])
        self.assertEqual(compare(before, after), 1)
        for bad in (
            ([1, 3], after[1], after[2]),
            ([1, 2], [(0, 9, key), (1, 10, key)], after[2]),
            ([1, 2], after[1], after[2][::-1]),
        ):
            with self.assertRaises(ValueError):
                compare(before, bad)
