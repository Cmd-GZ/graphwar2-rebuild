#!/usr/bin/env python3
"""Local adversarial self-audit engine for gw2-rebuild.

Reproduces the full classes of checks caught during external reviews (Waves F-K)
with a strict non-swallowing failure contract:
- Every executed step records `{name, group, cmd, rc, duration_s, status, summary_tail}`.
- If ANY executed step fails (`rc != 0` for normal checks, or `rc == 0` for
  negative controls with `expected_rc="nonzero"`), `overall_ok` is `False` and
  the CLI exits with code `1`.
- Live loopback groups (`dual_end_live`, `negatives`) enforce a loopback-only
  network namespace (`{n for _, n in socket.if_nameindex()} == {'lo'}`) unless
  `--auto-unshare` explicitly wraps them via `unshare --user --map-root-user --net`.
- `layout_archive` exports `git archive HEAD` to an out-of-repo temp directory,
  dynamically parses struct fields from the archived Rust source (without
  hardcoding field counts for `GraphwarGameClient` or `GraphwarRootNode`), injects
  read-only `size_of`/`offset_of!` probe tests into the archive copy ONLY, and
  measures both `--no-default-features --features player-build` and
  `--features gdext-bindings` release layouts.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
from typing import Any, Callable, Sequence

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
RE_ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import merge_check  # noqa: E402
from ref_paths import resolve_reference_dir as _resolve_reference_dir  # noqa: E402
import self_audit_live  # noqa: E402
from self_audit_live import (  # noqa: E402
    SELFTEST_COVERAGE_RE as SELFTEST_COVERAGE_RE,
    _run_tampered_client_negative as _run_tampered_client_negative,
    _stage_godot_repo_links as _stage_godot_repo_links,
    find_free_display_num as find_free_display_num,
    parse_selftest_coverage as parse_selftest_coverage,
    run_godot_suite,
)

ALL_GROUPS: tuple[str, ...] = (
    "merge",
    "dual_end_unit",
    "ledgers",
    "docs",
    "isolation",
    "layout_archive",
    "dual_end_live",
    "negatives",
    "cross_target",
    "rust",
    "godot",
    "replays",
)

QUICK_GROUPS: tuple[str, ...] = (
    "merge",
    "dual_end_unit",
    "ledgers",
    "docs",
    "isolation",
)

FULL_GROUPS: tuple[str, ...] = ALL_GROUPS

LOOPBACK_GROUPS: frozenset[str] = frozenset({"dual_end_live", "negatives"})

# A named assertion in each suite keeps an empty or filtered test run from passing.
PLAYER_MANAGER_CASES = (
    ("function_manager_truth", "primary_and_staged_payloads_match_each_recorded_queue"),
    ("graphwar_color_manager", "set_color_overrides_and_broadcasts"),
    ("graphwar_effect_manager", "add_effect_registers_and_broadcasts"),
    ("graphwar_entity_effect_manager", "rebroadcast_one_per_entity"),
    ("graphwar_name_manager", "name_changes_and_callbacks_match_both_clients"),
    ("graphwar_player_manager", "cascade_only_when_connection_is_empty"),
    ("graphwar_rank_manager", "set_rank_writes_or_removes"),
    ("graphwar_soldier_manager", "soldier_table_matches_both_original_libraries"),
    ("graphwar_target_manager", "register_then_rebroadcast"),
    ("graphwar_team_manager", "new_connection_replays_but_does_not_reassign"),
    ("misc_modules", "event_queue_tests::add_then_drain_is_fifo"),
    ("appearance_sync_truth", "setters_and_two_weak_subscriptions_per_manager"),
    ("obstacle_manager_truth", "linux_grid_pending_buckets_and_received_terrain"),
    ("turn_clock_truth", "rotation_clears_only_the_flag_and_wraps_finite_deadlines"),
    ("owner_sync_truth", "owner_snapshots_and_notifications"),
    ("value_tables_truth", "table_values_and_expiry_match_original_calls"),
)

LAYOUT_MARKER = "@@GW2_LAYOUT "

# (relative_src_path, struct_name, feature_gated_optional, orig_release_size_or_none, orig_note)
LAYOUT_TARGETS: tuple[tuple[str, str, bool, int | None, str], ...] = (
    ("src/graphwar_root_node.rs", "GraphwarRootNode", False, 0x1708, "orig 0x1708 (5896 B; video_writer @ +0x00c8)"),
    ("src/graphwar_game_client.rs", "GraphwarGameClient", False, 0x48, "client slot in GraphwarBackend"),
    ("src/graphwar_setup_control.rs", "GraphwarSetupControl", False, 0x200, "orig 0x200 (512 B)"),
    ("src/graphwar_play_screen_control.rs", "GraphwarPlayScreenControl", False, 0x90, "orig 0x90 (144 B)"),
    ("src/graphwar_video_writer.rs", "GraphwarVideoWriter", True, 0x1500, "orig 0x1500 (5376 B; video-codecs only)"),
    ("src/graphwar_ad_switch.rs", "GraphwarAdSwitch", False, 0x20, "orig 0x20 (32 B)"),
    ("src/axis_drawer.rs", "AxisDrawer", False, 0x20, "orig 0x20 (32 B)"),
    ("src/graphwar_long_press_animation.rs", "GraphwarLongPressAnimation", False, 0x28, "orig 0x28 (40 B)"),
    ("src/graphwar_button.rs", "GraphwarButton", False, 0x98, "orig 0x98 (152 B)"),
    ("src/effect_drawer.rs", "EffectDrawer", False, 0x70, "orig 0x70 (112 B)"),
    ("src/entity_drawer.rs", "EntityDrawer", False, 0x110, "orig 0x110 (272 B)"),
    ("src/graphwar_plane.rs", "GraphwarPlane", False, 0x110, "orig 0x110 (272 B)"),
)

EXACT_PARITY_STRUCTS: dict[str, int] = {
    "GraphwarGameClient": 0x48,
    "GraphwarSetupControl": 0x200,
    "GraphwarPlayScreenControl": 0x90,
    "GraphwarVideoWriter": 0x1500,
    "GraphwarAdSwitch": 0x20,
    "AxisDrawer": 0x20,
    "GraphwarLongPressAnimation": 0x28,
    "GraphwarButton": 0x98,
    "EffectDrawer": 0x70,
    "EntityDrawer": 0x110,
    "GraphwarPlane": 0x110,
}

BUILD_INVARIANT_STRUCTS: tuple[str, ...] = (
    "GraphwarGameClient",
    "GraphwarSetupControl",
    "GraphwarPlayScreenControl",
    "GraphwarAdSwitch",
    "AxisDrawer",
    "GraphwarLongPressAnimation",
    "GraphwarButton",
    "EffectDrawer",
    "EntityDrawer",
    "GraphwarPlane",
)

CJK_RE = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]")
HEX_ADDR_RE = re.compile(r"\b0x[0-9a-fA-F]{4,}\b")
FORBIDDEN_TRACKED_EXTS = (".so", ".dll", ".dylib", ".pck", ".apk", ".apks", ".aab")
TIER1_CODE_LIMIT_BYTES = 100 * 1024


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ParsedField:
    name: str
    ty: str
    cfgs: tuple[str, ...] = ()


@dataclass(frozen=True)
class StepSpec:
    name: str
    group: str
    cmd: tuple[str, ...] | None = None
    expected_rc: str = "zero"  # "zero" | "nonzero"
    expected_output_substrings: tuple[str, ...] = ()
    needs_loopback: bool = False
    cwd: Path | None = None
    env_overrides: tuple[tuple[str, str], ...] = ()
    handler: Callable[["AuditContext", "StepSpec"], "StepResult"] | None = None
    display_cmd: str | None = None
    description: str = ""


@dataclass
class StepResult:
    name: str
    group: str
    cmd: list[str] | str
    rc: int | None
    duration_s: float
    status: str  # "pass" | "fail" | "skip"
    summary_tail: str
    expected_rc: str = "zero"
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "group": self.group,
            "cmd": self.cmd,
            "expected_rc": self.expected_rc,
            "rc": self.rc,
            "duration_s": round(self.duration_s, 3),
            "status": self.status,
            "summary_tail": self.summary_tail,
        }
        if self.details:
            out["details"] = self.details
        return out


@dataclass
class AuditContext:
    repo_root: Path
    ref_dir: Path
    venv_python: str
    sys_python: str
    target_dir: Path
    base_ref: str
    auto_unshare: bool = False
    keep_archive: bool = False
    fresh_archive_target: bool = False
    rebuilt_so_override: Path | None = None
    dev_so_override: Path | None = None
    dry_run: bool = False
    net_ifaces_fn: Callable[[], list[str]] | None = None
    layout_report: dict[str, Any] | None = None
    merge_allow: tuple[str, ...] = ()

    def player_so_path(self) -> Path:
        if self.rebuilt_so_override is not None:
            return self.rebuilt_so_override.resolve()
        return (self.target_dir / "release" / "libgw2_rebuild.so").resolve()

    def dev_so_path(self) -> Path:
        if self.dev_so_override is not None:
            return self.dev_so_override.resolve()
        return (self.target_dir / "debug" / "libgw2_rebuild.so").resolve()

    def orig_so_path(self) -> Path:
        return (self.ref_dir / "game" / "libgraphwarrust.so").resolve()

    def godot_bin_path(self) -> Path:
        return (self.ref_dir / "godot" / "Godot_v4.7.2-stable_linux.x86_64").resolve()

    def replays_dir_path(self) -> Path:
        return (self.ref_dir / "replays" / "gw2-replays-snapshot" / "replays").resolve()

    def cargo_env(self, target_dir: Path | None = None) -> dict[str, str]:
        return build_cargo_env(self.repo_root, self.ref_dir, target_dir or self.target_dir)


# ---------------------------------------------------------------------------
# Environment, Git & Loopback Helpers
# ---------------------------------------------------------------------------

def resolve_reference_dir(repo_root: Path = REPO_ROOT) -> Path:
    return _resolve_reference_dir(repo_root)


def resolve_venv_python(ref_dir: Path) -> str:
    cand = ref_dir / "venv" / "bin" / "python"
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    return sys.executable


def build_cargo_env(repo_root: Path, ref_dir: Path, target_dir: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["CARGO_TARGET_DIR"] = str(target_dir.resolve())
    cargo_home = ref_dir / "cargo-home"
    if not env.get("CARGO_HOME") and cargo_home.is_dir():
        env["CARGO_HOME"] = str(cargo_home.resolve())
    rustup_home = ref_dir / "rustup"
    if not env.get("RUSTUP_HOME") and rustup_home.is_dir():
        env["RUSTUP_HOME"] = str(rustup_home.resolve())
    tc_bin = rustup_home / "toolchains" / "stable-x86_64-unknown-linux-gnu" / "bin"
    if tc_bin.is_dir():
        parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
        tc_str = str(tc_bin.resolve())
        if tc_str not in parts:
            env["PATH"] = os.pathsep.join([tc_str, *parts])
    ndk_bin = ref_dir / "toolkits" / "android-ndk-r27c" / "toolchains" / "llvm" / "prebuilt" / "linux-x86_64" / "bin"
    ndk_cc = ndk_bin / "aarch64-linux-android24-clang"
    ndk_ar = ndk_bin / "llvm-ar"
    if ndk_cc.is_file():
        env.setdefault("CC_aarch64_linux_android", str(ndk_cc.resolve()))
        env.setdefault("CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER", str(ndk_cc.resolve()))
    if ndk_ar.is_file():
        env.setdefault("AR_aarch64_linux_android", str(ndk_ar.resolve()))
    return env


def _git_stdout(repo_root: Path, *args: str) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def resolve_default_base(repo_root: Path, requested: str | None = None) -> str:
    if requested:
        return requested
    rc_head, head_sha, _ = _git_stdout(repo_root, "rev-parse", "--verify", "HEAD^{commit}")
    rc_gem, gem_sha, _ = _git_stdout(repo_root, "rev-parse", "--verify", "gemini^{commit}")
    # At the integration tip, review the whole unpublished range, not just its
    # last (often ledger-only) commit. Pin the fork point for both checks.
    if rc_head == 0 and rc_gem == 0 and head_sha == gem_sha:
        for branch in ("master", "main"):
            rc, base, _ = _git_stdout(repo_root, "merge-base", branch, head_sha)
            if rc == 0 and base != head_sha:
                return base
    if rc_head == 0 and rc_gem == 0 and head_sha != gem_sha:
        rc_anc, _, _ = _git_stdout(repo_root, "merge-base", "--is-ancestor", gem_sha, head_sha)
        if rc_anc == 0:
            return "gemini"
    rc_prev, _, _ = _git_stdout(repo_root, "rev-parse", "--verify", "HEAD~1^{commit}")
    if rc_prev == 0:
        return "HEAD~1"
    for cand in ("master", "main"):
        rc_c, _, _ = _git_stdout(repo_root, "rev-parse", "--verify", f"{cand}^{{commit}}")
        if rc_c == 0:
            return cand
    return "HEAD"


def list_net_interfaces() -> list[str]:
    return sorted({name for _, name in socket.if_nameindex()})


def is_loopback_only(ifaces: Sequence[str] | None = None) -> bool:
    names = list(ifaces) if ifaces is not None else list_net_interfaces()
    return set(names) == {"lo"}


def wrap_with_unshare(cmd: Sequence[str]) -> list[str]:
    return [
        "unshare",
        "--user",
        "--map-root-user",
        "--net",
        "bash",
        "-ec",
        'ip link set lo up; exec "$@"',
        "--",
        *cmd,
    ]


def evaluate_rc(rc: int, expected_rc: str) -> bool:
    if expected_rc == "zero":
        return rc == 0
    if expected_rc == "nonzero":
        return rc != 0
    raise ValueError(f"invalid expected_rc: {expected_rc!r} (expected 'zero' or 'nonzero')")


def compute_overall_ok(results: Sequence[StepResult], *, dry_run: bool = False) -> bool:
    if dry_run:
        return all(r.status != "fail" for r in results)
    executed = [r for r in results if r.status != "skip"]
    if not executed:
        return False
    for r in executed:
        if r.status != "pass":
            return False
        if r.rc is None or not evaluate_rc(r.rc, r.expected_rc):
            return False
    return True


def summarize_output(stdout: str, stderr: str, *, max_lines: int = 8, max_chars: int = 800) -> str:
    combined = "\n".join(part for part in (stdout.strip(), stderr.strip()) if part)
    if not combined:
        return "(no output)"
    lines = [ln.rstrip() for ln in combined.splitlines() if ln.strip()]
    tail = "\n".join(lines[-max_lines:])
    if len(tail) > max_chars:
        tail = "..." + tail[-(max_chars - 3):]
    return tail


def layout_failure(stdout: str, stderr: str) -> str:
    """Keep the failing assertion or compiler diagnostic ahead of Cargo's footer."""
    for output in (stdout, stderr):
        lines = output.splitlines()
        for i, line in enumerate(lines):
            if "panicked at " in line or line.startswith(("error[", "error: ")):
                return "\n".join(lines[i:i + 10])[:1000]
    return summarize_output(stdout, stderr)


