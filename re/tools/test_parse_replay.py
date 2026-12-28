"""Offline checks for replay notifications. All event payloads are synthetic."""
import gzip
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import parse_replay


def row(tick, kind, **payload):
    return {"tick": tick, "event": {kind: payload}}


def info(tick, sid, text, corrected=None):
    return row(tick, "FunctionInfo", owner_id=sid, function=text, corrected_function=corrected)


def fire(tick, sid):
    return row(tick, "FunctionFire", soldier_id=sid)


class FireNotifications(unittest.TestCase):
    def test_interleaved_soldiers_and_fire_during_calculation(self):
        records = parse_replay.fired_functions([
            row(1, "TurnCountInfo", turn_count=0),
            row(2, "GameStateInfo", game_state="WaitingForFunctions"),
            info(3, 71, "x"), row(3, "TurnInfo", player_id=11, soldier_id=74),
            info(4, 74, "y"),
            fire(5, 71), info(5, 71, ""),
            row(6, "GameStateInfo", game_state="CalculatingResults"),
            fire(6, 74), info(6, 71, "", "offset"),
        ])
        self.assertEqual(records, [
            {"tick": 5, "soldier_id": 71, "info_tick": 3, "owner_id": 71, "function": "x"},
            {"tick": 6, "soldier_id": 74, "info_tick": 4, "owner_id": 74, "function": "y"},
        ])

    def test_file_order_survives_ties_and_clock_reversal(self):
        records = parse_replay.fired_functions([
            info(110, 7, "first"), info(105, 7, "raw", "corrected"),
            fire(104, 7), info(104, 7, "later"), fire(104, 7), fire(103, 7),
        ])
        self.assertEqual([(r["tick"], r.get("info_tick"), r["function"]) for r in records],
                         [(104, 105, "raw"), (104, 104, "later"), (103, 104, "later")])

    def test_no_stale_fallback(self):
        for boundary in (
            row(2, "TurnCountInfo", turn_count=1),
            row(2, "GameStateInfo", game_state="WaitingForFunctions"),
            row(2, "GameStateInfo", game_state="Setup"),
            row(2, "EntityRemoved", entity_id=7),
        ):
            with self.subTest(boundary=boundary):
                self.assertEqual(parse_replay.fired_functions([
                    info(1, 7, "old"), boundary, info(2, 8, "other"), fire(3, 7),
                ]), [{"tick": 3, "soldier_id": 7, "info_tick": None,
                      "owner_id": None, "function": None}])

    def test_cli_preserves_empty_and_missing(self):
        rows = [info(1, 7, "old"), info(2, 7, ""), fire(3, 7), fire(4, 8)]
        with tempfile.TemporaryDirectory() as tmp:
            replay, output = Path(tmp) / "clip", Path(tmp) / "out.json"
            with gzip.open(replay, "wt", encoding="utf-8") as stream:
                for event in rows:
                    print(json.dumps(event), file=stream)
            printed = subprocess.check_output([
                sys.executable, "-B", "-X", "utf8", parse_replay.__file__,
                replay, "--functions", "--corpus", output,
            ], encoding="utf-8")
            self.assertIn('FunctionFire tick=3 soldier_id=7  FunctionInfo tick=2 function=""', printed)
            self.assertIn("function=null", printed)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), {"clip": [
                {"tick": 3, "soldier_id": 7, "info_tick": 2, "owner_id": 7, "function": ""},
                {"tick": 4, "soldier_id": 8, "info_tick": None, "owner_id": None, "function": None},
            ]})


if __name__ == "__main__":
    unittest.main()
