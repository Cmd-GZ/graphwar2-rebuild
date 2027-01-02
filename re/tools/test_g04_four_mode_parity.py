#!/usr/bin/env python3
"""Unit and fault-injection tests for `re/tools/g04_four_mode_parity.py` (`python -O -B` safe)."""

from __future__ import annotations

import base64
import gzip
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import g04_four_mode_parity as g04  # noqa: E402


def _make_sample_replay_gz(events: list[dict]) -> bytes:
    body = "\n".join(json.dumps(e, separators=(",", ":")) for e in events) + "\n"
    return gzip.compress(body.encode("utf-8"))


class TestG04FourModeParity(unittest.TestCase):
    def test_negative_controls_all_caught(self) -> None:
        res = g04.run_negative_controls()
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["total"], 8)
        self.assertEqual(res["caught"], 8)

    def test_cli_negative_only_exits_zero(self) -> None:
        rc = g04.main(["--negative-only"])
        self.assertEqual(rc, 0)

    def test_cli_unknown_suite_exits_nonzero(self) -> None:
        rc = g04.main(["--suites", "bogus_suite"])
        self.assertEqual(rc, 2)

    def test_replay_schema_validator_accepts_valid_and_rejects_tampered(self) -> None:
        valid_events = [
            {"tick": 0, "event": {"GameStateInfo": {"game_state": "Setup"}}},
            {"tick": 1, "event": {"GameNameInfo": {"game_name": "Level 0"}}},
            {"tick": 2, "event": {"FunctionModeInfo": {"function_mode": "NormalFunction"}}},
            {"tick": 3, "event": {"GameStateInfo": {"game_state": "WaitingForFunctions"}}},
            {"tick": 100, "event": {"GameStateInfo": {"game_state": "EndingGame"}}},
        ]
        gz = _make_sample_replay_gz(valid_events)
        parsed = g04.validate_replay_bytes(gz, expected_game_name="Level 0")
        self.assertEqual(parsed["line_count"], 5)
        self.assertEqual(parsed["game_name"], "Level 0")

        # Tamper 1: non-monotonic tick
        bad_tick = list(valid_events)
        bad_tick[3] = {"tick": 1, "event": {"GameStateInfo": {"game_state": "WaitingForFunctions"}}}
        with self.assertRaises(g04.G04ParityError):
            g04.validate_replay_bytes(_make_sample_replay_gz(bad_tick))

        # Tamper 2: unknown event variant outside the 32 RECORDER_SUBSCRIPTIONS
        bad_var = list(valid_events)
        bad_var[2] = {"tick": 2, "event": {"NotARealEvent": {}}}
        with self.assertRaises(g04.G04ParityError):
            g04.validate_replay_bytes(_make_sample_replay_gz(bad_var))

        # Tamper 3: truncated before EndingGame
        with self.assertRaises(g04.G04ParityError):
            g04.validate_replay_bytes(_make_sample_replay_gz(valid_events[:-1]))

        # Tamper 4: wrong game_name
        with self.assertRaises(g04.G04ParityError):
            g04.validate_replay_bytes(gz, expected_game_name="Level 6")

    def test_mask_codec_and_level6_solvers_on_synthetic_board(self) -> None:
        # Empty 1000x600 mask with a single center obstacle around (0, 0) radius 2.5
        buf = bytearray(g04.GRID_W * g04.GRID_H)
        for py in range(g04.GRID_H):
            wy = (py - 300.0) * 50.0 / 1000.0
            for px in range(g04.GRID_W):
                wx = (px - 500.0) * 50.0 / 1000.0
                if (wx * wx + wy * wy) <= 2.5 * 2.5:
                    buf[py * g04.GRID_W + px] = 1
        b64 = base64.b64encode(gzip.compress(bytes(buf))).decode("ascii")
        decoded = g04.decode_mask_gz_b64(b64)
        self.assertTrue(g04.mask_is_solid(decoded, 0.0, 0.0))
        self.assertFalse(g04.mask_is_solid(decoded, -15.0, 0.0))

        soldier = (-15.0, 0.0)
        targets = [(8.0, 4.0), (16.0, -3.0)]
        partial_expr = g04.solve_level6_partial_hit(soldier, targets, decoded)
        self.assertIsInstance(partial_expr, str)
        self.assertNotIn("e-", partial_expr.lower())
        dual_expr = g04.solve_level6_dual_hit(soldier, targets, decoded)
        self.assertIsInstance(dual_expr, str)
        self.assertIn("exp(", dual_expr)

        # Also verify steep close-x target pair (where parabola overshoots |y| > 15)
        steep_dual = g04.solve_level6_dual_hit(
            (-11.436, 2.191), [(10.288, 7.131), (13.028, -8.699)], decoded
        )
        self.assertIsInstance(steep_dual, str)

    def test_crater_drill_and_penetration_solver_proves_crater_necessity(self) -> None:
        shooter = {"pos_x": -14.0, "pos_y": 0.0, "radius": 0.65}
        target = {"pos_x": 14.0, "pos_y": 0.0, "radius": 0.65}
        obstacles = [{"pos_x": 0.0, "pos_y": 0.0, "radius": 2.5}]
        plan = g04.solve_crater_drill_and_penetration(shooter, target, flip=False, obstacles=obstacles)
        self.assertTrue(plan["sim_without_crater"]["hit_obstacle"])
        self.assertFalse(plan["sim_without_crater"]["hit_target"])
        self.assertTrue(plan["sim_with_crater"]["hit_target"])
        self.assertFalse(plan["sim_with_crater"]["hit_obstacle"])
        self.assertAlmostEqual(plan["expected_crater"]["radius"], 0.5)

    def test_validators_reject_all_divergence_classes(self) -> None:
        # Wrong version accepted without EOF
        bad_hs = {
            "wrong_version_reason": g04.REASON_INCOMPATIBLE_VERSION,
            "wrong_version_eof": False,
            "kicked_entity_removed": True,
            "banned_reason": g04.REASON_KICKED,
            "banned_eof": True,
            "locked_reason": None,
            "locked_eof": True,
        }
        self.assertTrue(g04.validate_negative_handshake_result(bad_hs))

        # Level 16 wrong function mode
        bad_l16 = {
            "save_bytes_hex": b"level_16".hex(),
            "function_mode": "NormalFunction",
            "endgame_team_label": "Team 1 Victory!",
            "endgame_self_label": "YOU WON",
        }
        self.assertTrue(g04.validate_campaign_level_result("level_16", bad_l16))

        # Replay teardown leak
        cp0 = {"popup_visible": False, "entities": [{"x": 1}], "line_summary": {"lines": []}}
        good_rp = {
            "lobby_meta": {"entry_count": 1},
            "checkpoint_count": 1,
            "checkpoints": [cp0],
            "after_prev": None,
            "after_rejump": None,
            "pause_icons": ["play_option", "pause_option", "play_option"],
            "pause_frozen": True,
            "final_realtime": {"play_visible": True, "popup_visible": False, "entity_count": 1, "entities": [{"x": 1}], "timer_label": "  5  "},
            "teardown": {"alive_after_free": 0, "valid_ids_after_free": 0, "leaked_sounds": 0, "leaked_generators": 0},
        }
        self.assertEqual(g04.compare_replay_playback_pair(good_rp, json.loads(json.dumps(good_rp))), [])
        leaked_rp = json.loads(json.dumps(good_rp))
        leaked_rp["teardown"]["leaked_sounds"] = 1
        self.assertTrue(g04.compare_replay_playback_pair(good_rp, leaked_rp))

    def test_no_bare_asserts_or_forbidden_paths_in_g04_tools(self) -> None:
        import ast
        forbidden_scratch = "." + "agent-work"
        forbidden_home = "/" + "home/"
        for fn in (
            HERE / "g04_four_mode_harness.py",
            HERE / "g04_four_mode_parity.py",
            HERE / "test_g04_four_mode_parity.py",
        ):
            self.assertLess(fn.stat().st_size, 100_000, f"{fn.name} exceeds 100 KB Tier-1 budget")
            src = fn.read_text(encoding="utf-8")
            self.assertNotIn(forbidden_scratch, src, f"scratch literal found in {fn.name}")
            self.assertNotIn(forbidden_home, src, f"home path literal found in {fn.name}")
            tree = ast.parse(src, filename=str(fn))
            bare_asserts = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Assert)]
            self.assertEqual(bare_asserts, [], f"bare asserts in {fn.name}: {bare_asserts}")

    def test_additional_adversarial_validator_bypasses_rejected(self) -> None:
        # 1. Crater queue_tick <= active_tick must fail
        bad_order = {
            "axis_cycle": list(g04.EXPECTED_AXIS_CYCLE),
            "function_cycle": list(g04.EXPECTED_FUNCTION_CYCLE),
            "turn_cycle": list(g04.EXPECTED_TURN_CYCLE),
            "time_cycle": list(g04.EXPECTED_TIME_CYCLE),
            "malformed_corrected": "((())) + 1.000",
            "malformed_offset_matches_y0": True,
            "crater": {
                "queue_present": True, "destroy_present": True, "radius": 0.5,
                "queue_tick": 120, "sim_expected_queue_tick": 120, "explosion_tick": 120, "active_tick": 120,
                "destroy_coords_match_queue": True,
            },
            "penetration_blocked_without_crater": True,
            "penetration_killed_target": True,
            "death_tick_in_active_explosion_window": True,
            "host_peer_endgame_parity": True,
        }
        self.assertTrue(g04.validate_crater_interop_result(bad_order))

        # 2. Circularly shifted (active=120, queue=121, exp=122) vs sim_expected_queue_tick=180 must fail!
        bad_sim_drift = json.loads(json.dumps(bad_order))
        bad_sim_drift["crater"]["queue_tick"] = 121
        bad_sim_drift["crater"]["explosion_tick"] = 122
        bad_sim_drift["crater"]["sim_expected_queue_tick"] = 180
        self.assertTrue(g04.validate_crater_interop_result(bad_sim_drift))

        # 3. Malformed offset mismatching shooter y0 must fail even when regex matches
        bad_mal = {
            "save_bytes_hex": b"level_0".hex(), "next_level_visible": True,
            "endgame_team_label": "Team 1 Victory!", "endgame_self_label": "YOU WON",
            "malformed_corrected": "((())) + 1.000", "malformed_offset_matches_y0": False,
        }
        self.assertTrue(g04.validate_campaign_level_result("level_0", bad_mal))

        # 4. Replay popup unexpectedly visible in AppMode::Replay must fail
        cp0 = {"popup_visible": True, "entities": [{"x": 1}], "line_summary": {"lines": []}}
        bad_pop = {
            "lobby_meta": {"entry_count": 1},
            "checkpoint_count": 1,
            "checkpoints": [cp0],
            "after_prev": None,
            "after_rejump": None,
            "pause_icons": ["play_option", "pause_option", "play_option"],
            "pause_frozen": True,
            "final_realtime": {"play_visible": True, "popup_visible": True, "entity_count": 1, "entities": [{"x": 1}], "timer_label": "  5  "},
            "teardown": {"alive_after_free": 0, "valid_ids_after_free": 0, "leaked_sounds": 0, "leaked_generators": 0},
        }
        self.assertTrue(g04.compare_replay_playback_pair(bad_pop, json.loads(json.dumps(bad_pop))))

        # 5. Empty checkpoints (checkpoint_count=0, checkpoints=[]) on BOTH sides must NOT silently pass!
        empty_rp = json.loads(json.dumps(bad_pop))
        empty_rp["checkpoint_count"] = 0
        empty_rp["checkpoints"] = []
        empty_rp["final_realtime"]["popup_visible"] = False
        self.assertTrue(g04.compare_replay_playback_pair(empty_rp, json.loads(json.dumps(empty_rp))))

        # 6. checkpoint_count != len(checkpoints) mismatch must fail!
        mismatch_cnt = json.loads(json.dumps(empty_rp))
        mismatch_cnt["checkpoint_count"] = 2
        mismatch_cnt["checkpoints"] = [{"popup_visible": False, "entities": [{"x": 1}], "line_summary": {"lines": []}}]
        self.assertTrue(g04.compare_replay_playback_pair(mismatch_cnt, json.loads(json.dumps(mismatch_cnt))))


if __name__ == "__main__":
    unittest.main()