# ---------------------------------------------------------------------------
# Dynamic Rust Struct Field Parser (comments, strings, #[cfg], multi-line)
# ---------------------------------------------------------------------------

def _skip_rust_string(src: str, i: int) -> int:
    n = len(src)
    # Raw string r"..." / r#"..."# / br#"..."#
    if src[i] == "b" and i + 1 < n and src[i + 1] == "r":
        i += 1
    if src[i] == "r":
        j = i + 1
        hashes = 0
        while j < n and src[j] == "#":
            hashes += 1
            j += 1
        if j < n and src[j] == '"':
            j += 1
            closing = '"' + ("#" * hashes)
            pos = src.find(closing, j)
            return n if pos < 0 else pos + len(closing)
        return i + 1
    # Byte string b"..."
    if src[i] == "b" and i + 1 < n and src[i + 1] == '"':
        i += 1
    # Normal string "..."
    if src[i] == '"':
        j = i + 1
        while j < n:
            if src[j] == "\\":
                j += 2
                continue
            if src[j] == '"':
                return j + 1
            j += 1
        return n
    return i + 1


def _skip_rust_char_or_lifetime(src: str, i: int) -> int:
    n = len(src)
    if i + 2 < n and src[i + 1] == "\\":
        j = i + 2
        while j < n and src[j] != "'":
            j += 1
        return min(j + 1, n)
    if i + 2 < n and src[i + 2] == "'":
        return i + 3
    return i + 1


def _skip_block_comment(src: str, i: int) -> int:
    n = len(src)
    depth = 1
    j = i + 2
    while j < n and depth > 0:
        if src[j:j + 2] == "/*":
            depth += 1
            j += 2
        elif src[j:j + 2] == "*/":
            depth -= 1
            j += 2
        else:
            j += 1
    return j


def find_rust_struct_span(src: str, struct_name: str) -> tuple[int, int, str]:
    """Locate `pub struct <struct_name> { ... }` skipping comments & strings.

    Returns `(body_start, close_brace_end, body_text)` where `close_brace_end`
    points immediately after the closing `}` of the struct definition.
    """
    n = len(src)
    i = 0
    # Scan code outside comments/strings for `struct <struct_name> {`
    decl_re = re.compile(
        rf"\b(?:pub(?:\s*\([^)]*\))?\s+)?struct\s+{re.escape(struct_name)}\b"
    )
    matches: list[tuple[int, int, str]] = []

    while i < n:
        ch = src[i]
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            nl = src.find("\n", i + 2)
            i = n if nl < 0 else nl + 1
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            i = _skip_block_comment(src, i)
            continue
        if ch == '"' or (ch == "r" and i + 1 < n and src[i + 1] in ('"', "#")) or (
            ch == "b" and i + 1 < n and src[i + 1] in ('"', "r")
        ):
            i = _skip_rust_string(src, i)
            continue
        if ch == "'":
            i = _skip_rust_char_or_lifetime(src, i)
            continue

        if ch in ("p", "s"):
            m = decl_re.match(src, i)
            if m:
                j = m.end()
                # Skip whitespace/comments between name and `{` (reject `;` unit structs and `(` tuple structs)
                while j < n:
                    if src[j].isspace():
                        j += 1
                    elif src[j:j + 2] == "//":
                        nl = src.find("\n", j + 2)
                        j = n if nl < 0 else nl + 1
                    elif src[j:j + 2] == "/*":
                        j = _skip_block_comment(src, j)
                    else:
                        break
                if j < n and src[j] == "{":
                    body_start = j + 1
                    k = body_start
                    depth = 1
                    while k < n and depth > 0:
                        c = src[k]
                        if c == "/" and k + 1 < n and src[k + 1] == "/":
                            nl = src.find("\n", k + 2)
                            k = n if nl < 0 else nl + 1
                        elif c == "/" and k + 1 < n and src[k + 1] == "*":
                            k = _skip_block_comment(src, k)
                        elif c == '"' or (c == "r" and k + 1 < n and src[k + 1] in ('"', "#")):
                            k = _skip_rust_string(src, k)
                        elif c == "'":
                            k = _skip_rust_char_or_lifetime(src, k)
                        elif c == "{":
                            depth += 1
                            k += 1
                        elif c == "}":
                            depth -= 1
                            k += 1
                        else:
                            k += 1
                    if depth != 0:
                        raise ValueError(f"unclosed struct body for {struct_name}")
                    matches.append((body_start, k, src[body_start:k - 1]))
                    i = k
                    continue
        i += 1

    if not matches:
        raise ValueError(f"braced struct `{struct_name}` not found")
    if len(matches) > 1:
        raise ValueError(f"multiple braced definitions of `{struct_name}` found ({len(matches)})")
    return matches[0]


