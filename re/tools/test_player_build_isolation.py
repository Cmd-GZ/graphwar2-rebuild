#!/usr/bin/env python3
"""Unit and integration tests for `check_player_build_isolation.py`."""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import os
import re
from pathlib import Path, PureWindowsPath
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parents[1]
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_player_build_isolation as iso  # noqa: E402
import check_status  # noqa: E402


class PlayerBuildIsolationUnitTest(unittest.TestCase):
    def test_source_reference_count_is_a_line_union(self):
        with tempfile.TemporaryDirectory() as directory:
            src = Path(directory)
            (src / "a.rs").write_text(
                '#[cfg(test)] // _scaffold _scaffold\n#[path = "../re/f.rs"] mod _scaffold;\n',
                encoding="utf-8",
            )
            (src / "b.rs").write_text("// ../re/ ../re/\n", encoding="utf-8")
            (src / "c.rs").write_text("// aa/re/\n", encoding="utf-8")
            (src / "d.rs.bak").write_text("_scaffold", encoding="utf-8")
            self.assertEqual(check_status.research_reference_counts(src), (3, 2, 3, 2, 2))
        self.assertFalse(check_status.contains_field("183 份源码中 76 份共 251 行命中", "83 份源码中 76 份共 251 行命中"))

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
        root = Path("scratch").resolve() / "re" / "Graphwar II"
        escaped = root.as_posix().replace(" ", "\\ ")
        sample = (
            f"{escaped}/target/libgw2_rebuild.so: src/lib.rs \\\n"
            f"  re/scaffold/mod.rs \\\r\n"
            f"  {escaped}/re/scaffold/rng.rs \\\n"
            f"  src/../re/scaffold/events.rs \\\n"
            f"  re/scaffold/mod.rs\n"
            f"second: {escaped}/re/fixtures/a\\ file.tsv\n"
            "src/lib.rs:\n"
            "# env-dep:ignored\n"
        )
        self.assertEqual(
            iso.parse_dep_info_files(sample, root),
            ["re/fixtures/a file.tsv", "re/scaffold/events.rs", "re/scaffold/mod.rs",
             "re/scaffold/rng.rs", "src/lib.rs"],
        )

    @staticmethod
    def player_inputs():
        # Compare the actual source tree with the independent module ledger.
        src = {"src/" + p.name for p in (REPO_ROOT / "src").glob("*.rs")}
        return (src - {iso.VIDEO_WRITER}) | {
            "compat/math/mod.rs", "compat/math/elf_math.rs",
            "compat/runtime/bot_workers.rs", "compat/runtime/linux_signals.rs",
        }

    def test_direct_and_staged_dep_info_must_belong_to_the_expected_export(self):
        for root in (Path("/tmp/re/one"), Path("D:/project")):
            direct = str(root).replace("\\", "/")
            stage = f"{direct}/.gw2-build/player-one"
            for base, expected in [(direct, "direct"), (stage, "stage"), (direct + "-other", "neither")]:
                text = f"lib: {base}/src/lib.rs {base}/src/../compat/math/mod.rs"
                for mode in ("direct", "stage"):
                    flags = dict(require_direct=mode == "direct", require_staging=mode == "stage")
                    if mode == expected:
                        self.assertEqual(iso.parse_dep_info_files(text, root, **flags),
                                         ["compat/math/mod.rs", "src/lib.rs"])
                    else:
                        with self.assertRaises(ValueError):
                            iso.parse_dep_info_files(text, root, **flags)
            for extra in ("/elsewhere/src/lib.rs", "../bad", f"{direct}/../neighbor/src/lib.rs", "src/other.rs"):
                with self.assertRaises(ValueError):
                    iso.parse_dep_info_files(f"lib: {direct}/src/lib.rs {extra}", root, require_direct=True)

    def test_direct_player_inputs_bind_a_single_existing_cargo_output(self):
        with tempfile.TemporaryDirectory(prefix="test cargo ") as directory:
            root = Path(directory).resolve()
            (root / "target").mkdir()
            (root / "src").mkdir()
            source = root / "src/lib.rs"
            for name in ("gw2_rebuild.dll", "libgw2_rebuild.so", "libgw2_rebuild.dylib"):
                lib = root / "target" / name
                lib.touch()
                dep = lib.with_suffix(".d")
                rlib = lib.with_name("libgw2_rebuild.rlib")

                def rule(output):
                    return f"{output}: {root}/src/lib.rs".replace(" ", r"\ ").replace(r":\ ", ": ")

                def verify():
                    return iso.direct_player_inputs(root, lib)

                dep.write_text(rule(lib), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "missing or linked input"):
                    verify()
                source.touch()
                self.assertEqual(verify(), ["src/lib.rs"])
                dep.write_text(rule(rlib), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "dep-info output"):
                    verify()
                rlib.touch()
                self.assertEqual(verify(), ["src/lib.rs"])
                rlib.unlink()
                for bad in (rule(root / name), rule(lib) + "\nother: src/lib.rs", rule(lib) + "\n" + rule(lib)):
                    dep.write_text(bad, encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "dep-info"):
                        verify()
                source.unlink()
                lib.unlink()

    @unittest.skipIf(os.name == "nt", "POSIX symlink traversal")
    def test_direct_dep_info_resolves_parents_before_deduplication(self):
        with tempfile.TemporaryDirectory(prefix="player paths ") as directory:
            root = Path(directory).resolve()
            for base in (root, root / "other"):
                (base / "src").mkdir(parents=True)
                (base / "src/lib.rs").touch()
                (base / "lib.so").touch()
            (root / "alias").symlink_to("other/src", target_is_directory=True)
            lib = root / "lib.so"
            src = root / "src/lib.rs"
            dep = lib.with_suffix(".d")

            def verify(output, *inputs):
                paths = [str(p).replace(" ", r"\ ") for p in (output, *inputs)]
                dep.write_text(paths[0] + ": " + " ".join(paths[1:]), encoding="utf-8")
                return iso.direct_player_inputs(root, lib)

            self.assertEqual(verify(lib, root / "src/../src/lib.rs"), ["src/lib.rs"])
            for parent in ("alias", "absent"):
                via = root / parent / ".."
                other = via / "src/lib.rs"
                for inputs in ((other,), (src, other), (other, src)):
                    with self.subTest(inputs=inputs):
                        with self.assertRaisesRegex(ValueError, "missing or linked input"):
                            verify(lib, *inputs)
                with self.subTest(parent=parent), self.assertRaisesRegex(ValueError, "dep-info output"):
                    verify(via / "lib.so", src)

    def test_staged_checkout_under_re_and_mixed_roots(self):
        root = (Path("scratch").resolve() / "re" / "Graphwar II" / ".gw2-build" / "player-xyz")
        escaped = root.as_posix().replace(" ", "\\ ")
        paths = self.player_inputs()
        sample = "out: " + " ".join(f"{escaped}/{p}" for p in paths)
        parsed = iso.parse_dep_info_files(sample)
        self.assertEqual(parsed, sorted(paths))
        self.assertEqual(iso.check_player_dep_info(parsed), [])
        for extra in ("re/fixtures/extra.tsv", f"{escaped}/re/notes.txt",
                      f"{escaped}/../other/src/lib.rs", f"{escaped}/../other/src/axis_drawer.rs"):
            with self.subTest(extra=extra):
                files = iso.parse_dep_info_files(sample + " " + extra)
                self.assertTrue(iso.check_player_dep_info(files))

    def test_windows_drive_letters_escaped_spaces_and_relative_rustc_inputs(self):
        root = r"C:\work\re\Graphwar\ II"
        paths = self.player_inputs() - {"compat/math/elf_math.rs", "compat/runtime/linux_signals.rs"}
        paths.add("compat/math/windows_math.rs")
        absolute = [root + "\\" + s.replace("/", "\\") for s in sorted(paths)]
        sample = r"D:\out\gw2_rebuild.dll: " + " \\\r\n ".join(absolute)
        parsed = iso.parse_dep_info_files(sample)
        self.assertEqual(parsed, sorted(paths))
        self.assertEqual(iso.check_player_dep_info(parsed, windows=True), [])
        self.assertTrue(iso.check_player_dep_info(parsed))
        for leak in (r"src\..\re\scaffold\capi.rs", root + r"\RE\fixtures\a\ b.txt"):
            with self.subTest(leak=leak):
                files = iso.parse_dep_info_files(sample + " " + leak)
                self.assertTrue(iso.check_player_dep_info(files, windows=True))
        self.assertEqual(
            iso.parse_dep_info_files(r"D:\out\gw2_rebuild.d: src\lib.rs src\..\compat\math\mod.rs"),
            ["compat/math/mod.rs", "src/lib.rs"],
        )

    def test_player_at_windows_volume_root(self):
        for drive in ("X:/", "x:/"):
            root = PureWindowsPath(drive)
            for src in ("src/lib.rs", "../src/lib.rs"):
                line = f"lib: {root / src} {root / 'compat/math/mod.rs'}"
                with self.subTest(drive=drive, src=src):
                    expected = ["compat/math/mod.rs", "src/lib.rs"]
                    self.assertEqual(iso.parse_dep_info_files(line, root, require_direct=True), expected)
                    self.assertEqual(iso.parse_dep_info_files(line), expected)
        with self.assertRaises(ValueError):
            iso.parse_dep_info_files("lib: X:/src/lib.rs Y:/src/lib.rs", root, require_direct=True)

    def test_profile_inputs_are_not_interchangeable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dev = root / "x86_64-unknown-linux-gnu/debug/libgw2_rebuild.so"
            player = root / "release/libgw2_rebuild.so"
            for path in (dev, player):
                path.parent.mkdir(parents=True)
                path.touch()
                path.with_suffix(".d").touch()
            self.assertEqual(iso.profile_artifacts(root, "release"), (player, player.with_suffix(".d")))
            self.assertEqual(iso.profile_artifacts(root, "debug"), (dev, dev.with_suffix(".d")))
            # A stale dep-info from the native target cannot validate this explicit target.
            (root / "debug").mkdir()
            (root / "debug/libgw2_rebuild.d").touch()
            dev.with_suffix(".d").unlink()
            self.assertFalse(iso.profile_artifacts(root, "debug")[1].exists())
            other = root / "external/libgw2_rebuild.so"
            self.assertEqual(iso.profile_artifacts(root, "release", other)[1], other.with_suffix(".d"))

    def test_no_build_json_does_not_hide_text_inputs_or_empty_manifests(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            dev = folder / "dev.d"
            player = folder / "player.d"
            dev.write_text("dev: " + " ".join(iso.REQUIRED_DEV_SCAFFOLD), encoding="utf-8")
            clean = "player: " + " ".join(sorted(self.player_inputs()))
            for text, ok in ((clean, True), (clean + " re/readme.txt", False), ("", False)):
                player.write_text(text, encoding="utf-8")
                output = io.StringIO()
                exports = [iso.EXPECTED_PLAYER_EXPORTS, iso.EXPECTED_DEV_GW2_EXPORTS | {"gdext_rust_init"}]
                with (patch.object(iso, "ORIG_LINUX_SO", folder / "absent"),
                      patch.object(iso, "read_nm_defined_symbols", side_effect=exports), redirect_stdout(output)):
                    rc = iso.main(["--check", "--no-build", "--json", "--player-so", str(player.with_suffix(".so")),
                                   "--dev-so", str(dev.with_suffix(".so"))])
                report = json.loads(output.getvalue())
                self.assertEqual(report["original_exports_check"], "skipped")
                self.assertEqual(rc == 0, ok)
                self.assertEqual(report["ok"], ok)
                self.assertEqual(report["scaffold_dep_info_after"], 0)
                self.assertEqual(report["player_re_inputs"], ["re/readme.txt"] if "re/readme.txt" in text else [])

    def test_explicit_original_library_is_required_before_build(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(iso, "build_artifacts") as build:
            with self.assertRaisesRegex(FileNotFoundError, "original library"):
                iso.main(["--check", "--orig-so", str(Path(tmp) / "absent")])
            build.assert_not_called()

    def test_no_research_input_is_permitted(self):
        clean = self.player_inputs()
        for name in ("re/scaffold/mod.rs", "re/scaffold/rng.rs", "re/scaffold/unknown.rs",
                     "re/fixtures/truth.jsonl", "re/docs/README.md", "re/fixture file", "re/log"):
            with self.subTest(name=name):
                errors = iso.check_player_dep_info(clean | {name})
                self.assertTrue(any(name in e for e in errors), errors)
        # Even an entire copy under this checkout's re/ directory must fail.
        root = (REPO_ROOT / "re").as_posix().replace(" ", "\\ ")
        sample = "out: " + " ".join(f"{root}/{p}" for p in clean)
        self.assertTrue(iso.check_player_dep_info(iso.parse_dep_info_files(sample)))

    def test_empty_partial_malformed_or_wrong_video_profile_fails(self):
        clean = self.player_inputs()
        video = clean | {iso.VIDEO_WRITER}
        self.assertEqual(iso.check_player_dep_info(clean), [])
        self.assertEqual(iso.check_player_dep_info(video, video_codecs=True), [])
        self.assertTrue(iso.check_player_dep_info(clean, video_codecs=True))
        self.assertTrue(iso.check_player_dep_info(video))
        for sample in ("", "src/lib.rs:\n", "# env-dep:x=y", "target: src/lib.rs"):
            with self.subTest(sample=sample):
                self.assertTrue(iso.check_player_dep_info(iso.parse_dep_info_files(sample)))
        with self.assertRaises(ValueError):
            iso.parse_dep_info_files("target: src/lib.rs\nre/fixtures/bad.txt\n")
        for omitted in sorted(clean):
            with self.subTest(omitted=omitted):
                errors = iso.check_player_dep_info(clean - {omitted})
                self.assertTrue(any(omitted in e for e in errors), errors)

    def test_dev_inputs_are_a_negative_control(self):
        dev = self.player_inputs() | iso.REQUIRED_DEV_SCAFFOLD
        self.assertEqual(iso.check_dev_dep_info(dev), [])
        self.assertTrue(iso.check_player_dep_info(dev))
        self.assertTrue(iso.check_dev_dep_info(self.player_inputs()))
        self.assertTrue(iso.check_dev_dep_info([]))
        for path in sorted(iso.REQUIRED_DEV_SCAFFOLD):
            with self.subTest(path=path):
                errors = iso.check_dev_dep_info(dev - {path})
                self.assertTrue(any(path in error for error in errors), errors)
                errors = iso.check_player_dep_info(self.player_inputs() | {path})
                self.assertTrue(any(path in error for error in errors), errors)

    def test_cli_profile_selects_build_feature(self):
        parser = iso.build_parser()
        self.assertFalse(parser.parse_args(["--check"]).no_build)
        self.assertFalse(parser.parse_args(["--build"]).no_build)
        self.assertTrue(parser.parse_args(["--no-build"]).no_build)
        for video in (False, True):
            with self.subTest(video=video), patch.object(iso, "run_cmd") as run:
                iso.build_artifacts(Path("target"), video_codecs=video)
                player, dev = run.call_args_list
                self.assertEqual(player.args[0][-1], "player-build,video-codecs" if video else "player-build")
                self.assertIn("--no-default-features", player.args[0])
                self.assertEqual(dev.args[0][-1], "gdext-bindings")

    def test_static_source_isolation_contracts(self):
        lib_rs = (REPO_ROOT / "src/lib.rs").read_text(encoding="utf-8")
        probe_gate = '#[cfg(any(not(feature = "player-build"), all(test, not(feature = "standalone"))))]\n'
        self.assertIn(
            probe_gate + '#[doc(hidden)]\n'
            '#[path = "../re/scaffold/mod.rs"]\npub mod _scaffold;', lib_rs,
        )
        self.assertEqual(lib_rs.count("mod _scaffold;"), 1)
        self.assertIn('#[cfg(feature = "video-codecs")]\npub mod graphwar_video_writer;', lib_rs)
        client_rs = (REPO_ROOT / "src" / "graphwar_game_client.rs").read_text(encoding="utf-8")
        self.assertNotIn("live_runtime", client_rs)
        self.assertNotIn("FrameTicks", client_rs)
        self.assertNotIn("pub struct LiveGameClient", client_rs)
        self.assertNotIn("pub struct LiveRemoteHost", client_rs)
        mod_rs = (REPO_ROOT / "re" / "scaffold" / "mod.rs").read_text(encoding="utf-8")
        for name in ("live_runtime", "campaign_control_harness"):
            self.assertIn(probe_gate + f"pub mod {name};", mod_rs)
            self.assertEqual(mod_rs.count(f"mod {name};"), 1)
        campaign = (REPO_ROOT / "src/graphwar_campaign_control.rs").read_text(encoding="utf-8")
        self.assertIn('#[cfg(not(feature = "player-build"))]\npub mod campaign_model {', mod_rs)
        for name in ("campaign_save_model", "campaign_level_diagnostics"):
            self.assertEqual(mod_rs.count(f'include!("{name}.rs");'), 1)
        for term in ("../re/", "CampaignControlHarness", "CampaignSave", "CampaignProgress"):
            self.assertNotIn(term, campaign)
        positions = (REPO_ROOT / "src/graphwar_plane_pos_manager.rs").read_text(encoding="utf-8")
        self.assertNotIn("positions_sorted", positions)
        self.assertIn(
            '#[cfg(all(not(feature = "gdext-bindings"), not(feature = "player-build")))]\n'
            'pub mod gdext;', mod_rs,
        )
        for mod_name in (
            "capi",
            "broker_runtime",
            "lan_runtime",
            "function_probe",
            "history_probe",
            "obstacle_probe",
            "offline_handshake",
            "server",
            "offline_match",
            "remote",
            "replaydiff",
            "serve_match",
            "server_clock",
            "server_scope",
            "tick_probe",
            "turn_probe",
            "id_probe",
            "room_server_room_provider",
            "server_broker_http_handler",
            "server_broker_provider_connection",
            "server_broker_room_provider_handler",
            "server_broker_request_connection",
            "server_broker_room_request_handler",
        ):
            prefix = "pub(crate)" if mod_name == "tick_probe" else "pub"
            self.assertIn(f'#[cfg(not(feature = "player-build"))]\n{prefix} mod {mod_name};', mod_rs)
        self.assertIn(
            '#[cfg(all(feature = "gdext-bindings", not(feature = "player-build")))]\n'
            'pub mod root_wiring;', mod_rs,
        )
        replay_rs = (REPO_ROOT / "re" / "scaffold" / "replay.rs").read_text(encoding="utf-8")
        self.assertIn('#[cfg(not(feature = "player-build"))]\n#[no_mangle]\npub unsafe extern "C" fn gw2_replay_event_count', replay_rs)
        self.assertIn('#[cfg(not(feature = "player-build"))]\n#[no_mangle]\npub unsafe extern "C" fn gw2_replay_state_at', replay_rs)

        backend_rs = (REPO_ROOT / "src" / "graphwar_backend.rs").read_text(encoding="utf-8")
        self.assertNotIn("backend_diagnostics_table", backend_rs)
        self.assertNotIn("struct BackendDiagnostics", backend_rs)
        lan_rs = (REPO_ROOT / "re/scaffold/lan_runtime.rs").read_text(encoding="utf-8")
        for table in ("LAN", "BROKER"):
            self.assertIn(f"static {table}: Mutex<BTreeMap<", lan_rs)
            self.assertNotIn(f"static {table}:", backend_rs)
        from v3_source_gap_audit import rust_code, verify_backend_drop_source
        verify_backend_drop_source(backend_rs)
        modules = sorted((REPO_ROOT / "src").glob("*.rs"))
        self.assertEqual(len(modules), 83)
        export = re.compile(r"\bpub\s*(?:\([^)]*\)\s*)?use\b[^;]*\b_scaffold\b")
        for module in modules:
            with self.subTest(module=module.name):
                self.assertNotRegex(rust_code(module.read_text(encoding="utf-8")), export)
        lan = "".join(rust_code(lan_rs).split())
        self.assertIn(
            "implDropforNetworkCleanup{fndrop(&mutself){"
            "entries(&LAN).remove(&self.0);entries(&BROKER).remove(&self.0);}}",
            lan,
        )
        self.assertIn(
            "fndiagnostics_cleanup(&self)->NetworkCleanup{NetworkCleanup(self.diagnostics_key())}",
            lan,
        )

        self.assertNotIn(
            "history_probe",
            (REPO_ROOT / "src" / "function_history_recorder.rs").read_text(encoding="utf-8"),
        )
        self.assertIn(
            '#[cfg(not(feature = "player-build"))]\n        if let Some(id) = crate::_scaffold::id_probe::take()',
            (REPO_ROOT / "src" / "graphwar_id_maker.rs").read_text(encoding="utf-8"),
        )
        self.assertNotIn(
            "obstacle_probe",
            (REPO_ROOT / "src/graphwar_obstacle_manager.rs").read_text(encoding="utf-8"),
        )
        self.assertIn('#[cfg(not(feature = "player-build"))]\npub mod obstacle_probe;', mod_rs)
        for name, interface in (
            ("turn_manager", "turn_probe"),
            ("level_generator", "level_catalog"),
            ("function_manager", "function_probe"),
            ("play_screen_control", "turnstate"),
            ("game_state_manager", "turnstate"),
            ("game_state_manager", "offline_events"),
        ):
            with self.subTest(module=name, research=interface):
                contents = (REPO_ROOT / "src" / f"graphwar_{name}.rs").read_text(encoding="utf-8")
                self.assertNotIn(interface, contents)
                self.assertIn(
                    f'#[cfg(not(feature = "player-build"))]\npub mod {interface};', mod_rs
                )
        self.assertIn(
            "pub use crate::_scaffold::offline_handshake::{on_new_connection, to_wire, RoomState};",
            (REPO_ROOT / "re/scaffold/server.rs").read_text(encoding="utf-8"),
        )
        self.assertNotIn(
            "offline_handshake",
            (REPO_ROOT / "src/graphwar_server_connection_handler.rs").read_text(encoding="utf-8"),
        )
        self.assertNotIn("pub use crate::_scaffold::function_probe", client_rs)
        self.assertIn(
            '#[cfg(not(feature = "player-build"))]\n        crate::_scaffold::receive_probe::record(&self.event_queue, &event);',
            (REPO_ROOT / "src" / "graphwar_client_connection_handler.rs").read_text(encoding="utf-8"),
        )

    def test_layout_metadata_stays_available_without_runtime_reexports(self):
        matrix = REPO_ROOT / "re/docs/coverage-matrix.tsv"
        files = [
            line.split("\t", 1)[0]
            for line in matrix.read_text(encoding="utf-8").splitlines()
            if line and not line.startswith(("#", "module\t"))
        ]
        self.assertEqual(len(files), 82)
        self.assertEqual(len(set(files)), 82)
        src = REPO_ROOT / "src"
        meta = REPO_ROOT / "re/scaffold/re_meta"
        self.assertEqual({p.name for p in src.glob("*.rs")}, {*files, "lib.rs"})
        self.assertEqual({p.name for p in meta.glob("*.rs")}, {*files, "mod.rs"})
        registry = (meta / "mod.rs").read_text(encoding="utf-8").splitlines()
        for filename in files:
            with self.subTest(module=filename):
                self.assertIn(f"pub mod {Path(filename).stem};", registry)
                self.assertNotIn("re_meta", (src / filename).read_text(encoding="utf-8"))
        self.assertNotIn("re_meta", (src / "lib.rs").read_text(encoding="utf-8"))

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
