"""Exercise archived callback traces without proprietary game images."""

from collections import Counter
from csv import DictReader
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import room_registration_history as room
import player_count_history as counts


def project(trace):
    held = Counter()
    active = 0
    publishes = []
    for code in trace:
        if code == "A":
            active += 1
        elif code == "F":
            active -= 1
        elif code == "C":
            publishes.append((active, tuple(held[k] for k in "MSR")))
        elif code.upper() in ("M", "S", "R"):
            held[code.upper()] += 1 if code.isupper() else -1
        else:
            raise ValueError(code)
    return publishes, active, tuple(held[k] for k in "MSR")


def rows(path):
    with path.open(encoding="ascii") as f:
        return list(DictReader(f, delimiter="\t"))


class RoomRegistration(unittest.TestCase):
    def test_archive(self):
        ledger = rows(room.TABLE)
        self.assertEqual(len(ledger), 41)
        self.assertEqual(len({(r["build"], r["arch"]) for r in ledger}), 41)
        self.assertEqual(Counter(r["sites"] for r in ledger), {"1": 16, "9": 25})
        for r in ledger:
            first, last = (int(r[k], 16) for k in ("begin", "end"))
            self.assertLess(int(r["owner"], 16), first)
            self.assertTrue(first < int(r["template_drop"], 16) < last)
            self.assertEqual(
                [int(r[k]) for k in ("allocs", "events", "peak", "reads")],
                [10, 9, 11, 27],
            )
            self.assertEqual(r["timeline"], room.expected("boxed"))

    def test_publisher_is_room_count_reader(self):
        addresses = {
            (r["build"], r["arch"]): r["owner"]
            for r in rows(counts.TABLE)
            if r["path"] == "room"
        }
        self.assertEqual(
            {(r["build"], r["arch"]): r["callback"] for r in rows(room.TABLE)},
            addresses,
        )

    def test_nine_distinct_names(self):
        src = (room.TABLE.parents[2] / "src/graphwar_game_server.rs").read_text()
        body = (
            src.split("pub const ROOM_INFO_UPDATE_EVENTS:", 1)[1]
            .split("= [", 1)[1]
            .split("];", 1)[0]
        )
        self.assertEqual(tuple(re.findall(r'"([a-z_]+)"', body)), room.EVENTS)
        self.assertEqual(len(set(room.EVENTS)), 9)

    def test_registration_counts(self):
        publishes, active, counts = project(room.expected("boxed"))
        self.assertEqual(publishes, [(i + 1, (i + 2,) * 3) for i in range(1, 10)])
        self.assertEqual((active, counts), (9, (9, 9, 9)))

    def test_omitting_outer_clones_preserves_final_counts(self):
        publishes, active, counts = project(room.expected("single"))
        self.assertEqual(publishes[-1], (10, (10, 10, 10)))
        self.assertEqual((active, counts), (9, (9, 9, 9)))

    def test_stack_template_preserves_peak(self):
        publishes, active, counts = project(room.expected("stack"))
        self.assertEqual(publishes[-1], (9, (11, 11, 11)))
        self.assertEqual((active, counts), (9, (9, 9, 9)))
        self.assertNotIn("AMSRC", room.expected("stack"))

    def test_extra_live_template(self):
        without_drop = room.expected("boxed").replace("msrF", "")
        self.assertEqual(project(without_drop)[1:], (10, (10, 10, 10)))
        with self.assertRaises(ValueError):
            room.expected("unknown")


if __name__ == "__main__":
    unittest.main()