def _strip_comments_inline(text: str) -> str:
    out: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i + 2)
            i = n if nl < 0 else nl
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i = _skip_block_comment(text, i)
            out.append(" ")
            continue
        if ch == '"':
            end = _skip_rust_string(text, i)
            out.append(text[i:end])
            i = end
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_first_top_colon(decl: str) -> tuple[str, str] | None:
    depth_angle = 0
    depth_paren = 0
    depth_brack = 0
    depth_brace = 0
    n = len(decl)
    i = 0
    while i < n:
        ch = decl[i]
        if ch == "(":
            depth_paren += 1
        elif ch == ")":
            depth_paren = max(0, depth_paren - 1)
        elif ch == "[":
            depth_brack += 1
        elif ch == "]":
            depth_brack = max(0, depth_brack - 1)
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace = max(0, depth_brace - 1)
        elif ch == "<":
            depth_angle += 1
        elif ch == ">":
            depth_angle = max(0, depth_angle - 1)
        elif ch == ":" and depth_angle == 0 and depth_paren == 0 and depth_brack == 0 and depth_brace == 0:
            if i + 1 < n and decl[i + 1] == ":":
                i += 2
                continue
            return decl[:i], decl[i + 1:]
        i += 1
    return None


def parse_rust_struct_fields(src: str, struct_name: str) -> list[ParsedField]:
    """Dynamically parse all fields (name, type, #[cfg(...)] gates) of a Rust struct."""
    _, _, body = find_rust_struct_span(src, struct_name)
    fields: list[ParsedField] = []
    pending_cfgs: list[str] = []
    buf: list[str] = []

    depth_angle = 0
    depth_paren = 0
    depth_brack = 0
    depth_brace = 0

    n = len(body)
    i = 0

    def flush_field() -> None:
        nonlocal pending_cfgs, buf
        raw = _strip_comments_inline("".join(buf)).strip()
        buf = []
        if not raw:
            return
        split = _split_first_top_colon(raw)
        if split is None:
            pending_cfgs = []
            return
        lhs, rhs = split
        lhs_clean = re.sub(r"^pub(?:\s*\([^)]*\))?\s+", "", lhs.strip()).strip()
        ident = lhs_clean.split()[-1] if lhs_clean else ""
        ty_clean = " ".join(rhs.strip().split())
        if ident and re.fullmatch(r"(?:r#)?[A-Za-z_][A-Za-z0-9_]*", ident):
            fields.append(ParsedField(name=ident, ty=ty_clean, cfgs=tuple(pending_cfgs)))
        pending_cfgs = []

    while i < n:
        ch = body[i]
        # Comments
        if ch == "/" and i + 1 < n and body[i + 1] == "/":
            nl = body.find("\n", i + 2)
            i = n if nl < 0 else nl + 1
            continue
        if ch == "/" and i + 1 < n and body[i + 1] == "*":
            i = _skip_block_comment(body, i)
            continue
        # Attributes at top level before a field declaration
        if (
            ch == "#"
            and i + 1 < n
            and body[i + 1] == "["
            and depth_angle == 0
            and depth_paren == 0
            and depth_brack == 0
            and depth_brace == 0
            and not "".join(buf).strip()
        ):
            j = i + 2
            adepth = 1
            while j < n and adepth > 0:
                c = body[j]
                if c == '"':
                    j = _skip_rust_string(body, j)
                elif c == "[":
                    adepth += 1
                    j += 1
                elif c == "]":
                    adepth -= 1
                    j += 1
                else:
                    j += 1
            attr_text = " ".join(body[i:j].split())
            # Strictly match `#[cfg(...)]` (NOT `#[cfg_attr(...)]`)
            if re.match(r"^#\[\s*cfg\s*\(", attr_text):
                pending_cfgs.append(attr_text)
            i = j
            continue
        # Strings / lifetimes inside types/attrs
        if ch == '"':
            end = _skip_rust_string(body, i)
            buf.append(body[i:end])
            i = end
            continue
        if ch == "'":
            end = _skip_rust_char_or_lifetime(body, i)
            buf.append(body[i:end])
            i = end
            continue
        # Delimiters
        if ch == "(":
            depth_paren += 1
            buf.append(ch)
        elif ch == ")":
            depth_paren = max(0, depth_paren - 1)
            buf.append(ch)
        elif ch == "[":
            depth_brack += 1
            buf.append(ch)
        elif ch == "]":
            depth_brack = max(0, depth_brack - 1)
            buf.append(ch)
        elif ch == "{":
            depth_brace += 1
            buf.append(ch)
        elif ch == "}":
            depth_brace = max(0, depth_brace - 1)
            buf.append(ch)
        elif ch == "<":
            depth_angle += 1
            buf.append(ch)
        elif ch == ">":
            if i > 0 and body[i - 1] == "-":
                buf.append(ch)
            else:
                depth_angle = max(0, depth_angle - 1)
                buf.append(ch)
        elif ch == "," and depth_angle == 0 and depth_paren == 0 and depth_brack == 0 and depth_brace == 0:
            flush_field()
        else:
            buf.append(ch)
        i += 1

    flush_field()
    return fields


def find_parasitic_player_build_fields(struct_name: str, fields: Sequence[ParsedField]) -> list[str]:
    """Return any non-PhantomVar field gated on `player-build`."""
    bad: list[str] = []
    for fld in fields:
        if any("player-build" in cfg for cfg in fld.cfgs):
            if not re.match(r"^(?:godot::prelude::)?PhantomVar\s*<", fld.ty):
                bad.append(f"{struct_name}.{fld.name}: {fld.ty} ({', '.join(fld.cfgs)})")
    return bad


# ---------------------------------------------------------------------------
# Out-of-Repo `git archive` Layout Probe
# ---------------------------------------------------------------------------

def _pick_out_of_repo_parent(repo_root: Path) -> Path:
    repo_resolved = repo_root.resolve()
    candidates: list[Path] = []
    env_parent = os.environ.get("GW2_AUDIT_PARENT")
    if env_parent:
        p = Path(env_parent).expanduser().resolve()
        if p == repo_resolved or p.is_relative_to(repo_resolved):
            raise ValueError(f"GW2_AUDIT_PARENT must be outside the repository: {p}")
        candidates.append(p)
    else:
        candidates.append((Path.home() / ".cache").resolve())
        candidates.append(Path(tempfile.gettempdir()).resolve())

    last_err: Exception | None = None
    for cand in candidates:
        if cand == repo_resolved or cand.is_relative_to(repo_resolved):
            continue
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = tempfile.mkdtemp(prefix="gw2-probe-rw-", dir=cand)
            shutil.rmtree(probe, ignore_errors=True)
            return cand
        except OSError as exc:
            last_err = exc
    raise RuntimeError(f"no writable out-of-repo temp parent available: {last_err}")


def _build_injected_layout_test(struct_name: str, fields: Sequence[ParsedField]) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", struct_name.lower()).strip("_")
    lines = [
        "",
        "#[cfg(test)]",
        "#[test]",
        f"fn __gw2_self_audit_layout_{slug}() {{",
        "    let mut fields: ::std::vec::Vec<(&'static str, usize)> = ::std::vec::Vec::new();",
    ]
    for fld in fields:
        for cfg in fld.cfgs:
            lines.append(f"    {cfg}")
        lines.append(
            f'    fields.push(("{fld.name}", ::core::mem::offset_of!({struct_name}, {fld.name})));'
        )
    fmt_str = (
        f"{LAYOUT_MARKER}"
        + '{{"struct":"'
        + struct_name
        + '","size":{},"align":{},"option_size":{},"field_count":{},"fields":[{}]}}'
    )
    lines.extend([
        f"    let sz = ::core::mem::size_of::<{struct_name}>();",
        f"    let al = ::core::mem::align_of::<{struct_name}>();",
        f"    let opt_sz = ::core::mem::size_of::<::core::option::Option<{struct_name}>>();",
        "    let mut pairs = ::std::vec::Vec::with_capacity(fields.len());",
        "    for (k, v) in &fields {",
        '        pairs.push(::std::format!("[\\\"{}\\\",{}]", k, v));',
        "    }",
        f"    ::std::println!({json.dumps(fmt_str)}, sz, al, opt_sz, fields.len(), pairs.join(\",\"));",
        "}",
        "",
    ])
    return "\n".join(lines)


