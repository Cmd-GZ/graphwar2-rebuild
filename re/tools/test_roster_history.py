"""Reject changes to roster order, guards or payloads when the return value matches."""

from unittest import TestCase
from roster_history import expect, pins, OWNER
from roster_room import changed, compare
from roster_arm import compare as compare_arm


class TestRoster(TestCase):
    def test_team_switch_tracks_bucket_order(self):
        soldiers = {1: OWNER, 3: 7, 5: OWNER}
        args = dict(teams={OWNER: 1, 5: 1}, soldiers=soldiers)
        a = expect("change", [5, 3, 1], **args)
        self.assertEqual([k for k, _ in a[1]], [24, 61, 24, 24])
        self.assertEqual(a[1][2][1], b"\x05\0\0\0\0")
        self.assertEqual(a[1][3][1], b"\1\0\0\0\0")
        self.assertNotIn(3, a[3])
        b = expect("change", [1, 3, 5], **args)
        self.assertNotEqual(a[1], b[1])
        self.assertEqual(a[3], b[3])
        for mode in ("read", "short"):
            c = expect("change", [5, 3, 1], mode=mode, **args)
            self.assertEqual(a[1:], c[1:])
            self.assertNotEqual(a[0], c[0])
        self.assertEqual(pins("change", "read"), pins("change", "candidate"))

    def test_count_limit_is_checked_before_id_allocation(self):
        opts = dict(players=dict.fromkeys(range(10), 3), seed=0xFFFFFFFF)
        ok = expect("join", [], **opts)
        bad = expect("join", [], mode="full", **opts)
        self.assertEqual(ok[1], [])
        self.assertNotIn("id", ok[0])
        self.assertEqual(ok[-2:], (None, 0xFFFFFFFF))
        self.assertEqual(bad[-2:], (0xFFFFFFFF, 0))
        self.assertEqual(pins("join", "candidate"), pins("join", "full"))

    def test_absent_owner_does_not_skip_removal(self):
        empty = expect("remove", [])
        miss = expect("remove", [], players={7: 10})
        self.assertEqual(empty[1], miss[1])
        self.assertNotIn("=P", empty[0])
        self.assertIn("=P", miss[0])
        self.assertEqual(miss[6], [OWNER])
        peer = expect("remove", [], players={7: 10, OWNER: 20})
        self.assertEqual([k for k, _ in peer[1]], [72, 14])
        self.assertEqual(peer[1][0][1], b"\x14\0\0\0\x0a\0\0\0")

    def test_comparison_includes_random_cursor_and_guard_position(self):
        writes = (("Sb", 1), ("Tb", -1), ("Tb", 0), ("Sb", 0))
        early = changed("short", "change", writes)
        self.assertEqual(early[1], ("Sb", 0))
        row = ("change", (b"event",), writes, 4)
        self.assertEqual(compare([row], [row], "candidate"), 0)
        for other in (
            (),
            [row, row],
            [row[:-1] + (5,)],
            [row[:2] + (early, 4)],
            [("change", (b"event ",), writes, 4)],
        ):
            with self.assertRaises(ValueError):
                compare([row], other, "candidate")

    def test_body_check_binds_call_targets_and_location_order(self):
        old = ([1, 2], [(2, 20, {"a"}), (4, 20, {"a"})], [(3, 1), (7, 0)])
        relocated = [(2, 44, {"a"}), (4, 44, {"a"})]
        self.assertEqual(compare_arm(old, (old[0], relocated, old[2])), 1)
        for body in [
            ([1, 3], relocated, old[2]),
            (old[0], relocated, [(3, 0), (7, 1)]),
            (old[0], [(2, 20, {"a"}), (4, 21, {"a"})], old[2]),
            (old[0], [(2, 20, {"a"}), (4, 20, {"b"})], old[2]),
        ]:
            with self.assertRaises(ValueError):
                compare_arm(old, body)
