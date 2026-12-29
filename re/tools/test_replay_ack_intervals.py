"""Exhaustive tiny schedules and counterexamples for endpoint reconstruction."""

from collections import defaultdict
from dataclasses import replace
from itertools import combinations_with_replacement, product
import unittest

import replay_ack_intervals as iv


def window(slots, stream):
    slots = [
        replace(s, times=tuple(t for t, kind, key in stream if (kind, key) == (s.kind, s.key)))
        for s in slots
    ]
    return iv.source.Window(1, 7, False, [], slots, list(stream), [])


def direct(slots, order, times):
    output = []
    for i, (s, t) in enumerate(zip(slots, times, strict=True)):
        local = (s.due, order.index(s.kind))
        received = (t, order.index("T"))
        output.append((*local, i, s.kind, s.key))
        if received > local:
            output.append((*received, i, s.kind, s.key))
    return tuple((t, tag, key) for t, _, _, tag, key in sorted(output))


class TestIntervals(unittest.TestCase):
    def test_complete_endpoints(self):
        tests = 0
        for kinds, due in product(product("LO", repeat=3), [(2, 4, 6), (3, 3, 4), (3, 5, 5)]):
            if any(a == b and x != y for a, b, x, y in zip(due, due[1:], kinds, kinds[1:])):
                continue
            slots = [iv.source.Slot(k, i, d, ()) for i, (k, d) in enumerate(zip(kinds, due))]
            observed = defaultdict(lambda: defaultdict(list))
            for times in combinations_with_replacement(range(2, 8), 3):
                if any(a == b and x != y for a, b, x, y in zip(due, due[1:], times, times[1:])):
                    continue
                for order in iv.ORDERS:
                    by_mode = observed[direct(slots, order, times)]
                    by_mode[order, "first"].append(times)
                    if all(t >= d - 1 for t, d in zip(times, due)):
                        by_mode[order, "previous"].append(times)
            for trace, expected in observed.items():
                w = window(slots, trace)
                for order, mode in product(iv.ORDERS, iv.MODES):
                    tests += 1
                    got = iv.bounds(w, order, mode)
                    valid = expected[order, mode]
                    self.assertEqual(bool(got), bool(valid))
                    if valid:
                        self.assertIn(got.hi, valid)
                        self.assertIn(got.lo, valid)
                        self.assertEqual(got.ambiguous, len(valid) > 1)
                        self.assertEqual(got.lo, tuple(map(min, zip(*valid))))
                        self.assertEqual(got.hi, tuple(map(max, zip(*valid))))
        self.assertGreater(tests, 2000)

    def test_forced_early_and_assumption(self):
        w = window([iv.source.Slot("L", 1, 5, ())], [(5, "L", 1)])
        wide = iv.bounds(w, "LOT", "first")
        narrow = iv.bounds(w, "LOT", "previous")
        self.assertEqual((wide.lo, wide.hi), ((2,), (4,)))
        self.assertEqual((narrow.lo, narrow.hi), ((4,), (4,)))
        self.assertEqual(wide.forced, (True,))
        self.assertFalse(narrow.ambiguous)
        self.assertTrue(iv.bounds(w, "TLO", "previous").ambiguous)

    def test_late_repeat_pins_singleton(self):
        slots = [iv.source.Slot("L", 1, 3, ()), iv.source.Slot("O", 2, 5, ())]
        a, b = (3, "L", 1), (5, "O", 2)
        w = window(slots, [a, (5, "L", 1), b])
        result = iv.bounds(w, "TLO", "first")
        self.assertEqual(result.lo, result.hi)
        self.assertEqual(result.lo, (5, 5))
        self.assertIsNone(iv.bounds(w, "OTL", "first"))
        impossible = window(slots, [a, b, (6, "L", 1)])
        self.assertFalse(any(iv.bounds(impossible, o, "first") for o in iv.ORDERS))

    def test_cut_can_narrow_the_same_file_order(self):
        slots = [iv.source.Slot("L", 1, 3, ())]
        a = (3, "L", 1)
        full = window(slots, [a])
        cut = replace(window(slots, [a, a]), cut=True)
        self.assertEqual(iv.source.choose([full]), "TLO")
        self.assertEqual(iv.source.choose([full, cut]), "LTO")
        for mode in iv.MODES:
            with self.assertRaisesRegex(ValueError, "narrow the file order"):
                iv.summary({"file": [full, cut]}, mode)

    def test_ties_partial_and_removal(self):
        slots = [iv.source.Slot("L", 1, 3, ()), iv.source.Slot("L", 2, 3, ())]
        w = window(slots, [(3, "L", 1), (3, "L", 2), (4, "L", 1), (5, "L", 2)])
        self.assertFalse(any(iv.bounds(w, o, "first") for o in iv.ORDERS))
        for invalid in (replace(w, cut=True), replace(w, removals=[(2, 1)])):
            with self.assertRaises(ValueError):
                iv.bounds(invalid, "LOT", "first")


if __name__ == "__main__":
    unittest.main()