def inject_layout_probes_into_archive(archive_dir: Path) -> tuple[dict[str, list[ParsedField]], list[str]]:
    """Parse target structs in archive_dir and inject read-only offset_of!/size_of tests."""
    parsed_by_struct: dict[str, list[ParsedField]] = {}
    parasitic_errors: list[str] = []

    by_file: dict[str, list[str]] = {}
    for rel_path, struct_name, _, _, _ in LAYOUT_TARGETS:
        by_file.setdefault(rel_path, []).append(struct_name)

    for rel_path, struct_names in by_file.items():
        path = archive_dir / rel_path
        src = path.read_text(encoding="utf-8")
        # Collect insertions sorted descending by offset so earlier offsets stay valid.
        insertions: list[tuple[int, str]] = []
        for struct_name in struct_names:
            _, close_end, _ = find_rust_struct_span(src, struct_name)
            fields = parse_rust_struct_fields(src, struct_name)
            parsed_by_struct[struct_name] = fields
            parasitic_errors.extend(find_parasitic_player_build_fields(struct_name, fields))
            snippet = _build_injected_layout_test(struct_name, fields)
            insertions.append((close_end, snippet))

        insertions.sort(key=lambda item: item[0], reverse=True)
        for pos, snippet in insertions:
            src = src[:pos] + snippet + src[pos:]
        path.write_text(src, encoding="utf-8")

    return parsed_by_struct, parasitic_errors


# Linux 2.0.60 init/ready and the six broker starts. See §102.1 and §156.
# Keep the binary offsets separate from the no-video projection.
ROOT_VIDEO_OFFSET = 0xC8
ROOT_VIDEO_SIZE = 0x1500
ROOT_OFFSETS = {
    "video_writer": ROOT_VIDEO_OFFSET,
    "broker_address": 0x15E0,
    "crash_report_address": 0x1600,
    "base": 0x1620,
    "screens": 0x1638,
    "backend": 0x1668,
    "level_manager": 0x1670,
    "texture_loader": 0x16A0,
    "player_config": 0x16A8,
    "logger": 0x16B0,
    "requested_server_port": 0x16F8,
    "lan_listen_port": 0x1700,
    "app_mode": 0x1704,
    "previous_game_state": 0x1705,
}


def root_layout_errors(config: str, fields: Sequence[Sequence[Any]], *, video: bool) -> list[str]:
    errors = []
    offsets = dict(fields)
    if len(offsets) != len(fields):
        errors.append(f"{config}: duplicate GraphwarRootNode field")
    for name, original in ROOT_OFFSETS.items():
        if not video and name == "video_writer":
            if name in offsets:
                errors.append(f"{config}: unexpected GraphwarRootNode.video_writer")
            continue
        expected = original
        if not video and original >= ROOT_VIDEO_OFFSET + ROOT_VIDEO_SIZE:
            expected -= ROOT_VIDEO_SIZE
        actual = offsets.get(name)
        if actual != expected:
            seen = f"+0x{actual:x}" if isinstance(actual, int) else "missing"
            errors.append(f"{config}: GraphwarRootNode.{name} {seen}, expected +0x{expected:x}")
    return errors


def parse_layout_marker_lines(output: str) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for raw in output.splitlines():
        idx = raw.find(LAYOUT_MARKER)
        if idx < 0:
            continue
        payload = raw[idx + len(LAYOUT_MARKER):].strip()
        rec = json.loads(payload)
        records[rec["struct"]] = rec
    return records


def format_layout_markdown(layout_data: dict[str, Any]) -> str:
    player = layout_data.get("player_build", {})
    gdext = layout_data.get("gdext_bindings", {})
    lines = [
        "| Struct | Fields (player/gdext) | `player-build` (B / hex) | `gdext-bindings` (B / hex) | Orig 2.0.60 | Key Offsets |",
        "|---|---:|---:|---:|---|---|",
    ]
    for _, name, is_opt, orig_sz, orig_note in LAYOUT_TARGETS:
        p = player.get(name)
        g = gdext.get(name)
        pf = str(p["field_count"]) if p else "—"
        gf = str(g["field_count"]) if g else "—"
        ps = f"{p['size']} (`0x{p['size']:x}`)" if p else "absent"
        gs = f"{g['size']} (`0x{g['size']:x}`)" if g else "absent"
        orig_str = f"{orig_sz} (`0x{orig_sz:x}`)" if orig_sz is not None else "dynamic"
        note = ""
        if name == "GraphwarRootNode" and g:
            fmap = dict(g["fields"])
            vw = fmap.get("video_writer")
            parts = [f"`{key}=+0x{fmap[key]:x}`" for key in ("broker_address", "crash_report_address") if key in fmap]
            if vw is not None:
                parts.append(f"`video_writer=+0x{vw:x}` (orig `+0xc8`)")
            note = ", ".join(parts)
        elif name == "GraphwarVideoWriter" and g:
            fmap = dict(g["fields"])
            parts = [f"`{k}=+0x{fmap[k]:x}`" for k in ("stream", "yuv", "encoder", "summary") if k in fmap]
            note = ", ".join(parts)
        elif name == "GraphwarGameClient" and p:
            note = f"`Option<Self>={p['option_size']} B`, align={p['align']}"
        elif orig_sz is not None and g:
            delta = g["size"] - orig_sz
            note = f"delta `{delta:+d} B`"
        lines.append(f"| `{name}` | {pf} / {gf} | {ps} | {gs} | {orig_str} | {note or orig_note} |")

    root_video = layout_data.get("player_video", {}).get("GraphwarRootNode")
    if root_video:
        lines.extend(["", f"Player build with video codecs: GraphwarRootNode {root_video['size']} B."])

    client_rec = player.get("GraphwarGameClient") or gdext.get("GraphwarGameClient")
    if client_rec:
        lines.append("")
        lines.append(
            f"#### `GraphwarGameClient` Measured Field Offsets "
            f"(`size_of={client_rec['size']} B / 0x{client_rec['size']:x}`, "
            f"`Option={client_rec['option_size']} B`, `fields={client_rec['field_count']}`)"
        )
        lines.append("")
        lines.append("| Field | Offset (dec) | Offset (hex) |")
        lines.append("|---|---:|---:|")
        for fname, off in sorted(client_rec["fields"], key=lambda kv: (kv[1], kv[0])):
            lines.append(f"| `{fname}` | {off} | `+0x{off:04x}` |")
    return "\n".join(lines)


