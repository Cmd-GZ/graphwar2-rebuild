"""Check the archived player count projections without access to private originals."""

from csv import reader
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import player_count_history as p


def archived():
    with p.TABLE.open(encoding="ascii") as source:
        data = reader(source, delimiter="\t")
        if next(data) != p.HEADER:
            raise ValueError("ledger columns")
        return [
            tuple(int(s) if i in (5, 15, 16) else s for i, s in enumerate(row))
            for row in data
        ]


class PlayerCounts(unittest.TestCase):
    def test_archive(self):
        rows = archived()
        p.validate(rows)
        self.assertEqual(
            (sum(r[-3] for r in rows), sum(r[-2] for r in rows)), (1440, 351)
        )
        self.assertEqual(len(rows) * len(p.CASES), 1791)
        self.assertEqual(
            [n & 0xFFFFFFFF for n in p.CASES if n >= 2**32], [0, 7, 0xFFFFFFFF]
        )

    def test_linux_formatter(self):
        rows = {r[2]: r for r in archived() if r[0] == "l60" and r[5] == 8}
        self.assertEqual(set(rows), {"request", "connect", "periodic"})
        self.assertEqual(
            {r[9:15] + r[-1:] for r in rows.values()},
            {
                (
                    "0x925430",
                    "0x956870",
                    "0x9573d0",
                    "0x447530",
                    "0x0",
                    "0x0",
                    "0x1c0a34",
                )
            },
        )
        with p.TABLE.with_name("global_triage.tsv").open(encoding="utf8") as f:
            [marker] = [s.split("\t") for s in f if s.startswith("0x447530\t")]
        self.assertIn("TryFromIntError", marker[1])
        self.assertEqual(marker[6:9], ["na:std-mono", "spec-fmt", "L6-diagnostic"])

    def reject(self, role, column, value):
        rows = archived()
        i = next(i for i, r in enumerate(rows) if r[0] == "l60" and r[2] == role)
        r = rows[i]
        j = p.HEADER.index(column)
        rows[i] = r[:j] + (value,) + r[j + 1 :]
        with self.assertRaises(ValueError):
            p.validate(rows)

    def test_wrong_load(self):
        self.reject("lan", "width", 8)
        self.reject("request", "width", 4)

    def test_lost_guard(self):
        self.reject("connect", "guard", "0x0")
        self.reject("periodic", "stopped", 0)

    def test_wrong_debug(self):
        self.reject("connect", "fmt", "0x43ac80")
        self.reject("request", "size", "0x1")
        self.reject("periodic", "drop", "0x447530")

    def test_wrong_location(self):
        self.reject("room", "location", "0x956870")
        self.reject("periodic", "location", "0x956878")

    def test_duplicate_and_incomplete(self):
        rows = archived()
        for damaged in (rows[:-1], rows[:-1] + rows[:1]):
            with self.assertRaises(ValueError):
                p.validate(damaged)


if __name__ == "__main__":
    unittest.main()
