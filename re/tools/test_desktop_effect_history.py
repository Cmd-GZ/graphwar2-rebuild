"""Synthetic counterexamples for the historical effect traces."""

from unittest import TestCase

from desktop_effect_history import (
    CONTROL,
    MANAGER,
    QUEUE,
    Trial,
    check_insert,
    check_overwrite,
    check_writes,
)
from effect_replacement_history import SITES, OLD, check_sites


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


class ReplacementOrder(TestCase):
    def test_must_keep_key_and_metadata_even_when_rewriting_same_bytes(self):
        p = CONTROL - 32

        def emit(offset, n):
            return p + offset, n, 0, 1

        xy = [emit(8, 8), emit(16, 8)]
        wide = xy + [emit(24, 8)]
        split = xy + [emit(24, 4), emit(28, 1)]
        check_overwrite(wide, 44, p, True, 3)
        check_overwrite(split, 44, p, True, 4)
        for change in (
            emit(0, 4),
            emit(24, 8),
            (MANAGER + 72, 8, 1, 1),
            (CONTROL, 1, 0, 1),
        ):
            with self.assertRaises(ValueError):
                check_overwrite([change] + wide, 44, p, True, 4)
        for bad in (xy, split[:-1], xy + [emit(24, 9)]):
            with self.assertRaises(ValueError):
                check_overwrite(bad, 44, p, True, len(bad))
        with self.assertRaises(ValueError):
            check_overwrite(wide, 44, p, True, 2)

    def test_queue_read_and_return_are_separate_boundaries(self):
        p = CONTROL - 8
        loan = [(QUEUE + 16, 8, -1, 1), (QUEUE + 16, 8, 0, 2)]
        player = [(p + 4, 4, 0, 3)]
        entity = [(p + 4, 1, 0, 4)]
        check_overwrite(player + loan, 13, p, False, 1)
        check_overwrite(loan + entity, 56, p, False, 0)
        check_overwrite([], 56, p, True, 0)
        for tag, stores, busy, read in (
            (13, player + loan, False, 0),
            (13, loan + player, False, 0),
            (56, entity + loan, False, 1),
            (56, loan[:1] + entity + loan[1:], False, 0),
            (56, entity, True, 1),
        ):
            with self.assertRaises(ValueError):
                check_overwrite(stores, tag, p, busy, read)

    def test_only_constructor_may_be_absent_from_a_slice(self):
        check_sites(SITES, SITES)
        for tag, sites in SITES.items():
            check_sites({**SITES, tag: sites[1:]}, SITES)
            for j in range(1, len(sites)):
                with self.assertRaises(ValueError):
                    check_sites({**SITES, tag: sites[:j] + sites[j + 1 :]}, SITES)
        with self.assertRaises(ValueError):
            check_sites(OLD, SITES)
        with self.assertRaises(ValueError):
            check_sites(SITES, OLD)

    def test_no_insertion_markers_on_replacement(self):
        self.assertTrue(check_writes(13, False, "MIQnseQM", edit="I"))
        self.assertFalse(check_writes(56, True, "MQsenQIM", edit="I"))
        for seq in ("MLIQnseQM", "MILQnseQM", "MQnseQIM"):
            with self.assertRaises(ValueError):
                check_writes(44, False, seq, edit="I")
