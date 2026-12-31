"""Check the public room-exit ledgers without loading a game image."""

from collections import Counter
import csv
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import room_exit_arm as arm
import room_exit_drops as drops


def rows():
    with drops.TABLE.open(encoding="ascii") as f:
        fields, *cases = csv.reader(f, delimiter="\t")
    if fields != drops.FIELDS:
        raise ValueError(fields)
    return cases


class RoomExit(unittest.TestCase):
    def test_platforms(self):
        inputs = rows()
        drops.validate(inputs)
        self.assertEqual(
            Counter(row[0][0] for row in inputs), dict(l=11, w=10, m=19, a=1)
        )
        with self.assertRaisesRegex(ValueError, "slice"):
            drops.validate(inputs[:-1])
        with self.assertRaisesRegex(ValueError, "slice"):
            drops.validate(inputs[:-1] + inputs[:1])

    def test_distinguish_fields(self):
        for left, right in [
            ("queue", "handler"),
            ("modules", "name"),
            ("info", "flag"),
        ]:
            with self.subTest(left=left):
                inputs = rows()
                i, j = map(drops.FIELDS.index, (left, right))
                inputs[0][i], inputs[0][j] = inputs[0][j], inputs[0][i]
                with self.assertRaisesRegex(ValueError, "sites"):
                    drops.validate(inputs)

    def test_independent_controls(self):
        for owned, early, mode in [
            (False, True, "baseline"),
            (False, False, "borrowed"),
            (True, True, "earlyname"),
        ]:
            with self.subTest(mode=mode):
                arm.assert_profile(mode, owned, early)
                with self.assertRaisesRegex(
                    ValueError, "name lifetime" if owned else "message ownership"
                ):
                    arm.assert_profile("candidate", owned, early)
        arm.assert_profile("candidate", True, False)

    def test_worker_paths(self):
        with arm.TABLE.open(encoding="ascii") as f:
            inputs = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual(
            [(v["case"], int(v["players"]), int(v["entropy_offset"])) for v in inputs],
            [(k, n, rng) for k, n, rng, _ in arm.CASES],
        )
        self.assertEqual(len({v["case"] for v in inputs}), 14)
        self.assertEqual(sum(int(v["bytes"]) for v in inputs), 1719)
        for row in inputs:
            case = row["case"]
            if case in arm.HOLD:
                _, line, column = arm.HOLD[case]
                self.assertEqual(
                    (row["stop"], row["last"], row["publications"]),
                    (f"{line}:{column}", "location", "-"),
                )
            else:
                self.assertEqual((row["stop"], row["last"]), ("-", "port_tx:1>0"))
            if case in arm.HOLD or case == "last":
                self.assertEqual(
                    (row["bytes"], row["wire_sha256"], row["advertised_count"]),
                    ("0", "-", "-"),
                )
            else:
                self.assertRegex(row["wire_sha256"], r"^[0-9a-f]{64}$")
                self.assertGreater(int(row["bytes"]), 0)
                self.assertEqual(
                    int(row["advertised_count"]), int(case in ("one", "ten", "tenAlt"))
                )

    def test_bucket_order_and_published_counts(self):
        with arm.TABLE.open(encoding="ascii") as f:
            inputs = [
                row for row in csv.DictReader(f, delimiter="\t") if int(row["players"])
            ]
        self.assertEqual(len({row["bucket_ids"] for row in inputs}), 4)
        for row in inputs:
            n = int(row["players"])
            order = list(map(int, row["bucket_ids"].split(",")))
            self.assertCountEqual(order, arm.KEYS[:n])
            records = [
                tuple(map(int, record.split("/")))
                for record in row["publications"].split(",")
            ]
            self.assertEqual(records[:2], [(30, 0, n), (29, 0, n)])
            self.assertEqual([r[:2] for r in records[2:]], [(14, k) for k in order])
            start = n if row["case"] != "tenOther" else n - 1
            self.assertEqual(
                [r[2] for r in records[2:]], list(range(start, start - n, -1))
            )
            self.assertEqual(records[-1][2], int(row["advertised_count"]))


if __name__ == "__main__":
    unittest.main()
