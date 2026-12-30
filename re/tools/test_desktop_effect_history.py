"""Synthetic counterexamples for the historical effect traces."""

from unittest import TestCase

from desktop_effect_history import CONTROL, QUEUE, Trial, check_insert, check_writes


class Sequences(TestCase):
    def test_order_by_event_and_destination(self):
        for first, queue in ((True, "QnseQ"), (False, "QsenQ")):
            for tag in (13, 44, 56):
                before, after = "MLI" + queue + "M", "M" + queue + "LIM"
                valid, wrong = (after, before) if tag == 56 else (before, after)
                self.assertEqual(check_writes(tag, False, valid), first)
                with self.assertRaisesRegex(ValueError, "write sequence"):
                    check_writes(tag, False, wrong)
                if first:
                    with self.assertRaisesRegex(ValueError, "write sequence"):
                        check_writes(tag, True, valid)
                else:
                    self.assertFalse(check_writes(tag, True, valid))

    def test_reject_interrupted_slot(self):
        for bad in ("MLIQsneQM", "MLIQQsenM", "MLIQsQenM", "MLIQsenQ"):
            with self.assertRaisesRegex(ValueError, "write sequence"):
                check_writes(44, False, bad)

    def test_reject_partial_or_late_fields(self):
        p = CONTROL - 32
        key = (p, 4, 0, 1)
        xy = (p + 8, 16, 0, 2)
        rest = (p + 24, 5, 0, 3)
        loan = [(QUEUE + 16, 8, -1, 4), (QUEUE + 16, 8, 0, 5)]
        check_insert([key, xy, rest] + loan, 44, p, busy=False)
        check_insert([key, xy, rest], 44, p, busy=True)
        for bad in (
            [key, xy] + loan,
            [key] + loan + [xy, rest],
            [key, xy],
            [key, xy, (p + 24, 9, 0, 3)] + loan,
        ):
            with self.assertRaises(ValueError):
                check_insert(bad, 44, p, busy=False)
        entity = (CONTROL - 8, 5, 0, 2)
        check_insert(loan + [entity], 56, CONTROL - 8, busy=False)
        with self.assertRaises(ValueError):
            check_insert([entity] + loan, 56, CONTROL - 8, busy=False)

    def test_reject_slot_holes_and_overlaps(self):
        slot = QUEUE + 256
        trial = Trial.__new__(Trial)
        trial.bucket = CONTROL - 8
        trial.t = 13
        for start in (35, 37):
            trial.writes = [(slot, 36, 0, 1), (slot + start, 72 - start, 0, 2)]
            with self.assertRaisesRegex(ValueError, "duplicate|coverage"):
                trial.order(False, slot)
