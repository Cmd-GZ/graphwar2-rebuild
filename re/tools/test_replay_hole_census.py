"""Counterexamples for the last-blocker and all-explosion projections."""

from collections import Counter
from hashlib import sha256
import unittest

import replay_hole_census as h

A, B = (1.0, 2.0), (3.0, 4.0)


def shot(owner, point, at):
    return [
        (0, "FunctionActive", {"owner_id": owner}),
        (
            0,
            "EffectInfo",
            dict(effect_type="ExplosionEffect", pos_x=point[0], pos_y=point[1], start_tick=at),
        ),
    ]


def change(x, y):
    return dict(kind="EffectInfo", path="EffectInfo.pos_x", observed=str(x), ours=str(y))


def project(deliveries, diffs=(), blocked=B, *, window=None, final=True, last=20, stats=None):
    if window is None:
        window = shot(1, A, 20) + shot(2, B, 10)
    row = dict(
        blocked=blocked,
        owners=[v["owner_id"] for _, k, v in window if k == "FunctionActive"],
        content_ok=not diffs,
        diffs=diffs,
        obs_destroy=[p for _, p in deliveries],
        obs_destroy_in_window=0,
        our_destroy_in_window=0,
    )
    return h.classify(
        row,
        window,
        [(t, h.pair(p)) for t, p in deliveries],
        final,
        last,
        stats if stats is not None else Counter(),
    )


class IsolatedProjection(unittest.TestCase):
    def test_last_hit_hides_an_earlier_miss(self):
        stats = Counter()
        result = project(
            [(10, B), (10, B), (19, A), (21, A)], [change(1, 1.0000000000000002)], stats=stats
        )
        self.assertEqual(result, ("earlier_miss", 2, 1, 0))
        self.assertEqual(stats["first_order_differs"], 1)
        self.assertEqual(stats["last_blocker_hits"], 1)
        self.assertEqual(stats["matching_points"], 1)
        self.assertEqual(stats["all_points_match"], 0)
        self.assertEqual(stats["repeat_same_tick"], 1)
        self.assertEqual(stats["repeat_later"], 1)
        self.assertEqual(stats["one_tick_early"], 1)

    def test_last_blocker_is_not_necessarily_the_last_shot(self):
        stats = Counter()
        self.assertEqual(project([(20, A)], blocked=A, stats=stats), ("all_match", 1, 0, 0))
        self.assertEqual(stats["last_blocker_not_last_shot"], 1)
        with self.assertRaisesRegex(ValueError, "shot order"):
            project([(10, B), (20, A)], blocked=A)

    def test_other_effects_cannot_claim_the_same_scalar(self):
        other = (0, "EffectInfo", dict(effect_type="SparkEffect", pos_x=1.0, pos_y=-3.5))
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            project([(10, B)], [change(1, 2)], window=[other] + shot(1, A, 20) + shot(2, B, 10))

    def test_duplicate_point_and_truncated_or_repeated_field(self):
        diff = change(1, 2)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            project([(20, A)], window=shot(1, A, 20) + shot(2, A, 10))
        with self.assertRaisesRegex(ValueError, "truncated"):
            project([(10, B)], [diff] * 16)
        with self.assertRaisesRegex(ValueError, "repeated"):
            project([(10, B)], [diff, diff])
        with self.assertRaisesRegex(ValueError, "unrelated"):
            project([(10, B)], [change(1.0000000000000002, 2)])

    def test_signed_zero_has_a_distinct_projection(self):
        p = (0.0, 1.5)
        q = (-0.0, 1.5)
        self.assertNotEqual(h.pair(p), h.pair(q))
        result = project([(10, q)], [change(-0.0, 0.0)], blocked=p, window=shot(1, q, 10))
        self.assertEqual(result, ("last_miss", 1, 1, 0))

    def test_cut_requires_end_of_file_before_the_only_explosion(self):
        self.assertEqual(project([], window=shot(2, B, 10), last=7), ("cut", 0, 0, 3))
        for final, last in [(True, 10), (True, 11), (False, 7)]:
            with self.subTest(final=final, last=last), self.assertRaises(ValueError):
                project([], window=shot(2, B, 10), final=final, last=last)
        with self.assertRaises(ValueError):
            project([], last=7)

    def test_delayed_only_or_ambiguous_or_out_of_order(self):
        with self.assertRaisesRegex(ValueError, "without blocker"):
            project([(10, B)], blocked=None)
        for deliveries in [[(8, B)], [(10, B)] * 3, [(20, A), (10, B)], [(10, (3.0, 4.1))]]:
            with self.subTest(deliveries=deliveries), self.assertRaises(ValueError):
                project(deliveries)

    def test_cross_hit_is_ambiguous_even_when_set_membership_succeeds(self):
        other = (3.0, 2.0)
        with self.assertRaisesRegex(ValueError, "cross-hit"):
            project(
                [(10, other), (20, A)],
                [change(1, 2), change(3, 1)],
                blocked=A,
                window=shot(1, A, 20) + shot(2, other, 10),
            )


class FixedTrialJoin(unittest.TestCase):
    def test_no_trial_splicing_and_no_missing_votes(self):
        yes, no = [True] * 4, [False] * 4
        raw = {("x", j): {"owners": [7]} for j in (0, 2)}
        entries = [(key, ([yes, no], 0, 1)) for key in raw]
        digest = sha256(b"".join(h.ph.line([*key, 0, 1, [yes, no]]) for key in raw)).hexdigest()
        joint = sha256(h.ph.line(["x", [1] * 4])).hexdigest()
        ref = dict(verdict_sha256=digest, joint_sha256=joint)
        totals, common = h.forecasts(raw, entries, ref)
        self.assertEqual(totals["x", 2], (1, 2, True))
        self.assertEqual(common["x"], list(h.br.ROUTES))
        for bad in [
            entries[:1],
            entries * 2,
            entries[::-1],
            [entries[0], (("x", 2), ([no, yes], 0, 1))],
            [entries[0], (("x", 2), ([yes, no], 1, 1))],
            [entries[0], (("x", 2), ([yes, no], 0, 2))],
            [entries[0], (("x", 2), ([yes, no], True, 1))],
        ]:
            with self.subTest(entries=bad), self.assertRaises(ValueError):
                h.forecasts(raw, bad, ref)
        with self.assertRaisesRegex(ValueError, "whole-game mismatch"):
            h.forecasts(raw, entries, {**ref, "joint_sha256": "0" * 64})


if __name__ == "__main__":
    unittest.main()