def run_layout_archive_probe(ctx: AuditContext, spec: StepSpec) -> StepResult:
    t0 = time.monotonic()
    archive_dir: Path | None = None
    try:
        parent = _pick_out_of_repo_parent(ctx.repo_root)
        archive_dir = Path(tempfile.mkdtemp(prefix="gw2-self-audit-", dir=parent))
        # Export git archive HEAD without touching working tree
        arch = subprocess.run(
            ["git", "-C", str(ctx.repo_root), "archive", "--format=tar", "HEAD"],
            capture_output=True,
            check=False,
        )
        if arch.returncode != 0:
            err = arch.stderr.decode("utf-8", errors="replace").strip()
            return StepResult(
                name=spec.name,
                group=spec.group,
                cmd="git archive HEAD -> out-of-repo layout probe",
                rc=arch.returncode or 1,
                duration_s=time.monotonic() - t0,
                status="fail",
                summary_tail=f"git archive HEAD failed: {err}",
            )
        with tarfile.open(fileobj=io.BytesIO(arch.stdout), mode="r:") as tf:
            try:
                tf.extractall(archive_dir, filter="data")
            except TypeError:
                tf.extractall(archive_dir)

        parsed_fields, parasitic_errors = inject_layout_probes_into_archive(archive_dir)
        if parasitic_errors:
            return StepResult(
                name=spec.name,
                group=spec.group,
                cmd="git archive HEAD -> out-of-repo layout probe",
                rc=1,
                duration_s=time.monotonic() - t0,
                status="fail",
                summary_tail="parasitic player-build struct fields detected:\n" + "\n".join(parasitic_errors),
                details={"parasitic_errors": parasitic_errors},
            )

        archive_target = (
            archive_dir / "target"
            if ctx.fresh_archive_target
            else parent / "gw2-self-audit-cargo-target"
        )
        env = ctx.cargo_env(target_dir=archive_target)

        configs = (
            (
                "player_build",
                [
                    "cargo", "test", "--frozen", "--release", "-p", "gw2-rebuild", "--lib",
                    "--no-default-features", "--features", "player-build",
                    "__gw2_self_audit_layout_", "--", "--nocapture", "--test-threads=1",
                ],
            ),
            (
                "player_video",
                [
                    "cargo", "test", "--frozen", "--release", "-p", "gw2-rebuild", "--lib",
                    "--no-default-features", "--features", "player-build,video-codecs",
                    "__gw2_self_audit_layout_graphwarrootnode", "--", "--nocapture", "--test-threads=1",
                ],
            ),
            (
                "gdext_bindings",
                [
                    "cargo", "test", "--frozen", "--release", "-p", "gw2-rebuild", "--lib",
                    "--features", "gdext-bindings",
                    "__gw2_self_audit_layout_", "--", "--nocapture", "--test-threads=1",
                ],
            ),
        )
        measured: dict[str, dict[str, dict[str, Any]]] = {}
        for cfg_name, cmd in configs:
            proc = subprocess.run(
                cmd,
                cwd=archive_dir,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if proc.returncode != 0:
                return StepResult(
                    name=spec.name,
                    group=spec.group,
                    cmd=cmd,
                    rc=proc.returncode,
                    duration_s=time.monotonic() - t0,
                    status="fail",
                    summary_tail=f"[{cfg_name}] cargo test failed:\n" + layout_failure(proc.stdout, proc.stderr),
                )
            measured[cfg_name] = parse_layout_marker_lines(proc.stdout)

        player = measured["player_build"]
        gdext = measured["gdext_bindings"]
        errors: list[str] = []

        expected_player = {name for _, name, is_opt, _, _ in LAYOUT_TARGETS if not is_opt}
        expected_gdext = {name for _, name, _, _, _ in LAYOUT_TARGETS}
        missing_player = sorted(expected_player - set(player))
        missing_gdext = sorted(expected_gdext - set(gdext))
        if missing_player:
            errors.append(f"missing player-build measurements: {missing_player}")
        if missing_gdext:
            errors.append(f"missing gdext-bindings measurements: {missing_gdext}")

        for sname in BUILD_INVARIANT_STRUCTS:
            if sname in player and sname in gdext:
                p, g = player[sname], gdext[sname]
                if (p["size"], p["align"], p["option_size"]) != (g["size"], g["align"], g["option_size"]):
                    errors.append(
                        f"{sname} build layout divergence: player=({p['size']}, align={p['align']}, opt={p['option_size']}) "
                        f"!= gdext=({g['size']}, align={g['align']}, opt={g['option_size']})"
                    )

        for sname, expected_sz in EXACT_PARITY_STRUCTS.items():
            rec = gdext.get(sname)
            if rec is not None and rec["size"] != expected_sz:
                errors.append(f"{sname} gdext size {rec['size']} != expected original {expected_sz} (0x{expected_sz:x})")
            if sname != "GraphwarVideoWriter":
                prec = player.get(sname)
                if prec is not None and prec["size"] != expected_sz:
                    errors.append(f"{sname} player-build size {prec['size']} != expected original {expected_sz} (0x{expected_sz:x})")

        if "GraphwarVideoWriter" in gdext:
            vw = gdext["GraphwarVideoWriter"]
            if vw["option_size"] != 0x1500:
                errors.append(f"Option<GraphwarVideoWriter> size {vw['option_size']} != 0x1500 (5376)")

        if "GraphwarRootNode" in player and "GraphwarRootNode" in gdext and "GraphwarVideoWriter" in gdext:
            root_p = player["GraphwarRootNode"]
            root_g = gdext["GraphwarRootNode"]
            vw_opt = gdext["GraphwarVideoWriter"]["option_size"]
            diff = root_g["size"] - root_p["size"]
            if diff != vw_opt:
                errors.append(
                    f"GraphwarRootNode gdext-player delta ({root_g['size']} - {root_p['size']} = {diff}) "
                    f"!= Option<GraphwarVideoWriter> ({vw_opt})"
                )
            if root_g["size"] != 0x1708:
                errors.append(f"GraphwarRootNode gdext size {root_g['size']} != expected original 5896 (0x1708)")
            if root_p["size"] != 0x208:
                errors.append(f"GraphwarRootNode player-build size {root_p['size']} != expected 520 (0x208)")
        for config, records in measured.items():
            root = records.get("GraphwarRootNode")
            if root is None:
                errors.append(f"{config}: missing GraphwarRootNode measurement")
                continue
            if config == "player_video" and root["size"] != 0x1708:
                errors.append(f"{config}: GraphwarRootNode size {root['size']} != 5896")
            errors.extend(root_layout_errors(config, root["fields"], video=config != "player_build"))

        # Also run `non_gdext_controller_layout_truth` and `manager_layout_truth` inside the same
        # out-of-repo `git archive HEAD` directory to verify GraphwarBackend (608 B) and all 9
        # non-GDExt controllers (0 B delta) under both release `player-build` and `gdext-bindings`.
        archive_suite_configs = (
            (
                "archive_player_controllers_and_managers",
                [
                    "cargo", "test", "--frozen", "--release", "-p", "gw2-re",
                    "--no-default-features", "--features", "player-build",
                    "--test", "non_gdext_controller_layout_truth",
                    "--test", "manager_layout_truth",
                ],
            ),
            (
                "archive_gdext_controllers_and_managers",
                [
                    "cargo", "test", "--frozen", "--release", "-p", "gw2-re",
                    "--features", "gdext-bindings",
                    "--test", "non_gdext_controller_layout_truth",
                    "--test", "manager_layout_truth",
                ],
            ),
        )
        archive_suites: dict[str, dict[str, Any]] = {}
        for suite_name, suite_cmd in archive_suite_configs:
            sproc = subprocess.run(
                suite_cmd,
                cwd=archive_dir,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if sproc.returncode:
                report = layout_failure(sproc.stdout, sproc.stderr)
                errors.append(f"[{suite_name}] archive layout test failed (rc={sproc.returncode}): {report}")
            else:
                report = summarize_output(sproc.stdout, sproc.stderr, max_lines=4, max_chars=260)
            archive_suites[suite_name] = {"rc": sproc.returncode, "tail": report}

        layout_payload = {
            "archive_dir": str(archive_dir),
            "kept_archive": ctx.keep_archive,
            "parsed_field_counts": {k: len(v) for k, v in parsed_fields.items()},
            "player_build": player,
            "player_video": measured["player_video"],
            "gdext_bindings": gdext,
            "archive_suites": archive_suites,
            "errors": errors,
        }
        ctx.layout_report = layout_payload

        if errors:
            return StepResult(
                name=spec.name,
                group=spec.group,
                cmd="git archive HEAD -> out-of-repo layout probe",
                rc=1,
                duration_s=time.monotonic() - t0,
                status="fail",
                summary_tail="layout verification failed:\n" + "\n".join(errors),
                details=layout_payload,
            )

        root_p = player["GraphwarRootNode"]
        root_g = gdext["GraphwarRootNode"]
        client_p = player["GraphwarGameClient"]
        vw_off = dict(root_g["fields"]).get("video_writer")
        summary = (
            f"12 structs verified + non_gdext_controller_layout_truth & manager_layout_truth (out-of-repo git archive HEAD): "
            f"Root={root_p['size']} B (player) / {root_g['size']} B (player+video and gdext, video_writer=+0x{vw_off:x}), "
            f"GraphwarGameClient={client_p['size']} B ({client_p['field_count']} fields), "
            f"Backend=608 B, 9/9 non-GDExt controllers + 7/7 drawers exact 0 B delta"
        )
        return StepResult(
            name=spec.name,
            group=spec.group,
            cmd="git archive HEAD -> out-of-repo layout probe",
            rc=0,
            duration_s=time.monotonic() - t0,
            status="pass",
            summary_tail=summary,
            details=layout_payload,
        )
    finally:
        if archive_dir is not None and not ctx.keep_archive:
            shutil.rmtree(archive_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Built-in Hygiene, Tampered Client, and Headless Godot Handlers
# ---------------------------------------------------------------------------

def _scan_rust_comments(src: str) -> list[tuple[int, str]]:
    """Return `(1-based-line, comment_text)` for all `//` and `/* */` comments in Rust code."""
    comments: list[tuple[int, str]] = []
    n = len(src)
    i = 0
    line = 1
    while i < n:
        ch = src[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            nl = src.find("\n", i + 2)
            end = n if nl < 0 else nl
            comments.append((line, src[i:end]))
            i = end
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            end = _skip_block_comment(src, i)
            seg = src[i:end]
            comments.append((line, seg))
            line += seg.count("\n")
            i = end
            continue
        if ch == '"' or (ch == "r" and i + 1 < n and src[i + 1] in ('"', "#")) or (
            ch == "b" and i + 1 < n and src[i + 1] in ('"', "r")
        ):
            end = _skip_rust_string(src, i)
            line += src[i:end].count("\n")
            i = end
            continue
        if ch == "'":
            end = _skip_rust_char_or_lifetime(src, i)
            line += src[i:end].count("\n")
            i = end
            continue
        i += 1
    return comments


def run_git_hygiene(ctx: AuditContext, spec: StepSpec) -> StepResult:
    t0 = time.monotonic()
    errors: list[str] = []

    # 1. git diff --check (commit range + working tree)
    for label, git_args in (
        (f"{ctx.base_ref}..HEAD", ("diff", "--check", f"{ctx.base_ref}..HEAD")),
        ("index", ("diff", "--cached", "--check")),
        ("working-tree", ("diff", "--check")),
    ):
        rc, out, err = _git_stdout(ctx.repo_root, *git_args)
        if rc != 0:
            errors.append(f"git diff --check ({label}) failed (rc={rc}): {(out or err)[:300]}")

    # 2. src/ flat layout: strictly 83 *.rs files (lib.rs + 82 modules), 0 subdirs
    src_dir = ctx.repo_root / "src"
    rs_files = sorted(src_dir.glob("*.rs"))
    subdirs = sorted(p.name for p in src_dir.iterdir() if p.is_dir())
    if len(rs_files) != 83:
        errors.append(f"expected 83 flat src/*.rs files, found {len(rs_files)}")
    if subdirs:
        errors.append(f"forbidden subdirectories under src/: {subdirs}")

    # 3. src/*.rs comment hygiene: 0 CJK, 0 raw 0xXXXX addresses
    cjk_hits: list[str] = []
    hex_hits: list[str] = []
    for path in rs_files:
        text = path.read_text(encoding="utf-8")
        for lineno, comment in _scan_rust_comments(text):
            if CJK_RE.search(comment):
                cjk_hits.append(f"{path.name}:{lineno}")
            if HEX_ADDR_RE.search(comment):
                hex_hits.append(f"{path.name}:{lineno}")
    if cjk_hits:
        errors.append(f"CJK comments in src/*.rs ({len(cjk_hits)}): {cjk_hits[:8]}")
    if hex_hits:
        errors.append(f"raw 0xXXXX address comments in src/*.rs ({len(hex_hits)}): {hex_hits[:8]}")

    # 4. Tracked git index cleanliness (no .agent-work/ or binaries)
    try:
        raw = merge_check.git_bytes(ctx.repo_root, "ls-files", "-z").stdout
        tracked = [os.fsdecode(p) for p in raw.split(b"\0") if p]
        bad_aw = [p for p in tracked if p.startswith(".agent-work/") or "/.agent-work/" in p]
        bad_bin = [p for p in tracked if p.lower().endswith(FORBIDDEN_TRACKED_EXTS)]
        if bad_aw:
            errors.append(f"tracked .agent-work files: {bad_aw[:8]}")
        if bad_bin:
            errors.append(f"tracked forbidden binary files: {bad_bin[:8]}")
    except merge_check.EnvError as exc:
        errors.append(str(exc))

    # Measure the committed blob, even if the worktree copy has since changed.
    oversized: list[str] = []
    try:
        sizes = merge_check.blob_sizes(ctx.repo_root, "HEAD")
        for status, rel, _ in merge_check.changed_files(ctx.repo_root, ctx.base_ref, "HEAD"):
            if status != "A" or merge_check.classify_tier(rel) != merge_check.TIER_CODE:
                continue
            size = sizes.get(rel)
            if size is None:
                errors.append(f"missing blob size for {rel!r}")
            elif size > TIER1_CODE_LIMIT_BYTES:
                oversized.append(f"{rel} ({size} B > {TIER1_CODE_LIMIT_BYTES} B)")
    except merge_check.EnvError as exc:
        errors.append(str(exc))
    if oversized:
        errors.append(f"Tier 1 (>100 KB) newly added code/doc files: {oversized}")

    summary = (
        f"src/*.rs={len(rs_files)}, subdirs={len(subdirs)}, "
        f"cjk_comments={len(cjk_hits)}, hex_comments={len(hex_hits)}, errors={len(errors)}"
    )
    if errors:
        summary = summary + "\n" + "\n".join(errors)
    return StepResult(
        name=spec.name,
        group=spec.group,
        cmd=spec.display_cmd or "builtin:git_hygiene",
        rc=1 if errors else 0,
        duration_s=time.monotonic() - t0,
        status="fail" if errors else "pass",
        summary_tail=summary,
        details={
            "src_rs_count": len(rs_files),
            "src_subdirs": subdirs,
            "cjk_comment_hits": len(cjk_hits),
            "hex_comment_hits": len(hex_hits),
            "errors": errors,
        },
    )


def _run_subprocess_step(
    ctx: AuditContext,
    spec: StepSpec,
    cmd: Sequence[str],
    *,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
) -> StepResult:
    t0 = time.monotonic()
    actual_cmd = list(cmd)
    if spec.needs_loopback:
        ifaces = ctx.net_ifaces_fn() if ctx.net_ifaces_fn is not None else list_net_interfaces()
        if not is_loopback_only(ifaces):
            if ctx.auto_unshare:
                actual_cmd = wrap_with_unshare(actual_cmd)
            else:
                return StepResult(
                    name=spec.name,
                    group=spec.group,
                    cmd=actual_cmd,
                    rc=1,
                    duration_s=time.monotonic() - t0,
                    status="fail",
                    expected_rc=spec.expected_rc,
                    summary_tail=(
                        f"loopback-only network namespace required (found interfaces={ifaces}); "
                        "run inside `unshare --user --map-root-user --net bash -ec 'ip link set lo up; ...'` "
                        "or pass --auto-unshare"
                    ),
                )

    run_env = ctx.cargo_env() if env is None else dict(env)
    for k, v in spec.env_overrides:
        run_env[k] = v

    proc = subprocess.run(
        actual_cmd,
        cwd=cwd or spec.cwd or ctx.repo_root,
        env=run_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    ok = evaluate_rc(proc.returncode, spec.expected_rc)
    combined_out = f"{proc.stdout}\n{proc.stderr}"
    missing_patterns = [
        pat for pat in spec.expected_output_substrings if pat not in combined_out
    ]
    if ok and missing_patterns:
        ok = False
    tail = summarize_output(proc.stdout, proc.stderr)
    if spec.expected_rc == "nonzero":
        if ok:
            verdict = f"EXPECTED NONZERO PASS (rc={proc.returncode})"
        elif proc.returncode == 0:
            verdict = "NEGATIVE CONTROL FAILED: expected rc!=0, got rc=0"
        else:
            verdict = (
                f"NEGATIVE CONTROL WRONG REASON (rc={proc.returncode}): "
                f"missing required output token(s) {missing_patterns}"
            )
        tail = f"{verdict}\n{tail}"
    elif missing_patterns:
        tail = f"MISSING REQUIRED OUTPUT TOKEN(S) {missing_patterns}\n{tail}"
    return StepResult(
        name=spec.name,
        group=spec.group,
        cmd=actual_cmd,
        rc=proc.returncode,
        duration_s=time.monotonic() - t0,
        status="pass" if ok else "fail",
        expected_rc=spec.expected_rc,
        summary_tail=tail,
    )


# ---------------------------------------------------------------------------
# Step Registry & Execution Engine
# ---------------------------------------------------------------------------

def build_step_plan(ctx: AuditContext, selected_groups: Sequence[str]) -> list[StepSpec]:
    group_set = set(selected_groups)
    py, vpy, root = ctx.sys_python, ctx.venv_python, ctx.repo_root
    replay_out = root / ".agent-work" / "self-audit-replays"
    replays_dir = ctx.replays_dir_path()
    player_so, dev_so = ctx.player_so_path(), ctx.dev_so_path()
    plan: list[StepSpec] = []

    def add(name: str, group: str, cmd: tuple[str, ...] | None = None, **kw: Any) -> None:
        plan.append(StepSpec(name=name, group=group, cmd=cmd, **kw))

    if "merge" in group_set:
        add("merge_check", "merge", (
            py, str(root / "re/tools/merge_check.py"), "--base", ctx.base_ref, "--branch", "HEAD", "--no-report",
            *(f"--allow={path}" for path in ctx.merge_allow),
        ))
        add("test_merge_check", "merge", (vpy, str(root / "re/tools/test_merge_check.py"), "-v"))
        add("test_merge_agent", "merge", (vpy, str(root / "re/tools/test_merge_agent.py"), "-v"))
        add("git_hygiene", "merge", handler=run_git_hygiene,
            display_cmd=f"builtin:git_hygiene (base={ctx.base_ref}, 83 src/*.rs, 0 subdirs, 0 CJK/0xXXXX, <100KB)")

    if "dual_end_unit" in group_set:
        add("test_broker_cli_probe", "dual_end_unit", (vpy, str(root / "re/tools/test_broker_cli_probe.py"), "-v"))
        add("test_dual_end_pilot", "dual_end_unit", (vpy, str(root / "re/tools/test_dual_end_pilot.py"), "-v"))
        add("test_dual_end_physics_room", "dual_end_unit", (vpy, str(root / "re/tools/test_dual_end_physics_room.py"), "-v"))
        add("test_dual_end_diffeq_room", "dual_end_unit", (vpy, str(root / "re/tools/test_dual_end_diffeq_room.py"), "-v"))
        add("test_dual_end_replay_truth", "dual_end_unit", (vpy, str(root / "re/tools/test_dual_end_replay_truth.py"), "-v"))
        add("test_dual_end_bot_profile_truth", "dual_end_unit", (vpy, str(root / "re/tools/test_dual_end_bot_profile_truth.py"), "-v"))

    if "ledgers" in group_set:
        ledger_env_items: list[tuple[str, str]] = []
        upstream_dir = ctx.ref_dir / "upstream"
        if upstream_dir.is_dir() and not os.environ.get("COVERAGE_MATRIX_UPSTREAM"):
            ledger_env_items.append(("COVERAGE_MATRIX_UPSTREAM", str(upstream_dir.resolve())))
        android_so = ctx.ref_dir / "steam" / "android-2.0.60" / "libgraphwarrust.so"
        if android_so.is_file() and not os.environ.get("MODULE_DENOM_ANDROID"):
            ledger_env_items.append(("MODULE_DENOM_ANDROID", str(android_so.resolve())))
        ledger_env = tuple(ledger_env_items)
        add("coverage_matrix_check", "ledgers", (vpy, str(root / "re/tools/coverage_matrix.py"), "--check"), env_overrides=ledger_env)
        add("boundary_audit_check", "ledgers", (vpy, str(root / "re/tools/boundary_audit.py"), "--check"), env_overrides=ledger_env)
        add("function_coverage_check", "ledgers", (py, str(root / "re/tools/function_coverage.py"), "--check"))
        add("global_triage_check", "ledgers", (vpy, str(root / "re/tools/global_triage.py"), "--denom-outside", "--check-ledger"))
        add("impl_audit_check", "ledgers", (py, str(root / "re/tools/impl_audit.py"), "--check"))
        add("shared_entries_check", "ledgers", (py, str(root / "re/tools/shared_entries.py"), "--check"))
        add("acceptance_inventory", "ledgers", (py, str(root / "re/tools/acceptance.py"), "--inventory"))
        add("check_status", "ledgers", (py, str(root / "re/tools/check_status.py")))
        add("check_evidence_ledgers", "ledgers", (vpy, str(root / "re/tools/check_evidence_ledgers.py"), "--check"))
        add("test_shared_entries", "ledgers", (py, str(root / "re/tools/test_shared_entries.py"), "-v"))

    if "docs" in group_set:
        add("docsec_06_verification", "docs", (py, str(root / "re/tools/docsec.py"), "check", str(root / "re/docs/06-verification.md")))
        add("docsec_16_client", "docs", (py, str(root / "re/tools/docsec.py"), "check", str(root / "re/docs/16-client.md")))
        add("check_doc_refs", "docs", (py, str(root / "re/tools/check_doc_refs.py")))
        add("guide_debt_recount", "docs", (py, str(root / "re/fixtures/guide_debt_recount.py"), "--check"))
        add("extract_annotations_check", "docs", (py, str(root / "re/tools/extract_annotations.py"), "--check"))

    if "isolation" in group_set:
        iso_cmd = [py, str(root / "re/tools/check_player_build_isolation.py"), "--check", "--target-dir", str(ctx.target_dir)]
        if ctx.rebuilt_so_override is not None:
            iso_cmd.extend(["--player-so", str(player_so)])
        if ctx.dev_so_override is not None:
            iso_cmd.extend(["--dev-so", str(dev_so)])
        add("test_feature_isolation", "isolation", (py, str(root / "re/tools/test_feature_isolation.py"), "-v"))
        add("check_player_build_isolation", "isolation", tuple(iso_cmd))
        add("test_player_build_isolation", "isolation", (py, str(root / "re/tools/test_player_build_isolation.py"), "-v"))

    if "layout_archive" in group_set:
        add(
            "layout_archive_probe",
            "layout_archive",
            handler=run_layout_archive_probe,
            display_cmd="git archive HEAD -> out-of-repo temp dir -> dynamic size_of/offset_of! + non_gdext_controller_layout_truth & manager_layout_truth",
        )

    if "dual_end_live" in group_set:
        self_audit_live.build_dual_end_live_steps(ctx, add)

    if "negatives" in group_set:
        self_audit_live.build_negative_steps(ctx, add)

    manager_args = tuple(arg for suite, _ in PLAYER_MANAGER_CASES for arg in ("--test", suite))
    if "cross_target" in group_set:
        for name, target in (
            ("cross_linux_player_build", "x86_64-unknown-linux-gnu"),
            ("cross_windows_player_build", "x86_64-pc-windows-gnu"),
            ("cross_android_player_build", "aarch64-linux-android"),
        ):
            add(name, "cross_target", ("cargo", "check", "--frozen", "--release", "--target", target,
                "--no-default-features", "--features", "player-build", "-p", "gw2-rebuild", "--lib", "--tests"))
            add(name + "_managers", "cross_target", (
                "cargo", "check", "--frozen", "--release", "--target", target,
                "--no-default-features", "--features", "player-build", "-p", "gw2-re", *manager_args,
            ))
        # Separate Cargo invocations keep player-build out of the probe suites.
        windows_check = (
            "cargo", "check", "--frozen", "--release", "--target", "x86_64-pc-windows-gnu",
            "--no-default-features", "--features",
        )
        add("cross_windows_gw2_re_gdext", "cross_target", (
            *windows_check, "gdext-bindings", "-p", "gw2-re",
            "--test", "function_token_truth", "--test", "replay_function_truth", "--test", "windows_broker_truth",
        ))
        add("cross_windows_gw2_re_player", "cross_target", (
            *windows_check, "player-build", "-p", "gw2-re",
            "--test", "gdext_ui_layout_truth", "--test", "manager_layout_truth", "--test", "gdext_drawers_layout_truth",
        ))

    if "rust" in group_set:
        add("cargo_test_default", "rust", ("cargo", "test", "--offline"))
        add("cargo_test_gdext", "rust", ("cargo", "test", "--offline", "--features", "gdext-bindings"))
        add("cargo_test_release_player_suites", "rust", (
            "cargo", "test", "--release", "--offline", "-p", "gw2-re", "--no-default-features", "--features", "player-build",
            "--test", "gdext_ui_layout_truth", "--test", "gdext_drawers_layout_truth", "--test", "setup_control_ownership_truth",
            "--test", "play_screen_ownership_truth", "--test", "manager_layout_truth", "--test", "non_gdext_controller_layout_truth",
            "--test", "remote_output_truth", "--test", "graphwar_replay_control",
            "--", "--color", "never", "--format", "pretty",
        ), expected_output_substrings=(
            "test remote_prints_preserve_tag_niches_and_optional_reason ... ok",
            "test tick_reply_writes_keep_the_clock_and_release_its_borrow ... ok",
            "test four_mode_buttons ... ok",
            "test entry_scene_and_label ... ok",
            "test update_clears_rows_and_queues_reversed_order ... ok",
            "test play_replay_callback_reloads_and_sends_events ... ok",
            "test process_pops_one_replay_per_frame_on_main_thread ... ok",
        ))
        add("cargo_test_release_player_managers", "rust", (
            "cargo", "test", "--release", "--frozen", "-p", "gw2-re",
            "--no-default-features", "--features", "player-build", *manager_args,
            "--", "--color", "never", "--format", "pretty",
        ), expected_output_substrings=tuple(f"test {case} ... ok" for _, case in PLAYER_MANAGER_CASES))
        add("cargo_test_release_player_lifecycle", "rust", (
            "cargo", "test", "--release", "--offline", "-p", "gw2-rebuild", "--lib",
            "--no-default-features", "--features", "player-build",
            "--", "--color", "never", "live_client_lifecycle_truth", "request_probe::tests",
        ), expected_output_substrings=(
            "test result: ok. 9 passed; 0 failed; 0 ignored",
            "::position_callbacks_follow_the_registered_manager ... ok",
            "::request_receipts_only_count_new_events_on_the_attached_client ... ok",
            "::update_only_does_not_confirm_fire_even_with_a_pending_fire ... ok",
        ))
        add("cargo_test_release_gdext_suites", "rust", (
            "cargo", "test", "--release", "--offline", "-p", "gw2-re", "--features", "gdext-bindings",
            "--test", "gdext_ui_layout_truth", "--test", "gdext_drawers_layout_truth",
            "--test", "manager_layout_truth", "--test", "non_gdext_controller_layout_truth",
        ))

    if "godot" in group_set:
        add("build_godot_debug_artifacts", "godot", ("cargo", "build", "--frozen", "-p", "gw2-rebuild", "--lib", "--features", "gdext-bindings"))
        add("build_serve_match_example", "godot", ("cargo", "build", "--frozen", "-p", "gw2-re", "--example", "serve_match"))
        add("godot_headless_24_and_selftest", "godot", handler=run_godot_suite,
            display_cmd="godot --headless (all 24 client/tools/*_check.gd + selftest)")

    if "replays" in group_set:
        fire_j, batch_j, conv_j = replay_out / "fire.jsonl", replay_out / "batch.jsonl", replay_out / "batch_conv.jsonl"
        add("replay_axis_fire", "replays", ("cargo", "run", "--release", "--offline", "-q", "-p", "gw2-re", "--example", "replay_attrib", "--", "--dir", str(replays_dir), "--drive", "fire", "--policy", "default", "--json", str(fire_j)))
        add("replay_baseline_fire", "replays", (py, str(root / "re/tools/bit_exact_attrib.py"), "--json", str(fire_j), "--check-baseline", "--axis", "fire", "--snapshot", str(replays_dir)))
        add("replay_axis_batch", "replays", ("cargo", "run", "--release", "--offline", "-q", "-p", "gw2-re", "--example", "replay_attrib", "--", "--dir", str(replays_dir), "--drive", "batch", "--policy", "default", "--json", str(batch_j)))
        add("replay_baseline_batch", "replays", (py, str(root / "re/tools/bit_exact_attrib.py"), "--json", str(batch_j), "--check-baseline", "--axis", "batch", "--snapshot", str(replays_dir)))
        add("replay_axis_batch_conv", "replays", ("cargo", "run", "--release", "--offline", "-q", "-p", "gw2-re", "--example", "batch_conv", "--", "--dir", str(replays_dir), "--policy", "strict", "--drive", "batch", "--json", str(conv_j)))
        add("replay_baseline_batch_conv", "replays", (py, str(root / "re/tools/bit_exact_attrib.py"), "--json", str(conv_j), "--check-baseline", "--axis", "batch_conv", "--snapshot", str(replays_dir)))
        add("replay_removal_check", "replays", (py, str(root / "re/tools/removal_replays.py"), "--snapshot", str(replays_dir), "--json", str(fire_j), str(batch_j), str(conv_j), "--check"))

    return plan


def execute_step(ctx: AuditContext, spec: StepSpec) -> StepResult:
    if ctx.dry_run:
        shown: list[str] | str
        if spec.cmd is not None:
            shown = wrap_with_unshare(spec.cmd) if (spec.needs_loopback and ctx.auto_unshare) else list(spec.cmd)
        else:
            shown = spec.display_cmd or f"handler:{spec.name}"
        note = "dry-run planned"
        if spec.needs_loopback and not ctx.auto_unshare:
            note += " [requires loopback net=={'lo'}]"
        if spec.expected_rc == "nonzero":
            note += " [expected_rc=nonzero]"
        return StepResult(
            name=spec.name,
            group=spec.group,
            cmd=shown,
            rc=None,
            duration_s=0.0,
            status="skip",
            expected_rc=spec.expected_rc,
            summary_tail=note,
        )

    if spec.group == "replays":
        (ctx.repo_root / ".agent-work" / "self-audit-replays").mkdir(parents=True, exist_ok=True)

    t0 = time.monotonic()
    try:
        if spec.handler is not None:
            res = spec.handler(ctx, spec)
            # Enforce non-swallowing consistency on handler return
            if res.status == "pass" and (res.rc is None or not evaluate_rc(res.rc, spec.expected_rc)):
                res.status = "fail"
                res.summary_tail = f"INVARIANT VIOLATION: handler marked pass with rc={res.rc}, expected={spec.expected_rc}\n{res.summary_tail}"
            return res
        if spec.cmd is None:
            raise ValueError(f"step {spec.name!r} has neither cmd nor handler")
        return _run_subprocess_step(ctx, spec, spec.cmd)
    except Exception as exc:  # noqa: BLE001 — never swallow; always fail step
        return StepResult(
            name=spec.name,
            group=spec.group,
            cmd=list(spec.cmd) if spec.cmd is not None else (spec.display_cmd or spec.name),
            rc=1,
            duration_s=time.monotonic() - t0,
            status="fail",
            expected_rc=spec.expected_rc,
            summary_tail=f"UNHANDLED EXCEPTION: {type(exc).__name__}: {exc}",
        )


def _headline(summary_tail: str, *, expected_rc: str = "zero", max_chars: int = 120) -> str:
    lines = [ln.strip() for ln in summary_tail.splitlines() if ln.strip()]
    if not lines:
        return ""
    # For negative controls or multi-line error headers, line 0 carries the verdict;
    # for normal subprocess output tails, the final line carries the verdict.
    chosen = lines[0] if (expected_rc == "nonzero" or lines[0].startswith(("UNHANDLED", "INVARIANT", "loopback-only", "12 structs verified", "src/*.rs=", "headless ", "parasitic ", "layout verification", "LIVE JSON", "MISSING REQUIRED", "INVALID JSON"))) else lines[-1]
    return chosen if len(chosen) <= max_chars else chosen[: max_chars - 3] + "..."


def run_audit_steps(
    ctx: AuditContext,
    steps: Sequence[StepSpec],
    *,
    mode_label: str,
    selected_groups: Sequence[str],
    quiet: bool = False,
) -> dict[str, Any]:
    t0 = time.monotonic()
    results: list[StepResult] = []
    for idx, spec in enumerate(steps, 1):
        if not quiet:
            tag = "[dry-run]" if ctx.dry_run else f"[{idx}/{len(steps)}]"
            print(f"{tag} {spec.group} :: {spec.name} ...", flush=True)
        res = execute_step(ctx, spec)
        results.append(res)
        if not quiet:
            rc_str = "-" if res.rc is None else str(res.rc)
            hl = _headline(res.summary_tail, expected_rc=res.expected_rc, max_chars=140)
            print(
                f"    -> {res.status.upper():4s} rc={rc_str:>3s} ({res.duration_s:5.2f}s) {hl}",
                flush=True,
            )

    overall_ok = compute_overall_ok(results, dry_run=ctx.dry_run)
    _, head_sha, _ = _git_stdout(ctx.repo_root, "rev-parse", "HEAD")
    total_s = round(time.monotonic() - t0, 3)

    counts = {
        "total": len(results),
        "pass": sum(1 for r in results if r.status == "pass"),
        "fail": sum(1 for r in results if r.status == "fail"),
        "skip": sum(1 for r in results if r.status == "skip"),
    }
    report: dict[str, Any] = {
        "schema_version": 1,
        "mode": mode_label,
        "dry_run": ctx.dry_run,
        "selected_groups": list(selected_groups),
        "head_sha": head_sha,
        "base_ref": ctx.base_ref,
        "target_dir": str(ctx.target_dir),
        "overall_ok": overall_ok,
        "duration_s": total_s,
        "counts": counts,
        "steps": [r.to_dict() for r in results],
    }
    if ctx.layout_report is not None:
        report["layout_measurements"] = ctx.layout_report
    return report


# ---------------------------------------------------------------------------
# Report Formatters (Markdown & Console)
# ---------------------------------------------------------------------------

def render_markdown_report(report: dict[str, Any]) -> str:
    verdict = "DRY-RUN" if report["dry_run"] else ("PASS" if report["overall_ok"] else "FAIL")
    c = report["counts"]
    lines = [
        f"# Self-Audit Report ({verdict})",
        "",
        f"- **Mode**: `{report['mode']}` | **Groups**: `{','.join(report['selected_groups'])}`",
        f"- **HEAD**: `{report.get('head_sha') or 'unknown'}` | **Base**: `{report.get('base_ref')}`",
        f"- **Summary**: `{c['pass']}` pass, `{c['fail']}` fail, `{c['skip']}` skip / `{c['total']}` total (`{report['duration_s']:.2f}s`)",
        f"- **overall_ok**: `{report['overall_ok']}`",
        "",
        "| # | Group | Step | Expected | Status | RC | Duration (s) | Summary |",
        "|---:|---|---|---|---|---:|---:|---|",
    ]
    for idx, step in enumerate(report["steps"], 1):
        rc_str = "—" if step["rc"] is None else str(step["rc"])
        tail = _headline(step["summary_tail"], expected_rc=step.get("expected_rc", "zero"), max_chars=110).replace("|", "\\|")
        lines.append(
            f"| {idx} | `{step['group']}` | `{step['name']}` | `{step['expected_rc']}` "
            f"| **{step['status'].upper()}** | `{rc_str}` | {step['duration_s']:.2f} | {tail} |"
        )

    failed = [s for s in report["steps"] if s["status"] == "fail"]
    if failed:
        lines.extend(["", "## Failures", ""])
        for s in failed:
            lines.append(f"### `{s['group']} :: {s['name']}` (rc={s['rc']}, expected={s['expected_rc']})")
            lines.append("```text")
            lines.append(s["summary_tail"])
            lines.append("```")
            lines.append("")

    if "layout_measurements" in report:
        lines.extend(["", "## Out-of-Repo `git archive HEAD` Layout Measurements", ""])
        lines.append(format_layout_markdown(report["layout_measurements"]))
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def parse_only_groups(raw_items: Sequence[str] | None) -> list[str]:
    if not raw_items:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        for part in item.split(","):
            name = part.strip()
            if not name:
                continue
            if name not in ALL_GROUPS:
                raise ValueError(f"unknown group {name!r}; valid groups: {', '.join(ALL_GROUPS)}")
            if name not in seen:
                seen.add(name)
                out.append(name)
    return out


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("quick", "full"),
        default=None,
        help="Preset audit mode (default: quick unless --only is specified)",
    )
    parser.add_argument(
        "--only",
        action="append",
        default=None,
        help=f"Run only specific comma-separated group(s): {', '.join(ALL_GROUPS)}",
    )
    parser.add_argument(
        "--base",
        default=None,
        help="Git base for merge and hygiene checks (gemini tip uses its fork point with master/main)",
    )
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="PATH",
        help="Forward a reviewed protected path to merge_check.py (repeatable, no default grants)",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Write full structured JSON audit report to PATH",
    )
    parser.add_argument(
        "--md-out",
        type=Path,
        default=None,
        help="Write Markdown summary report (including layout table) to PATH",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned steps and commands without executing them",
    )
    parser.add_argument(
        "--auto-unshare",
        action="store_true",
        help="Wrap loopback-required live/negative steps via `unshare --user --map-root-user --net` when not already in a loopback namespace",
    )
    parser.add_argument(
        "--keep-archive",
        action="store_true",
        help="Keep the temporary out-of-repo `git archive HEAD` directory after layout_archive finishes",
    )
    parser.add_argument(
        "--fresh-archive-target",
        action="store_true",
        help="Use a cold CARGO_TARGET_DIR inside each archive temp directory instead of reusing the out-of-repo cache",
    )
    parser.add_argument(
        "--target-dir",
        type=Path,
        default=None,
        help="Isolated CARGO_TARGET_DIR (default: $CARGO_TARGET_DIR or .agent-work/target)",
    )
    parser.add_argument(
        "--rebuilt-so",
        type=Path,
        default=None,
        help="Optional pre-built release player-build libgw2_rebuild.so override",
    )
    parser.add_argument(
        "--dev-so",
        type=Path,
        default=None,
        help="Optional pre-built debug gdext-bindings libgw2_rebuild.so override",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.mode is not None and args.only is not None:
        parser.error("--mode cannot be combined with --only")

    if args.only is not None:
        try:
            selected_groups = parse_only_groups(args.only)
        except ValueError as exc:
            parser.error(str(exc))
        if not selected_groups:
            parser.error("--only requires at least one group name")
        mode_label = f"only:{','.join(selected_groups)}"
    else:
        mode = args.mode or "quick"
        selected_groups = list(QUICK_GROUPS if mode == "quick" else FULL_GROUPS)
        mode_label = mode

    ref_dir = resolve_reference_dir(REPO_ROOT)
    target_dir = (
        args.target_dir.resolve()
        if args.target_dir is not None
        else Path(os.environ.get("CARGO_TARGET_DIR") or (REPO_ROOT / ".agent-work" / "target")).resolve()
    )
    base_ref = resolve_default_base(REPO_ROOT, args.base)

    ctx = AuditContext(
        repo_root=REPO_ROOT,
        ref_dir=ref_dir,
        venv_python=resolve_venv_python(ref_dir),
        sys_python=sys.executable,
        target_dir=target_dir,
        base_ref=base_ref,
        merge_allow=tuple(args.allow),
        auto_unshare=args.auto_unshare,
        keep_archive=args.keep_archive,
        fresh_archive_target=args.fresh_archive_target,
        rebuilt_so_override=args.rebuilt_so,
        dev_so_override=args.dev_so,
        dry_run=args.dry_run,
    )

    steps = build_step_plan(ctx, selected_groups)
    report = run_audit_steps(ctx, steps, mode_label=mode_label, selected_groups=selected_groups)
    md_text = render_markdown_report(report)

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.md_out is not None:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(md_text, encoding="utf-8")

    print("\n" + md_text, end="", flush=True)
    return 0 if report["overall_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
