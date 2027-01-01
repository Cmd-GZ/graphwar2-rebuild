"""Regression tests for the Linux ID experiment. No game, Frida, or raw archive needed."""
import copy
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import id_lifetime_analysis as analysis
import id_lifetime_evidence as evidence
import id_lifetime_probe as probe
from id_lifetime_cases import TARGETS, matrix


def trace(start=1, stop=4):
    return dict(
        allocs=[dict(seq=n + 1, cat="player", role="server#1", phase="pre_dlopen",
                     before=(start + n) & 0xffffffff, after=(start + n + 1) & 0xffffffff)
                for n in range(3)],
        lifecycle=[
            dict(kind="dlopen_attach", seq=0, initial_counter=start, role="main"),
            dict(kind="phase_mark", tag="boot_ready", seq=4, counter=stop, role="main"),
            dict(kind="phase_mark", tag="scenario_done", seq=5, counter=stop, role="main"),
        ],
        counter_final=stop,
        wire_frames=[],
    )


def record():
    return dict(driver_cfg={}, saw_done=True, script_errors=[], analysis=analysis.analyze_trace(trace()))


class EffectArguments(unittest.TestCase):
    def test_position_abi(self):
        pair = {"rdi", "xmm0", "xmm1", "sil", "edx"}
        indirect = {"rdi", "rsi", "dl", "ecx"}
        self.assertEqual(probe.effect_type_arg(pair), 1)
        self.assertEqual(probe.effect_type_arg(indirect), 2)
        for unknown in (set(), pair - {"xmm1"}, indirect - {"dl"}, pair | indirect):
            with self.assertRaisesRegex(ValueError, "Unknown add_new_effect"):
                probe.effect_type_arg(unknown)

    def test_tcp_accept_caller_matches_split_and_inlined_methods(self):
        self.assertTrue(probe._is_tcp_accept_caller(
            "_RNvMNtCs_11gw2_rebuild34graphwar_server_connection_handlerNtB2_31GraphwarServerConnectionHandler14add_connectionB4_"
        ))
        self.assertTrue(probe._is_tcp_accept_caller(
            "_RNvMNtCs_11gw2_rebuild34graphwar_server_connection_handlerNtB2_31GraphwarServerConnectionHandler4tickB4_"
        ))
        # NC can be part of a base-62 crate disambiguator, including on a direct method.
        direct = ("_RNvMNtCs3PNCVJLV6dR_11gw2_rebuild34graphwar_server_connection_handler"
                  "NtB2_31GraphwarServerConnectionHandler14add_connectionB4_")
        self.assertTrue(probe._is_tcp_accept_caller(direct))
        self.assertTrue(probe._is_tcp_accept_caller(direct + ".llvm.12"))
        for non_match in (
            direct.replace("Cs3PNC", "Cs3PQy") + "9child_fn",
            "_RNvMNtCs_11gw2_rebuild34graphwar_server_connection_handlerNtB2_31GraphwarServerConnectionHandler4tickNCNv0_",
            "_RNvMNtCs_11gw2_rebuild34graphwar_server_connection_handlerNtB2_31GraphwarServerConnectionHandler14add_connection_closure",
            "_RNvMNtCs_11gw2_rebuild34graphwar_server_connection_handlerNtB2_31GraphwarServerConnectionHandler14receive_eventsB4_",
        ):
            self.assertFalse(probe._is_tcp_accept_caller(non_match))


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = evidence.load_ledger(probe.LEDGER_DEFAULT, archived=True)

    def test_archived_inputs_and_fresh_controls(self):
        self.assertEqual(sum(r["instrumented"] for r in self.rows), 58)
        self.assertEqual(sum(r["total_allocs"] or 0 for r in self.rows), 23022)
        for archived in (True, False):
            diff = [case.run_id for case in matrix(archived=archived)
                    if len({case.inputs(t, case.roles[0])["pin_chacha"] for t in TARGETS}) > 1]
            self.assertEqual(diff, ["g4c_seedB_1shot_bot3"] if archived else [])

    def test_reject_matrix_substitution(self):
        for change in ("duplicate", "missing", "round", "role", "group", "traced", "target",
                       "exe", "library", "scene", "client", "config", "no_control", "partial"):
            with self.subTest(change=change):
                rows = copy.deepcopy(self.rows)
                if change == "duplicate":
                    rows[1] = rows[0]
                elif change == "missing":
                    rows[:12] = rows[-12:]
                elif change == "group":
                    rows[0]["group"] = rows[-1]["group"]
                elif change == "role":
                    rows[0]["proc_role"] = "remote"
                elif change == "traced":
                    rows[0]["instrumented"] = False
                elif change == "target":
                    rows[0]["target"] = "rebuilt"
                elif change == "round":
                    rows[0]["round"] = 2
                elif change in ("exe", "library", "scene", "client"):
                    index, key = {"exe": (0, "godot"), "library": (0, "libgraphwarrust.so"),
                                  "scene": (1, "main.tscn"), "client": (1, "libgw2_rebuild.so")}[change]
                    rows[index]["hashes"][key] = "1" * 64
                elif change == "config":
                    rows[0]["config"]["soldiers"] = 1
                elif change == "no_control":
                    rows[-1]["replays"] = []
                else:
                    rows[0]["saw_done"] = False
                with self.assertRaises(ValueError):
                    evidence.validate_rows(rows, archived=True)

    def test_reject_wrong_callbacks_sync_and_ids(self):
        for change in ("er_cb", "soldiers", "sync", "accept", "rm_death", "replays", "phase"):
            with self.subTest(change=change):
                rows = copy.deepcopy(self.rows)
                r = next(x for x in rows if x["run_id"] == "g4a_seedA_0shot")
                s = r["per_server"]["server#1"]
                if change == "er_cb":
                    s["er_cb"].reverse()
                elif change == "replays":
                    r["replays"][0]["soldiers"].reverse()
                elif change == "phase":
                    r["phase_conservation_ok"] = False
                else:
                    s[change][0] = 0
                with self.assertRaises(ValueError):
                    evidence.validate_rows(rows, archived=True)

    def test_exit_after_auto_save_preserves_empty_replay(self):
        case = next(c for c in matrix() if c.run_id == "g4c_seedB_wait")
        row = copy.deepcopy(next(r for r in self.rows if r["run_id"] == "g4c_seedB_1shot_bot3"
                                 and r["target"] == "original"))
        row.update(case.inputs("original", "single"))
        empty = dict(num_events=0, players=[], soldiers=[], targets=[], effects=[])
        first, second = row["replays"]
        row["replays"] = [first, empty, second]
        evidence.validate_row(case, row, archived=False)
        self.assertEqual(len(row["replays"]), 3)
        for bad in ([empty, first, second], [first, empty, empty, second], [first, empty],
                    [first, dict(empty, soldiers=[230]), second], [first, second, second]):
            with self.assertRaises(ValueError):
                evidence.validate_row(case, dict(row, replays=bad), archived=False)
        run = dict(stdout="PHASE_MARK boot_ready\nPHASE_MARK scenario_done\n", instrumented=False,
                   returncode=0, replays=[dict(empty, sha256=evidence.EMPTY_REPLAY_SHA)])
        evidence.validate_result(run)
        run["replays"][0]["sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            evidence.validate_result(run)

    def test_reject_invalid_replays_instead_of_reporting_zero_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "replays/1"
            path.parent.mkdir()
            path.write_bytes(gzip.compress(b"not an event\n"))
            with self.assertRaises(ValueError):
                analysis.read_replays_in_home(Path(tmp))
            path.write_bytes(b"not gzip")
            with self.assertRaises(gzip.BadGzipFile):
                analysis.read_replays_in_home(Path(tmp))

    def test_optimized_python_still_checks_archive_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.jsonl"
            rows = copy.deepcopy(self.rows)
            rows[0]["hashes"]["libgraphwarrust.so"] = "a" * 64
            bad.write_text("".join(json.dumps(r) + "\n" for r in rows))
            cmd = [sys.executable, "-O", probe.__file__, "--check", "--ledger", str(bad)]
            result = subprocess.run(cmd, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("wrong binary identity", result.stderr)
            (Path(tmp) / "SHA256SUMS").write_text("wrong")
            with self.assertRaisesRegex(ValueError, "manifest"):
                evidence.check_raw(Path(tmp), probe.LEDGER_DEFAULT, archived=True)

    def test_wraparound_large_gap_and_duplicates(self):
        clean = analysis.analyze_trace(trace(0xfffffffe, 1))
        self.assertTrue(clean["conservation_ok"])
        self.assertEqual([p["counter_delta"] for p in clean["phases"]], [3, 0, 0])
        bad = analysis.analyze_trace(trace(1, 0))
        self.assertFalse(bad["conservation_ok"])
        self.assertEqual(bad["missing_ids"], list(range(4, 24)))
        t = trace()
        t["allocs"][1] = t["allocs"][0]
        bad = analysis.analyze_trace(t)
        self.assertFalse(bad["conservation_ok"])
        self.assertEqual((bad["dup_ids"], bad["missing_ids"]), ([1], [2]))
        t = trace()
        t["lifecycle"][1]["counter"] = 7
        self.assertFalse(analysis.analyze_trace(t)["phase_conservation_ok"])

    def test_invalid_counters_and_unpaired_lifetimes(self):
        for change in ("none", "negative", "after", "bracket", "missing_attachment"):
            with self.subTest(change=change):
                t = trace()
                if change == "none":
                    t["lifecycle"][1]["counter"] = None
                elif change == "negative":
                    t["counter_final"] = -1
                elif change == "bracket":
                    t["lifecycle"].append(dict(seq=6, kind="recorder_new_enter", role="main"))
                elif change == "missing_attachment":
                    t["lifecycle"].pop(0)
                else:
                    t["allocs"][0]["after"] = 0
                with self.assertRaises(ValueError):
                    analysis.analyze_trace(t)

    def test_differences_previously_hidden_by_equal_totals(self):
        x = record()
        self.assertIsNone(analysis.compare_summaries(x, x)["first_diff"])
        for change in ("incomplete", "conservation", "callbacks", "sync", "effect", "turn",
                       "input", "allocation", "roles", "phase", "position", "error"):
            with self.subTest(change=change):
                y = copy.deepcopy(x)
                a = y["analysis"]
                s = a["per_server"]["server#1"]
                wire = a["server_observations"]["server#1"]
                if change == "incomplete":
                    y["saw_done"] = False
                elif change == "conservation":
                    a["conservation_ok"] = False
                elif change == "callbacks":
                    s["entity_removed_cb_order"] = ["gsm", "soldier_mgr"]
                elif change == "sync":
                    s["start_sync_conn"] = [0]
                elif change == "effect":
                    s["effect_hit"] = [0]
                elif change == "turn":
                    wire["turns"] = [[232, 233]]
                elif change == "position":
                    wire["positions"] = [[230, -1., 1., .5]]
                elif change == "input":
                    y["pin_chacha"] = "1" * 64
                elif change == "allocation":
                    a["allocation_order"].reverse()
                elif change == "roles":
                    a["phases"][0]["roles"] = {"main": 3}
                elif change == "phase":
                    a["phases"].append(a["phases"][-1])
                else:
                    y["script_errors"] = ["hook failed"]
                self.assertIsNotNone(analysis.compare_summaries(x, y)["first_diff"])

    def test_stale_analysis_never_excuses_failed_run(self):
        x = dict(record(), instrumented=True, trace=trace(),
                 stdout="PHASE_MARK boot_ready\nPHASE_MARK scenario_done\n",
                 detach_reason=["process-terminated:None"])
        for change in ("failed", "timeout", "aborted", "trace"):
            y = copy.deepcopy(x)
            if change == "trace":
                y["trace"]["counter_final"] = 0
            elif change == "failed":
                y["script_errors"] = ["failed"]
            elif change == "aborted":
                y["stdout"] = ""
            else:
                y["forced_stop"] = True
            with self.assertRaises(ValueError):
                evidence.validate_result(y)

    def test_no_reuse_of_outputs_or_tracked_ledger(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, BOOST_WORK=tmp):
            old = Path(tmp) / "run/live_smoke/work/marker"
            old.parent.mkdir(parents=True)
            old.write_text("keep")
            for option in ("--suite", "--live-smoke"):
                with patch.object(probe, "ensure_loopback_only"), patch.object(sys, "argv", [
                        "test", option, "--out", str(old.parent.parent)]):
                    with self.assertRaises(FileExistsError):
                        probe.main()
            with self.assertRaises(FileExistsError):
                probe.write_new(old, "replaced")
            self.assertNotEqual(probe.new_run(None, "suite"), probe.new_run(None, "suite"))
            self.assertEqual(old.read_text(), "keep")

    def test_live_inputs_restricted(self):
        with patch.object(probe.socket, "if_nameindex", return_value=[(1, "lo"), (2, "eth0")]):
            with self.assertRaises(SystemExit):
                probe.ensure_loopback_only()
        with patch.object(probe, "ensure_loopback_only"):
            for opts in (dict(pin_hash="00"), dict(pin_chacha="X" * 64),
                         dict(pin_chacha="1" * 64, use_frida=False)):
                with self.assertRaisesRegex(ValueError, "lowercase hex"):
                    probe.run_single_process("rebuilt", {}, Path("."), Path("."), stage=Path("."), **opts)


if __name__ == "__main__":
    unittest.main()
