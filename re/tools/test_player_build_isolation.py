#!/usr/bin/env python3
"""Unit and integration tests for `check_player_build_isolation.py`."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import unittest
import tempfile

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_player_build_isolation as iso  # noqa: E402


class PlayerBuildIsolationUnitTest(unittest.TestCase):
    def test_parse_nm_defined_symbols_strips_versions_and_addresses(self):
        sample = """
        000000000041a2f0 T __cxa_thread_atexit_impl@@GLIBC_2.18
        000000000041a300 T gdext_rust_init
                         T gw2_parse_len
        """
        self.assertEqual(
            iso.parse_nm_defined_symbols(sample),
            {"__cxa_thread_atexit_impl", "gdext_rust_init", "gw2_parse_len"},
        )

    def test_player_exports_pass_only_on_exact_original_two_symbols(self):
        self.assertEqual(
            iso.check_player_exports(
                {"__cxa_thread_atexit_impl", "gdext_rust_init"},
                {"__cxa_thread_atexit_impl", "gdext_rust_init"},
            ),
            [],
        )

    def test_player_exports_reject_each_leaked_gw2_symbol(self):
        for sym in sorted(iso.EXPECTED_DEV_GW2_EXPORTS):
            with self.subTest(leaked=sym):
                errs = iso.check_player_exports(
                    {"__cxa_thread_atexit_impl", "gdext_rust_init", sym},
                    {"__cxa_thread_atexit_impl", "gdext_rust_init"},
                )
                self.assertTrue(errs, f"expected failure when {sym} leaks into player-build")
                self.assertTrue(any(sym in e for e in errs), errs)

    def test_player_exports_reject_missing_gdext_or_unknown_extra_symbol(self):
        errs_missing = iso.check_player_exports({"__cxa_thread_atexit_impl"})
        self.assertTrue(errs_missing)
        errs_extra = iso.check_player_exports(
            {"__cxa_thread_atexit_impl", "gdext_rust_init", "unexpected_export"}
        )
        self.assertTrue(errs_extra)

    def test_dev_exports_require_all_eight_gw2_symbols_and_gdext_init(self):
        full_dev = set(iso.EXPECTED_DEV_GW2_EXPORTS) | {"gdext_rust_init", "__cxa_thread_atexit_impl"}
        self.assertEqual(iso.check_dev_exports(full_dev), [])
        for sym in sorted(iso.EXPECTED_DEV_GW2_EXPORTS):
            with self.subTest(missing=sym):
                errs = iso.check_dev_exports(full_dev - {sym})
                self.assertTrue(errs, f"expected failure when dev build drops {sym}")
                self.assertTrue(any(sym in e for e in errs), errs)
        self.assertTrue(iso.check_dev_exports(full_dev - {"gdext_rust_init"}))

    def test_parse_dep_info_handles_continuations_and_normalizes_paths(self):
        abs_keep = (REPO_ROOT / "re" / "scaffold" / "rng.rs").as_posix()
        sample = (
            f"target/release/libgw2_rebuild.so: src/lib.rs \\\n"
            f"  re/scaffold/mod.rs \\\n"
            f"  {abs_keep} \\\n"
            f"  src/../re/scaffold/events.rs \\\n"
            f"  re/scaffold/mod.rs\n"
        )
        self.assertEqual(
            iso.parse_dep_info_scaffold_files(sample, REPO_ROOT),
            ["re/scaffold/events.rs", "re/scaffold/mod.rs", "re/scaffold/rng.rs"],
        )

    def test_profile_inputs_are_not_interchangeable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dev = root / "x86_64-unknown-linux-gnu/debug/libgw2_rebuild.d"
            player = root / "release/libgw2_rebuild.d"
            for path in (dev, player):
                path.parent.mkdir(parents=True)
                path.touch()
            self.assertEqual(iso.resolve_dep_info_path(root, None), player)
            self.assertEqual(iso.resolve_dep_info_path(root, None, "debug"), dev)
            dev.unlink()
            self.assertFalse(iso.resolve_dep_info_path(root, None, "debug").exists())

    def test_dep_info_check_passes_clean_set_and_rejects_regressions(self):
        clean_set = sorted(iso.REQUIRED_KEEP_RUNTIME_LINUX)
        self.assertEqual(iso.check_scaffold_dep_info(clean_set), [])

        for leaked_file in (
            "re/scaffold/sampler.rs",
            "re/scaffold/capi.rs",
            "re/scaffold/audio_control_host.rs",
            "re/scaffold/audio_wav.rs",
            "re/scaffold/lan_runtime.rs",
            "re/scaffold/live_runtime.rs",
            "re/scaffold/unit_tests/live_client_lifecycle_truth.rs",
            "re/scaffold/live_client_diagnostics.rs",
            "re/scaffold/replay/probe.rs",
            "re/scaffold/function_probe.rs",
            "re/scaffold/history_probe.rs",
            "re/scaffold/id_probe.rs",
            "re/scaffold/obstacle_probe.rs",
            "re/scaffold/offline_handshake.rs",
            "re/scaffold/turn_probe.rs",
            "re/scaffold/remote.rs",
            "re/scaffold/room_server_room_provider.rs",
            "re/scaffold/serve_match.rs",
            "re/scaffold/effect_drawer_model.rs",
            "re/scaffold/entity_drawer_model.rs",
            "re/scaffold/play_screen_snapshot.rs",
            "re/scaffold/server_clock.rs",
            "re/scaffold/server_scope.rs",
            "re/scaffold/server_broker_http_handler.rs",
        ):
            with self.subTest(leaked_file=leaked_file):
                errs_leaked = iso.check_scaffold_dep_info([*clean_set, leaked_file])
                self.assertTrue(
                    any(leaked_file in e for e in errs_leaked),
                    errs_leaked,
                )

        missing_rt = [f for f in clean_set if f != "re/scaffold/rng.rs"]
        errs_rt = iso.check_scaffold_dep_info(missing_rt)
        self.assertTrue(any("rng.rs" in e for e in errs_rt), errs_rt)

        too_many = [*clean_set, *(f"re/scaffold/extra_{i}.rs" for i in range(40))]
        errs_count = iso.check_scaffold_dep_info(too_many)
        self.assertTrue(any("exceeds expected ceiling" in e for e in errs_count), errs_count)

    def test_static_source_isolation_contracts(self):
        client_rs = (REPO_ROOT / "src" / "graphwar_game_client.rs").read_text(encoding="utf-8")
        self.assertIn(
            '#[cfg(any(test, not(feature = "player-build")))]\n#[path = "../re/scaffold/live_runtime.rs"]\npub mod live_runtime;',
            client_rs,
        )
        self.assertNotIn("pub struct LiveGameClient", client_rs)
        self.assertNotIn("pub struct LiveRemoteHost", client_rs)
        mod_rs = (REPO_ROOT / "re" / "scaffold" / "mod.rs").read_text(encoding="utf-8")
        for mod_name in (
            "capi",
            "broker_runtime",
            "function_probe",
            "history_probe",
            "obstacle_probe",
            "offline_handshake",
            "offline_match",
            "remote",
            "replaydiff",
            "root_wiring",
            "serve_match",
            "server_clock",
            "server_scope",
            "tick_probe",
            "turn_probe",
        ):
            decl = (
                f"pub(crate) mod {mod_name};"
                if mod_name in ("broker_runtime", "tick_probe")
                else f"pub mod {mod_name};"
            )
            self.assertIn(f'#[cfg(not(feature = "player-build"))]\n{decl}' if mod_name not in ("root_wiring",) else decl, mod_rs)
        for win_only_mod in (
            "id_probe",
            "room_server_room_provider",
            "server_broker_http_handler",
            "server_broker_provider_connection",
            "server_broker_room_provider_handler",
            "server_broker_request_connection",
            "server_broker_room_request_handler",
        ):
            self.assertIn(
                f'#[cfg(any(not(feature = "player-build"), target_os = "windows"))]\npub mod {win_only_mod};',
                mod_rs,
            )
        replay_rs = (REPO_ROOT / "re" / "scaffold" / "replay.rs").read_text(encoding="utf-8")
        self.assertIn('#[cfg(not(feature = "player-build"))]\n#[no_mangle]\npub unsafe extern "C" fn gw2_replay_event_count', replay_rs)
        self.assertIn('#[cfg(not(feature = "player-build"))]\n#[no_mangle]\npub unsafe extern "C" fn gw2_replay_state_at', replay_rs)

        backend_rs = (REPO_ROOT / "src" / "graphwar_backend.rs").read_text(encoding="utf-8")
        self.assertIn('#[cfg(not(feature = "player-build"))]\nfn backend_diagnostics_table()', backend_rs)
        from v3_source_gap_audit import verify_backend_drop_source
        verify_backend_drop_source(backend_rs)

        self.assertIn(
            '#[cfg(not(feature = "player-build"))]\npub use crate::_scaffold::history_probe::{FunctionRecorderEvent, History};',
            (REPO_ROOT / "src" / "function_history_recorder.rs").read_text(encoding="utf-8"),
        )
        self.assertIn(
            '#[cfg(any(not(feature = "player-build"), target_os = "windows"))]\n        if let Some(id) = crate::_scaffold::id_probe::take()',
            (REPO_ROOT / "src" / "graphwar_id_maker.rs").read_text(encoding="utf-8"),
        )
        self.assertIn(
            '#[cfg(not(feature = "player-build"))]\npub use crate::_scaffold::obstacle_probe::ObstacleTable;',
            (REPO_ROOT / "src" / "graphwar_obstacle_manager.rs").read_text(encoding="utf-8"),
        )
        self.assertIn(
            '#[cfg(not(feature = "player-build"))]\npub use crate::_scaffold::turn_probe::{',
            (REPO_ROOT / "src" / "graphwar_turn_manager.rs").read_text(encoding="utf-8"),
        )
        self.assertIn(
            '#[cfg(not(feature = "player-build"))]\npub use crate::_scaffold::offline_handshake::{RoomState, on_new_connection, to_wire};',
            (REPO_ROOT / "src" / "graphwar_server_connection_handler.rs").read_text(encoding="utf-8"),
        )
        self.assertIn(
            '#[cfg(not(feature = "player-build"))]\n        crate::_scaffold::receive_probe::record(&self.event_queue, &event);',
            (REPO_ROOT / "src" / "graphwar_client_connection_handler.rs").read_text(encoding="utf-8"),
        )

    def test_cli_help_exits_zero(self):
        res = subprocess.run(
            [sys.executable, str(TOOLS_DIR / "check_player_build_isolation.py"), "--help"],
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--check", res.stdout)
        self.assertIn("--no-build", res.stdout)

    def test_live_isolation_check_passes(self):
        target_dir = Path(
            os.environ.get("CARGO_TARGET_DIR") or (REPO_ROOT / ".agent-work" / "target")
        )
        cmd = [
            sys.executable,
            str(TOOLS_DIR / "check_player_build_isolation.py"),
            "--check",
            "--target-dir",
            str(target_dir),
        ]
        # Cargo must validate freshness even if a stale pair of libraries passes the checks.
        res = subprocess.run(
            cmd,
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"check_player_build_isolation.py --check failed:\nstdout:\n{res.stdout}\nstderr:\n{res.stderr}",
        )
        self.assertIn("OK: player-build isolation checks passed.", res.stdout)


if __name__ == "__main__":
    unittest.main()
