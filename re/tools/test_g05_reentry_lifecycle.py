#!/usr/bin/env python3
"""Unit and negative-control tests for g05_reentry_lifecycle.py (python -O safe)."""

from __future__ import annotations

import copy
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import g05_reentry_lifecycle as mod


def sample_valid_trace() -> list[list]:
    base = {
        "visible": ["MainMenu"],
        "team1_rows": 0,
        "team2_rows": 0,
        "replay_rows": 0,
        "plane_lines": 0,
        "entity_sprites": 0,
        "entity_labels": 0,
        "chat_play_disabled": False,
        "chat_text": "",
        "disc_label": "",
        "team_victory": "",
        "self_victory": "",
        "victory_slots": 0,
        "master_muted": False,
        "mute_icon_valid": True,
        "player_grids": [[3] * 5, [3] * 5, [3] * 9],
        "player_config": "name: tester\nskin: blue\nface: regular_eyes\nhat: no_hat\nmuted: false\n",
        "perm_delta": 1,
    }
    muted = dict(base, master_muted=True)
    unmuted = dict(base, master_muted=False)
    setup2 = dict(base, visible=["GameSetup"], team1_rows=1, team2_rows=0, chat_text="")
    rep2 = dict(base, visible=["ReplayLobby"], replay_rows=1)
    cov = {"count": 15, "screens": sorted(mod.ALL_SCREENS), "auto_saved_replays_present": True}
    td = {
        "pre_free_total_ge_200": True,
        "alive_after_free": 0,
        "valid_ids_after_free": 0,
        "all_tracked_exited": True,
        "leaked_sounds": 0,
        "leaked_generators": 0,
        "perm_delta_after_free": 0,
    }
    return [
        ["00_boot_main_menu", base],
        ["03_replay_lobby_reentry", rep2],
        ["11_campaign_muted", muted],
        ["12_campaign_unmuted", unmuted],
        ["28_game_setup_2_clean", setup2],
        ["44_screen_coverage", cov],
        ["45_teardown", td],
    ]


class TestReentryLifecycleComparator(unittest.TestCase):
    def test_identical_valid_traces_pass(self) -> None:
        a = sample_valid_trace()
        b = copy.deepcopy(a)
        res = mod.compare_traces(a, b)
        self.assertTrue(res["ok"], res["violations"])
        self.assertEqual(res["screens_covered"], 15)

    def test_negative_leaked_replay_row_caught(self) -> None:
        a = sample_valid_trace()
        b = copy.deepcopy(a)
        b[1][1]["replay_rows"] = 2
        res = mod.compare_traces(a, b)
        self.assertFalse(res["ok"])
        self.assertTrue(any("replay_rows" in v for v in res["violations"]))

    def test_negative_stale_mute_caught(self) -> None:
        a = sample_valid_trace()
        b = copy.deepcopy(a)
        b[3][1]["master_muted"] = True
        res = mod.compare_traces(a, b)
        self.assertFalse(res["ok"])
        self.assertTrue(any("master_muted" in v for v in res["violations"]))

    def test_negative_leaked_node_on_teardown_caught_even_if_symmetric(self) -> None:
        a = sample_valid_trace()
        a[-1][1]["alive_after_free"] = 1
        b = copy.deepcopy(a)
        res = mod.compare_traces(a, b)
        self.assertFalse(res["ok"])
        self.assertTrue(any("leaked Godot nodes" in v for v in res["violations"]))

    def test_negative_incomplete_15_screen_coverage_caught_even_if_symmetric(self) -> None:
        a = sample_valid_trace()
        a[-2][1]["screens"].pop()
        a[-2][1]["count"] = 14
        b = copy.deepcopy(a)
        res = mod.compare_traces(a, b)
        self.assertFalse(res["ok"])
        self.assertTrue(any("15-screen coverage" in v for v in res["violations"]))

    def test_negative_leaked_audio_on_teardown_caught(self) -> None:
        a = sample_valid_trace()
        b = copy.deepcopy(a)
        b[-1][1]["leaked_generators"] = 1
        res = mod.compare_traces(a, b)
        self.assertFalse(res["ok"])
        self.assertTrue(any("leaked audio" in v for v in res["violations"]))

    def test_negative_missing_auto_saved_replay_caught_even_if_symmetric(self) -> None:
        a = sample_valid_trace()
        a[-2][1]["auto_saved_replays_present"] = False
        b = copy.deepcopy(a)
        res = mod.compare_traces(a, b)
        self.assertFalse(res["ok"])
        self.assertTrue(any("auto-saved replay" in v for v in res["violations"]))

    def test_endgame_wire_frames_loader_parses_exact_70_frames(self) -> None:
        frames = mod.load_endgame_wire_frames()
        self.assertEqual(len(frames), 70)
        self.assertTrue(all(len(f) > 2 for f in frames))


if __name__ == "__main__":
    unittest.main()
