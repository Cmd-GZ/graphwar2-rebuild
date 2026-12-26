#!/usr/bin/env python3
"""Verify `player-build` dynamic export and `re/scaffold` compile-input isolation.

Checks three invariants on Linux x86-64:
1. Release `player-build` `libgw2_rebuild.so` exports strictly the two original
   symbols (`__cxa_thread_atexit_impl`, `gdext_rust_init`) and zero `gw2_*`
   research C-ABI symbols (matching `.reference/game/libgraphwarrust.so` when present).
2. Release `player-build` `dep-info` `re/scaffold/**/*.rs` input count drops cleanly
   from the Wave F baseline (63) to <= 14 with zero forbidden research modules and all
   11 runtime-critical `keep-runtime` modules intact.
3. Dev-build (`--features gdext-bindings`) `libgw2_rebuild.so` retains all 8
   `gw2_*` C-ABI exports required by Python ctypes oracles (`capi_check.py`, etc.).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parents[2]
ORIG_LINUX_SO = REPO_ROOT / ".reference" / "game" / "libgraphwarrust.so"

BASELINE_LINUX_SCAFFOLD_COUNT = 63
MAX_LINUX_SCAFFOLD_COUNT = 14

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

REQUIRED_KEEP_RUNTIME_LINUX = frozenset({
    "re/scaffold/mod.rs",
    "re/scaffold/bot_workers.rs",
    "re/scaffold/linux_signals.rs",
    "re/scaffold/elf_math.rs",
    "re/scaffold/events.rs",
    "re/scaffold/plane.rs",
    "re/scaffold/player_config_file.rs",
    "re/scaffold/replay_inflate.rs",
    "re/scaffold/replay_store.rs",
    "re/scaffold/rng.rs",
    "re/scaffold/token.rs",
})

FORBIDDEN_ISOLATED_RESEARCH = frozenset({
    "re/scaffold/sampler.rs",
    "re/scaffold/ai_explain.rs",
    "re/scaffold/audio_control_host.rs",
    "re/scaffold/audio_wav.rs",
    "re/scaffold/api.rs",
    "re/scaffold/axis_drawer_class.rs",
    "re/scaffold/broker.rs",
    "re/scaffold/broker_runtime.rs",
    "re/scaffold/lan_runtime.rs",
    "re/scaffold/live_runtime.rs",
    "re/scaffold/unit_tests/live_client_lifecycle_truth.rs",
    "re/scaffold/live_client_diagnostics.rs",
    "re/scaffold/replay/probe.rs",
    "re/scaffold/capi.rs",
    "re/scaffold/diffconv.rs",
    "re/scaffold/gdext_class.rs",
    "re/scaffold/gdext_mod.rs",
    "re/scaffold/function_probe.rs",
    "re/scaffold/history_probe.rs",
    "re/scaffold/id_probe.rs",
    "re/scaffold/graphwar_lan_vbox_model.rs",
    "re/scaffold/lan_vbox_probe.rs",
    "re/scaffold/level_catalog.rs",
    "re/scaffold/obstacle_probe.rs",
    "re/scaffold/offline_events.rs",
    "re/scaffold/offline_evolution.rs",
    "re/scaffold/offline_game_rules.rs",
    "re/scaffold/offline_handshake.rs",
    "re/scaffold/offline_match.rs",
    "re/scaffold/plane_events.rs",
    "re/scaffold/plane_probes.rs",
    "re/scaffold/player_showcase_model.rs",
    "re/scaffold/re_meta/graphwar_client_connection_handler.rs",
    "re/scaffold/re_meta/graphwar_game_state_manager.rs",
    "re/scaffold/re_meta/graphwar_module_container.rs",
    "re/scaffold/receive_probe.rs",
    "re/scaffold/recording.rs",
    "re/scaffold/remote.rs",
    "re/scaffold/replay_driver.rs",
    "re/scaffold/replay_meta.rs",
    "re/scaffold/replaydiff.rs",
    "re/scaffold/room_server_room_provider.rs",
    "re/scaffold/root_wiring.rs",
    "re/scaffold/serve_match.rs",
    "re/scaffold/server.rs",
    "re/scaffold/server_broker_http_handler.rs",
    "re/scaffold/server_broker_provider_connection.rs",
    "re/scaffold/server_broker_request_connection.rs",
    "re/scaffold/server_broker_room_provider_handler.rs",
    "re/scaffold/server_broker_room_request_handler.rs",
    "re/scaffold/effect_drawer_model.rs",
    "re/scaffold/entity_drawer_model.rs",
    "re/scaffold/play_screen_snapshot.rs",
    "re/scaffold/server_clock.rs",
    "re/scaffold/server_scope.rs",
    "re/scaffold/shot_settle.rs",
    "re/scaffold/tick_probe.rs",
    "re/scaffold/turn_probe.rs",
    "re/scaffold/windows_math.rs",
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
    out = run_cmd(["nm", "-D", "--defined-only", str(so_path)])
    return parse_nm_defined_symbols(out)


def parse_dep_info_scaffold_files(dep_info_text: str, repo_root: Path = REPO_ROOT) -> list[str]:
    """Extract normalized, deduplicated `re/scaffold/**/*.rs` paths from a rustc `.d` file."""
    unfolded = dep_info_text.replace("\\\n", " ")
    root_resolved = repo_root.resolve()
    found: set[str] = set()
    for line in unfolded.splitlines():
        if ":" not in line:
            continue
        rhs = line.split(":", 1)[1]
        for token in rhs.split():
            if not token.endswith(".rs"):
                continue
            p = Path(token)
            if p.is_absolute():
                try:
                    rel = p.resolve().relative_to(root_resolved).as_posix()
                except ValueError:
                    rel = p.as_posix()
            else:
                rel = Path(os.path.normpath(token)).as_posix()
            if rel.startswith("re/scaffold/"):
                found.add(rel)
            elif "/re/scaffold/" in rel:
                found.add("re/scaffold/" + rel.split("/re/scaffold/", 1)[1])
    return sorted(found)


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


def check_scaffold_dep_info(
    scaffold_files: Iterable[str],
    *,
    baseline_count: int = BASELINE_LINUX_SCAFFOLD_COUNT,
    max_count: int = MAX_LINUX_SCAFFOLD_COUNT,
) -> list[str]:
    """Verify `re/scaffold` dep-info count dropped cleanly without cutting `keep-runtime`."""
    files = set(scaffold_files)
    errors: list[str] = []
    if len(files) >= baseline_count:
        errors.append(
            f"re/scaffold dep-info count did not drop below baseline {baseline_count}: got {len(files)}"
        )
    if len(files) > max_count:
        errors.append(
            f"re/scaffold dep-info count {len(files)} exceeds expected ceiling {max_count}"
        )
    leaked_research = sorted(FORBIDDEN_ISOLATED_RESEARCH & files)
    if leaked_research:
        errors.append(
            f"{len(leaked_research)} isolated research file(s) leaked into player-build dep-info: {leaked_research}"
        )
    missing_runtime = sorted(REQUIRED_KEEP_RUNTIME_LINUX - files)
    if missing_runtime:
        errors.append(
            f"{len(missing_runtime)} keep-runtime file(s) missing from player-build dep-info: {missing_runtime}"
        )
    return errors


def default_target_dir() -> Path:
    env_dir = os.environ.get("CARGO_TARGET_DIR")
    if env_dir:
        return Path(env_dir)
    return REPO_ROOT / ".agent-work" / "target-player-isolation"


def resolve_dep_info_path(target_dir: Path, explicit: Path | None, profile: str = "release") -> Path:
    if explicit is not None:
        return explicit
    candidates = [
        target_dir / profile / "libgw2_rebuild.d",
        target_dir / profile / "deps" / "gw2_rebuild.d",
        target_dir / "x86_64-unknown-linux-gnu" / profile / "libgw2_rebuild.d",
        target_dir / "x86_64-unknown-linux-gnu" / profile / "deps" / "gw2_rebuild.d",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return candidates[0]


def build_artifacts(target_dir: Path) -> None:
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
            "player-build",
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
            "Check Linux player-build dynamic export isolation, re/scaffold dep-info "
            "reduction (63 -> isolated), and dev-build ctypes oracle exports."
        )
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run all isolation assertions and exit non-zero on any violation.",
    )
    parser.add_argument(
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
        help="Report the current development inputs from this .d file.",
    )
    parser.add_argument(
        "--orig-so",
        type=Path,
        default=ORIG_LINUX_SO,
        help="Path to reference original libgraphwarrust.so (optional if absent).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON summary.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    target_dir = (args.target_dir or default_target_dir()).resolve()

    if not args.no_build:
        build_artifacts(target_dir)

    player_so = args.player_so or (target_dir / "release" / "libgw2_rebuild.so")
    dev_so = args.dev_so or (target_dir / "debug" / "libgw2_rebuild.so")
    dep_info_path = resolve_dep_info_path(target_dir, args.dep_info)
    # A separately supplied library may have no corresponding local dep-info.
    # Do not substitute the historical Wave F baseline or another target's inputs.
    dev_dep = args.dev_dep_info or (dev_so.with_suffix(".d") if args.dev_so else
                                    resolve_dep_info_path(target_dir, None, "debug"))
    if args.dev_dep_info and not dev_dep.is_file():
        raise FileNotFoundError(f"development dep-info file not found: {dev_dep}")
    dev_files = parse_dep_info_scaffold_files(dev_dep.read_text(encoding="utf-8")) if dev_dep.is_file() else None

    player_syms = read_nm_defined_symbols(player_so)
    dev_syms = read_nm_defined_symbols(dev_so)
    orig_syms = read_nm_defined_symbols(args.orig_so) if args.orig_so and args.orig_so.is_file() else None

    if not dep_info_path.is_file():
        raise FileNotFoundError(f"dep-info file not found: {dep_info_path}")
    scaffold_files = parse_dep_info_scaffold_files(dep_info_path.read_text(encoding="utf-8"))

    errors: list[str] = []
    errors.extend(check_player_exports(player_syms, orig_syms))
    errors.extend(check_dev_exports(dev_syms))
    errors.extend(check_scaffold_dep_info(scaffold_files))

    report = {
        "player_so": str(player_so),
        "dev_so": str(dev_so),
        "dep_info": str(dep_info_path),
        "orig_so": str(args.orig_so) if orig_syms is not None else None,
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
            print(f"original .so     : {args.orig_so} ({len(orig_syms)} symbols, exact match={player_syms == orig_syms})")
        print(f"dev-build .so    : {dev_so}")
        print(f"  gw2_* exports   ({len(report['dev_gw2_exports'])}/8): {', '.join(report['dev_gw2_exports'])}")
        present = len(REQUIRED_KEEP_RUNTIME_LINUX.intersection(scaffold_files))
        print(
            f"dep-info scaffold: dev={len(dev_files) if dev_files is not None else 'unavailable'}, "
            f"player={len(scaffold_files)}, Wave F baseline={BASELINE_LINUX_SCAFFOLD_COUNT} "
            f"({present}/{len(REQUIRED_KEEP_RUNTIME_LINUX)} required inputs present)"
        )
        if errors:
            for err in errors:
                print(f"FAIL: {err}", file=sys.stderr)
        else:
            print("OK: player-build isolation checks passed.")

    if errors and args.check:
        return 1
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
