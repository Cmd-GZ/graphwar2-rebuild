"""Reject plausible removal traces with the same final pending list or queue length."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from desktop_history_vm import HIGH, MASK
from removed_history import OWNER, fault_trace, order, cases, pins
from removed_player import products, compare, OLD, NEW
from removed_room import Run, expected, check_room


class TestRemoval(TestCase):
    def test_owner_borrow_and_deallocation(self):
        case = ("A-x?N", (OWNER,), (OWNER,), True, 2, False, 2)
        trace = order(case, False)
        self.assertEqual(trace.count("life"), 4)
        self.assertEqual(trace.count("pos"), 2)
        self.assertEqual(
            trace[trace.index("pos") : trace.index("-P") + 1],
            [
                "pos",
                "tLoan",
                "eLoan",
                "tick",
                "+E",
                "id",
                "+Q",
                "main",
                "-Q",
                "-E",
                "-P",
            ],
        )
        self.assertEqual(
            trace[trace.index("free") :],
            [
                "free",
                "-S",
                "left",
                "server",
                "phase",
                "fire",
                "dropT",
                "dropP",
                "dropE",
                "dropL",
                "dropS",
            ],
        )
        self.assertEqual(order(case, False, "borrowed").count("owner"), 2)
        self.assertEqual(fault_trace(10), ["fail"])
        self.assertEqual(fault_trace(11)[-3:], ["+E", "id", "fail"])
        self.assertEqual(fault_trace(8)[-3:], ["pos", "tLoan", "fail"])
        self.assertEqual(fault_trace(9)[-3:], ["tLoan", "eLoan", "fail"])
        self.assertEqual(len(set(tuple(fault_trace(i)) for i in range(12))), 11)

    def test_empty_and_untouched(self):
        case = ("", (), (), True, 2, False, 0)
        trace = order(case, False)
        self.assertNotIn("left", trace)
        self.assertNotIn("seen", trace)
        self.assertIn("fire", trace)
        early = order(case, True)
        self.assertIn("seen", early)
        self.assertIn("left", early)
        case = ("A", (), (OWNER, 9), True, 2, True, 0)
        trace = order(case, False)
        self.assertIn("staged", trace)
        self.assertNotIn("server", trace)
        self.assertNotIn("phase", trace)
        eager = order(case, False, "eager")
        self.assertIn("phase", eager)
        self.assertNotIn("fire", eager)
        self.assertEqual(len(list(cases())), 96)

    def test_dispatch_and_payload(self):
        ref = Run((False,) * 4, (HIGH,) * 2, expected())
        check_room(ref, ref, "arm96", "only")
        regular = replace(ref, direct=(True,) * 4)
        check_room(ref, regular, "arm96", "candidate")
        check_room(ref, replace(regular, reason=(MASK,) * 2), "arm99b", "candidate")
        for wrong in (
            ref,
            replace(regular, reason=(MASK,) * 2),
            replace(regular, rounds=tuple(reversed(ref.rounds))),
            replace(regular, rounds=(ref.rounds[0][1:], *ref.rounds[1:])),
        ):
            with self.assertRaises(ValueError):
                check_room(ref, wrong, "arm96", "candidate")
        self.assertEqual(
            [r[0] for r in ref.rounds[0][:4]], ["GameState", "death", "death", "Player"]
        )

    def test_shape_and_locations(self):
        self.assertEqual([x - 189 for x, y in NEW[:-1]], [x for x, y in pins(False)])
        self.assertEqual([y for x, y in NEW], [y for x, y in pins(True)] + [26])
        self.assertNotEqual([y for x, y in NEW], [y for x, y in OLD])
        words = list(range(412))
        calls = [(i, i % 23, {"call"}) for i in range(38)]
        original = (words, calls)
        compare(original, original, False)
        other = list(words)
        other[84:87] = [7, 8, 9]
        compare(original, (other, calls), True)
        for bad in (
            (other[:-1], calls),
            (other[:99] + [0] + other[100:], calls),
            (other, calls[:-1] + [(37, 99, {"call"})]),
        ):
            with self.assertRaises(ValueError):
                compare(original, bad, True)

    def test_no_partial_matrix(self):
        with TemporaryDirectory() as d:
            p = Path(d)
            for key in ("baseline", "candidate"):
                (p / (key + ".so")).touch()
            self.assertEqual(len(products("arm99b", p)), 2)
            for profile in ("arm96", "win96", "unsupported"):
                with self.assertRaises(ValueError):
                    products(profile, p)
