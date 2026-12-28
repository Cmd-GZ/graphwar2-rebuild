"""Validate save classifications without supplying original or private replay data."""
import gzip
import json
import unittest

from replay_save_collision import check_campaign, contents, state, title


def blob(events):
    data = b"".join(json.dumps({"event": e, "tick": i}).encode() + b"\n" for i, e in enumerate(events))
    return gzip.compress(data, mtime=0)


def example():
    first = [
        state("Connecting"), state("Setup"), title("Level 0"), state("WaitingForFunctions"),
        {"FunctionFire": {}}, state("CalculatingResults"), {"FunctionPoints": {}},
        state("SynchronizingResults"), {"FunctionActive": {}}, state("ExecutingResults"),
        state("EndingGame"),
    ]
    return {
        "before": {}, "title": "YOU WON", "progress": "level_0", "input": "1*x",
        "button": ["exit_play", True, False], "result_time": 4001, "delay_ms": 350,
        "first": {"4": blob(first).hex()}, "start": 4, "stop": 4,
        "second": {"4": blob([]).hex()},
        "mouse": {"visible": True, "disabled": False, "inside": True,
                  "center_hit": True, "input": [True, False], "pressed": 1},
    }


EMPTY = [True, []]
KEPT = [True, [["Level 0", True]]]


class SaveTests(unittest.TestCase):
    def test_actual_clock_decides_the_outcome(self):
        row = example()
        self.assertEqual(check_campaign(350, row, row["second"], EMPTY), ("same", 11, False))
        row.update(stop=5)
        self.assertEqual(check_campaign(350, row, row["second"], EMPTY), ("boundary", 11, False))
        row["second"] = {**row["first"], "5": blob([]).hex()}
        row.update(result_time=4770)
        self.assertEqual(check_campaign(350, row, row["second"], KEPT), ("boundary", 11, True))
        row.update(start=5)
        self.assertEqual(check_campaign(350, row, row["second"], KEPT), ("later", 11, True))
        row.update(start=4, second=row["first"], delay_ms=0)
        del row["mouse"]
        self.assertEqual(check_campaign(0, row, row["second"], KEPT), ("auto", 11, True))

    def test_inconsistent_time_disk_and_menu_fail(self):
        row = example()
        for updates in [
            {"result_time": 3999}, {"start": 5}, {"delay_ms": 349}, {"progress": ""},
            {"button": ["exit_play", False, False]}, {"input": ""}, {"title": "YOU LOST"},
            {"mouse": dict(row["mouse"], center_hit=False)}, {"mouse": dict(row["mouse"], pressed=0)},
            {"mouse": dict(row["mouse"], input=[False])}, {"first": {"4": blob([]).hex()}},
        ]:
            with self.subTest(fields=list(updates)), self.assertRaises(AssertionError):
                check_campaign(350, {**row, **updates}, row["second"], EMPTY)
        with self.assertRaises(AssertionError):
            check_campaign(350, row, row["first"], KEPT)
        with self.assertRaises(AssertionError):
            check_campaign(350, row, row["second"], KEPT)
        with self.assertRaises(AssertionError):
            check_campaign(350, row, row["second"], [False, []])

    def test_reject_partial_and_appended_gzip_members(self):
        empty = blob([])
        self.assertEqual(contents(empty), [])
        for data in [empty[:-1], empty + empty, empty + b"!", blob([title("first")]) + empty]:
            with self.assertRaises(AssertionError):
                contents(data)


if __name__ == "__main__":
    unittest.main()
