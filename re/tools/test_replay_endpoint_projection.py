"""Synthetic controls for endpoint comparisons. No original inputs, files or binaries."""

from collections import Counter, defaultdict
from hashlib import sha256
from math import inf, nextafter
from struct import pack
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import replay_endpoint_projection as ep


class ClipComparisonTests(unittest.TestCase):
    def test_direction(self):
        for sign in (1, -1):
            for edge in (1.0, -1.0):
                inner = nextafter(edge, -sign * inf)
                self.assertEqual(ep.kind(inner, edge, sign), "inner_ulp")
                self.assertEqual(
                    ep.kind(nextafter(inner, -sign * inf), edge, sign), "other_small"
                )
                self.assertEqual(ep.kind(edge - sign, edge, sign), "over_1e-9")
                self.assertEqual(ep.kind(edge, edge, sign), "same")
                with self.assertRaises(AssertionError):
                    ep.kind(inner, edge, -sign)

    @staticmethod
    def compare(
        sign, *, count_ok=True, causal=True, gap=1, tx_error=0, corrupted=False
    ):
        tx = sign * 2.0
        decoded = tx
        for _ in range(gap):
            decoded = nextafter(decoded, -sign * inf)
        x, y, last = 0.0, 0.0, sign * 1.0
        start = pack("<dd", x, y)
        kept = pack("<dd", last, 1.0)
        tail = pack("<dd", tx, tx)

        def sample(lib, sx, sy, edge):
            if edge == tx:
                return start + kept + tail
            return (
                start + (pack("<dd", last, 0.0) if corrupted else kept)
                if count_ok
                else start
            )

        data = (0, x.hex(), y.hex(), tx.hex(), (tx + tx_error).hex())
        stats = defaultdict(Counter)
        ep.analyze_selected(
            {data: 2},
            sample,
            x,
            y,
            last,
            decoded,
            sign,
            "right" if sign > 0 else "left",
            "different",
            causal,
            sha256(),
            stats,
        )
        return stats

    def test_same_start_single_component(self):
        for sign, side in [(1, "right"), (-1, "left")]:
            stats = self.compare(sign)
            self.assertEqual(stats["end_only.different"], {side + ".in.-1": 1})
            self.assertEqual(
                stats["sample"], {"distinct_tuples": 1, "slot_conditions": 2}
            )
            self.assertEqual(stats["count_diff.different"], {"-1": 1})

    def test_reject_false_causality_and_wrong_prefix(self):
        for delta in (
            dict(count_ok=False),
            dict(causal=False),
            dict(gap=2),
            dict(tx_error=1),
            dict(corrupted=True),
        ):
            with self.subTest(delta=delta), self.assertRaises(AssertionError):
                self.compare(1, **delta)

    def test_tighter_can_leave_an_empty_vector(self):
        # Stub only the codec so the boundary check can run on CI.
        raw = pack("<dd", 1.0, 2.0)
        instant = ep.points_event(37, 1.0, 2.0, 1.0)
        client = SimpleNamespace(decode_event=lambda wire, tag: bytes(instant))
        native = SimpleNamespace(client=client)

        def sample(lib, x, y, end):
            return b"" if end < 1.0 else raw

        def trial(wire):
            return ep.adjacent(
                native, (37,), wire, 1, 1.0, 2.0, 1.0, 1.0, sample, sha256()
            )

        with patch.object(ep, "encode", lambda n, e: bytes(e)):
            self.assertEqual(trial(bytes(instant)), (1, 0, True))
            with self.assertRaises(AssertionError):
                trial(bytes(instant)[:-1])

    def test_intermediate_drift_can_be_hidden_at_both_ends(self):
        start = pack("<dd", 0.0, 0.0)
        end = pack("<dd", 2.0, 3.0)

        def sample(lib, sx, sy, edge):
            return start + pack("<dd", 1.0, nextafter(2.0, inf) if lib else 2.0) + end

        coords = tuple(value.hex() for value in (0.0, 0.0, 2.0, 3.0))
        stats = defaultdict(Counter)
        ep.analyze_selected(
            {(0, *coords): 3, (2, *coords): 2},
            sample,
            0.0,
            0.0,
            2.0,
            2.0,
            1,
            "right",
            "same",
            False,
            sha256(),
            stats,
        )
        self.assertEqual(stats["equal_xy"], {"same.all": 1})
        self.assertEqual(stats["equal_all"], {"same.some": 1})
        self.assertEqual(stats["equal_xy_changed_interior"], {"same.some": 1})


if __name__ == "__main__":
    unittest.main()
