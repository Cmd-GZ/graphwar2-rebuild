#!/usr/bin/env python3
"""Synthetic counterexamples and an independent tiny transport enumerator."""

from dataclasses import replace
from itertools import combinations_with_replacement, product
import unittest

import replay_confirmation_order as model
import replay_confirmation_prefix as prefix


def form(slots, log):
    slots = [
        replace(s, times=tuple(t for t, tag, key in log if (tag, key) == (s.kind, s.key)))
        for s in slots
    ]
    return model.Window(1, 7, False, [], slots, list(log), [])


def play(slots, order, times):
    """Execute all three observers in order at each step; filter pending acks."""
    pending = set(range(len(slots)))
    stream = []
    for t in range(2, 8):
        for tag in order:
            for i, s in enumerate(slots):
                if tag == "T":
                    if times[i] == t and i not in pending:
                        stream.append((t, s.kind, s.key))
                elif s.kind == tag and s.due == t:
                    pending.remove(i)
                    stream.append((t, s.kind, s.key))
    return tuple(stream)


class TestConfirmationOrder(unittest.TestCase):
    def test_removal_and_truncation_have_separate_witnesses(self):
        w = form([model.Slot("L", 11, 8, ())], [])
        model.validate(replace(w, cut=True))
        model.validate(replace(w, end=8, removals=[(5, 11)]))
        with self.assertRaisesRegex(ValueError, "removal across cut"):
            model.validate(replace(w, cut=True, removals=[(5, 11)]))

    def test_small_two_slot_exhaustion(self):
        # Include arrivals two or more ticks early. The latest silent assignment
        # must cover these projections too, even though it uses at most -1.
        tested = 0
        for a, b in product("LO", repeat=2):
            for d in range(4 if a == b else 5, 7):
                slots = [model.Slot(a, 11, 4, ()), model.Slot(b, 13, d, ())]
                feasible, nonnegative, constant = {}, {}, {}
                minima = {}
                for t, u in combinations_with_replacement(range(2, 8), 2):
                    if d == 4 and t != u:
                        continue
                    for o in model.ORDERS:
                        log = play(slots, o, (t, u))
                        feasible.setdefault(log, set()).add(o)
                        cost = int(t < 4) + int(u < d)
                        minima[log, o] = min(cost, minima.get((log, o), 3))
                        if t >= 4 and u >= d:
                            nonnegative.setdefault(log, set()).add(o)
                        if t - 4 == u - d:
                            constant.setdefault(log, set()).add(o)
                for log, expected in feasible.items():
                    tested += 1
                    window = form(slots, log)
                    model.validate(window)
                    local = prefix.observations(window)
                    for order in model.ORDERS:
                        self.assertEqual(prefix.bound(window, local, order), minima.get((log, order)))
                        self.assertEqual(
                            prefix.uniform(window, local, order), order in constant.get(log, ())
                        )
                    self.assertEqual(model.feasible(window), expected)
                    self.assertEqual(model.feasible(window, False), nonnegative.get(log, set()))
                    self.assertEqual(model.common_delay(window), constant.get(log, set()))
        self.assertGreater(tested, 60)

    def test_transport_order_and_joint_key(self):
        slots = [model.Slot("L", 1, 3, ()), model.Slot("O", 2, 4, ())]
        a, b = (3, "L", 1), (4, "O", 2)
        # Delayed A must arrive before the on-time singleton B is dequeued.
        w = form(slots, [a, (4, "L", 1), b])
        self.assertEqual(model.feasible(w), {"LTO", "TLO", "TOL"})
        # The same two late confirmations in reverse order are impossible.
        w = form(slots, [a, b, (6, "O", 2), (6, "L", 1)])
        model.validate(w)
        self.assertFalse(model.feasible(w))
        # Confirmed A is too late to let B pass silently on this ordered stream.
        w = form(slots, [a, b, (6, "L", 1)])
        self.assertFalse(model.feasible(w))

    def test_no_independent_window_choices(self):
        slots = [model.Slot("L", 1, 3, ()), model.Slot("L", 2, 4, ())]
        a, b = (3, "L", 1), (4, "L", 2)
        first = form(slots, [a, (4, "L", 1), b])
        second = form(slots, [a, a, b])
        self.assertTrue(model.feasible(first))
        self.assertTrue(model.feasible(second))
        self.assertFalse(model.feasible(second, early=False))
        self.assertFalse(model.choices([first, second]))
        with self.assertRaises(ValueError):
            model.choose([first, second])

    def test_immediate_silent_receipt(self):
        slots = [model.Slot("L", 1, 2, ())]
        w = form(slots, [(2, "L", 1)])
        self.assertEqual(model.common_delay(w), {"TLO", "TOL", "OTL"})
        self.assertEqual(model.feasible(w), model.common_delay(w))

    def test_missing_and_tied(self):
        slots = [model.Slot("L", 1, 3, ()), model.Slot("L", 2, 3, ())]
        a, b = (3, "L", 1), (3, "L", 2)
        tied = form(slots, [a, b, (4, "L", 1), (5, "L", 2)])
        self.assertFalse(model.feasible(tied))  # a shared deadline must co-arrive
        w = form(slots, [a])
        with self.assertRaises(ValueError):
            model.validate(w)
        model.validate(replace(w, removals=[(2, 2)]))
        for bad in (
            replace(w, cut=True, end=3),
            replace(w, removals=[(3, 2)]),
            form(slots, [a, a, a, b]),
            form(slots, [(4, "L", 1), b]),
            replace(w, slots=[slots[0], slots[0]]),
            form([slots[0], replace(slots[1], kind="O")], [a, (3, "O", 2)]),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                model.validate(bad)

    def test_prefix_ignores_proposed_receipts(self):
        window = form([model.Slot("L", 9, 4, ())], [(4, "L", 9)])
        fake = replace(window, slots=[replace(window.slots[0], times=(4, 4))])
        observed = prefix.observations(fake)
        self.assertEqual(prefix.bound(fake, observed, "LTO"), 1)
        self.assertEqual(prefix.bound(fake, observed, "TLO"), 0)
        with self.assertRaisesRegex(ValueError, "disagreement"):
            model.cross_check({"s": [fake]}, {})

    def test_prefix_expiry_and_erasure(self):
        w = form([model.Slot("L", 9, 4, ()), model.Slot("O", 7, 9, ())], [])
        gone = replace(w, removals=[(2, 9)], cut=True)
        obs = prefix.observations(gone)
        self.assertEqual(prefix.bound(gone, obs, "TLO"), 0)
        self.assertTrue(prefix.uniform(gone, obs, "LTO"))
        self.assertIsNone(prefix.bound(w, prefix.observations(w), "TLO"))
        with self.assertRaisesRegex(ValueError, "same tick"):
            prefix.observations(replace(gone, removals=[(4, 9)]))
        with self.assertRaisesRegex(ValueError, "outside"):
            prefix.observations(replace(w, stream=[(w.end + 1, "L", 9)]))

    def test_coarrival_is_a_separate_assumption(self):
        slots = [model.Slot("L", x, 4, ()) for x in [1, 2]]
        w = form(slots, [(4, "L", 1), (4, "L", 2), (5, "L", 2)])
        obs = prefix.observations(w)
        self.assertIsNone(prefix.bound(w, obs, "TLO"))
        self.assertEqual(prefix.bound(w, obs, "TLO", ties=False), 0)


if __name__ == "__main__":
    unittest.main()
