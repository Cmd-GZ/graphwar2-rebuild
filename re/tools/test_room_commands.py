"""Portable checks for the Windows command data, including length boundaries."""

from csv import DictReader
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import room_command_history as cmd


def rows():
    with cmd.TABLE.open(encoding="ascii", newline="") as file:
        return list(DictReader(file, delimiter="\t"))


class RoomCommands(unittest.TestCase):
    def test_versions(self):
        history = rows()
        cmd.validate(history)
        self.assertEqual(sum(int(row["calls"]) for row in history), 1176)
        self.assertEqual(sum(int(row["messages"]) for row in history), 390)
        self.assertEqual(
            [r["build"] for r in history if r["cache"] == "none"],
            ["w45", "w47", "w48", "w50"],
        )

    def test_text_is_not_enough(self):
        self.assertEqual(cmd.name_layout(0, "candidate"), (5, 5))
        self.assertEqual(cmd.name_layout(3, "candidate"), (5, 10))
        self.assertEqual(cmd.name_layout(3, "baseline"), (8, 8))
        self.assertEqual(cmd.name_layout(5, "candidate"), (5, 10))
        self.assertEqual(cmd.name_layout(6, "candidate"), (5, 11))
        self.assertEqual(cmd.name_layout(6, "interpolated"), (10, 20))
        self.assertEqual(cmd.name_layout(11, "candidate"), (5, 16))
        self.assertEqual(cmd.name_layout(11, "baseline"), (8, 16))

    def test_reject_mixed_families_and_unsupported_claims(self):
        for tag, key, value in (
            ("w45", "cache", "+48"),
            ("w53a", "family", "short"),
            ("w60", "calls", "117"),
            ("w57", "messages", "27"),
            ("w54", "send", "0"),
            ("w47", "build", "w48"),
            ("w60", "length_caps", "3/8"),
        ):
            with self.subTest(tag=tag, key=key):
                history = rows()
                row = next(r for r in history if r["build"] == tag)
                if key == "length_caps":
                    value = row[key].replace("3/10", value, 1)
                row[key] = value
                with self.assertRaises(ValueError):
                    cmd.validate(history)
