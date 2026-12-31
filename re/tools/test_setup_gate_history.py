"""Small, offline ordering controls for the setup trace and room comparison."""

import unittest
from setup_gate_history import cases, plan, sites_for
from setup_gate_room import compare


class SetupGate(unittest.TestCase):
    def test_inputs(self):
        rows = cases()
        self.assertEqual((len(rows), sum(r["started"] for r in rows)), (192, 48))
        self.assertEqual(sum(r["started"] and r["phase"] == 1 for r in rows), 6)
        self.assertEqual(
            sum(
                "pending"
                in plan(r["soldiers"], r["targets"], "original", r["pending"], False)
                for r in rows
            ),
            96,
        )

    def test_lookup_miss(self):
        for i, role in enumerate("MST"):
            expected = ["get" + x for x in "MST"[: i + 1]] + ["fail"]
            self.assertEqual(
                plan([0], [1], "candidate", 0, False, "missing" + role), expected
            )

    def test_check_precedes_id_on_failure(self):
        for mode in ("candidate", "refs", "baseline"):
            self.assertEqual(
                plan([0], [1], mode, 0, False, "busyM"),
                ["getM", "getS", "getT", "+S", "fail"],
            )
            self.assertEqual(
                plan([], [1], mode, 0, False, "busyM")[-3:], ["-S", "+T", "fail"]
            )
            result = plan([0], [1], mode, 0, False)
            self.assertEqual(
                result.index("id50") - result.index("+M"),
                1 if mode == "candidate" else -1,
            )

    def test_complete_pair_still_borrows_targets(self):
        for mode in ("baseline", "original", "candidate"):
            got = plan([0, 1], [], mode, 1, False, "busyT")
            self.assertEqual(got[-2:], ["-S", "fail"])
            self.assertNotIn("pending", got)
        for control in ("early", "first"):
            self.assertNotIn("fail", plan([0, 1], [], control, 1, False, "busyT"))

    def test_cleanup_order(self):
        both = plan([0, 1, None], [None], "candidate", 0, True)
        self.assertIn("id100", both)
        self.assertEqual(
            both[-13:],
            [
                "-T",
                "dropT",
                "dropS",
                "dropM",
                "pending",
                "+W",
                "+Q",
                "+W",
                "terrain",
                "-W",
                "start",
                "-W",
                "-Q",
            ],
        )
        skip = plan([0], [None], "candidate", 0, False)
        self.assertNotIn("pending", skip)
        self.assertNotIn("terrain", skip)

    def test_position_and_order(self):
        self.assertEqual(
            [
                a - c
                for (a, b), (c, d) in zip(
                    sites_for("candidate"), sites_for("original"), strict=True
                )
                if b == d
            ],
            [489] * 7,
        )
        self.assertEqual(
            [
                a != b
                for a, b in zip(sites_for("candidate"), sites_for("refs"), strict=True)
            ],
            [False] * 3 + [True, False, True, False],
        )

    def test_room_trace_requires_order(self):
        ref = [
            (192, 48, 496, 96, "direct"),
            (0, 0, 0, 0, "rejected"),
            (24, 6, 62, 12, "leader"),
        ]
        compare(ref, ref, "candidate")
        changed = ref[:2] + [(24, 6, 62, 12, "permuted")]
        with self.assertRaises(ValueError):
            compare(ref, changed, "candidate")
        with self.assertRaises(ValueError):
            compare(ref, ref, "refs")
