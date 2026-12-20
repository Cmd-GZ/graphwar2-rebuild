#!/usr/bin/env python3
"""Verify workspace and package feature isolation for codecs and serde_json."""
import os
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]
VIDEO_CODEC_CRATES = ("minimp4", "openh264", "openh264-sys2")
PACKAGE_SCOPES = (
    ("workspace", ()),
    ("gw2-rebuild", ("-p", "gw2-rebuild")),
    ("gw2-re", ("-p", "gw2-re")),
)
TARGETS = ("x86_64-pc-windows-gnu", "x86_64-unknown-linux-gnu")
CRATE_NAME_RE = re.compile(r"([A-Za-z0-9][A-Za-z0-9_-]*)\s+v[0-9]+\.[0-9]+")


def cargo_env():
    env = dict(os.environ)
    if not env.get("CARGO_HOME"):
        ref_home = ROOT / ".reference" / "cargo-home"
        if ref_home.is_dir():
            env["CARGO_HOME"] = str(ref_home)
    return env


def run_cargo_tree(args):
    cmd = ["cargo", "tree", "--frozen", *args]
    result = subprocess.run(
        cmd,
        cwd=ROOT,
        env=cargo_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"command failed ({result.returncode}): {' '.join(cmd)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result.stdout


def extract_crates(tree_output):
    return set(CRATE_NAME_RE.findall(tree_output))


class FeatureIsolationTest(unittest.TestCase):
    def test_pcm_reader_is_an_engine_dependency(self):
        for target in TARGETS:
            for features in ((), ("--features", "gdext-bindings"), ("--features", "player-build")):
                with self.subTest(target=target, features=features):
                    output = run_cargo_tree([
                        "-p", "gw2-rebuild", "--target", target, "--no-default-features",
                        *features, "-e", "normal", "--depth", "1",
                    ])
                    self.assertEqual("hound" in extract_crates(output), bool(features), output)
                    if features:
                        self.assertIn("hound v3.5.1", output)

    def test_player_build_excludes_video_codecs_across_all_scopes(self):
        for target in TARGETS:
            for scope_name, pkg_args in PACKAGE_SCOPES:
                for depth_args in (("--depth", "2"), ()):
                    with self.subTest(target=target, scope=scope_name, depth=depth_args):
                        output = run_cargo_tree(
                            [
                                *pkg_args,
                                "--target",
                                target,
                                "--no-default-features",
                                "--features",
                                "player-build",
                                "-e",
                                "normal,build",
                                *depth_args,
                            ]
                        )
                        crates = extract_crates(output)
                        leaked = sorted(c for c in (*VIDEO_CODEC_CRATES, "minimp4-sys") if c in crates)
                        self.assertEqual(
                            leaked,
                            [],
                            f"video-codecs crates leaked into {scope_name} ({target}): {leaked}\n{output}",
                        )

    def test_video_codecs_feature_includes_codec_crates_across_all_scopes(self):
        for target in TARGETS:
            for scope_name, pkg_args in PACKAGE_SCOPES:
                for feat_args in (
                    ("--features", "video-codecs"),
                    ("--no-default-features", "--features", "player-build,video-codecs"),
                ):
                    with self.subTest(target=target, scope=scope_name, features=feat_args):
                        output = run_cargo_tree(
                            [
                                *pkg_args,
                                "--target",
                                target,
                                *feat_args,
                                "-e",
                                "normal,build",
                                "--depth",
                                "2",
                            ]
                        )
                        crates = extract_crates(output)
                        missing = [c for c in VIDEO_CODEC_CRATES if c not in crates]
                        self.assertEqual(
                            missing,
                            [],
                            f"expected video-codecs crates missing from {scope_name} ({target}): {missing}\n{output}",
                        )

    def test_serde_json_arbitrary_precision_boundary(self):
        # gw2-rebuild normal/build graph must not activate serde_json/arbitrary_precision;
        # gw2-re (and workspace unification) explicitly enables it in re/Cargo.toml.
        rebuild_tree = run_cargo_tree(
            [
                "-p",
                "gw2-rebuild",
                "--target",
                "x86_64-pc-windows-gnu",
                "--no-default-features",
                "--features",
                "player-build",
                "-e",
                "normal,build",
                "-f",
                "{p} [{f}]",
            ]
        )
        rebuild_serde = [line for line in rebuild_tree.splitlines() if "serde_json v" in line]
        self.assertTrue(rebuild_serde, f"serde_json missing from gw2-rebuild graph:\n{rebuild_tree}")
        for line in rebuild_serde:
            self.assertNotIn("arbitrary_precision", line)

        re_tree = run_cargo_tree(
            [
                "-p",
                "gw2-re",
                "--target",
                "x86_64-pc-windows-gnu",
                "--no-default-features",
                "--features",
                "player-build",
                "-e",
                "normal,build",
                "-f",
                "{p} [{f}]",
            ]
        )
        re_serde = [line for line in re_tree.splitlines() if "serde_json v" in line]
        self.assertTrue(re_serde, f"serde_json missing from gw2-re graph:\n{re_tree}")
        self.assertTrue(any("arbitrary_precision" in line for line in re_serde), re_serde)


if __name__ == "__main__":
    unittest.main()
