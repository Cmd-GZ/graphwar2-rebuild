"""Exhaustive tiny schedules and counterexamples for endpoint reconstruction."""

from collections import defaultdict
from dataclasses import replace
from itertools import combinations_with_replacement, product
from math import comb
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
        prefix = iv.source.prefix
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
                obs = prefix.observations(w)
                for order, mode in product(iv.ORDERS, iv.MODES):
                    tests += 1
                    got = iv.bounds(w, order, mode)
                    valid = expected[order, mode]
                    self.assertEqual(bool(got), bool(valid))
                    self.assertEqual(got.count() if got else 0, len(valid))
                    minimum, n = prefix.tally(w, obs, order, previous=mode == "previous")
                    self.assertEqual(n, len(valid))
                    costs = (sum(t < d for t, d in zip(plan, due)) for plan in valid)
                    self.assertEqual(minimum, min(costs, default=None))
                    if valid:
                        self.assertIn(got.hi, valid)
                        self.assertIn(got.lo, valid)
                        self.assertEqual(got.ambiguous, len(valid) > 1)
                        self.assertEqual(got.lo, tuple(map(min, zip(*valid))))
                        self.assertEqual(got.hi, tuple(map(max, zip(*valid))))
        self.assertGreater(tests, 2000)

    def test_tied_group_and_silent_arrivals(self):
        slots = [iv.source.Slot("L", i, 4, ()) for i in (1, 2)]
        w = window(slots, [(4, "L", 1), (4, "L", 2)])
        prefix = iv.source.prefix
        obs = prefix.observations(w)
        self.assertEqual(iv.bounds(w, "TLO", "previous").count(), 2)
        self.assertEqual(prefix.tally(w, obs, "TLO", ties=False, previous=True), (0, 3))
        w = window([slots[0], replace(slots[1], due=5)], [(4, "L", 1), (5, "L", 2)])
        # 3 x 4 choices as separate ranges, excluding (3,2), (4,2), (4,3).
        self.assertEqual(iv.bounds(w, "TLO", "first").count(), 9)
        self.assertEqual(iv.bounds(w, "TLO", "previous").count(), 4)

    def test_long_intervals_without_tick_enumeration(self):
        n, width = 80, 2**32 - 2
        # A common ceiling gives multisets of n ticks chosen from width ticks.
        slots = tuple(iv.source.Slot("L", i, i + 1, ()) for i in range(n))
        b = iv.Bounds(slots, (1,) * n, (width,) * n)
        self.assertEqual(b.count(), comb(width + n - 1, n))

    def test_equal_intervals_still_have_distinct_deadlines(self):
        slots = [iv.source.Slot("L", 1, 3, ()), iv.source.Slot("O", 2, 4, ())]
        w = window(slots, [(3, "L", 1), (4, "O", 2)])
        b = iv.bounds(w, "OTL", "first")
        self.assertEqual((b.lo, b.hi), ((2, 2), (3, 3)))
        self.assertEqual(b.count(), 3)

    def test_no_solution_is_not_a_unique_schedule(self):
        s = iv.source.Slot("L", 1, 2, ())
        # A silent receipt has to precede this first eligible tick.
        w = window([s], [(2, "L", 1)])
        self.assertIsNone(iv.bounds(w, "LOT", "previous"))
        # Letting one tied slot arrive by the deadline and one follow it
        # is only valid if we relax the same-receipt rule.
        slots = [iv.source.Slot("L", i, 4, ()) for i in (1, 2)]
        w = window(slots, [(4, "L", 1), (4, "L", 2), (5, "L", 2)])
        prefix = iv.source.prefix
        obs = prefix.observations(w)
        self.assertIsNone(iv.bounds(w, "TLO", "previous"))
        self.assertEqual(prefix.tally(w, obs, "TLO", previous=True), (None, 0))
        self.assertEqual(prefix.tally(w, obs, "TLO", ties=False, previous=True), (0, 2))

    def test_fixed_repeat_between_two_flexible_blocks(self):
        for m in (1, 2, 11, 1_000_000):
            a, b, c, d = m + 1, 2 * m + 1, 2 * m + 2, 3 * m + 3
            items = list(enumerate((a, a, b, c, d, d)))
            slots = [iv.source.Slot("L", i, t, ()) for i, t in items]
            stream = [(t, "L", i) for i, t in items]
            stream.insert(4, (c + 1, "L", 3))
            w = replace(window(slots, stream), start=0, end=d)
            # For each 1 <= x <= a, there are b-x+1 choices until b.
            # The repeat fixes the third group. The last has d-c choices.
            wide = (m + 1) ** 2 * (3 * m + 2) // 2
            self.assertEqual(iv.bounds(w, "TLO", "first").count(), wide)
            self.assertEqual(iv.bounds(w, "TLO", "previous").count(), 8)

    def test_validate_before_solving(self):
        slot = iv.source.Slot("L", 1, 3, (3,))
        w = window([slot], [(3, "L", 1)])
        for malformed in (
            replace(w, start=3), replace(w, end=2), replace(w, slots=[slot, slot]),
            replace(w, slots=[replace(slot, times=(3, 4))]),
            window([replace(slot, kind="X")], [(3, "X", 1)]),
        ):
            with self.subTest(w=malformed), self.assertRaises(ValueError):
                iv.bounds(malformed, "TLO", "first")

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
