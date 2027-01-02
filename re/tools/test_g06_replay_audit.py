#!/usr/bin/env python3
"""Unit and negative tamper tests for re/tools/g06_replay_audit.py.

Runs without private recordings or native binaries, and passes under both
default python and `python -O` (zero bare asserts in production or tests).
"""

from copy import deepcopy
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import g06_replay_audit as audit


def _make_axis_row(file_name, batch, tick, owners, *, content_ok=True, killed=None, obs_deaths=None):
    killed = [] if killed is None else list(killed)
    obs_deaths = [] if obs_deaths is None else list(obs_deaths)
    diffs = [] if content_ok else [{"kind": "EffectInfo", "path": "EffectInfo.pos_x", "ours": "1.0", "observed": "2.0"}]
    return {
        "file": file_name,
        "batch": batch,
        "tick": tick,
        "shots": len(owners),
        "owners": list(owners),
        "content_ok": content_ok,
        "order_ok": content_ok,
        "kind_seq_ok": True,
        "counter_ok": True,
        "our_kinds": ["GameStateInfo", "FunctionInfo", "FunctionPoints", "GameStateInfo", "FunctionActive", "EffectInfo/ExplosionEffect", "GameStateInfo"],
        "obs_kinds": ["GameStateInfo", "FunctionInfo", "FunctionPoints", "GameStateInfo", "FunctionActive", "EffectInfo/ExplosionEffect", "GameStateInfo"],
        "invalid": 0,
        "missing": 0,
        "extra": 0,
        "collapsed": 0,
        "diffs": diffs,
        "blocked": None,
        "obs_destroy": [],
        "queued_deaths": [[eid, tick + 70] for eid in sorted(set(killed))],
        "killed": killed,
        "obs_deaths": obs_deaths,
    }


def _gz_lines(path, events):
    with gzip.open(path, "wt", encoding="utf-8") as dst:
        for tick, kind, body in events:
            dst.write(json.dumps({"tick": tick, "event": {kind: body}}, separators=(",", ":")) + "\n")


class KeyIndexNegativeTests(unittest.TestCase):
    """Negative tamper tests: delete key, duplicate key, swap field, reorder keys."""

    def setUp(self):
        self.expected_keys = {
            ("100", 0): (10, [1]),
            ("100", 1): (50, [2]),
            ("200", 0): (20, [3, 4]),
        }
        self.expected_excluded = {"300"}
        self.valid_rows = [
            _make_axis_row("100", 0, 10, [1]),
            _make_axis_row("100", 1, 50, [2]),
            _make_axis_row("200", 0, 20, [3, 4]),
            {"file": "300", "error": "没有结算批"},
            {"file": "MANIFEST.tsv", "error": "第 1 行: json: err"},
            {"file": "SHA256SUMS", "error": "第 1 行: json: err"},
        ]

    def test_valid_index_accepts(self):
        table = audit._index_axis(self.valid_rows, self.expected_keys, self.expected_excluded, "fire")
        self.assertEqual(list(table.keys()), list(self.expected_keys.keys()))

    def test_delete_key_rejected(self):
        tampered = [r for r in self.valid_rows if not (r.get("file") == "100" and r.get("batch") == 1)]
        with self.assertRaisesRegex(ValueError, "scored key set or order mismatch"):
            audit._index_axis(tampered, self.expected_keys, self.expected_excluded, "fire")

    def test_duplicate_key_rejected(self):
        tampered = list(self.valid_rows)
        tampered.insert(1, deepcopy(self.valid_rows[0]))
        with self.assertRaisesRegex(ValueError, "duplicate scored key"):
            audit._index_axis(tampered, self.expected_keys, self.expected_excluded, "fire")

    def test_reordered_keys_rejected(self):
        tampered = deepcopy(self.valid_rows)
        tampered[0], tampered[1] = tampered[1], tampered[0]
        with self.assertRaisesRegex(ValueError, "key order regression"):
            audit._index_axis(tampered, self.expected_keys, self.expected_excluded, "fire")

    def test_swapped_owner_field_rejected(self):
        tampered = deepcopy(self.valid_rows)
        tampered[2]["owners"] = [4, 3]
        with self.assertRaisesRegex(ValueError, "header field mismatch"):
            audit._index_axis(tampered, self.expected_keys, self.expected_excluded, "fire")

    def test_swapped_tick_field_rejected(self):
        tampered = deepcopy(self.valid_rows)
        tampered[0]["tick"] = 11
        with self.assertRaisesRegex(ValueError, "header field mismatch"):
            audit._index_axis(tampered, self.expected_keys, self.expected_excluded, "fire")

    def test_non_bool_flag_and_nonzero_invalid_rejected(self):
        tampered = deepcopy(self.valid_rows)
        tampered[0]["content_ok"] = 1
        with self.assertRaisesRegex(ValueError, "non-bool content_ok"):
            audit._index_axis(tampered, self.expected_keys, self.expected_excluded, "fire")

        tampered2 = deepcopy(self.valid_rows)
        tampered2[0]["invalid"] = 1
        with self.assertRaisesRegex(ValueError, "nonzero invalid"):
            audit._index_axis(tampered2, self.expected_keys, self.expected_excluded, "fire")

    def test_missing_or_duplicate_excluded_file_rejected(self):
        tampered = [r for r in self.valid_rows if r.get("file") != "300"]
        with self.assertRaisesRegex(ValueError, "excluded file set mismatch"):
            audit._index_axis(tampered, self.expected_keys, self.expected_excluded, "fire")

        dup_excl = list(self.valid_rows)
        dup_excl.insert(4, {"file": "300", "error": "没有结算批"})
        with self.assertRaisesRegex(ValueError, "duplicate excluded file"):
            audit._index_axis(dup_excl, self.expected_keys, self.expected_excluded, "fire")


