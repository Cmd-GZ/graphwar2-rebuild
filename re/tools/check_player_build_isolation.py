#!/usr/bin/env python3
"""Check desktop player binaries, Cargo compile inputs and Linux exports.

The player library must use the original modules and platform compatibility
files only. The development library retains the research API and its sources.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "build_support"))
from player_checks import (  # noqa: E402
    DESKTOP_TARGETS as DESKTOP_TARGETS,
    REQUIRED_COMPAT_ANDROID as REQUIRED_COMPAT_ANDROID,
    REQUIRED_COMPAT_LINUX as REQUIRED_COMPAT_LINUX,
    REQUIRED_COMPAT_MACOS as REQUIRED_COMPAT_MACOS,
    REQUIRED_COMPAT_WINDOWS as REQUIRED_COMPAT_WINDOWS,
    VIDEO_WRITER,
    check_binary as check_binary,
    direct_player_inputs as direct_player_inputs,
    parse_dep_info_files,
    player_input_errors,
    require as require,
)

ORIG_LINUX_SO = REPO_ROOT / ".reference" / "game" / "libgraphwarrust.so"

BASELINE_LINUX_SCAFFOLD_COUNT = 63

EXPECTED_PLAYER_EXPORTS = frozenset({
    "__cxa_thread_atexit_impl",
    "gdext_rust_init",
})

EXPECTED_DEV_GW2_EXPORTS = frozenset({
    "gw2_parse_len",
    "gw2_shot_points",
    "gw2_correction",
    "gw2_rasterize",
    "gw2_is_occupied",
    "gw2_simulate",
    "gw2_replay_event_count",
    "gw2_replay_state_at",
})

REQUIRED_DEV_SCAFFOLD = frozenset({
    "re/scaffold/mod.rs",
    "re/scaffold/capi.rs",
    "re/scaffold/replay.rs",
    "re/scaffold/live_runtime.rs",
    "re/scaffold/axis_drawer_model.rs",
    "re/scaffold/campaign_control_harness.rs",
    "re/scaffold/campaign_level_diagnostics.rs",
    "re/scaffold/campaign_save_model.rs",
    "re/scaffold/graphwar_function_input_buffer.rs",
    "re/scaffold/graphwar_function_input_model.rs",
    "re/scaffold/graphwar_nodes_model.rs",
    "re/scaffold/graphwar_setup_control_model.rs",
    "re/scaffold/obstacle_drawer_model.rs",
    "re/scaffold/play_screen_model.rs",
    "re/scaffold/player_screen_offline.rs",
})


def cargo_env(target_dir: Path) -> dict[str, str]:
    """Return environment configured for offline builds in an isolated target dir."""
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(target_dir)
    if not env.get("CARGO_HOME"):
        ref_home = REPO_ROOT / ".reference" / "cargo-home"
        if ref_home.is_dir():
            env["CARGO_HOME"] = str(ref_home)
    if not env.get("RUSTUP_HOME"):
        ref_rustup = REPO_ROOT / ".reference" / "rustup"
        if ref_rustup.is_dir():
            env["RUSTUP_HOME"] = str(ref_rustup)
    toolchain_bin = (
        REPO_ROOT
        / ".reference"
        / "rustup"
        / "toolchains"
        / "stable-x86_64-unknown-linux-gnu"
        / "bin"
    )
    if toolchain_bin.is_dir():
        path = env.get("PATH", "")
        parts = path.split(os.pathsep) if path else []
        if str(toolchain_bin) not in parts:
            env["PATH"] = os.pathsep.join([str(toolchain_bin), *parts])
    return env


def run_cmd(cmd: list[str], *, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"command failed ({result.returncode}): {' '.join(cmd)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result.stdout


def parse_nm_defined_symbols(nm_output: str) -> set[str]:
    """Parse `nm -D --defined-only` output into defined dynamic symbol names."""
    symbols: set[str] = set()
    for raw in nm_output.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        name = parts[-1]
        if "@" in name:
            name = name.split("@", 1)[0]
        symbols.add(name)
    return symbols


def read_nm_defined_symbols(so_path: Path) -> set[str]:
    if not so_path.is_file():
        raise FileNotFoundError(f"shared object not found: {so_path}")
    out = run_cmd(["nm", "-D", "--defined-only", str(so_path.resolve())])
    return parse_nm_defined_symbols(out)


def scaffold_sources(files: Iterable[str]) -> list[str]:
    """Keep the historical scaffold Rust count separate from the all-input check."""
    return sorted(f for f in files if f.startswith("re/scaffold/") and f.endswith(".rs"))


def check_player_exports(
    player_syms: Iterable[str],
    orig_syms: Iterable[str] | None = None,
) -> list[str]:
    """Verify release `player-build` dynamic exports match the original 2-symbol surface."""
    syms = set(player_syms)
    errors: list[str] = []
    gw2_leaks = sorted(s for s in syms if s.startswith("gw2_"))
    if gw2_leaks:
        errors.append(
            f"player-build leaked {len(gw2_leaks)} gw2_* export(s): {gw2_leaks}"
        )
    if syms != EXPECTED_PLAYER_EXPORTS:
        extra = sorted(syms - EXPECTED_PLAYER_EXPORTS)
        missing = sorted(EXPECTED_PLAYER_EXPORTS - syms)
        errors.append(
            f"player-build export mismatch: extra={extra} missing={missing}"
        )
    if orig_syms is not None:
        orig = set(orig_syms)
        if syms != orig:
            errors.append(
                f"player-build exports {sorted(syms)} != original {sorted(orig)}"
            )
    return errors


def check_dev_exports(dev_syms: Iterable[str]) -> list[str]:
    """Verify dev-build (`--features gdext-bindings`) retains all 8 ctypes oracle exports."""
    syms = set(dev_syms)
    errors: list[str] = []
    if "gdext_rust_init" not in syms:
        errors.append("dev-build missing gdext_rust_init export")
    missing_gw2 = sorted(EXPECTED_DEV_GW2_EXPORTS - syms)
    if missing_gw2:
        errors.append(
            f"dev-build missing {len(missing_gw2)} expected gw2_* oracle export(s): {missing_gw2}"
        )
    return errors


def audited_modules() -> set[str]:
    ledger = REPO_ROOT / "re/fixtures/module_denom_audit.tsv"
    with ledger.open(encoding="utf-8") as stream:
        rows = csv.DictReader((s for s in stream if not s.startswith("#")), delimiter="\t")
        modules = {"src/" + row["module"] for row in rows if row["android"] == "yes"}
    if len(modules) != 82 or VIDEO_WRITER not in modules:
        raise ValueError(f"expected the 82 original modules in {ledger}")
    return modules


def check_player_dep_info(
    files: Iterable[str], *, video_codecs: bool = False, windows: bool = False, macos: bool = False,
    android: bool = False,
) -> list[str]:
    """Require exactly the audited source set for this player profile."""
    return player_input_errors(
        files, audited_modules(), video_codecs=video_codecs, windows=windows, macos=macos,
        android=android,
    )


def check_dev_dep_info(files: Iterable[str]) -> list[str]:
    """Reject a player manifest or empty file supplied as the development control."""
    missing = sorted(REQUIRED_DEV_SCAFFOLD - set(files))
    return [f"missing dev-build research inputs: {missing}"] if missing else []


def default_target_dir() -> Path:
    env_dir = os.environ.get("CARGO_TARGET_DIR")
    if env_dir:
        return Path(env_dir)
    return REPO_ROOT / ".agent-work" / "target-player-isolation"


def profile_artifacts(
    target_dir: Path, profile: str, library: Path | None = None, dep_info: Path | None = None,
) -> tuple[Path, Path]:
    """Never pair a library with another profile's or another target's inputs."""
    if library is not None:
        return library, dep_info or library.with_suffix(".d")
    folder = target_dir / profile
    explicit_target = target_dir / "x86_64-unknown-linux-gnu" / profile
    if not (folder / "libgw2_rebuild.so").is_file() and (explicit_target / "libgw2_rebuild.so").is_file():
        folder = explicit_target
    library = folder / "libgw2_rebuild.so"
    if dep_info is None:
        dep_info = library.with_suffix(".d")
        if not dep_info.is_file() and (folder / "deps/gw2_rebuild.d").is_file():
            dep_info = folder / "deps/gw2_rebuild.d"
    return library, dep_info


def build_artifacts(target_dir: Path, *, video_codecs: bool = False) -> None:
    env = cargo_env(target_dir)
    run_cmd(
        [
            "cargo",
            "build",
            "--frozen",
            "--release",
            "-p",
            "gw2-rebuild",
            "--lib",
            "--no-default-features",
            "--features",
            "player-build,video-codecs" if video_codecs else "player-build",
        ],
        env=env,
    )
    run_cmd(
        [
            "cargo",
            "build",
            "--frozen",
            "-p",
            "gw2-rebuild",
            "--lib",
            "--features",
            "gdext-bindings",
        ],
        env=env,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Check Linux player-build dynamic exports, zero re/ inputs, "
            "required sources and the development ctypes API."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run all isolation assertions and exit non-zero on any violation.",
    )
    parser.add_argument(
        "--video-codecs",
        action="store_true",
        help="Build and require the optional graphwar_video_writer module.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--build", dest="no_build", action="store_false", help="Build first (default).")
    mode.add_argument(
        "--no-build",
        action="store_true",
        help="Inspect existing artifacts instead of invoking cargo build.",
    )
    parser.add_argument(
        "--target-dir",
        type=Path,
        default=None,
        help="Cargo target directory (defaults to $CARGO_TARGET_DIR or .agent-work/target-player-isolation).",
    )
    parser.add_argument(
        "--player-so",
        type=Path,
        default=None,
        help="Override path to release player-build libgw2_rebuild.so.",
    )
    parser.add_argument(
        "--dev-so",
        type=Path,
        default=None,
        help="Override path to dev (--features gdext-bindings) libgw2_rebuild.so.",
    )
    parser.add_argument(
        "--dep-info",
        type=Path,
        default=None,
        help="Override path to release player-build .d dep-info file.",
    )
    parser.add_argument(
        "--dev-dep-info",
        type=Path,
        help="Verify the development control inputs from this .d file.",
    )
    parser.add_argument(
        "--orig-so",
        type=Path,
        help="Require the specified original library. Otherwise compare the default one if available.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON summary.",
    )
    parser.set_defaults(no_build=False)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    target_dir = (args.target_dir or default_target_dir()).resolve()

    if args.orig_so is not None and not args.orig_so.is_file():
        raise FileNotFoundError(f"original library not found: {args.orig_so}")
    orig_so = args.orig_so or ORIG_LINUX_SO
    if not args.no_build:
        build_artifacts(target_dir, video_codecs=args.video_codecs)

    player_so, dep_info_path = profile_artifacts(target_dir, "release", args.player_so, args.dep_info)
    dev_so, dev_dep = profile_artifacts(target_dir, "debug", args.dev_so, args.dev_dep_info)
    # An externally supplied development library may lack its dep-info.
    if (args.dev_dep_info or not args.dev_so) and not dev_dep.is_file():
        raise FileNotFoundError(f"development dep-info file not found: {dev_dep}")

    player_syms = read_nm_defined_symbols(player_so)
    dev_syms = read_nm_defined_symbols(dev_so)
    orig_syms = read_nm_defined_symbols(orig_so) if args.orig_so is not None or orig_so.exists() else None

    if not dep_info_path.is_file():
        raise FileNotFoundError(f"dep-info file not found: {dep_info_path}")
    errors: list[str] = []

    def read_inputs(path: Path) -> list[str]:
        try:
            return parse_dep_info_files(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            errors.append(f"{path}: {exc}")
            return []

    player_inputs = read_inputs(dep_info_path)
    scaffold_files = scaffold_sources(player_inputs)
    dev_files = None
    if dev_dep.is_file():
        dev_inputs = read_inputs(dev_dep)
        errors.extend(check_dev_dep_info(dev_inputs))
        dev_files = scaffold_sources(dev_inputs)

    errors.extend(check_player_exports(player_syms, orig_syms))
    errors.extend(check_dev_exports(dev_syms))
    errors.extend(check_player_dep_info(player_inputs, video_codecs=args.video_codecs))

    report = {
        "player_so": str(player_so),
        "dev_so": str(dev_so),
        "dep_info": str(dep_info_path),
        "video_codecs": args.video_codecs,
        "player_dep_info_files": player_inputs,
        "player_src_count": sum(p.startswith("src/") for p in player_inputs),
        "player_compat_count": sum(p.startswith("compat/") for p in player_inputs),
        "player_re_inputs": [p for p in player_inputs if p.startswith("re/")],
        "orig_so": str(orig_so) if orig_syms is not None else None,
        "original_exports_check": ("skipped" if orig_syms is None else
                                   "passed" if player_syms == orig_syms else "failed"),
        "player_exports": sorted(player_syms),
        "player_gw2_exports": sorted(s for s in player_syms if s.startswith("gw2_")),
        "orig_exports": sorted(orig_syms) if orig_syms is not None else None,
        "dev_gw2_exports": sorted(s for s in dev_syms if s.startswith("gw2_")),
        "dev_dep_info": str(dev_dep) if dev_files is not None else None,
        "scaffold_dep_info_dev": len(dev_files) if dev_files is not None else None,
        "scaffold_dep_info_dev_files": dev_files,
        "scaffold_dep_info_before": BASELINE_LINUX_SCAFFOLD_COUNT,
        "scaffold_dep_info_after": len(scaffold_files),
        "scaffold_dep_info_removed": BASELINE_LINUX_SCAFFOLD_COUNT - len(scaffold_files),
        "scaffold_dep_info_files": scaffold_files,
        "ok": not errors,
        "errors": errors,
    }

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"player-build .so : {player_so}")
        print(f"  defined exports ({len(player_syms)}): {', '.join(sorted(player_syms))}")
        print(f"  gw2_* exports   ({len(report['player_gw2_exports'])}): {report['player_gw2_exports']}")
        if orig_syms is not None:
            print(f"original .so     : {orig_so} ({len(orig_syms)} symbols, exact match={player_syms == orig_syms})")
        else:
            print("SKIP: original library unavailable. Checked the expected export list only.")
        print(f"dev-build .so    : {dev_so}")
        print(f"  gw2_* exports   ({len(report['dev_gw2_exports'])}/8): {', '.join(report['dev_gw2_exports'])}")
        print(
            f"player inputs: src={report['player_src_count']}, compat={report['player_compat_count']}, "
            f"re={len(report['player_re_inputs'])}, video-codecs={args.video_codecs}"
        )
        print(
            f"dep-info scaffold: dev={len(dev_files) if dev_files is not None else 'unavailable'}, "
            f"player={len(scaffold_files)}, Wave F baseline={BASELINE_LINUX_SCAFFOLD_COUNT}"
        )
        if errors:
            for err in errors:
                print(f"FAIL: {err}", file=sys.stderr)
        else:
            print("OK: player-build isolation checks passed.")

    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
