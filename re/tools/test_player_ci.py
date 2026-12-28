"""Boundaries between research checks and a standalone player checkout."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_player_build_isolation as iso
from check_player_export import _expected, WORKFLOW
import client_toolchain
import native_ci
import player_checks
import player_ci
import player_smoke
from player_workflow import standalone


class StandaloneChecks(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name).resolve()
        self.root = self.work / "checkout"
        for name in player_checks.INPUTS:
            path = self.root / name
            if name in ("src", "compat", "build_support", "client"):
                path.mkdir(parents=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
        for name in iso.audited_modules() | {"src/lib.rs"}:
            (self.root / name).touch()
        (self.root / ".git").mkdir()

    def test_source_set_and_platforms_match_the_ledger(self):
        modules = player_checks.source_modules(self.root)
        self.assertEqual(modules, iso.audited_modules())
        for video in (False, True):
            for flags, compat in (
                ({}, iso.REQUIRED_COMPAT_LINUX),
                ({"windows": True}, iso.REQUIRED_COMPAT_WINDOWS),
                ({"macos": True}, iso.REQUIRED_COMPAT_MACOS),
                ({"android": True}, iso.REQUIRED_COMPAT_ANDROID),
            ):
                selected = modules | compat | {"src/lib.rs"}
                if not video:
                    selected.remove(iso.VIDEO_WRITER)
                for files in (selected, selected | {"foreign.rs"}, selected - {"src/lib.rs"}):
                    expected = iso.check_player_dep_info(files, video_codecs=video, **flags)
                    self.assertEqual(
                        player_checks.player_input_errors(files, modules, video_codecs=video, **flags),
                        expected,
                    )
                    self.assertEqual(bool(expected), files != selected)
        self.assertIn(iso.VIDEO_WRITER, modules)
        extra = self.root / "src/extra.rs"
        extra.touch()
        with self.assertRaisesRegex(ValueError, "82 player modules"):
            player_checks.source_modules(self.root)
        extra.unlink()
        (self.root / "src/lib.rs").unlink()
        with self.assertRaisesRegex(ValueError, "lib.rs"):
            player_checks.source_modules(self.root)

    def test_build_is_direct_locked_and_requires_a_fresh_checkout(self):
        triple = "x86_64-unknown-linux-gnu"
        with patch.object(player_ci, "ROOT", self.root), patch.object(
            player_ci, "cargo_run", side_effect=RuntimeError("probe")
        ) as run:
            for forbidden in ("re", ".reference", ".gw2-build", "client/assets", "target"):
                path = self.root / forbidden
                path.mkdir()
                with self.assertRaisesRegex(ValueError, "unexpected input"):
                    player_ci.build_player(triple)
                path.rmdir()
            run.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, "probe"):
                player_ci.build_player(triple)
            self.assertEqual(run.call_args.args[0], [
                "cargo", "build", "--release", "--locked", "--lib", "--target", triple,
            ])
            self.assertEqual(run.call_args.kwargs["cwd"], self.root)
            target = Path(run.call_args.kwargs["env"]["CARGO_TARGET_DIR"])
            self.assertFalse(target.is_relative_to(self.root))
            self.assertFalse(target.exists())

    def test_smoke_uses_a_fresh_copy_and_separate_downloads(self):
        def run(root, scratch, package, engine, video):
            self.assertFalse(root.is_relative_to(self.root))
            self.assertFalse((root / ".git").exists())
            self.assertIsNone(package)
            self.assertFalse(video)
            self.assertEqual(engine, scratch / "engine/Godot")
            (root / ".gw2-build").mkdir()

        def godot(explicit, offline, *, work):
            self.assertIsNone(explicit)
            self.assertFalse(offline)
            self.assertFalse(work.is_relative_to(self.root))
            return work / "Godot", None

        with (
            patch.object(player_ci, "ROOT", self.root),
            patch.object(client_toolchain, "godot_path", side_effect=godot),
            patch.object(player_smoke, "run_smoke", side_effect=run) as mock,
            patch.object(player_ci, "summary"),
        ):
            player_ci.smoke("x86_64-unknown-linux-gnu")
            mock.assert_called_once()
            self.assertFalse(mock.call_args.args[0].exists())
            player_checks.check_tree(self.root, checkout=True)

    def test_download_cache_is_independent_of_the_checkout(self):
        private = self.work / "private"
        default = self.work / "default"
        with (
            patch.object(client_toolchain, "CACHE", default),
            patch.object(client_toolchain, "ROOT", self.root),
            patch.dict(os.environ, GODOT=""),
            patch.object(client_toolchain, "urlopen") as online,
        ):
            with self.assertRaises(ValueError):
                client_toolchain.godot_path(None, True, work=private)
            self.assertTrue((private / "downloads").is_dir())
            self.assertFalse(default.exists())
            online.assert_not_called()

    def test_research_wrapper_checks_the_same_commit_after_the_child_exits(self):
        def export(root):
            root.mkdir()
            return "f" * 40

        for stage in ("player", "smoke"):
            target = "aarch64-apple-darwin"
            with (
                patch.object(native_ci, "export_player", side_effect=export),
                patch.object(native_ci, "check_export") as audit,
                patch.object(native_ci, "summary"),
                patch.object(subprocess, "run") as child,
            ):
                native_ci.player_stage(stage, target)
                child.assert_called_once()
                cmd = child.call_args.args[0]
                self.assertEqual(cmd[:6], [sys.executable, "-E", "-s", "-B", "-X", "utf8"])
                self.assertEqual(cmd[6:], ["build_support/player_ci.py", stage, target])
                self.assertTrue(child.call_args.kwargs["check"])
                audit.assert_called_once_with(iso.REPO_ROOT, "f" * 40, child.call_args.kwargs["cwd"])

    def test_workflow_keeps_every_platform_and_player_condition(self):
        raw = (iso.REPO_ROOT / WORKFLOW).read_text(encoding="utf-8")
        actual = standalone(raw)
        self.assertEqual(actual.encode(), _expected(WORKFLOW, raw.encode()))
        self.assertNotIn("re/", actual)
        self.assertNotIn("native_ci.py", actual)
        self.assertEqual(actual.count("build_support/player_ci.py "), 3)
        for triple in (*player_ci.TARGETS, player_ci.IOS):
            self.assertIn(triple, actual)
        self.assertIn("persist-credentials: false", actual)
        for bad in (
            raw.replace("test accounting", "result accounting"),
            raw.replace("      - name: Measure", "      - uses: extra\n      - name: Measure"),
            raw.replace("Select native Rust", "Use re/tools"),
            raw.replace("player aarch64-apple-ios", "smoke aarch64-apple-ios"),
            raw.replace("native_ci.py player", "other.py player", 1),
            raw + raw,
        ):
            with self.assertRaises(ValueError):
                standalone(bad)


if __name__ == "__main__":
    unittest.main()
