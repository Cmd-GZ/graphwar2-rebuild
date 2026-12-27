#!/usr/bin/env python3
"""Run the public native checks. No installed game, personal files or secrets."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import re
import struct
import subprocess
import sys
import tempfile

from check_player_build_isolation import (
    DESKTOP_TARGETS as TARGETS,
    check_binary,
    check_player_dep_info,
    parse_dep_info_files,
    require,
)
from clean_player import check_player, check_tree, export_player

ROOT = Path(__file__).resolve().parents[2]
IOS = "aarch64-apple-ios"
IOS_HOST = "x86_64-apple-darwin"
IOS_MINIMUM = "15.0"
SUITES = (
    "enum_codec_truth",
    "event_layout_truth",
    "events",
    "function_token_truth",
    "game_recorder_truth",
    "graphwar_event",
    "graphwar_color_manager",
    "graphwar_module_container",
    "graphwar_player_manager",
    "graphwar_rank_manager",
    "graphwar_name_manager",
    "replay_reader_truth",
    "replay_player_truth",
    "replay_function_truth",
    "lobby_replay_control_truth",
    "diff_conv",
    "diffconv_parity",
    "replay_diff",
    "replay_endings_truth",
)
PRIVATE = {
    "real_corpus_replays_that_are_byte_identical",
    "conv_layer_matches_the_kernel_bit_for_bit_on_the_fixed_sample",
    "full_corpus_parity_matches_the_documented_command",
    "all_replay_frames_match_sender_and_linux_receiver",
    "replay_list_and_clicks_on_frozen_snapshot",
    "real_corpus_smoke_if_present",
    "recorded_inputs_up_to_each_ending",
    "replay_endpoints_and_original_point_vectors",
    "original_checkpoint_tables_on_every_frozen_replay",
    "frozen_replays_compare_original_input_and_typed_reencode_separately",
}


def summary(message):
    print(message, flush=True)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as out:
            print(message + "\n", file=out)


def annotate(level, message):
    if os.environ.get("GITHUB_ACTIONS") == "true":
        data = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::{level} title=Native player::{data}", flush=True)


def failed_checks(output):
    """Keep annotations limited to public test names, source locations and error codes."""
    names = re.findall(r"^test ([a-zA-Z0-9_:]{1,150}) \.\.\. FAILED$", output, re.M)
    sites = re.findall(
        r"(?:panicked at |--> )((?:re/)?(?:tests|src)/[A-Za-z0-9_/]+\.rs:\d+:\d+)",
        output.replace("\\", "/"),
    )
    codes = re.findall(r"^error\[(E\d{4})\]", output, re.M)
    kinds = [
        label
        for text, label in (
            ("error: linking with", "linker error"),
            ("could not compile", "compilation failed"),
            ("failed to get", "dependency unavailable"),
            ("failed to download", "download failed"),
            ("failed to run custom build command", "build script failed"),
            ("process didn't exit successfully", "subprocess failed"),
        )
        if text in output
    ]
    return list(dict.fromkeys(names + sites + codes + kinds))[:10]


def cargo_run(cmd, **kwargs):
    process = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        **kwargs,
    )
    print(process.stdout, flush=True)
    if process.returncode:
        items = failed_checks(process.stdout)
        annotate(
            "error", f"Cargo {cmd[1]} exited {process.returncode}. " + ", ".join(items)
        )
    return process


def smoke(target):
    sys.path.insert(0, str(ROOT))
    from build_support.client_toolchain import godot_path

    engine, _ = godot_path(None, False)
    check_player(None, engine, False)
    summary(
        f"**Headless scene passed** · `{target}` · offline build from a second clean export. "
        "Synthetic images, fonts and sounds only. No comparison to the original."
    )


def native_host(target):
    machine = platform.machine().lower().replace("amd64", "x86_64")
    if target == IOS:
        # Both Mac architectures can build for iPhoneOS. Check the host rustc
        # against the machine running Cargo, not the architecture of the dylib.
        target = "aarch64-apple-darwin" if machine == "arm64" else IOS_HOST
    system, arch, _ = TARGETS[target]
    require((platform.system(), machine) == (system, arch), f"wrong host for {target}")
    version = subprocess.check_output(["rustc", "-vV"], text=True)
    print(version, flush=True)
    require(f"host: {target}" in version.splitlines(), f"wrong Rust host for {target}")


def check_ios_library(library):
    """Check a device dylib without loading it into a macOS process."""
    with library.open("rb") as f:
        require(
            f.read(16) == struct.pack("<4I", 0xFEEDFACF, 0x0100000C, 0, 6),
            "expected a thin arm64 MH_DYLIB",
        )

    def xcode(*args):
        return subprocess.check_output(
            ["xcrun", "--sdk", "iphoneos", *args, str(library)], text=True
        )

    # macOS, Catalyst and the iOS simulator also produce arm64 dylibs.
    commands = xcode("otool", "-l")
    platforms = re.findall(r"^\s*platform\s+(\S+)\s*$", commands.lower(), re.M)
    versions = re.findall(r"^\s*minos\s+(\S+)\s*$", commands.lower(), re.M)
    require(
        len(re.findall(r"^\s*cmd\s+LC_BUILD_VERSION\s*$", commands, re.M)) == 1
        and "LC_VERSION_MIN_" not in commands
        and platforms in (["ios"], ["2"]),
        "expected one iPhoneOS device build record",
    )
    require(
        versions in ([IOS_MINIMUM], [IOS_MINIMUM + ".0"]),
        f"expected iOS {IOS_MINIMUM} minimum, got {versions}",
    )
    # A public symbol alone cannot establish that dyld exports it.
    symbols = xcode("nm", "-gU")
    try:
        exports = xcode("objdump", "--macho", "--exports-trie")
    except subprocess.CalledProcessError:
        exports = xcode("llvm-objdump", "--macho", "--exports-trie")
    text = re.findall(r"^\s*([\da-fA-F]+)\s+T\s+_gdext_rust_init\s*$", symbols, re.M)
    trie = re.findall(r"^\s*0x([\da-fA-F]+)\s+_gdext_rust_init\s*$", exports, re.M)
    require(
        len(text) == len(trie) == 1 and int(text[0], 16) == int(trie[0], 16) > 0,
        "expected a defined and exported gdext_rust_init function at one address",
    )


def build_player(target):
    sys.path.insert(0, str(ROOT))
    from build_support.client_toolchain import player_manifest

    with tempfile.TemporaryDirectory(prefix="gw2-native-") as work:
        root = Path(work).resolve() / "source"
        dest = Path(work) / "build"
        commit = export_player(root)
        manifest = root / "Cargo.toml"
        manifest.write_text(
            player_manifest(manifest.read_text(encoding="utf-8")), encoding="utf-8"
        )
        check_tree(root)
        cmd = [
            "cargo",
            "build",
            "--release",
            "--locked",
            "--lib",
            "--target",
            target,
            "--no-default-features",
            "--features",
            "player-build",
        ]
        ios = target == IOS
        env = dict(os.environ, CARGO_TARGET_DIR=str(dest))
        if ios:
            # Let host build scripts and the target select their respective SDKs.
            env.pop("SDKROOT", None)
            env["IPHONEOS_DEPLOYMENT_TARGET"] = IOS_MINIMUM
        cargo_run(cmd, cwd=root, env=env).check_returncode()
        # The filename and required source set match the Apple desktop profile.
        system, _, name = TARGETS[IOS_HOST if ios else target]
        library = dest / target / "release" / name
        if ios:
            check_tree(root)
            check_ios_library(library)
        else:
            check_binary(library, target)
        files = parse_dep_info_files(
            library.with_suffix(".d").read_text(encoding="utf-8"), root
        )
        errors = check_player_dep_info(
            files, windows=system == "Windows", macos=system == "Darwin"
        )
        require(not errors, "\n".join(errors))
        if ios:
            summary(
                f"**iPhoneOS library built** · `{target}` · `{commit[:12]}` · {len(files)} inputs, "
                f"no research tree. Checked iOS {IOS_MINIMUM} minimum, device platform and exported entry. "
                "No app packaging, signing, device run or original comparison."
            )
            return
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                "import ctypes,sys; ctypes.CDLL(sys.argv[1]).gdext_rust_init",
                str(library),
            ],
            cwd=root,
            check=True,
        )
        summary(
            f"**Player library passed** · `{target}` · `{commit[:12]}` · {len(files)} inputs, "
            "no research tree. Checked the binary header, loader and entry symbol. "
            "No engine initialization or game assets."
        )


def results(output):
    counts = re.findall(
        r"^test result: (ok|FAILED)\. (\d+) passed; (\d+) failed; (\d+) ignored;"
        r" (\d+) measured; (\d+) filtered out;",
        output,
        re.M,
    )
    ignored = re.findall(r"^test (\S+) \.\.\. ignored(?:, .*)?$", output, re.M)
    passed = re.findall(r"^test (\S+)(?: - should panic)? \.\.\. ok$", output, re.M)
    return counts, ignored, passed


def totals(counts):
    return tuple(sum(int(row[i]) for row in counts) for i in (1, 2, 3))


def validate(counts, ignored, passed, *, windows=False):
    private = (
        PRIVATE | {"windows_function::original_windows_function_entries"}
        if windows
        else PRIVATE
    )
    n, failed, skipped = totals(counts)
    require(
        len(counts) == len(SUITES) and n > 0 and not failed,
        "missing or unsuccessful suites",
    )
    require(
        all(
            row[0] == "ok" and row[4:] == ("0", "0") and int(row[1]) + int(row[3]) > 0
            for row in counts
        ),
        "empty, filtered or incomplete test run",
    )
    require(
        skipped == len(ignored) == len(private) and set(ignored) == private,
        "unexpected ignored tests or a private test counted as executed",
    )
    require(
        n == len(passed) and not private.intersection(passed),
        "unaccounted passes or a private test reported as passed",
    )


def regressions():
    require(
        not (ROOT / ".reference").exists(),
        "run public tests in a clean checkout without .reference",
    )
    require(
        not any(
            v in os.environ
            for v in (
                "GW2_REPLAY_DIR",
                "GW2_PARITY_FULL",
                "GW2_REQUIRE_REPLAY_SNAPSHOT",
                "GW2_ORACLE_PYTHON",
            )
        ),
        "public checks cannot use local replay overrides",
    )
    cmd = [
        "cargo",
        "test",
        "--locked",
        "-p",
        "gw2-re",
        "--no-default-features",
        "--no-fail-fast",
    ]
    for name in SUITES:
        cmd += ["--test", name]
    cmd += ["--", "--test-threads=1", "--format", "pretty"]
    process = cargo_run(cmd, cwd=ROOT)
    counts, ignored, passed = results(process.stdout)
    n, failed, skipped = totals(counts)
    if process.returncode != 0:
        summary(
            f"**Regression command failed** · {failed} reported failures · {skipped} ignored "
            f"· {len(counts)}/{len(SUITES)} suites reported. No overall pass."
        )
    if ignored:
        summary(
            "**Not run** · private replays, Windows DLL or explicit opt-in required\n\n"
            + "\n".join(f"- `{name}`" for name in sorted(ignored))
        )
    process.check_returncode()
    validate(counts, ignored, passed, windows=sys.platform == "win32")
    ran = sum(int(row[1]) > 0 for row in counts)
    annotate(
        "notice",
        f"{n} passed, {failed} failed, {skipped} ignored. {ran}/{len(SUITES)} suites ran tests.",
    )
    summary(
        f"**Public regression results** · {n} passed · {failed} failed · {skipped} ignored "
        f"· {ran}/{len(SUITES)} suites ran tests · {len(counts) - ran} entirely ignored"
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("player", "tests", "smoke"))
    cli.add_argument("target", choices=(*TARGETS, IOS))
    args = cli.parse_args()
    if args.target == IOS and args.stage != "player":
        cli.error("iPhoneOS is a compile-only target")
    try:
        native_host(args.target)
        if args.stage == "player":
            build_player(args.target)
        elif args.stage == "smoke":
            smoke(args.target)
        else:
            regressions()
    except Exception as exc:
        annotate(
            "error", f"{args.stage} on {args.target} failed ({type(exc).__name__})."
        )
        summary(f"**Failed** · {args.stage} on `{args.target}`. See the failing step.")
        raise


if __name__ == "__main__":
    main()