class ForcedCraterNegativeTests(unittest.TestCase):
    """Negative tests on forced vs whole-game crater verification."""

    def test_route_divergence_in_schedule_rejected(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            joined_rows = [
                ["100", 0, 100, 200, [[["hole", 0], 80, [80], 80, [10, 20], [10, 20]]]]
            ]
            variants = root / "variants.jsonl"
            schedules = root / "schedules.jsonl"
            variants.write_text(json.dumps([["100", 0], [[[True, True, True, True]], 0, 1]]) + "\n")
            hole_a = [[0, 80, [10, 20], [10, 20]]]
            hole_b = [[0, 80, [10, 20], [10, 21]]]
            # Route 1 disagrees with route 0 on crater center.
            schedules.write_text(
                json.dumps([["100", 0], [[[[], hole_a], [[], hole_b], [[], hole_a], [[], hole_a]]]]) + "\n"
            )
            with self.assertRaisesRegex(ValueError, "math route changed a crater schedule"):
                audit._audit_forced_and_fixed_craters(joined_rows, variants, schedules)

    def test_whole_game_fixed_mismatch_rejected(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            joined_rows = [
                ["100", 0, 100, 200, [[["hole", 0], 80, [80], 80, [10, 20], [10, 21]]]]
            ]
            variants = root / "variants.jsonl"
            schedules = root / "schedules.jsonl"
            variants.write_text(json.dumps([["100", 0], [[[True, True, True, True]], 0, 1]]) + "\n")
            hole_a = [[0, 80, [10, 20], [10, 20]]]
            schedules.write_text(
                json.dumps([["100", 0], [[[[], hole_a]] * 4]]) + "\n"
            )
            with self.assertRaisesRegex(ValueError, "whole-game fixed crater mismatch"):
                audit._audit_forced_and_fixed_craters(joined_rows, variants, schedules)


class UnscoredAndExcludedNegativeTests(unittest.TestCase):
    """Negative tests ensuring hidden combat/crater events in excluded files cannot pass."""

    def _run_synthetic_excluded(self, extra_event):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = root / "1782640000"
            base_events = [
                (10, "GameStateInfo", {"game_state": "Setup"}),
                (10, "LifeInfo", {"entity_id": 1, "alive": True}),
                (10, "GameStateInfo", {"game_state": "WaitingForFunctions"}),
                extra_event,
            ]
            _gz_lines(p, base_events)
            # Patch hc.snapshot to return our single synthetic file and relax the 401 count guard only after scan?
            # Even better: test that hidden events fail BEFORE the 401 count check!
            with patch.object(audit.hc, "snapshot", return_value=[p] * 401):
                audit.audit_unscored_and_excluded(root)

    def test_hidden_destroy_obstacle_in_nocalc_rejected(self):
        with self.assertRaisesRegex(ValueError, "hidden DestroyObstacle"):
            self._run_synthetic_excluded(
                (15, "DestroyObstacle", {"pos_x": 1.0, "pos_y": 2.0, "radius": 0.5})
            )

    def test_hidden_function_points_in_nocalc_rejected(self):
        with self.assertRaisesRegex(ValueError, "hidden FunctionPoints"):
            self._run_synthetic_excluded(
                (15, "FunctionPoints", {"owner_id": 1, "start_x": 1.0, "start_y": 2.0, "end_x": 3.0})
            )

    def test_hidden_live_to_dead_combat_transition_in_nocalc_rejected(self):
        with self.assertRaisesRegex(ValueError, "combat live->dead LifeInfo"):
            self._run_synthetic_excluded(
                (15, "LifeInfo", {"entity_id": 1, "alive": False})
            )

    def test_hidden_explosion_effect_in_nocalc_rejected(self):
        with self.assertRaisesRegex(ValueError, "hidden ExplosionEffect"):
            self._run_synthetic_excluded(
                (
                    15,
                    "EffectInfo",
                    {"effect_id": 9, "pos_x": 1.0, "pos_y": 2.0, "effect_type": "ExplosionEffect", "start_tick": 15},
                )
            )


class UtilityTests(unittest.TestCase):
    def test_check_raises_even_under_optimize(self):
        audit.check(True, "should not raise")
        with self.assertRaisesRegex(ValueError, "boom"):
            audit.check(False, "boom")

    def test_u64_delta_signed_difference(self):
        self.assertEqual(audit.u64_delta((100, 200), (92, 199)), (-8, -1))
        with self.assertRaisesRegex(ValueError, "delta length mismatch"):
            audit.u64_delta((1,), (1, 2))


if __name__ == "__main__":
    unittest.main()
