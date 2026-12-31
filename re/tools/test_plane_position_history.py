"""Counterexamples for position table probes. No game binaries required."""

from unittest import TestCase

from plane_constructor import ALLOC_FIRST, BORROW_FIRST, EARLY, compare_manager
from plane_position_history import CYCLIC, cases, check_closure, validate_sites
from position_erase import expected, validate


class PlanePositions(TestCase):
    def test_manager_pair_only_differs_at_constructor(self):
        reference = dict(
            new=BORROW_FIRST, get_position=1, get_all_positions=2, send_all_info_events=3
        )
        reordered = dict(reference, new=ALLOC_FIRST)
        compare_manager(reference, reordered)
        for wrong in (
            reference,
            dict(reordered, new=EARLY),
            dict(reordered, get_position=9),
            dict(reordered, send_all_info_events=9),
            dict(reordered, extra=1),
        ):
            with self.subTest(wrong=wrong), self.assertRaises(AssertionError):
                compare_manager(reference, wrong)
        with self.assertRaises(AssertionError):
            compare_manager(reordered, reordered)
        with self.assertRaises(AssertionError):
            compare_manager(dict(new=BORROW_FIRST), dict(new=ALLOC_FIRST))

    def test_ctor_owner(self):
        player = CYCLIC.replace("graphwarrust", "gw2_rebuild")
        before = player.replace(">::new::", ">::with_queue::")
        check_closure("linux99", [player], False)
        check_closure("linux99", [before], True)
        for names in ([before], [player, before], [player, player], []):
            with self.subTest(names=names), self.assertRaisesRegex(ValueError, "cyclic owner"):
                check_closure("linux99", names, False)

    def test_same_count_wrong_location(self):
        sites = {
            (81, 27),
            (111, 26),
            (112, 26),
            (116, 26),
            (120, 26),
            (124, 26),
            (133, 34),
            (142, 34),
            (144, 18),
        }
        self.assertEqual(validate_sites(sites, False)[-2:], ((142, 34), (144, 18)))
        for line, col in sites:
            wrong = sites - {(line, col)} | {(line, col + 1)}
            with (
                self.subTest(line=line),
                self.assertRaisesRegex(ValueError, "unexpected plane site"),
            ):
                validate_sites(wrong, False)

    def test_clear_inputs(self):
        separate, inline = (set(cases(method)) for method in (True, False))
        self.assertEqual((len(separate), len(inline)), (10, 12))
        self.assertIn((32, 0, 3, 0, False), separate)
        self.assertIn((32, 0, 3, 0, True), separate)
        self.assertLess(separate, inline)
        self.assertTrue(all(loan for _, _, _, loan, _ in inline - separate))

    def test_late_key_copy(self):
        for inline in (True, False):
            trace = expected(False, "hit", False, fused=inline)
            self.assertEqual(trace[:5], ["tag", "id", "lock", "poison?", "save"])
            self.assertEqual(
                expected(False, "poison", False, fused=inline),
                ["tag", "id", "lock", "poison?", "panic.poison"],
            )
            trace.insert(2, trace.pop(4))
            with self.assertRaisesRegex(AssertionError, "removal order"):
                validate(False, "hit", False, trace, fused=inline)

    def test_inlined_key_and_missing_id(self):
        hit = expected(False, "hit", False, fused=True)
        miss = expected(False, "miss", False, fused=True)
        self.assertEqual(hit[-4:], ["group", "register.remove", "length--", "unlock"])
        self.assertEqual(miss[-3:], ["group", "absent", "unlock"])
        with self.assertRaisesRegex(AssertionError, "removal order"):
            validate(False, "miss", False, hit, fused=True)
        with self.assertRaisesRegex(AssertionError, "removal order"):
            validate(False, "hit", False, hit, fused=False)
