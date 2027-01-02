#!/usr/bin/env python3
"""G08 + G09 candidate delivery rehearsal & readiness verifier (-O -B safe).

Verifies a candidate commit (default HEAD) without embedding local user paths or
private review files in the repository:
- `--check`:
  1. Exports a pristine player tree (`clean_player.export_player`) and checks
     every file, symlink, POSIX mode, 82-module census, and Cargo single-package
     delta via `check_player_export.check_export`.
  2. Audits full-repo and clean-player hygiene via `g09_delivery_audit`, checks
     the exact 5-file clean-player scratch-helper allowlist, and verifies that
     `build_support.build_client.stage_views` copies 0 of those 5 files and 0
     temp-work references into the staged player client directory.
  3. Verifies `acceptance.py` inventory (`rc=0`), `--require-ready` without
     review (`rc=1`, explicit blocker accounting), and unfilled review rejection
     (`ValueError` / `rc=2` on clean trees).
  4. Audits locally available offline toolchains/SDKs and reports an honest
     desktop + mobile target capability matrix (separating native Linux runs,
     offline cross-compiles, and targets requiring external Windows/macOS/iOS hosts).
- `--negative`:
  Runs 10 candidate-rehearsal negative tamper controls (including `re/`
  injection, 1-byte `src/lib.rs` tamper, `build.sh` exec-bit strip, staged
  scratch-path injection, unfilled/wrong-commit/disallowed-decision review
  rejection, strict-legacy rejection, wrong-host `native_ci` rejection, and
  all 18 `g09_delivery_audit` tamper controls).
- `--run-live`:
  Executes the live offline G08 rehearsals from pristine temp directories:
  `clean_player.py --check` (plain and `--video-codecs`),
  `native_ci.py player x86_64-unknown-linux-gnu`, and optionally
  `--include-smoke` (`native_ci.py smoke`) and `--include-cross`
  (`x86_64-pc-windows-gnu` and `aarch64-linux-android` clean-player cross builds).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
RE_DIR = HERE.parent
REPO_ROOT = RE_DIR.parent
BUILD_SUPPORT = REPO_ROOT / "build_support"
for _p in (HERE, BUILD_SUPPORT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import acceptance
import build_client
import check_player_export
import clean_player
import g09_delivery_audit as g09
import player_checks
import player_ci
from ref_paths import resolve_reference_dir

EXPECTED_EXPORT_FILES = 479
EXPECTED_EXPORT_SYMLINKS = 45
EXPECTED_CLEAN_SCRATCH_HELPERS: frozenset[str] = frozenset({
    ".gitignore",
    "client/run.sh",
    "client/tools/media_capture_check.sh",
    "client/tools/shots.sh",
    "client/tools/startup_capture.sh",
})

SCRATCH_HELPER_ROLES: dict[str, str] = {
    ".gitignore": "intentional gitignore rule blocking accidental scratch dirs from commits",
    "client/run.sh": "dev-only launcher (selftest/shots/dump XDG defaults); never invoked by player build.sh/build.cmd or staged by stage_views",
    "client/tools/media_capture_check.sh": "dev-only Xvfb media capture test script; never staged into player runtime",
    "client/tools/shots.sh": "dev-only screenshot capture helper; never staged into player runtime",
    "client/tools/startup_capture.sh": "dev-only startup flicker capture helper; never staged into player runtime",
}


def req(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def _is_nonneg_int(value: object) -> bool:
    return type(value) is int and value >= 0


def _is_real_commit(repo_root: Path, rev: str) -> bool:
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", rev):
        return False
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "--no-replace-objects", "cat-file", "-t", rev],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "commit"


def live_blocker_buckets(repo_root: Path) -> dict[str, list[str]]:
    """Read authoritative C- (open/partial) and SG- (open) ID buckets via acceptance.py."""
    issues = acceptance.conflicts(
        (repo_root / "re/docs/CONFLICTS.md").read_text(encoding="utf-8")
    )
    gaps = acceptance.table(repo_root, "v3_source_gaps", "gap_id")
    open_c = sorted(k for k, s in issues.items() if s == "开放")
    partial_c = sorted(k for k, s in issues.items() if s == "部分裁决")
    open_sg = sorted(k for k, row in gaps.items() if row["status"].startswith("open-"))
    return {
        "open_conflict_ids": open_c,
        "partial_conflict_ids": partial_c,
        "open_source_gap_ids": open_sg,
    }


def resolve_commit(repo_root: Path, rev: str = "HEAD") -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo_root), "--no-replace-objects", "rev-parse", "--verify", f"{rev}^{{commit}}"],
        text=True,
    ).strip()


def is_clean_worktree(repo_root: Path) -> bool:
    tracked = subprocess.check_output(
        ["git", "-C", str(repo_root), "status", "--porcelain", "--untracked-files=no"],
        text=True,
    ).strip()
    untracked = subprocess.check_output(
        [
            "git",
            "-C",
            str(repo_root),
            "ls-files",
            "--others",
            "--exclude-standard",
            "--",
            ".",
            ":(exclude).codex-attachments/**",
        ],
        text=True,
    ).strip()
    return not tracked and not untracked


def _scan_staged_client(stage_dir: Path) -> dict[str, object]:
    staged_files: list[str] = []
    scratch_hits: list[str] = []
    home_hits: list[tuple[str, str]] = []
    for path in sorted(stage_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(stage_dir).as_posix()
        staged_files.append(rel)
        data = path.read_bytes()
        if g09.AGENT_WORK_RE.search(data):
            scratch_hits.append(rel)
        for kind, rx in (
            ("local_home_bare", g09.LOCAL_HOME_BARE_RE),
            ("linux_home", g09.LOCAL_HOME_RE),
            ("mac_home", g09.MAC_HOME_RE),
            ("win_home", g09.WIN_HOME_RE),
        ):
            if rx.search(data):
                home_hits.append((rel, kind))
    helper_leaks = [
        name
        for name in (
            ".gitignore",
            "run.sh",
            "tools/media_capture_check.sh",
            "tools/shots.sh",
            "tools/startup_capture.sh",
        )
        if (stage_dir / name).exists()
    ]
    req(len(staged_files) > 0, "staged client directory is empty")
    req(not helper_leaks, f"scratch helper file(s) staged into player runtime: {helper_leaks}")
    req(not scratch_hits, f"temp-work path leaked into staged player runtime: {scratch_hits}")
    req(not home_hits, f"home path leaked into staged player runtime: {home_hits}")
    return {
        "staged_file_count": len(staged_files),
        "staged_helper_leaks": 0,
        "staged_scratch_hits": 0,
        "staged_home_hits": 0,
    }


def detect_local_toolchains(ref_dir: Path | None) -> dict[str, object]:
    """Inspect offline toolchains and classify every G08 target honestly."""
    host_sys = platform.system()
    host_arch = platform.machine().lower().replace("amd64", "x86_64")
    ref_exists = ref_dir is not None and ref_dir.is_dir()

    rustup_bin = (
        ref_dir / "rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin"
        if ref_exists
        else None
    )
    has_ref_rust = bool(rustup_bin and (rustup_bin / "rustc").is_file())
    rustc_exe = str(rustup_bin / "rustc") if has_ref_rust else shutil.which("rustc")
    rustc_version = ""
    if rustc_exe:
        rustc_version = subprocess.check_output([rustc_exe, "--version"], text=True).strip()

    rustlib = (
        ref_dir / "rustup/toolchains/stable-x86_64-unknown-linux-gnu/lib/rustlib"
        if has_ref_rust
        else None
    )
    installed_targets = sorted(
        p.name
        for p in (rustlib.iterdir() if rustlib and rustlib.is_dir() else ())
        if p.is_dir() and p.name != "etc"
    )
    has_pck = bool(ref_exists and (ref_dir / "game/Graphwar.pck").is_file())
    has_godot = bool(
        ref_exists and (ref_dir / "godot/Godot_v4.7.2-stable_linux.x86_64").is_file()
    )
    has_llvm_mingw = bool(
        ref_exists
        and (
            ref_dir / "toolkits/llvm-mingw-20240917-ucrt-ubuntu-20.04-x86_64/bin/x86_64-w64-mingw32-gcc"
        ).is_file()
    )
    has_ndk = bool(
        ref_exists
        and (
            ref_dir
            / "toolkits/android-ndk-r27c/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android29-clang"
        ).is_file()
    )
    has_wine = shutil.which("wine") is not None
    has_fonttools = (
        subprocess.run(
            [sys.executable, "-c", "import fontTools"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode
        == 0
    )

    is_linux_x64 = (host_sys, host_arch) == ("Linux", "x86_64")
    targets = {
        "x86_64-unknown-linux-gnu": {
            "category": "desktop_native",
            "local_status": (
                "locally_runnable"
                if (is_linux_x64 and bool(rustc_exe) and has_pck and has_godot)
                else "missing_local_deps"
            ),
            "supports_native_ci_player": is_linux_x64 and bool(rustc_exe),
            "supports_native_ci_smoke": is_linux_x64 and bool(rustc_exe) and has_godot and has_fonttools,
            "supports_clean_player_pck": is_linux_x64 and bool(rustc_exe) and has_pck and has_godot,
            "note": "Full native host build + Graphwar.pck import + GW2_CLIENT_READY smoke (plain & video-codecs).",
        },
        "x86_64-pc-windows-gnu": {
            "category": "desktop_cross_compile",
            "local_status": (
                "locally_cross_compilable"
                if ("x86_64-pc-windows-gnu" in installed_targets and has_llvm_mingw)
                else "missing_local_sdk"
            ),
            "supports_native_ci_player": False,
            "supports_wine_load_probe": has_wine,
            "note": "Offline cross-compile of clean player DLL (PE32+, 82 src + 3 compat + 0 re); does NOT replace native Windows 11 playtest.",
        },
        "aarch64-linux-android": {
            "category": "mobile_cross_compile",
            "local_status": (
                "locally_cross_compilable"
                if ("aarch64-linux-android" in installed_targets and has_ndk)
                else "missing_local_sdk"
            ),
            "supports_native_ci_player": False,
            "note": "Offline cross-compile via android_player.py (ELF64 ARM64, API 29, 16 KiB LOAD, 82 src + 1 compat + 0 re); does NOT replace Android device run.",
        },
        "x86_64-pc-windows-msvc": {
            "category": "desktop_native",
            "local_status": "external_host_required",
            "supports_native_ci_player": False,
            "note": "Requires native Windows x86_64 host with MSVC toolchain and Godot 4.7.2.",
        },
        "x86_64-apple-darwin": {
            "category": "desktop_native",
            "local_status": "external_host_required",
            "supports_native_ci_player": False,
            "note": "Requires native macOS x86_64 host with Apple clang/SDK and Godot 4.7.2.",
        },
        "aarch64-apple-darwin": {
            "category": "desktop_native",
            "local_status": "external_host_required",
            "supports_native_ci_player": False,
            "note": "Requires native macOS arm64 host with Apple clang/SDK and Godot 4.7.2.",
        },
        "aarch64-apple-ios": {
            "category": "mobile_compile_only",
            "local_status": "external_host_required",
            "supports_native_ci_player": False,
            "note": "Requires macOS host with Xcode and iPhoneOS SDK (compile-only target in native_ci.py).",
        },
    }
    return {
        "host": f"{host_sys}/{host_arch}",
        "rustc_version": rustc_version,
        "installed_ref_targets": installed_targets,
        "has_pck": has_pck,
        "has_godot": has_godot,
        "has_llvm_mingw": has_llvm_mingw,
        "has_android_ndk": has_ndk,
        "has_wine": has_wine,
        "has_fonttools_in_current_python": has_fonttools,
        "targets": targets,
    }


def run_check(
    repo_root: Path,
    *,
    commit: str = "HEAD",
    originals: Path | None = None,
) -> dict[str, object]:
    """Run deterministic G08 + G09 static/export/staging/gate checks."""
    full_commit = resolve_commit(repo_root, commit)
    ref_dir = originals if originals is not None else resolve_reference_dir(repo_root)
    use_ref = ref_dir if ref_dir.is_dir() else None

    with tempfile.TemporaryDirectory(prefix="gw2-g08-g09-check-") as td:
        base = Path(td).resolve(strict=True)
        export_dir = base / "player"
        exported_commit = clean_player.export_player(export_dir, commit=full_commit)
        req(exported_commit == full_commit, f"export commit mismatch: {exported_commit} != {full_commit}")
        export_counts = check_player_export.check_export(repo_root, full_commit, export_dir)
        req(
            export_counts["files"] == EXPECTED_EXPORT_FILES,
            f"unexpected export file count: {export_counts}",
        )
        if os.name == "nt":
            req(export_counts["text_links"] == EXPECTED_EXPORT_SYMLINKS, f"unexpected text_links: {export_counts}")
        else:
            req(
                export_counts["symlinks"] == EXPECTED_EXPORT_SYMLINKS
                and export_counts["posix_modes"] == EXPECTED_EXPORT_FILES,
                f"unexpected POSIX symlink/mode counts: {export_counts}",
            )

        # Stage exported client views using the real player build_client.stage_views.
        stage_dir = base / "staged-client"
        stage_dir.mkdir()
        build_client.stage_views(export_dir / "client", stage_dir)
        stage_summary = _scan_staged_client(stage_dir)

        # G09 scan on both full repo archive and clean player export.
        repo_entries, repo_syms = g09.load_git_archive_entries(repo_root, full_commit)
        player_entries: list[tuple[str, bytes]] = []
        player_syms: list[tuple[str, str]] = []
        for path in sorted(export_dir.rglob("*")):
            rel = path.relative_to(export_dir).as_posix()
            if path.is_symlink():
                player_syms.append((rel, str(path.readlink())))
            elif path.is_file():
                player_entries.append((rel, path.read_bytes()))

        repo_rep = g09.scan_entries("git_archive", repo_entries, repo_syms)
        player_rep = g09.scan_entries("clean_player", player_entries, player_syms)
        repo_stats = g09.verify_scan(repo_rep, is_clean_player=False)
        player_stats = g09.verify_scan(player_rep, is_clean_player=True)

        req(
            frozenset(g09.PLAYER_SCRATCH_HELPER_FILES) == EXPECTED_CLEAN_SCRATCH_HELPERS,
            f"g09 allowlist drifted: {sorted(g09.PLAYER_SCRATCH_HELPER_FILES)}",
        )
        req(
            frozenset(player_rep.scratch_path_hits) == EXPECTED_CLEAN_SCRATCH_HELPERS,
            f"clean player scratch hits drifted: {sorted(player_rep.scratch_path_hits)}",
        )

        # Acceptance inventory & gate checks.
        checks, pending, inv_lines = acceptance.inventory(repo_root, reference=use_ref)
        req(len(checks) == 13, f"expected 13 G/R acceptance items, got {len(checks)}")

        inv_argv = ["--inventory"]
        ready_argv = ["--require-ready"]
        if use_ref is not None:
            inv_argv += ["--originals", str(use_ref)]
            ready_argv += ["--originals", str(use_ref)]
        rc_inv = acceptance.main(inv_argv, root=repo_root)
        req(rc_inv == 0, f"acceptance --inventory returned {rc_inv}")
        rc_ready = acceptance.main(ready_argv, root=repo_root)
        req(rc_ready == 1, f"acceptance --require-ready without review expected rc=1, got {rc_ready}")

        # Verify unfilled template is rejected by verify_review (and by CLI rc=2 on clean worktree).
        unfilled_path = base / "unfilled.json"
        unfilled_path.write_text(
            json.dumps(acceptance.template(full_commit, checks), indent=2),
            encoding="utf-8",
        )
        unfilled_err = ""
        try:
            acceptance.verify_review(unfilled_path, full_commit, checks)
        except ValueError as exc:
            unfilled_err = str(exc)
        req(unfilled_err == "G01: decision", f"unexpected unfilled review error: {unfilled_err!r}")

        rc_unfilled_cli: int | None = None
        if is_clean_worktree(repo_root) and full_commit == resolve_commit(repo_root, "HEAD"):
            rc_unfilled_cli = acceptance.main(
                [*ready_argv, "--review", str(unfilled_path)], root=repo_root
            )
            req(rc_unfilled_cli == 2, f"acceptance unfilled review CLI expected rc=2, got {rc_unfilled_cli}")

    buckets = live_blocker_buckets(repo_root)
    c_open_ids = buckets["open_conflict_ids"]
    c_partial_ids = buckets["partial_conflict_ids"]
    sg_open_ids = buckets["open_source_gap_ids"]

    return {
        "commit": full_commit,
        "originals_verified": use_ref is not None,
        "export_counts": export_counts,
        "staged_client_audit": stage_summary,
        "g09_repo": {
            **repo_stats,
            "symlinks": repo_rep.symlink_count,
        },
        "g09_player": {
            **player_stats,
            "symlinks": player_rep.symlink_count,
            "scratch_helper_files": sorted(player_rep.scratch_path_hits),
            "scratch_helper_roles": SCRATCH_HELPER_ROLES,
        },
        "acceptance_gates": {
            "total_items": len(checks),
            "inventory_rc": rc_inv,
            "require_ready_no_review_rc": rc_ready,
            "unfilled_review_error": unfilled_err,
            "unfilled_review_cli_rc": rc_unfilled_cli,
            "open_conflicts": len(c_open_ids),
            "open_conflict_ids": c_open_ids,
            "partial_conflicts": len(c_partial_ids),
            "partial_conflict_ids": c_partial_ids,
            "open_source_gaps": len(sg_open_ids),
            "open_source_gap_ids": sg_open_ids,
            "pending_ids": pending,
            "total_conflict_blockers": len(c_open_ids) + len(c_partial_ids),
        },
        "toolchains": detect_local_toolchains(use_ref),
    }


def run_negative_controls(
    repo_root: Path,
    *,
    commit: str = "HEAD",
) -> dict[str, int]:
    """Run 10 candidate-rehearsal negative controls + 18 G09 tamper controls."""
    full_commit = resolve_commit(repo_root, commit)

    def expect_value_error(label: str, fn, pattern: str | None = None) -> None:
        try:
            fn()
        except ValueError as exc:
            if pattern is not None and not re.search(pattern, str(exc)):
                raise RuntimeError(
                    f"negative control {label} failed with unexpected message: {exc}"
                ) from exc
            return
        raise RuntimeError(f"negative control {label} unexpectedly passed")

    with tempfile.TemporaryDirectory(prefix="gw2-g08-g09-neg-") as td:
        base = Path(td).resolve(strict=True)
        clean_dir = base / "clean"
        clean_player.export_player(clean_dir, commit=full_commit)

        # N1: Inject re/ into clean player export.
        n1_dir = base / "n1-re"
        shutil.copytree(clean_dir, n1_dir, symlinks=True)
        (n1_dir / "re").mkdir()
        (n1_dir / "re/README.md").write_text("# leaked\n", encoding="utf-8")
        expect_value_error(
            "N1_export_re_injection",
            lambda: check_player_export.check_export(repo_root, full_commit, n1_dir),
            r"unexpected path: re",
        )

        # N2: 1-byte tamper in src/lib.rs.
        n2_dir = base / "n2-byte"
        shutil.copytree(clean_dir, n2_dir, symlinks=True)
        lib_rs = n2_dir / "src/lib.rs"
        lib_rs.write_bytes(lib_rs.read_bytes() + b" ")
        expect_value_error(
            "N2_export_src_1byte_tamper",
            lambda: check_player_export.check_export(repo_root, full_commit, n2_dir),
            r"wrong bytes: src/lib\.rs",
        )

        # N3: Strip executable bit on build.sh (POSIX).
        if os.name != "nt":
            n3_dir = base / "n3-chmod"
            shutil.copytree(clean_dir, n3_dir, symlinks=True)
            os.chmod(n3_dir / "build.sh", 0o644)
            expect_value_error(
                "N3_export_exec_bit_strip",
                lambda: check_player_export.check_export(repo_root, full_commit, n3_dir),
                r"wrong permissions: build\.sh",
            )

        # N4: Inject temp-work-dir reference into staged client view.
        n4_stage = base / "n4-stage"
        n4_stage.mkdir()
        build_client.stage_views(clean_dir / "client", n4_stage)
        bad_token = ".agent-" + "work/leaked.log"
        (n4_stage / "leak_note.gd").write_text(f"# {bad_token}\n", encoding="utf-8")
        expect_value_error(
            "N4_staged_scratch_leak",
            lambda: _scan_staged_client(n4_stage),
            r"temp-work path leaked",
        )

        # N5/N6/N7: Acceptance review schema negative controls.
        checks = acceptance.requirements(
            (repo_root / "re/docs/ACCEPTANCE.md").read_text(encoding="utf-8")
        )
        n5_review = base / "n5_unfilled.json"
        n5_review.write_text(
            json.dumps(acceptance.template(full_commit, checks), indent=2),
            encoding="utf-8",
        )
        expect_value_error(
            "N5_unfilled_review_rejected",
            lambda: acceptance.verify_review(n5_review, full_commit, checks),
            r"G01: decision",
        )

        wrong_commit = ("0" if full_commit[0] != "0" else "1") + full_commit[1:]
        n6_review = base / "n6_wrong_commit.json"
        n6_review.write_text(
            json.dumps(acceptance.template(wrong_commit, checks), indent=2),
            encoding="utf-8",
        )
        expect_value_error(
            "N6_wrong_commit_review_rejected",
            lambda: acceptance.verify_review(n6_review, full_commit, checks),
            r"wrong review revision",
        )

        n7_dir = base / "n7_review"
        n7_dir.mkdir()
        n7_doc = acceptance.template(full_commit, checks)
        for idx, key in enumerate(checks):
            rep_file = n7_dir / f"{key}.txt"
            blob = f"evidence report {idx} for {key}\n".encode("utf-8")
            rep_file.write_bytes(blob)
            item = {
                "decision": "bounded" if key == "G08" else "verified",
                "command": "python3 re/tools/g08_g09_candidate_rehearsal.py --check",
                "source": "re/docs/ACCEPTANCE.md",
                "result": "synthetic negative control",
                "reopen": "synthetic",
                "report": rep_file.name,
                "sha256": hashlib.sha256(blob).hexdigest(),
            }
            if key == "G08":
                item["alternatives"] = "should be rejected on G-item"
            n7_doc["checks"][key] = item
        n7_review = n7_dir / "review.json"
        n7_review.write_text(json.dumps(n7_doc, indent=2), encoding="utf-8")
        expect_value_error(
            "N7_g08_bounded_disallowed",
            lambda: acceptance.verify_review(n7_review, full_commit, checks),
            r"G08: decision",
        )

        # N8: Strict-legacy rejects the 5 clean-player scratch helpers.
        repo_entries, repo_syms = g09.load_git_archive_entries(repo_root, full_commit)
        player_entries: list[tuple[str, bytes]] = []
        player_syms: list[tuple[str, str]] = []
        for path in sorted(clean_dir.rglob("*")):
            rel = path.relative_to(clean_dir).as_posix()
            if path.is_symlink():
                player_syms.append((rel, str(path.readlink())))
            elif path.is_file():
                player_entries.append((rel, path.read_bytes()))
        player_rep = g09.scan_entries("n8_player", player_entries, player_syms)
        expect_value_error(
            "N8_g09_strict_legacy_rejects_helpers",
            lambda: g09.verify_scan(player_rep, is_clean_player=True, strict_legacy=True),
            r"forbidden temp-work path",
        )

        # N9: native_ci / player_ci rejects foreign-host targets on Linux.
        if platform.system() == "Linux":
            for foreign in (
                "x86_64-pc-windows-msvc",
                "x86_64-apple-darwin",
                "aarch64-apple-darwin",
                "aarch64-apple-ios",
            ):
                expect_value_error(
                    f"N9_foreign_host_{foreign}",
                    lambda t=foreign: player_ci.native_host(t),
                    r"wrong host",
                )

        # N10: Delegate to all 18 g09_delivery_audit negative tamper controls.
        g09_neg_count = g09.run_negative_controls(
            repo_entries, player_entries, repo_syms, player_syms
        )
        req(g09_neg_count == 18, f"expected 18 g09 negative controls, got {g09_neg_count}")

    rehearsal_controls = 9 if os.name != "nt" else 8
    return {
        "rehearsal_negative_controls": rehearsal_controls,
        "g09_negative_controls": g09_neg_count,
        "total_negative_controls": rehearsal_controls + g09_neg_count,
    }


def _offline_rust_env(ref_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    cargo_home = ref_dir / "cargo-home"
    rustup_home = ref_dir / "rustup"
    tc_bin = rustup_home / "toolchains/stable-x86_64-unknown-linux-gnu/bin"
    if cargo_home.is_dir():
        env["CARGO_HOME"] = str(cargo_home.resolve())
    if rustup_home.is_dir():
        env["RUSTUP_HOME"] = str(rustup_home.resolve())
    if tc_bin.is_dir():
        env["PATH"] = f"{tc_bin.resolve()}{os.pathsep}{env.get('PATH', '')}"
    env["CARGO_NET_OFFLINE"] = "true"
    return env


def _parse_clean_player_line(stdout: str) -> dict[str, object]:
    match = re.search(
        r"^(?P<artifact>\S+)\s+sha256=(?P<sha256>[0-9a-f]{64})\s+"
        r"inputs=\{'src':\s*(?P<src>\d+),\s*'compat':\s*(?P<compat>\d+),\s*'re':\s*(?P<re>\d+)\}\s+"
        r"GW2_CLIENT_READY$",
        stdout,
        re.M,
    )
    req(match is not None, "missing verified clean_player GW2_CLIENT_READY summary line")
    return {
        "artifact": match.group("artifact"),
        "sha256": match.group("sha256"),
        "inputs": {
            "src": int(match.group("src")),
            "compat": int(match.group("compat")),
            "re": int(match.group("re")),
        },
        "ready_marker": "GW2_CLIENT_READY",
    }


def run_live_rehearsal(
    repo_root: Path,
    *,
    originals: Path | None = None,
    godot: Path | None = None,
    include_smoke: bool = False,
    include_cross: bool = False,
    target_dir: Path | None = None,
) -> dict[str, object]:
    """Execute live offline G08 rehearsals from pristine temp trees."""
    ref_dir = originals if originals is not None else resolve_reference_dir(repo_root)
    req(ref_dir.is_dir(), f"missing reference directory: {ref_dir}")
    pck = ref_dir / "game/Graphwar.pck"
    req(pck.is_file(), f"missing Graphwar.pck: {pck}")
    godot_exe = godot if godot is not None else ref_dir / "godot/Godot_v4.7.2-stable_linux.x86_64"
    req(godot_exe.is_file(), f"missing Godot executable: {godot_exe}")

    env = _offline_rust_env(ref_dir)
    live: dict[str, object] = {}

    for label, extra in (("linux_clean_plain", []), ("linux_clean_video", ["--video-codecs"])):
        proc = subprocess.run(
            [
                sys.executable,
                "-O",
                "-B",
                str(HERE / "clean_player.py"),
                "--check",
                str(pck),
                "--godot",
                str(godot_exe),
                *extra,
            ],
            cwd=repo_root,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        req(proc.returncode == 0, f"{label} failed (rc={proc.returncode}): {proc.stderr[-400:]}")
        live[label] = _parse_clean_player_line(proc.stdout)

    proc_native = subprocess.run(
        [
            sys.executable,
            "-O",
            "-B",
            str(HERE / "native_ci.py"),
            "player",
            "x86_64-unknown-linux-gnu",
        ],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    req(
        proc_native.returncode == 0,
        f"native_ci player failed (rc={proc_native.returncode}): {proc_native.stderr[-400:]}",
    )
    m_inputs = re.search(r"(\d+) inputs, no research tree", proc_native.stdout)
    req(m_inputs is not None, "missing native_ci player input count summary")
    live["native_ci_linux_player"] = {
        "target": "x86_64-unknown-linux-gnu",
        "inputs": int(m_inputs.group(1)),
        "status": "PASS",
    }

    if include_smoke:
        smoke_env = dict(env, GODOT=str(godot_exe))
        proc_smoke = subprocess.run(
            [
                sys.executable,
                "-O",
                "-B",
                str(HERE / "native_ci.py"),
                "smoke",
                "x86_64-unknown-linux-gnu",
            ],
            cwd=repo_root,
            env=smoke_env,
            capture_output=True,
            text=True,
            check=False,
        )
        req(
            proc_smoke.returncode == 0,
            f"native_ci smoke failed (rc={proc_smoke.returncode}): {proc_smoke.stderr[-400:]}",
        )
        live["native_ci_linux_smoke"] = {
            **_parse_clean_player_line(proc_smoke.stdout),
            "mode": "placeholder",
        }

    if include_cross:
        live["cross_targets"] = _run_live_cross_targets(
            repo_root, ref_dir, env, target_dir=target_dir
        )

    return live


def _run_live_cross_targets(
    repo_root: Path,
    ref_dir: Path,
    base_env: dict[str, str],
    *,
    target_dir: Path | None = None,
) -> dict[str, object]:
    """Build and verify clean-player cross targets supported offline by `.reference`."""
    commit = resolve_commit(repo_root, "HEAD")
    results: dict[str, object] = {}

    with tempfile.TemporaryDirectory(prefix="gw2-g08-cross-") as td:
        work = Path(td).resolve(strict=True)
        # 1) Windows x86_64 GNU clean-player cross-compile
        lmw_bin = ref_dir / "toolkits/llvm-mingw-20240917-ucrt-ubuntu-20.04-x86_64/bin"
        if (lmw_bin / "x86_64-w64-mingw32-gcc").is_file():
            win_src = work / "win-src"
            clean_player.export_player(win_src, commit=commit)
            win_target = (target_dir / "win-gnu-clean") if target_dir else (work / "win-target")
            win_env = dict(base_env)
            win_env["PATH"] = f"{lmw_bin.resolve()}{os.pathsep}{win_env.get('PATH', '')}"
            win_env["CARGO_TARGET_DIR"] = str(win_target.resolve())
            win_env["CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER"] = "x86_64-w64-mingw32-gcc"
            proc = subprocess.run(
                [
                    "cargo",
                    "build",
                    "--offline",
                    "--locked",
                    "--release",
                    "--lib",
                    "--target",
                    "x86_64-pc-windows-gnu",
                ],
                cwd=win_src,
                env=win_env,
                capture_output=True,
                text=True,
                check=False,
            )
            req(proc.returncode == 0, f"windows-gnu cross build failed: {proc.stderr[-400:]}")
            dll = win_target / "x86_64-pc-windows-gnu/release/gw2_rebuild.dll"
            player_checks.check_binary(dll, "x86_64-pc-windows-msvc")
            raw = dll.read_bytes()
            player_checks.check_video_variant(raw, video=False)
            files = player_checks.direct_player_inputs(win_src, dll)
            errs = player_checks.player_input_errors(
                files, player_checks.source_modules(win_src), windows=True, video_codecs=False
            )
            req(not errs, "\n".join(errs))
            results["x86_64-pc-windows-gnu"] = {
                "artifact": "x86_64-pc-windows-gnu/gw2_rebuild.dll",
                "sha256": hashlib.sha256(raw).hexdigest(),
                "inputs": {
                    k: sum(p.startswith(k + "/") for p in files)
                    for k in ("src", "compat", "re")
                },
                "status": "PASS_CROSS_COMPILE",
            }

        # 2) Android ARM64 clean-player cross-compile via android_player.py
        ndk = ref_dir / "toolkits/android-ndk-r27c"
        if ndk.is_dir():
            and_dir = (target_dir / "android-clean") if target_dir else (work / "android-clean")
            if and_dir.exists():
                shutil.rmtree(and_dir)
            proc = subprocess.run(
                [
                    sys.executable,
                    "-O",
                    "-B",
                    str(HERE / "android_player.py"),
                    "--build",
                    str(and_dir),
                    "--ndk",
                    str(ndk),
                ],
                cwd=repo_root,
                env=base_env,
                capture_output=True,
                text=True,
                check=False,
            )
            req(proc.returncode == 0, f"android_player cross build failed: {proc.stderr[-400:]}")
            so = and_dir / "target/aarch64-linux-android/release/libgw2_rebuild.so"
            req(so.is_file(), f"missing built Android library: {so}")
            results["aarch64-linux-android"] = {
                "artifact": "aarch64-linux-android/libgw2_rebuild.so",
                "sha256": hashlib.sha256(so.read_bytes()).hexdigest(),
                "summary_line": proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "",
                "status": "PASS_CROSS_COMPILE",
            }

    return results


def verify_rehearsal_result(res: dict[str, object]) -> None:
    """Validate all structural invariants of a `run_check` result (fails loudly on tamper)."""
    commit = res.get("commit")
    req(
        isinstance(commit, str) and bool(re.fullmatch(r"[0-9a-f]{40}", commit)),
        f"invalid commit SHA: {commit!r}",
    )
    ec = res.get("export_counts")
    req(isinstance(ec, dict), "missing export_counts")
    req(ec.get("files") == EXPECTED_EXPORT_FILES, f"unexpected export files: {ec}")
    if os.name == "nt":
        req(ec.get("text_links") == EXPECTED_EXPORT_SYMLINKS, f"unexpected text_links: {ec}")
    else:
        req(
            ec.get("symlinks") == EXPECTED_EXPORT_SYMLINKS
            and ec.get("posix_modes") == EXPECTED_EXPORT_FILES,
            f"unexpected POSIX export counts: {ec}",
        )

    staged = res.get("staged_client_audit")
    req(isinstance(staged, dict), "missing staged_client_audit")
    req(
        isinstance(staged.get("staged_file_count"), int)
        and staged["staged_file_count"] > 0
        and staged.get("staged_helper_leaks") == 0
        and staged.get("staged_scratch_hits") == 0
        and staged.get("staged_home_hits") == 0,
        f"staged client audit failed: {staged}",
    )

    gp = res.get("g09_player")
    req(isinstance(gp, dict), "missing g09_player")
    req(
        gp.get("files") == EXPECTED_EXPORT_FILES
        and gp.get("symlinks") == EXPECTED_EXPORT_SYMLINKS
        and gp.get("legacy_home_files") == 0
        and frozenset(gp.get("scratch_helper_files", ())) == EXPECTED_CLEAN_SCRATCH_HELPERS,
        f"g09_player hygiene invariants failed: {gp}",
    )

    gates = res.get("acceptance_gates")
    req(isinstance(gates, dict), "missing acceptance_gates")
    req(gates.get("total_items") == 13, f"expected 13 acceptance items: {gates}")
    req(gates.get("inventory_rc") == 0, f"acceptance inventory must exit 0: {gates}")
    req(
        gates.get("require_ready_no_review_rc") == 1,
        f"acceptance --require-ready without review must exit 1: {gates}",
    )
    req(
        gates.get("unfilled_review_error") == "G01: decision",
        f"unfilled review error mismatch: {gates}",
    )
    pending = gates.get("pending_ids")
    req(isinstance(pending, list), "pending_ids must be a list")
    open_c = gates.get("open_conflicts")
    part_c = gates.get("partial_conflicts")
    open_sg = gates.get("open_source_gaps")
    req(
        all(_is_nonneg_int(v) for v in (open_c, part_c, open_sg)),
        f"invalid blocker counts: {gates}",
    )
    req(
        open_c + part_c == gates.get("total_conflict_blockers")
        and len(pending) >= open_c + part_c + open_sg,
        f"blocker counts inconsistent with pending_ids: {gates}",
    )
    c_in_pending = [k for k in pending if isinstance(k, str) and k.startswith("C-")]
    sg_in_pending = [k for k in pending if isinstance(k, str) and k.startswith("SG-")]
    req(
        len(c_in_pending) == open_c + part_c and len(sg_in_pending) == open_sg,
        f"pending_ids C-/SG- counts disagree with summary counters: {gates}",
    )

    tc = res.get("toolchains")
    req(isinstance(tc, dict) and isinstance(tc.get("targets"), dict), "missing toolchains.targets")
    expected_targets = {
        "x86_64-unknown-linux-gnu",
        "x86_64-pc-windows-gnu",
        "aarch64-linux-android",
        "x86_64-pc-windows-msvc",
        "x86_64-apple-darwin",
        "aarch64-apple-darwin",
        "aarch64-apple-ios",
    }
    req(set(tc["targets"]) == expected_targets, f"target matrix mismatch: {sorted(tc['targets'])}")


def _validate_id_list(
    blockers: dict[str, object],
    ids_key: str,
    count_key: str,
    prefix: str,
) -> list[str]:
    ids = blockers.get(ids_key)
    req(
        isinstance(ids, list) and all(isinstance(x, str) and x.startswith(prefix) for x in ids),
        f"{ids_key} must be a list of {prefix}* strings: {ids!r}",
    )
    req(len(ids) == len(set(ids)), f"duplicate IDs in {ids_key}: {ids}")
    req(
        len(ids) == blockers[count_key],
        f"{ids_key} length ({len(ids)}) != {count_key} ({blockers[count_key]})",
    )
    return ids


def verify_dryrun_review_summary(
    doc: dict[str, object],
    *,
    repo_root: Path | None = None,
    expected_commit: str | None = None,
    expected_buckets: dict[str, list[str]] | None = None,
) -> None:
    """Validate an out-of-repo candidate readiness dry-run JSON summary.

    Enforces:
    - `candidate_commit` is a 40-hex SHA resolving to a real git commit in
      `repo_root` (when `repo_root` is given) and matching `expected_commit`
      when explicitly supplied;
    - `honest_blockers` counts are strict non-negative ints (rejecting `bool`
      and negatives) and `open_conflict_ids`, `partial_conflict_ids`,
      `open_source_gap_ids` are exact unique lists matching counts, disjoint,
      and equal to the live `acceptance.inventory` buckets (`expected_buckets`);
    - `overall_ready` MUST be `False` whenever any open/partial conflict,
      open SG, or external host blocker exists;
    - All 13 `G01..G09` + `R01..R04` gates are present with valid schema.
    """
    req(isinstance(doc, dict), "dry-run review summary must be a JSON object")
    rev = doc.get("candidate_commit")
    req(
        isinstance(rev, str) and bool(re.fullmatch(r"[0-9a-f]{40}", rev)),
        f"invalid candidate_commit: {rev!r}",
    )
    if repo_root is not None:
        req(_is_real_commit(repo_root, rev), f"candidate_commit not found in repo: {rev}")
    if expected_commit is not None:
        req(rev == expected_commit, f"candidate_commit mismatch: {rev} != {expected_commit}")
    req(doc.get("schema") == "gw2-candidate-dryrun-v1", f"unexpected schema: {doc.get('schema')!r}")

    blockers = doc.get("honest_blockers")
    req(isinstance(blockers, dict), "missing honest_blockers")
    open_c = blockers.get("open_conflicts")
    part_c = blockers.get("partial_conflicts")
    open_sg = blockers.get("open_source_gaps")
    ext_hosts = blockers.get("external_hosts_required")
    req(
        _is_nonneg_int(open_c)
        and _is_nonneg_int(part_c)
        and _is_nonneg_int(open_sg)
        and isinstance(ext_hosts, list)
        and all(isinstance(h, str) and h.strip() for h in ext_hosts),
        f"malformed honest_blockers: {blockers}",
    )
    open_c_ids = _validate_id_list(blockers, "open_conflict_ids", "open_conflicts", "C-")
    part_c_ids = _validate_id_list(blockers, "partial_conflict_ids", "partial_conflicts", "C-")
    open_sg_ids = _validate_id_list(blockers, "open_source_gap_ids", "open_source_gaps", "SG-")
    req(
        not (set(open_c_ids) & set(part_c_ids)),
        f"overlapping open and partial conflict IDs: {sorted(set(open_c_ids) & set(part_c_ids))}",
    )

    if expected_buckets is None and repo_root is not None:
        expected_buckets = live_blocker_buckets(repo_root)
    if expected_buckets is not None:
        for key in ("open_conflict_ids", "partial_conflict_ids", "open_source_gap_ids"):
            actual_set = set(blockers[key])
            expected_set = set(expected_buckets[key])
            req(
                actual_set == expected_set,
                f"honest_blockers.{key} differs from live repository inventory: "
                f"extra={sorted(actual_set - expected_set)} missing={sorted(expected_set - actual_set)}",
            )

    has_any_blocker = (open_c > 0) or (part_c > 0) or (open_sg > 0) or (len(ext_hosts) > 0)
    overall_ready = doc.get("overall_ready")
    req(type(overall_ready) is bool, "overall_ready must be bool")
    if has_any_blocker:
        req(
            overall_ready is False,
            "bogus overall_ready=True while open conflicts, open SGs, or external hosts remain",
        )

    gates = doc.get("gates")
    req(isinstance(gates, dict), "missing gates mapping")
    expected_ids = {f"G{i:02d}" for i in range(1, 10)} | {f"R{i:02d}" for i in range(1, 5)}
    req(set(gates) == expected_ids, f"gates keys mismatch: {sorted(gates)}")
    allowed_statuses = {"rehearsed_pass_scoped", "partial_open_blockers", "not_ready_blocked"}
    for gate_id in sorted(expected_ids):
        entry = gates[gate_id]
        req(isinstance(entry, dict), f"{gate_id}: must be object")
        req(
            entry.get("status") in allowed_statuses,
            f"{gate_id}: invalid dry-run status {entry.get('status')!r}",
        )
        for field_name in ("evidence_grade", "commands", "evidence_summary", "remaining_blockers"):
            req(field_name in entry, f"{gate_id}: missing {field_name}")
        req(
            isinstance(entry["commands"], list)
            and len(entry["commands"]) > 0
            and all(isinstance(c, str) and c.strip() for c in entry["commands"]),
            f"{gate_id}: commands must be a non-empty string list",
        )
        req(
            isinstance(entry["evidence_summary"], str) and bool(entry["evidence_summary"].strip()),
            f"{gate_id}: empty evidence_summary",
        )
        req(
            isinstance(entry["remaining_blockers"], list),
            f"{gate_id}: remaining_blockers must be a list",
        )
        if gate_id == "G08" and ext_hosts:
            req(
                len(entry["remaining_blockers"]) > 0,
                "G08 must honestly list external host sign-off blockers",
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", help="run G08/G09 export, staging, hygiene, and gate checks")
    parser.add_argument("--negative", action="store_true", help="run all negative tamper controls")
    parser.add_argument("--run-live", action="store_true", help="run full live offline clean_player and native_ci rehearsals")
    parser.add_argument("--include-smoke", action="store_true", help="with --run-live, also run native_ci smoke (requires fontTools)")
    parser.add_argument("--include-cross", action="store_true", help="with --run-live, also run offline windows-gnu & android cross builds")
    parser.add_argument(
        "--check-dryrun-json",
        type=Path,
        help="validate an out-of-repo candidate dry-run JSON summary against live repo commits & blocker buckets",
    )
    parser.add_argument("--commit", default=None, help="explicit git commit to verify (default HEAD)")
    parser.add_argument("--originals", type=Path, help="optional override path to .reference originals root")
    parser.add_argument("--godot", type=Path, help="optional override path to Godot 4.7.2 binary")
    parser.add_argument("--target-dir", type=Path, help="optional isolated Cargo target directory for cross builds")
    parser.add_argument("--write-json", type=Path, help="optional path (out-of-repo) to write JSON rehearsal summary")
    args = parser.parse_args(argv)
    if not (args.check or args.negative or args.run_live or args.check_dryrun_json):
        args.check = True
    commit_arg = args.commit if args.commit is not None else "HEAD"

    summary: dict[str, object] = {}
    check_res: dict[str, object] | None = None
    if args.check:
        check_res = run_check(REPO_ROOT, commit=commit_arg, originals=args.originals)
        verify_rehearsal_result(check_res)
        summary["check"] = check_res
        c = check_res["export_counts"]
        s = check_res["staged_client_audit"]
        g = check_res["acceptance_gates"]
        print(
            f"PASS G08/G09 check ({check_res['commit'][:8]}): "
            f"export={c['files']} files/{c['symlinks']} symlinks/{c['posix_modes']} modes (0 re/), "
            f"staged_client={s['staged_file_count']} files (0 helper leaks, 0 scratch hits), "
            f"g09_helpers={len(check_res['g09_player']['scratch_helper_files'])}, "
            f"acceptance inv={g['inventory_rc']} ready={g['require_ready_no_review_rc']} "
            f"blockers={g['open_conflicts']} open C- + {g['partial_conflicts']} partial C- + {g['open_source_gaps']} open SG-"
        )
    if args.check_dryrun_json is not None:
        dry_doc = json.loads(args.check_dryrun_json.read_text(encoding="utf-8"))
        exp_buckets = (
            {
                "open_conflict_ids": check_res["acceptance_gates"]["open_conflict_ids"],
                "partial_conflict_ids": check_res["acceptance_gates"]["partial_conflict_ids"],
                "open_source_gap_ids": check_res["acceptance_gates"]["open_source_gap_ids"],
            }
            if check_res is not None
            else live_blocker_buckets(REPO_ROOT)
        )
        verify_dryrun_review_summary(
            dry_doc,
            repo_root=REPO_ROOT,
            expected_commit=resolve_commit(REPO_ROOT, args.commit) if args.commit is not None else None,
            expected_buckets=exp_buckets,
        )
        print(
            f"PASS dry-run review summary ({dry_doc['candidate_commit'][:8]}): "
            f"13/13 gates verified, overall_ready={dry_doc['overall_ready']}"
        )
    if args.negative:
        neg = run_negative_controls(REPO_ROOT, commit=commit_arg)
        summary["negative"] = neg
        print(
            f"PASS {neg['total_negative_controls']} negative tamper controls rejected "
            f"({neg['rehearsal_negative_controls']} rehearsal + {neg['g09_negative_controls']} G09)"
        )
    if args.run_live:
        live = run_live_rehearsal(
            REPO_ROOT,
            originals=args.originals,
            godot=args.godot,
            include_smoke=args.include_smoke,
            include_cross=args.include_cross,
            target_dir=args.target_dir,
        )
        summary["live"] = live
        plain = live["linux_clean_plain"]
        video = live["linux_clean_video"]
        nat = live["native_ci_linux_player"]
        print(
            f"PASS G08 live rehearsal: "
            f"plain={plain['sha256'][:12]} {plain['inputs']} {plain['ready_marker']}, "
            f"video={video['sha256'][:12]} {video['inputs']} {video['ready_marker']}, "
            f"native_ci_player={nat['inputs']} inputs"
        )
    if args.write_json is not None:
        args.write_json.parent.mkdir(parents=True, exist_ok=True)
        args.write_json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
