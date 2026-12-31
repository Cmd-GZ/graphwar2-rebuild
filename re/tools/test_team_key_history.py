"""Negative controls for the team-key representation checks."""

from unittest import TestCase
from team_key_history import check_access, check_write, seed, BYTE, REFERENCE


class TestTeamKey(TestCase):
    def test_field_and_discriminant_are_separate(self):
        for k in (0, 1):
            b = bytes([k])
            wide = b.ljust(8, b"\0")
            check_write([(0, 1)], [wide], k, 8)
            check_write([(0, 1)], [b], k, 1)
            for seen, sent in [
                ([(0, 8)], [wide]),
                ([(1, 1)], [wide]),
                ([(0, 1)], [b]),
                ([(0, 1)], [wide, wide]),
                ([(0, 1)], [wide[:-1] + b"\1"]),
            ]:
                with self.assertRaises(ValueError):
                    check_write(seen, sent, k, 8)

    def test_prepared_and_rebuilt_buckets_differ(self):
        for k, (a, b) in enumerate(zip(REFERENCE, BYTE, strict=True)):
            slot, other = a & 31, b & 31
            self.assertNotEqual(slot, other)
            base = -32 * (slot + 1)
            seen = [(slot, 8), (base, 1), (base + 24, 8)]
            check_access(seen, k, slot, True)
            for bad in [
                seen[:1],
                [(other, 8), (base, 1)],
                seen[:1] + [(base, 8)],
                seen + [(base + 32, 8)],
                seen + [(base, 1)],
            ]:
                with self.assertRaises(ValueError):
                    check_access(bad, k, slot, True)
            check_access(seen[:1], k, slot, False)
            with self.assertRaises(ValueError):
                check_access(seen, k, slot, False)

    def test_colliding_slots_are_not_a_valid_control(self):
        class Sink:
            def mem_write(self, p, data):
                pass

        with self.assertRaisesRegex(ValueError, "colliding test setup"):
            seed(Sink(), {0: 1, 1: 33})
