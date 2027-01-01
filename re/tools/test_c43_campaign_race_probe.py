"""Synthetic controls for the C-43 source and live-output checks. Does not start Godot."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import c43_campaign_race_probe as probe


RUN = "test-run"
FAIL = ("@@SELFTEST_CAMPAIGN_FAILURE level=10 reason=timeout request_ms=165 wait_ms=3054 "
        "polls=2 state=Setup entities=0 tick=7")


def sample(index, level, *, stalled=False, **changes):
    row = dict(run=RUN, index=index, level=level, ok=not stalled, request_ms=165,
               wait_ms=3055 if stalled else 100, elapsed_ms=3220 if stalled else 265,
               polls=2, wait_frames=1, frames=3, frames3_ms=14, tick=7, after_tick=186,
               stall_ms=3050 if stalled else 0, state="Setup" if stalled else "WaitingForFunctions",
               entities=0 if stalled else 2, occ=51855 if level else 0,
               after_state="WaitingForFunctions", ents=3 if level else 2)
    row.update(changes)
    return ("C43_AFTER3 " if stalled else "C43_SAMPLE ") + json.dumps(row)


ZERO, TEN = sample(0, 0), sample(0, 10)
AFTER = sample(0, 10, stalled=True)


class C43ProbeTests(unittest.TestCase):
    def test_static_pipeline_audit(self):
        summary = probe.audit_source_pipeline()
        self.assertEqual(summary["selftest_timeout_ms"], 3000)
        self.assertEqual(summary["post_wait_frames"], 3)
        self.assertTrue(summary["final_poll"])

    def test_static_rejects_local_changes_despite_unrelated_matches(self):
        read = Path.read_text
        for filename, anchor, old, new in (
            ("selftest.gd", "func _start_campaign_and_wait(", "3000)", "5000)"),
            ("selftest.gd", "func _wait_until_ms(", "return bool(pred.call())", "return false"),
            ("selftest.gd", "func _wait_until_ms(", "\treturn bool(pred.call())", "\t\treturn bool(pred.call())"),
            ("selftest.gd", "func _frames(", "await get_tree().process_frame", "pass"),
            ("selftest.gd", "_start_campaign_and_wait(native_root, 10)", "_frames(3)", "_frames(4)"),
            ("graphwar_backend.rs", "fn setup_level(", "client.wait_for_players::<", "other::<"),
            ("graphwar_game_server.rs", "fn setup_level(", "tx.send(name.into())", "noop()"),
            ("graphwar_game_server.rs", "fn run<", "self.dispatch_tick::<L>(", "noop("),
            ("graphwar_game_server.rs", "fn dispatch_tick<", "self.event_handler.process_events();", ""),
            ("graphwar_level_manager.rs", "fn setup_level_10(", "STARTED", "event_handler.process_events(); STARTED"),
            ("obstacle_drawer.rs", "fn update(", "texture.update(&image);", ""),
            ("plane_probes.rs", "fn occupied_pixels(", "c != EMPTY", "c == EMPTY"),
            ("graphwar_game_server.rs", "fn run<", "let sleep =", "self.event_handler.process_events(); let sleep ="),
        ):
            with self.subTest(filename=filename, anchor=anchor):
                def changed(path, *args, **kwargs):
                    src = read(path, *args, **kwargs)
                    if path.name != filename:
                        return src
                    before, sep, after = src.partition(anchor)
                    if old not in after:
                        raise ValueError(f"mutation target missing: {anchor} {old}")
                    return before + sep + after.replace(old, new, 1) + "\n" + old + "\n"

                with patch.object(Path, "read_text", changed), self.assertRaises(AssertionError):
                    probe.audit_source_pipeline()

    def test_stall_log_order_count_and_provenance(self):
        lines = [ZERO, FAIL, AFTER]
        fail, after = probe.parse_failure_and_after3("Godot\n" + "\r\n".join(lines), RUN)
        self.assertTrue(probe.verify_reproduced_c43(fail, after))
        for bad in (
            lines[::-1], lines[1:], lines + lines, [ZERO, AFTER, FAIL],
            lines + [FAIL], lines + [AFTER], lines + ["C43_BASELINE n=1"],
            lines + ["@@SELFTEST_CAMPAIGN_FAILURE broken"], lines + ["SCRIPT ERROR: bad sample"],
            [ZERO, FAIL, AFTER.replace(RUN, "different")],
            [ZERO, FAIL, AFTER.replace("{", '{"tick": 7, ')],
            [ZERO, FAIL + " trailing", AFTER], [ZERO, FAIL, "C43_AFTER3 invalid"],
        ):
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                probe.parse_failure_and_after3("\n".join(bad), RUN)

    def test_timeout_and_sampling_consistency(self):
        fail, after = probe.parse_failure_and_after3("\n".join((ZERO, FAIL, AFTER)), RUN)
        for key, value in (
            ("level", 0), ("reason", "no_client"), ("entities", False), ("tick", -1),
            ("state", "WaitingForFunctions"), ("wait_ms", 2999), ("wait_ms", 3056),
            ("request_ms", 164), ("request_ms", 167), ("polls", 3), ("tick", 9), ("polls", 2.0),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(AssertionError):
                probe.verify_reproduced_c43({**fail, key: value}, after)
        for key, value in (
            ("ok", 0), ("occ", 0), ("ents", 2), ("frames", 4), ("frames3_ms", -1),
            ("wait_frames", 2), ("stall_ms", 3049), ("stall_ms", 3055), ("after_tick", 7),
            ("tick", True), ("elapsed_ms", 3219), ("after_state", "Setup"), ("entities", 1),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(AssertionError):
                probe.verify_reproduced_c43(fail, {**after, key: value})

    def test_baseline_is_recomputed_from_ordered_samples(self):
        records = (ZERO, TEN, sample(1, 0), sample(1, 10, request_ms=124, wait_ms=130, elapsed_ms=254))
        res = probe.verify_baseline("\n".join(records), 2, RUN)
        self.assertEqual(res, dict(n=2, request_max_ms=165, wait_p50_ms=115, wait_max_ms=130,
                                   elapsed_max_ms=265, occ=51855, wait_ge_deadline=0))
        final_poll = sample(0, 10, wait_ms=3001, elapsed_ms=3166)
        self.assertEqual(probe.verify_baseline(ZERO + "\n" + final_poll, 1, RUN)["wait_ge_deadline"], 1)

    def test_incomplete_or_inconsistent_baseline_is_not_a_pass(self):
        for n in (0, True, -1, 1.0):
            with self.subTest(n=n), self.assertRaises(AssertionError):
                probe.verify_baseline(ZERO + "\n" + TEN, n, RUN)
        for bad in (
            [ZERO], [TEN, ZERO], [ZERO, ZERO], [ZERO, AFTER], [ZERO, TEN, FAIL],
            [ZERO, TEN, "C43_SAMPLE malformed"], [ZERO, sample(1, 10)],
            [sample(0, 0, ok=False), TEN], [sample(0, 0, occ=51855), TEN],
            [ZERO, sample(0, 10, wait_ms=101)], [ZERO, sample(0, 10, stall_ms=1)],
            [ZERO, sample(0, 10, request_ms=-2)], [ZERO, sample(0, 10, ok=1)],
            [ZERO, sample(0, 10, entities=0)], [ZERO, sample(0, 10, run="different")],
            ["C43_BASELINE n=1 fails=0 req_max=295 wait_p50=268 wait_max=295 occ=51855"],
        ):
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                probe.verify_baseline("\n".join(bad), 1, RUN)

    def test_live_refuses_host_network_or_different_suite_before_launch(self):
        with patch.object(probe.subprocess, "run") as launch, tempfile.TemporaryDirectory() as directory:
            client = Path(directory)
            with patch.object(probe.socket, "if_nameindex", return_value=[(1, "lo"), (2, "eth0")]):
                with self.assertRaisesRegex(AssertionError, "loopback"):
                    probe.run_live(client, None, 1)
            (client / "project.godot").touch()
            (client / "tools").mkdir()
            (client / "tools/selftest.gd").write_text("changed", encoding="utf-8")
            with patch.object(probe.socket, "if_nameindex", return_value=[(1, "lo")]):
                with self.assertRaisesRegex(AssertionError, "staged selftest"):
                    probe.run_live(client, None, 1)
            launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
