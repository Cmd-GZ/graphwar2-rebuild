"""Exercise the lifetime comparator without a game or profile."""
import json
import unittest

from player_lifetime_scene import check, expected


class AvatarLifetime(unittest.TestCase):
    def test_reference_shape(self):
        rows = expected()
        self.assertEqual(len(rows), 14)
        self.assertEqual(len(rows[1][1]), 76)
        self.assertEqual(len(rows[-1][1][2]), 8)
        check(rows, "synthetic")

    def reject(self, *changes):
        for change in changes:
            # Independent rows, including arrays shared by the expected-value builder.
            rows = json.loads(json.dumps(expected()))
            change(rows)
            with self.subTest(case=change.__code__.co_firstlineno):
                with self.assertRaises(ValueError):
                    check(rows, "synthetic")

    def test_early_connection_or_full_row(self):
        self.reject(
            lambda r: r[1][1][0].__setitem__(1, 3),
            lambda r: r[1][1][1].__setitem__(4, [0]),
            lambda r: r[1][1][20].__setitem__(2, True),
            lambda r: r[1][1][41].__setitem__(2, "wrong"),
            lambda r: r[1][1].pop(42),
            lambda r: r[-1][1][2][2].__setitem__(5, []),
        )

    def test_shop_reused_dropped_too_early_or_retained(self):
        self.reject(
            lambda r: r[1][1][21].__setitem__(-1, [False, 0, 0, 0]),
            lambda r: r[1][1][22].__setitem__(-1, [True, 1, 1, 1]),
            lambda r: r[1][1][22].__setitem__(-1, [True, 2, 2, 2]),
            lambda r: r[-1][1][2][3].__setitem__(-1, [True, 42, 1, 1]),
            lambda r: r[-1][1].__setitem__(-1, [False, 42, 0, 1]),
        )

    def test_switch_and_teardown(self):
        self.reject(
            lambda r: r[7][1].__setitem__(4, False),
            lambda r: r[7][1].__setitem__(4, 1),
            lambda r: r[7][1].__setitem__(5, [216, 216, 1]),
            lambda r: r[7][1].__setitem__(9, 41),
            lambda r: r[7][1][10].__setitem__(1, [0]),
            lambda r: r[7][1].__setitem__(-2, 75),
            lambda r: r[7][1].__setitem__(-1, 125),
            lambda r: r[-1][1][2].reverse(),
            lambda r: r[-1][1].__setitem__(0, [1, 1, 215]),
            lambda r: r[-1][1].__setitem__(1, 1),
            lambda r: r.pop(),
        )


if __name__ == "__main__":
    unittest.main()
