"""Fast projection and negative controls. Original-code tests run in teamwork_followup.py."""
import csv
import io
import unittest

import teamwork_followup as follow


class FollowupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = (follow.FIX / follow.TSV).read_bytes()
        cls.start = set(follow.classify(cls.data))

    def test_sample_and_extras(self):
        table = follow.classify(self.data)
        self.assertEqual(self.start, set(follow.projection()) | follow.EXTRAS.keys())
        self.assertEqual(table[0x6b4480]["layer"], "L6-m6-extra")
        self.assertEqual(table[0x6b8700]["name"], table[0x6db1a0]["name"])
        self.assertEqual(table[0x6db8d0]["name"], "tiny_http::common::StatusCode::default_reason_phrase")
        self.assertIn("EffectDrawer", table[0x419660]["name"])
        self.assertIn("floor", table[0x9302b0]["name"])
        follow.check_live(table)

    def test_content_controls(self):
        lines = self.data.splitlines(keepends=True)
        for altered in (lines[:-1], lines + [lines[-1]], [lines[0], lines[2], lines[1], *lines[3:]]):
            with self.assertRaises(ValueError):
                follow.classify(b"".join(altered))
        for before, after in [
                ("EffectDrawer", "ObstacleDrawer"), ("floor [f64]", "trunc [f64]"),
                ("na:std-mono", "na:other"), ("观测\t推断", "观测\t逐位"),
                ("0x6b4480\textra", "0x6b4480\tB")]:
            with self.subTest(before=before):
                altered = self.data.replace(before.encode(), after.encode(), 1)
                self.assertNotEqual(altered, self.data)
                with self.assertRaises(ValueError):
                    follow.classify(altered)

    def test_collision_and_denominator_controls(self):
        for n in range(4):
            args = [self.start.copy(), set(), set(), set()]
            args[n].symmetric_difference_update({0x6b4480})
            with self.assertRaisesRegex(ValueError, "0x6b4480"):
                follow.entries(follow.FIX.parent, *args)

    def test_selection_and_class_changes(self):
        rows = list(csv.DictReader(io.StringIO(self.data.decode()), delimiter="\t"))
        for cohort, size, changes in (("B", 92, 68), ("C", 9, 8), ("extra", 3, 3)):
            target = [r for r in rows if r["cohort"] == cohort]
            self.assertEqual(len(target), size)
            self.assertEqual(sum(r["cls"] != r["old_cls"] for r in target), changes)
            self.assertTrue(all(r["cls"].startswith("na:") for r in target))


if __name__ == "__main__":
    unittest.main()
