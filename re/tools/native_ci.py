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

from check_player_build_isolation import check_player_dep_info, parse_dep_info_files
from clean_player import check_tree, export_player

ROOT = Path(__file__).resolve().parents[2]
TARGETS = {
    "x86_64-unknown-linux-gnu": ("Linux", "x86_64", "libgw2_rebuild.so"),
    "x86_64-pc-windows-msvc": ("Windows", "x86_64", "gw2_rebuild.dll"),
    "x86_64-apple-darwin": ("Darwin", "x86_64", "libgw2_rebuild.dylib"),
    "aarch64-apple-darwin": ("Darwin", "arm64", "libgw2_rebuild.dylib"),
}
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


def require(condition, message):
    if not condition:
        raise ValueError(message)


def native_host(target):
    system, arch, _ = TARGETS[target]
    machine = platform.machine().lower().replace("amd64", "x86_64")
    require((platform.system(), machine) == (system, arch), f"wrong host for {target}")
    version = subprocess.check_output(["rustc", "-vV"], text=True)
    print(version, flush=True)
    require(f"host: {target}" in version.splitlines(), f"wrong Rust host for {target}")


def check_binary(path, target):
    """Verify the actual shared library header before loading it in a child."""
    system, arch, _ = TARGETS[target]
    with path.open("rb") as lib:
        head = lib.read(64)
        require(len(head) == 64, "truncated library header")
        if system == "Linux":
            require(
                head[:6] == b"\x7fELF\x02\x01"
                and struct.unpack_from("<HH", head, 16) == (3, 62),
                "expected ELF64 x86-64 shared object",
            )
        elif system == "Windows":
            require(head[:2] == b"MZ", "missing DOS header")
            lib.seek(struct.unpack_from("<I", head, 60)[0])
            pe = lib.read(26)
            require(
                len(pe) == 26
                and pe[:6] == b"PE\0\0\x64\x86"
                and (pe[23] & 0x20)
                and pe[24:26] == b"\x0b\x02",
                "expected AMD64 PE32+ DLL",
            )
        else:
            cpu = 0x0100000C if arch == "arm64" else 0x01000007
            magic, kind, _, filetype = struct.unpack_from("<4I", head)
            require(
                (magic, kind, filetype) == (0xFEEDFACF, cpu, 6),
                f"expected thin {arch} dylib",
            )


def build_player(target):
    sys.path.insert(0, str(ROOT))
    from build_support.client_toolchain import player_manifest

    with tempfile.TemporaryDirectory(prefix="gw2-native-") as work:
        root = Path(work) / "source"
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
        subprocess.run(
            cmd, check=True, cwd=root, env=dict(os.environ, CARGO_TARGET_DIR=str(dest))
        )
        system, _, name = TARGETS[target]
        library = dest / target / "release" / name
        check_binary(library, target)
        files = parse_dep_info_files(
            library.with_suffix(".d").read_text(encoding="utf-8"), root
        )
        errors = check_player_dep_info(
            files, windows=system == "Windows", macos=system == "Darwin"
        )
        require(not errors, "\n".join(errors))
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
    process = subprocess.run(
        cmd,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    print(process.stdout, flush=True)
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
    summary(
        f"**Public regression results** · {n} passed · {failed} failed · {skipped} ignored "
        f"· {ran}/{len(SUITES)} suites ran tests · {len(counts) - ran} entirely ignored"
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("player", "tests"))
    cli.add_argument("target", choices=TARGETS)
    args = cli.parse_args()
    try:
        native_host(args.target)
        if args.stage == "player":
            build_player(args.target)
        else:
            regressions()
    except Exception:
        summary(f"**Failed** · {args.stage} on `{args.target}`. See the failing step.")
        raise


if __name__ == "__main__":
    main()
