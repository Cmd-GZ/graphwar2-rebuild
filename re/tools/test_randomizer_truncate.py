"""Trace controls independent of a running game or private input."""

import unittest

from randomizer_truncate import STORES, check_writes


class LengthWrites(unittest.TestCase):
    def test_exact_prefix_still_writes_length(self):
        for n, final in ((3, 3), (4, 3)):
            check_writes("player", "player", "complete", n, 0, final, [(1, final)])
            with self.assertRaises(AssertionError):
                check_writes("player", "player", "complete", n, 0, final, [])

    def test_empty_sequence_has_no_second_store(self):
        check_writes("player", "player", "empty", 0, 1, 1, [(1, 1)])
        with self.assertRaises(AssertionError):
            check_writes("player", "player", "empty", 0, 1, 1, [(1, 1), (2, 1)])

    def test_same_result_different_paths(self):
        prior = [(1, v) for v in (4, 5, 6)]
        now = [*prior, (2, 6)]
        for role, good, bad in (("player", now, prior), ("previous", prior, now)):
            check_writes("guest", role, "many", 3, 3, 6, good)
            with self.assertRaises(AssertionError):
                check_writes("guest", role, "many", 3, 3, 6, bad)

    def test_equal_lengths_at_distinct_sites(self):
        for target, (push, end) in STORES.items():
            self.assertNotEqual(push, end)
            check_writes(target, "original", "unary", 1, 1, 2, [(push, 2), (end, 2)])
            for other in ([(end, 2), (push, 2)], [(push, 2)] * 2):
                with self.assertRaises(AssertionError):
                    check_writes(target, "original", "unary", 1, 1, 2, other)


if __name__ == "__main__":
    unittest.main()
