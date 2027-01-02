#!/usr/bin/env python3
"""Loopback-isolated, non-swallowing paired stress & forensic capture harness.

Covers open conflicts C-28, C-29, C-30, C-31, C-32, C-34, C-35, and C-42 by
directly executing the existing scene/oracle tools across repeated live trials
on both original Linux 2.0.60 and rebuilt (debug gdext-bindings + release
player-build) libraries, preserving every trial's full outcome and failure
forensics without swallowing any failure.

Usage:
  # Fast deterministic contract & negative-control self-check (-O -B safe):
  python3 -O -B re/tools/c28_c42_stress_forensics.py --check-contract --negative

  # Validate an existing forensic JSON report against non-swallowing invariants:
  python3 -O -B re/tools/c28_c42_stress_forensics.py --check-report <report.json>

  # Live loopback-isolated stress campaign:
  .reference/venv/bin/python -B re/tools/c28_c42_stress_forensics.py --run \
      --debug-client <staged-debug-client> \
      --player-client <staged-player-client> \
      --server <serve_match-bin> \
      --out-json <report.json> --out-md <report.md>
"""
from __future__ import annotations

import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Iterator

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from ref_paths import resolve_reference_dir  # noqa: E402

REPO_ROOT = HERE.parent.parent
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
POLYGON_ERROR = "Invalid polygon data, triangulation failed"
REQUIRED_UI_SOUNDS = frozenset({"pop.mp3", "explosion.mp3", "humm", "spark.mp3", "unpop.mp3"})

BOT_CASE_RE = re.compile(
    r"^(\d+)\s+(.+?)\s+hit\s+(\[[^\]]*\])\s+next soldier\s+(\d+)\s+"
    r"reference accept ids\s+(\[[^\]]*\])\s+"
    r"reference allocation digest\s+([0-9a-f]{64})\s+"
    r"deaths in replay\s+(.*)$"
)
BOT_POPUP_RE = re.compile(
    r"^(original|rebuilt)\s+setup and popup exit replay sizes \(events\)\s+(\[\[.*\]\])$"
)
BOT_MATCHED_RE = re.compile(
    r"^(\d+)\s+paired search(?:es)? matched for (server notifications(?: and allocation order)?)$"
)
BOT_DIFF_RE = re.compile(
    r"observations differ from the reference on row (\d+) at offset (\d+):\s*"
    r"expected (.*?), observed (.*)$"
)
BOT_PAIR_DIFF_RE = re.compile(
    r"case (\d+):\s*(accept ids \[.*?\],\s*first allocation difference .*?,\s*)?"
    r"original (\{.*\}), rebuilt (\{.*\})"
)

PAIRED_TURN_MATCHED_RE = re.compile(
    r"^(\d+)\s+rooms matched,\s+(\d+)\s+normalized notifications per build$"
)
PAIRED_TURN_ROW_RE = re.compile(r"^(\d+)\s+(original|rebuilt)\s+(\[.*\])$")

HASHMAP_ROW_RE = re.compile(
    r"^(\S+)\s+servers=\[(.*?)\]\s+searches=\[(.*?)\]\s+"
    r"main_biz=(\d+)/(\d+)\s+non_rx=(\d+)\s+gdext=(\d+)/(\d+)\s+dev_diag=(\d+)$"
)
HASHMAP_MATCHED_RE = re.compile(
    r"^(\d+)\s+scenarios matched\s+(\S+)\s+with 0 conservation gaps and 0 server/search/business diffs$"
)

AUDIO_CALLBACK_RE = re.compile(
    r"^(flat|slope)\s+(original|rebuilt)\s+(\d+)\s+direct weak callbacks matched to root frames$"
)
AUDIO_STEREO_RE = re.compile(
    r"^(flat|slope)\s+(original|rebuilt)\s+.*?\s+(\d+)\s+stereo frames$"
)
AUDIO_PCM_RE = re.compile(
    r"^(flat|slope)\s+(\d+)\s+common stereo frames matched bit for bit$"
)
AUDIO_NEG_RE = re.compile(r"^rejected 5 frame deletions and 6 shifted callbacks$")
AUDIO_EXIT_RE = re.compile(
    r"^(original|rebuilt)\s+5 snapshots, same generator after 221 frames in lobby, "
    r"released on replay start \((UI only|2 queued without a client)\)$"
)

REPLAY_LIFE_RE = re.compile(
    r"^LifeInfo (absent|late|dead): layer creation order and both visibility checkpoints matched$"
)
REPLAY_CASE_RE = re.compile(r"^(\d+)\s+(\d+)\s+replay UI samples matched$")
REPLAY_TEARDOWN_RE = re.compile(
    r"^1782640520: all five streams released in (\d+) runs per client$"
)

SELFTEST_GROUP_RE = re.compile(
    r"^@@SELFTEST_GROUP\s+(\S+)\s+checks=(\d+)\s+fails=(\d+)\s+skips=(\d+)\s+total=(\d+)$"
)
SELFTEST_COV_RE = re.compile(
    r"^@@SELFTEST_COVERAGE\s+groups=(\d+)\s+checks=(\d+)\s+expected=(\d+)\s+"
    r"missing=(\d+)\(claimed (\d+) / degraded (\d+) / silent (\d+)\)$"
)
SELFTEST_SUMMARY_RE = re.compile(r"^SELFTEST\s+(\d+)\s+passed,\s+(\d+)\s+failed$")
SELFTEST_DONE_RE = re.compile(r"^@@SELFTEST_DONE\s+code=(-?\d+)$")
PRIVATE_FILES_RE = re.compile(r"^Private files\s+(.+)$")

SIGNAL_RE = re.compile(
    r"(?:SIGSEGV|SIGABRT|SIGBUS|SIGILL|SIGFPE|signal\s+\d+|terminated by signal\s+-?\d+|"
    r"returncode\s*=\s*-\d+|0x[0-9a-fA-F]{4,16})"
)

CAMPAIGN_ORDER = (
    "c28_bot_opening_wire",
    "c28_bot_opening_debug",
    "c29_paired_turn_wire",
    "c30_c31_c42_hashmap_debug",
    "c30_c31_c42_hashmap_player",
    "c32_audio_frame_debug",
    "c32_audio_frame_player_ui",
    "c34_audio_exit_debug",
    "c34_replay_life_player",
    "c35_selftest_uninstrumented",
    "c35_selftest_polygons_watch",
)


def _is_strict_int(value: Any) -> bool:
    return type(value) is int


def _is_nonneg_int(value: Any) -> bool:
    return type(value) is int and value >= 0


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def current_ifaces() -> list[str]:
    return sorted(name for _, name in socket.if_nameindex())


def validate_loopback_ifaces(ifaces: list[str]) -> None:
    unique = set(ifaces)
    if unique != {"lo"}:
        raise RuntimeError(
            f"Refusing live execution outside loopback-only namespace: interfaces={sorted(unique)}"
        )


def probe_unshare_available() -> bool:
    try:
        proc = subprocess.run(
            ["unshare", "--user", "--map-root-user", "--net", "true"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        return proc.returncode == 0
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return False


def resolve_isolation_mode(requested: str, *, ifaces: list[str] | None = None, unshare_ok: bool | None = None) -> str:
    if requested not in ("auto", "unshare", "verify-lo"):
        raise ValueError(f"Unsupported isolation mode: {requested!r}")
    has_unshare = probe_unshare_available() if unshare_ok is None else unshare_ok
    if requested == "unshare":
        if not has_unshare:
            raise RuntimeError("Requested --isolation unshare, but `unshare --user --map-root-user --net` is unavailable")
        return "unshare-net"
    if requested == "auto" and has_unshare:
        return "unshare-net"
    active = current_ifaces() if ifaces is None else ifaces
    validate_loopback_ifaces(active)
    return "pre-isolated-loopback-only"


def wrap_isolated_command(cmd: list[str], isolation_mode: str) -> list[str]:
    if isolation_mode == "unshare-net":
        return [
            "unshare",
            "--user",
            "--map-root-user",
            "--net",
            "--",
            "sh",
            "-c",
            'ip link set lo up 2>/dev/null || true; exec "$@"',
            "gw2-lo-wrap",
            *cmd,
        ]
    if isolation_mode == "pre-isolated-loopback-only":
        return list(cmd)
    raise ValueError(f"Unknown isolation_mode: {isolation_mode!r}")


def build_isolated_env(home_dir: Path, base_env: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base_env is None else base_env)
    env["HOME"] = str(home_dir)
    env["GODOT_SILENCE_ROOT_WARNING"] = "1"
    env["GW2_BROKER_ADDR"] = "off"
    env.pop("GW2_CRASH_REPORTS", None)
    for key in ("DATA", "CONFIG", "CACHE", "STATE"):
        subdir = home_dir / key.lower()
        subdir.mkdir(parents=True, exist_ok=True)
        env[f"XDG_{key}_HOME"] = str(subdir)
    return env


@contextmanager
def temporary_reference_link(repo_root: Path, ref_dir: Path) -> Iterator[bool]:
    """Ensure legacy tools resolving `<repo>/.reference` work cleanly in git worktrees."""
    local_ref = repo_root / ".reference"
    if local_ref.exists() or local_ref.is_symlink():
        yield False
        return
    if not ref_dir.exists():
        raise FileNotFoundError(f"Resolved reference directory does not exist: {ref_dir}")
    os.symlink(ref_dir.resolve(), local_ref)
    try:
        yield True
    finally:
        if local_ref.is_symlink():
            local_ref.unlink()


def extract_polygon_contexts(raw_output: str) -> list[dict[str, Any]]:
    clean = strip_ansi(raw_output)
    lines = clean.splitlines()
    group_ends: list[tuple[int, str]] = []
    for idx, line in enumerate(lines, 1):
        match = SELFTEST_GROUP_RE.match(line)
        if match:
            group_ends.append((idx, match.group(1)))
    contexts: list[dict[str, Any]] = []
    for idx, line in enumerate(lines, 1):
        if POLYGON_ERROR not in line:
            continue
        prev_group = next((name for ln, name in reversed(group_ends) if ln < idx), None)
        next_group = next((name for ln, name in group_ends if ln > idx), None)
        contexts.append(
            {
                "line": idx,
                "previous_group_end": prev_group,
                "next_group_end": next_group,
                "text": line[:240],
            }
        )
    return contexts


def _check_common_process_health(
    rc: int,
    timed_out: bool,
    clean_output: str,
    *,
    allow_error_keyword: bool = False,
) -> list[str]:
    reasons: list[str] = []
    if timed_out:
        reasons.append("process timed out")
    if not _is_strict_int(rc) or rc != 0:
        reasons.append(f"non-zero exit code rc={rc}")
    if "panicked at" in clean_output:
        reasons.append("Rust panic detected in output")
    if not allow_error_keyword and re.search(r"^(?:ERROR:|SCRIPT ERROR:)", clean_output, re.M):
        reasons.append("Godot ERROR/SCRIPT ERROR detected in output")
    return reasons


def parse_bot_opening_result(
    output: str,
    *,
    rc: int,
    timed_out: bool,
    wire_only: bool,
    expected_cases: int = 4,
    expected_accept_ids: list[int] | None = None,
    expected_digests: dict[int, str] | None = None,
) -> tuple[bool, list[str], dict[str, Any]]:
    clean = strip_ansi(output)
    reasons = _check_common_process_health(rc, timed_out, clean)
    cases: list[dict[str, Any]] = []
    popup_sizes: dict[str, Any] = {}
    matched_count: int | None = None
    matched_scope: str | None = None
    first_divergence: dict[str, Any] | None = None

    for line in clean.splitlines():
        m_case = BOT_CASE_RE.match(line.strip())
        if m_case:
            case_id = int(m_case.group(1))
            accept_ids = json.loads(m_case.group(5))
            cases.append(
                {
                    "case": case_id,
                    "function": m_case.group(2),
                    "hits": json.loads(m_case.group(3)),
                    "next_soldier": int(m_case.group(4)),
                    "reference_accept_ids": accept_ids,
                    "reference_allocation_digest": m_case.group(6),
                    "replay_deaths": m_case.group(7),
                }
            )
            continue
        m_pop = BOT_POPUP_RE.match(line.strip())
        if m_pop:
            popup_sizes[m_pop.group(1)] = json.loads(m_pop.group(2))
            continue
        m_match = BOT_MATCHED_RE.match(line.strip())
        if m_match:
            matched_count = int(m_match.group(1))
            matched_scope = m_match.group(2)
            continue
        if first_divergence is None:
            m_diff = BOT_DIFF_RE.search(line)
            if m_diff:
                first_divergence = {
                    "kind": "reference_fixture_diff",
                    "row": int(m_diff.group(1)),
                    "offset": int(m_diff.group(2)),
                    "expected_window": m_diff.group(3),
                    "observed_window": m_diff.group(4),
                }
            else:
                m_pair = BOT_PAIR_DIFF_RE.search(line)
                if m_pair:
                    first_divergence = {
                        "kind": "pair_mismatch",
                        "case": int(m_pair.group(1)),
                        "detail": (m_pair.group(2) or "").strip(),
                        "original": m_pair.group(3)[:300],
                        "rebuilt": m_pair.group(4)[:300],
                    }

    if len(cases) != expected_cases:
        reasons.append(f"expected {expected_cases} bot_opening cases, observed {len(cases)}")
    if expected_cases >= 4 and set(popup_sizes) != {"original", "rebuilt"}:
        reasons.append(f"missing setup/popup exit replay sizes: observed={sorted(popup_sizes)}")
    expected_scope = "server notifications" if wire_only else "server notifications and allocation order"
    if matched_count != expected_cases or matched_scope != expected_scope:
        reasons.append(
            f"missing or wrong matched summary: count={matched_count}, scope={matched_scope!r}, "
            f"expected=({expected_cases}, {expected_scope!r})"
        )
    if expected_accept_ids is not None:
        for row in cases:
            if row["reference_accept_ids"] != expected_accept_ids:
                reasons.append(
                    f"case {row['case']} accept_ids {row['reference_accept_ids']} != expected {expected_accept_ids}"
                )
    if expected_digests is not None:
        for row in cases:
            exp = expected_digests.get(row["case"])
            if exp is not None and row["reference_allocation_digest"] != exp:
                reasons.append(
                    f"case {row['case']} allocation digest mismatch: {row['reference_allocation_digest']} != {exp}"
                )
    if first_divergence is not None:
        reasons.append(f"first divergence captured ({first_divergence['kind']})")

    parsed = {
        "cases": cases,
        "popup_replay_sizes": popup_sizes,
        "matched_count": matched_count,
        "matched_scope": matched_scope,
        "first_divergence": first_divergence,
    }
    return len(reasons) == 0, reasons, parsed


def parse_paired_turn_result(
    output: str,
    *,
    rc: int,
    timed_out: bool,
    expected_cases: int = 2,
) -> tuple[bool, list[str], dict[str, Any]]:
    clean = strip_ansi(output)
    reasons = _check_common_process_health(rc, timed_out, clean)
    clock_rows: list[dict[str, Any]] = []
    diagnoses: list[dict[str, Any]] = []
    matched_rooms: int | None = None
    normalized_notifications: int | None = None

    for line in clean.splitlines():
        s = line.strip()
        m_row = PAIRED_TURN_ROW_RE.match(s)
        if m_row:
            clock_rows.append(
                {"case": int(m_row.group(1)), "target": m_row.group(2), "clocks": m_row.group(3)}
            )
            continue
        m_match = PAIRED_TURN_MATCHED_RE.match(s)
        if m_match:
            matched_rooms = int(m_match.group(1))
            normalized_notifications = int(m_match.group(2))
            continue
        if s.startswith("{") and s.endswith("}"):
            try:
                obj = json.loads(s)
                if isinstance(obj, dict) and "case" in obj and (
                    "room" in obj or "allocations" in obj or "digests" in obj
                ):
                    diagnoses.append(obj)
            except json.JSONDecodeError:
                pass

    expected_rooms = expected_cases * 2
    if len(clock_rows) != expected_cases * 2:
        reasons.append(f"expected {expected_cases * 2} paired_turn clock rows, observed {len(clock_rows)}")
    if matched_rooms != expected_rooms or not normalized_notifications:
        reasons.append(
            f"missing or incomplete paired_turn summary: rooms={matched_rooms}, notifications={normalized_notifications}"
        )
    if diagnoses:
        reasons.append(f"paired_turn emitted {len(diagnoses)} mismatch diagnosis object(s)")

    parsed = {
        "clock_rows": clock_rows,
        "matched_rooms": matched_rooms,
        "normalized_notifications": normalized_notifications,
        "diagnoses": diagnoses,
    }
    return len(reasons) == 0, reasons, parsed


def parse_hashmap_order_result(
    output: str,
    *,
    rc: int,
    timed_out: bool,
    expected_scenarios: list[str],
    strict_main: bool = False,
) -> tuple[bool, list[str], dict[str, Any]]:
    clean = strip_ansi(output)
    reasons = _check_common_process_health(rc, timed_out, clean)
    scenarios: dict[str, dict[str, Any]] = {}
    matched_count: int | None = None
    matched_truth: str | None = None
    handoff_notes: list[str] = []
    signal_hits: list[str] = []
    tail_lines: list[str] = []

    for line in clean.splitlines():
        s = line.strip()
        m_row = HASHMAP_ROW_RE.match(s)
        if m_row:
            name = m_row.group(1)
            scenarios[name] = {
                "servers": m_row.group(2),
                "searches": m_row.group(3),
                "main_orig_biz": int(m_row.group(4)),
                "main_reb_biz": int(m_row.group(5)),
                "main_non_regex_biz": int(m_row.group(6)),
                "gdext_orig": int(m_row.group(7)),
                "gdext_reb": int(m_row.group(8)),
                "dev_diag": int(m_row.group(9)),
            }
            continue
        m_match = HASHMAP_MATCHED_RE.match(s)
        if m_match:
            matched_count = int(m_match.group(1))
            matched_truth = m_match.group(2)
            continue
        if "echo " in s or "no application read" in s:
            handoff_notes.append(s[:240])
        if any(
            tok in s
            for tok in (
                "TraceFailure",
                "mismatch",
                "conservation gap",
                "GroupInfo",
                "DfaCache",
                "ShotCalculator",
                "ConnectionRemoved",
                "phase=",
                "last_phase",
                "p1_tail",
            )
        ):
            tail_lines.append(s[:240])
        if SIGNAL_RE.search(s) and ("signal" in s.lower() or "sig" in s.lower() or "fault" in s.lower() or "offset" in s.lower()):
            signal_hits.append(s[:240])

    missing = [name for name in expected_scenarios if name not in scenarios]
    if missing:
        reasons.append(f"missing scenario summary row(s): {missing}")
    if strict_main:
        for name, row in scenarios.items():
            if row["dev_diag"] != 0:
                reasons.append(f"strict_main violation in {name}: dev_diag={row['dev_diag']}")
    if matched_count != len(expected_scenarios):
        reasons.append(
            f"missing or incomplete hashmap_order matched summary: count={matched_count}, "
            f"expected={len(expected_scenarios)}"
        )

    parsed = {
        "scenarios": scenarios,
        "missing_scenarios": missing,
        "matched_count": matched_count,
        "matched_truth": matched_truth,
        "handoff_notes": handoff_notes[:20],
        "tail_diagnostics": tail_lines[:40],
        "signal_or_offset_lines": signal_hits[:20],
    }
    return len(reasons) == 0, reasons, parsed


def _parse_ui_sound_list(raw_list: str) -> list[str] | None:
    try:
        parsed = ast.literal_eval(raw_list)
    except (SyntaxError, ValueError):
        return None
    if not isinstance(parsed, list) or not all(isinstance(x, str) for x in parsed):
        return None
    return parsed


def parse_audio_frame_result(
    output: str,
    *,
    rc: int,
    timed_out: bool,
    ui_only: bool = False,
    negative: bool = False,
) -> tuple[bool, list[str], dict[str, Any]]:
    clean = strip_ansi(output)
    reasons = _check_common_process_health(rc, timed_out, clean)
    callbacks: dict[str, int] = {}
    stereo_frames: dict[str, int] = {}
    common_pcm: dict[str, int] = {}
    ui_sounds: dict[str, list[str]] = {}
    neg_count = 0
    missed_root_frame = False
    audio_leak_or_timeout = False

    for line in clean.splitlines():
        s = line.strip()
        if "Timed out installing audio hooks" in s or "audio trace before go" in s or "trace error" in s:
            missed_root_frame = True
        if "Live audio after teardown" in s:
            audio_leak_or_timeout = True
        m_ui = re.match(r"^(flat|slope)\s+(original|rebuilt)\s+(\[[^\n]*\])$", s)
        if m_ui:
            sounds = _parse_ui_sound_list(m_ui.group(3))
            if sounds is not None:
                ui_sounds[f"{m_ui.group(1)}:{m_ui.group(2)}"] = sounds
            continue
        m_cb = AUDIO_CALLBACK_RE.match(s)
        if m_cb:
            callbacks[f"{m_cb.group(1)}:{m_cb.group(2)}"] = int(m_cb.group(3))
            continue
        m_st = AUDIO_STEREO_RE.match(s)
        if m_st:
            stereo_frames[f"{m_st.group(1)}:{m_st.group(2)}"] = int(m_st.group(3))
            continue
        m_pcm = AUDIO_PCM_RE.match(s)
        if m_pcm:
            common_pcm[m_pcm.group(1)] = int(m_pcm.group(2))
            continue
        if AUDIO_NEG_RE.match(s):
            neg_count += 1

    if missed_root_frame:
        reasons.append("audio root-frame hook installation or trace error detected")
    if audio_leak_or_timeout:
        reasons.append("live audio leaked after teardown")

    for path in ("flat", "slope"):
        for side in ("original", "rebuilt"):
            key = f"{path}:{side}"
            seen = ui_sounds.get(key)
            if seen is None or not REQUIRED_UI_SOUNDS.issubset(set(seen)):
                reasons.append(f"missing or incomplete audio stream list for {key}: observed={seen}")

    if not ui_only:
        for path in ("flat", "slope"):
            if path not in common_pcm or common_pcm[path] < 2047:
                reasons.append(f"missing or short bit-for-bit common stereo PCM for {path}: {common_pcm.get(path)}")
            for side in ("original", "rebuilt"):
                key = f"{path}:{side}"
                if callbacks.get(key) != 24:
                    reasons.append(f"expected 24 direct weak callbacks for {key}, observed {callbacks.get(key)}")
                if key not in stereo_frames or stereo_frames[key] <= 0:
                    reasons.append(f"missing stereo frame count for {key}")
        if negative and neg_count != 4:
            reasons.append(f"expected 4 negative-control rejections (2 paths x 2 sides), observed {neg_count}")

    parsed = {
        "ui_sounds": ui_sounds,
        "callbacks": callbacks,
        "stereo_frames": stereo_frames,
        "common_pcm_stereo_frames": common_pcm,
        "negative_control_rejections": neg_count,
        "missed_root_frame": missed_root_frame,
        "audio_leak_or_timeout": audio_leak_or_timeout,
    }
    return len(reasons) == 0, reasons, parsed


def parse_audio_exit_result(
    output: str,
    *,
    rc: int,
    timed_out: bool,
    ui_only: bool = False,
) -> tuple[bool, list[str], dict[str, Any]]:
    clean = strip_ansi(output)
    reasons = _check_common_process_health(rc, timed_out, clean)
    sides: dict[str, str] = {}
    audio_leak = "Live audio after teardown" in clean or "previous playback still alive" in clean
    for line in clean.splitlines():
        m = AUDIO_EXIT_RE.match(line.strip())
        if m:
            sides[m.group(1)] = m.group(2)

    expected_mode = "UI only" if ui_only else "2 queued without a client"
    for side in ("original", "rebuilt"):
        if sides.get(side) != expected_mode:
            reasons.append(f"missing or wrong audio_exit result for {side}: {sides.get(side)!r} != {expected_mode!r}")
    if audio_leak:
        reasons.append("audio generator or stream leaked after exit/teardown")

    parsed = {"sides": sides, "audio_leak": audio_leak}
    return len(reasons) == 0, reasons, parsed


def parse_replay_scene_result(
    output: str,
    *,
    rc: int,
    timed_out: bool,
    check_life: bool = True,
    check_teardown: bool = False,
) -> tuple[bool, list[str], dict[str, Any]]:
    clean = strip_ansi(output)
    reasons = _check_common_process_health(rc, timed_out, clean)
    life_variants: list[str] = []
    cases: dict[str, int] = {}
    teardown_runs: int | None = None

    for line in clean.splitlines():
        s = line.strip()
        m_life = REPLAY_LIFE_RE.match(s)
        if m_life:
            life_variants.append(m_life.group(1))
            continue
        m_case = REPLAY_CASE_RE.match(s)
        if m_case:
            cases[m_case.group(1)] = int(m_case.group(2))
            continue
        m_td = REPLAY_TEARDOWN_RE.match(s)
        if m_td:
            teardown_runs = int(m_td.group(1))

    if check_life and sorted(life_variants) != ["absent", "dead", "late"]:
        reasons.append(f"incomplete LifeInfo checkpoints: observed={life_variants}")
    expected_cases = ("1782640359", "1782640520", "1782640836")
    for cid in expected_cases:
        if cid not in cases or cases[cid] <= 0:
            reasons.append(f"missing replay_scene case {cid}")
    if check_teardown and teardown_runs != 16:
        reasons.append(f"missing or short teardown stream-release summary: {teardown_runs}")
    if "Live audio after teardown" in clean:
        reasons.append("live audio leaked after teardown in replay_scene")

    parsed = {
        "life_variants": life_variants,
        "cases": cases,
        "teardown_runs_per_client": teardown_runs,
    }
    return len(reasons) == 0, reasons, parsed


def parse_selftest_result(
    output: str,
    *,
    rc: int,
    timed_out: bool,
    watched: bool = False,
    watch_report: dict[str, Any] | None = None,
) -> tuple[bool, list[str], dict[str, Any]]:
    clean = strip_ansi(output)
    reasons = _check_common_process_health(rc, timed_out, clean, allow_error_keyword=True)

    poly_contexts = extract_polygon_contexts(clean)
    poly_count = len(poly_contexts)
    non_poly_errors = [
        line[:240]
        for line in clean.splitlines()
        if re.match(r"^(?:ERROR:|SCRIPT ERROR:)", line) and POLYGON_ERROR not in line
    ]
    if poly_count > 0:
        reasons.append(f"polygon triangulation error(s) detected: count={poly_count}")
    if non_poly_errors:
        reasons.append(f"non-polygon Godot ERROR/SCRIPT ERROR detected: count={len(non_poly_errors)}")
    if "@@SELFTEST_CAMPAIGN_FAILURE" in clean:
        reasons.append("campaign readiness failure marker detected")

    groups: list[dict[str, Any]] = []
    coverage: dict[str, int] | None = None
    summary: dict[str, int] | None = None
    done_code: int | None = None
    private_dir: str | None = None

    for line in clean.splitlines():
        m_grp = SELFTEST_GROUP_RE.match(line)
        if m_grp:
            groups.append(
                {
                    "name": m_grp.group(1),
                    "checks": int(m_grp.group(2)),
                    "fails": int(m_grp.group(3)),
                    "skips": int(m_grp.group(4)),
                    "total": int(m_grp.group(5)),
                }
            )
            continue
        m_cov = SELFTEST_COV_RE.match(line)
        if m_cov:
            coverage = {
                "groups": int(m_cov.group(1)),
                "checks": int(m_cov.group(2)),
                "expected": int(m_cov.group(3)),
                "missing": int(m_cov.group(4)),
                "claimed": int(m_cov.group(5)),
                "degraded": int(m_cov.group(6)),
                "silent": int(m_cov.group(7)),
            }
            continue
        m_sum = SELFTEST_SUMMARY_RE.match(line)
        if m_sum:
            summary = {"passed": int(m_sum.group(1)), "failed": int(m_sum.group(2))}
            continue
        m_done = SELFTEST_DONE_RE.match(line)
        if m_done:
            done_code = int(m_done.group(1))
            continue
        m_priv = PRIVATE_FILES_RE.match(line.strip())
        if m_priv:
            private_dir = m_priv.group(1).strip()

    if watched:
        if not isinstance(watch_report, dict):
            reasons.append("watched selftest missing report.json")
        else:
            w_cov = watch_report.get("coverage")
            if isinstance(w_cov, dict):
                coverage = w_cov
            if watch_report.get("watched") is not True:
                reasons.append(f"watched report flag invalid: {watch_report.get('watched')!r}")
            w_rc = watch_report.get("rc")
            if not _is_strict_int(w_rc) or w_rc != 0:
                reasons.append(f"watched selftest inner Godot rc={w_rc!r}")
            w_err = watch_report.get("errors")
            if w_err:
                w_count = w_err.get("count", 1) if isinstance(w_err, dict) else 1
                poly_count = max(poly_count, int(w_count) if _is_strict_int(w_count) else 1)
                reasons.append(f"watched selftest recorded polygon error(s): {w_err}")
            obs_rej = watch_report.get("observed_rejects")
            if isinstance(obs_rej, dict):
                rej_cnt = obs_rej.get("count", 0)
                if not _is_nonneg_int(rej_cnt) or rej_cnt > 0:
                    reasons.append(f"watched observer recorded {rej_cnt!r} rejected triangle(s)")
            if watch_report.get("observer_error"):
                reasons.append(f"watched observer_error={watch_report['observer_error']}")
            if (
                not isinstance(w_cov, dict)
                or not _is_nonneg_int(w_cov.get("missing"))
                or w_cov["missing"] != 0
                or not _is_nonneg_int(w_cov.get("checks"))
                or not _is_nonneg_int(w_cov.get("expected"))
                or w_cov["checks"] <= 0
                or w_cov["checks"] != w_cov["expected"]
            ):
                reasons.append(f"watched selftest incomplete coverage: {w_cov}")
    else:
        if coverage is None:
            reasons.append("missing @@SELFTEST_COVERAGE line")
        else:
            if (
                coverage["missing"] != 0
                or coverage["claimed"] != 0
                or coverage["degraded"] != 0
                or coverage["silent"] != 0
                or coverage["checks"] != coverage["expected"]
                or coverage["checks"] <= 0
            ):
                reasons.append(f"incomplete/degraded selftest coverage: {coverage}")
            if len(groups) != coverage["groups"]:
                reasons.append(f"group count mismatch: observed={len(groups)} != coverage={coverage['groups']}")
        if any(g["fails"] != 0 or g["skips"] != 0 for g in groups):
            reasons.append("one or more selftest groups reported fails or skips")
        if summary is None or summary["failed"] != 0 or (coverage is not None and summary["passed"] != coverage["checks"]):
            reasons.append(f"missing or failing SELFTEST summary: {summary}")
        if done_code != 0:
            reasons.append(f"missing or non-zero @@SELFTEST_DONE code={done_code}")

    parsed = {
        "watched": watched,
        "groups_count": len(groups),
        "coverage": coverage,
        "summary": summary,
        "done_code": done_code,
        "polygon_error_count": poly_count,
        "polygon_error_contexts": poly_contexts,
        "non_polygon_errors": non_poly_errors[:20],
        "private_dir": private_dir,
        "watch_report": watch_report,
    }
    return len(reasons) == 0, reasons, parsed


def _compute_forensics_rollup(trials: list[dict[str, Any]]) -> dict[str, Any]:
    c28_accept_ids: dict[str, int] = {}
    c28_digests_by_case: dict[str, list[str]] = {}
    c30_server_counts: dict[str, list[str]] = {}
    c32_common_pcm: dict[str, list[int]] = {"flat": [], "slope": []}
    c35_incidence = {
        "uninstrumented_trials": 0,
        "uninstrumented_polygon_trials": 0,
        "uninstrumented_polygon_errors": 0,
        "watched_trials": 0,
        "watched_polygon_trials": 0,
        "watched_polygon_errors": 0,
    }

    for t in trials:
        camp = t.get("campaign", "")
        parsed = t.get("parsed") or {}
        if camp in ("c28_bot_opening_wire", "c28_bot_opening_debug"):
            for row in parsed.get("cases") or []:
                aid_key = json.dumps(row.get("reference_accept_ids"))
                c28_accept_ids[aid_key] = c28_accept_ids.get(aid_key, 0) + 1
                cid = str(row.get("case"))
                dig = row.get("reference_allocation_digest")
                if isinstance(dig, str):
                    bucket = c28_digests_by_case.setdefault(cid, [])
                    if dig not in bucket:
                        bucket.append(dig)
        elif camp in ("c30_c31_c42_hashmap_debug", "c30_c31_c42_hashmap_player"):
            for sname, srow in (parsed.get("scenarios") or {}).items():
                key = f"{camp}:{sname}"
                val = str(srow.get("servers", ""))
                bucket = c30_server_counts.setdefault(key, [])
                if val not in bucket:
                    bucket.append(val)
        elif camp == "c32_audio_frame_debug":
            pcm = parsed.get("common_pcm_stereo_frames") or {}
            for path in ("flat", "slope"):
                v = pcm.get(path)
                if _is_strict_int(v):
                    c32_common_pcm[path].append(v)
        elif camp == "c35_selftest_uninstrumented":
            c35_incidence["uninstrumented_trials"] += 1
            pe = parsed.get("polygon_error_count", 0)
            if _is_strict_int(pe) and pe > 0:
                c35_incidence["uninstrumented_polygon_trials"] += 1
                c35_incidence["uninstrumented_polygon_errors"] += pe
        elif camp == "c35_selftest_polygons_watch":
            c35_incidence["watched_trials"] += 1
            pe = parsed.get("polygon_error_count", 0)
            if _is_strict_int(pe) and pe > 0:
                c35_incidence["watched_polygon_trials"] += 1
                c35_incidence["watched_polygon_errors"] += pe

    pcm_summary = {
        path: (
            {"runs": len(vals), "min": min(vals), "max": max(vals)}
            if vals
            else {"runs": 0, "min": None, "max": None}
        )
        for path, vals in c32_common_pcm.items()
    }
    return {
        "c28_accept_ids_counts": c28_accept_ids,
        "c28_unique_digests_by_case": c28_digests_by_case,
        "c30_c31_c42_server_counts": c30_server_counts,
        "c32_common_pcm_stereo_frames": pcm_summary,
        "c35_polygon_incidence": c35_incidence,
    }


def summarize_report(trials: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    order_idx = {name: i for i, name in enumerate(CAMPAIGN_ORDER)}
    ordered = sorted(
        trials,
        key=lambda t: (order_idx.get(t.get("campaign", ""), 999), t.get("trial_index", 0), t.get("trial_id", "")),
    )
    by_campaign: dict[str, dict[str, Any]] = {}
    for trial in ordered:
        key = trial["campaign"]
        bucket = by_campaign.setdefault(
            key,
            {
                "campaign": key,
                "conflicts": list(trial["conflicts"]),
                "total": 0,
                "passed": 0,
                "failed": 0,
                "timed_out": 0,
                "polygon_errors_total": 0,
                "trials_with_polygon_errors": 0,
                "failure_trial_ids": [],
            },
        )
        bucket["total"] += 1
        if trial["passed"]:
            bucket["passed"] += 1
        else:
            bucket["failed"] += 1
            bucket["failure_trial_ids"].append(trial["trial_id"])
        if trial.get("timed_out"):
            bucket["timed_out"] += 1
        poly_n = (trial.get("parsed") or {}).get("polygon_error_count", 0)
        if _is_strict_int(poly_n) and poly_n > 0:
            bucket["polygon_errors_total"] += poly_n
            bucket["trials_with_polygon_errors"] += 1

    total = len(ordered)
    passed = sum(1 for t in ordered if t["passed"])
    failed = total - passed
    return {
        "schema_version": 1,
        "meta": meta,
        "totals": {
            "total": total,
            "passed": passed,
            "failed": failed,
            "all_passed": total > 0 and failed == 0,
        },
        "campaigns": by_campaign,
        "forensics": _compute_forensics_rollup(ordered),
        "trials": ordered,
    }


def _exact_type_equal(left: Any, right: Any) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_exact_type_equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_exact_type_equal(a, b) for a, b in zip(left, right))
    return left == right


def validate_forensic_report(report: Any, *, repo_root: Path | None = None) -> None:
    """Strictly verify a forensic JSON report against non-swallowing & type invariants."""
    if not isinstance(report, dict):
        raise ValueError("report root must be a JSON object")
    if not _is_strict_int(report.get("schema_version")) or report["schema_version"] != 1:
        raise ValueError(f"unsupported schema_version: {report.get('schema_version')!r}")

    meta = report.get("meta")
    if not isinstance(meta, dict):
        raise ValueError("missing meta object")
    iso_mode = meta.get("isolation_mode")
    if iso_mode not in ("unshare-net", "pre-isolated-loopback-only"):
        raise ValueError(f"invalid isolation_mode: {iso_mode!r}")
    ifaces = meta.get("ifaces")
    if iso_mode == "pre-isolated-loopback-only" and ifaces != ["lo"]:
        raise ValueError(f"pre-isolated-loopback-only requires ifaces==['lo'], got {ifaces!r}")
    git_head = meta.get("git_head")
    if not isinstance(git_head, str) or not git_head:
        raise ValueError("missing meta.git_head")
    if repo_root is not None:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "cat-file", "-t", git_head],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0 or proc.stdout.strip() != "commit":
            raise ValueError(f"meta.git_head does not resolve to a real git commit: {git_head!r}")

    trials = report.get("trials")
    if not isinstance(trials, list) or not trials:
        raise ValueError("report.trials must be a non-empty list")

    seen_ids: set[str] = set()
    for idx, t in enumerate(trials):
        if not isinstance(t, dict):
            raise ValueError(f"trial[{idx}] must be an object")
        tid = t.get("trial_id")
        if not isinstance(tid, str) or not tid or tid in seen_ids:
            raise ValueError(f"trial[{idx}] missing or duplicate trial_id: {tid!r}")
        seen_ids.add(tid)
        if type(t.get("passed")) is not bool or type(t.get("timed_out")) is not bool:
            raise ValueError(f"trial {tid}: passed/timed_out must be bool")
        if not _is_strict_int(t.get("rc")):
            raise ValueError(f"trial {tid}: rc must be strict int")
        reasons = t.get("failure_reasons")
        if not isinstance(reasons, list) or not all(isinstance(r, str) for r in reasons):
            raise ValueError(f"trial {tid}: failure_reasons must be list[str]")
        parsed = t.get("parsed")
        if not isinstance(parsed, dict):
            raise ValueError(f"trial {tid}: parsed must be dict")
        poly_n = parsed.get("polygon_error_count", 0)
        if not _is_nonneg_int(poly_n):
            raise ValueError(f"trial {tid}: polygon_error_count must be non-neg int")
        if t["passed"]:
            if t["rc"] != 0 or t["timed_out"] or reasons or poly_n > 0:
                raise ValueError(
                    f"trial {tid}: forged passed=True despite rc={t['rc']}, "
                    f"timed_out={t['timed_out']}, reasons={reasons}, polygon_error_count={poly_n}"
                )
        else:
            if not reasons:
                raise ValueError(f"trial {tid}: passed=False must record non-empty failure_reasons")

    totals = report.get("totals")
    if not isinstance(totals, dict):
        raise ValueError("missing totals object")
    for k in ("total", "passed", "failed"):
        if not _is_nonneg_int(totals.get(k)):
            raise ValueError(f"totals.{k} must be non-neg strict int, got {totals.get(k)!r}")
    if type(totals.get("all_passed")) is not bool:
        raise ValueError("totals.all_passed must be bool")

    recomputed = summarize_report(trials, meta)
    if not _exact_type_equal(totals, recomputed["totals"]):
        raise ValueError(f"totals mismatch recomputed values: {totals} != {recomputed['totals']}")
    if not _exact_type_equal(report.get("campaigns"), recomputed["campaigns"]):
        raise ValueError("campaigns summary does not match recomputed trial buckets")
    if not _exact_type_equal(report.get("forensics"), recomputed["forensics"]):
        raise ValueError("forensics rollup does not match recomputed trial data")


def render_markdown_summary(report: dict[str, Any]) -> str:
    meta = report["meta"]
    totals = report["totals"]
    lines = [
        "# C-28..C-42 Paired Stress & Forensic Capture Summary",
        "",
        f"- Generated UTC: `{meta.get('timestamp_utc', 'unknown')}`",
        f"- Baseline commit: `{meta.get('git_head', 'unknown')}`",
        f"- Isolation mode: `{meta.get('isolation_mode', 'unknown')}`",
        f"- Overall trials: **{totals['passed']}/{totals['total']} passed**, **{totals['failed']} failed**",
        "",
        "| Campaign | Conflicts | Passed / Total | Failed | Timeouts | Polygon Errors |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for c in report["campaigns"].values():
        conflicts = ", ".join(c["conflicts"])
        lines.append(
            f"| `{c['campaign']}` | {conflicts} | {c['passed']} / {c['total']} | "
            f"{c['failed']} | {c['timed_out']} | {c['polygon_errors_total']} |"
        )
    failures = [t for t in report["trials"] if not t["passed"]]
    lines.append("")
    if failures:
        lines.append("## Captured Failures (Non-Swallowing)")
        lines.append("")
        for t in failures:
            lines.append(
                f"- `{t['trial_id']}` (`{t['campaign']}`, `{t['target_build']}`): "
                f"rc={t['rc']}, timed_out={t['timed_out']}, reasons={t['failure_reasons']}"
            )
    else:
        lines.append("## Captured Failures")
        lines.append("")
        lines.append("- None (0 failures across all recorded trials).")
    return "\n".join(lines) + "\n"


def _run_subprocess(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout_s: float,
    log_path: Path,
) -> tuple[int, bool, float, str]:
    t0 = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
        rc = proc.returncode
        out = proc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        rc = -9
        raw_out = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout.decode("utf-8", "replace") if exc.stdout else "")
        raw_err = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr.decode("utf-8", "replace") if exc.stderr else "")
        out = raw_out + ("\n" + raw_err if raw_err else "") + f"\n[HARNESS TIMEOUT after {timeout_s:.1f}s]\n"
    duration = round(time.monotonic() - t0, 3)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(out, encoding="utf-8")
    return rc, timed_out, duration, out


def _stage_uninstrumented_selftest(
    debug_client: Path,
    ref_dir: Path,
    stage_dir: Path,
    godot_bin: Path,
    server_bin: Path,
) -> tuple[Path, Path]:
    from self_audit_live import _stage_godot_repo_links

    _stage_godot_repo_links(REPO_ROOT, ref_dir, stage_dir)
    staged_client = shutil.copytree(
        debug_client,
        stage_dir / "client",
        ignore=shutil.ignore_patterns(".godot"),
    )
    import_home = stage_dir / "home-import"
    import_env = build_isolated_env(import_home)
    import_env["GW2_NET_SERVER"] = str(server_bin)
    import_env["GW2_SNAPSHOT"] = str(ref_dir / "replays/gw2-replays-snapshot/replays")
    proc = subprocess.run(
        [str(godot_bin), "--headless", "--path", str(staged_client), "--import"],
        cwd=REPO_ROOT,
        env=import_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        timeout=120,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Godot --import failed for staged selftest client (rc={proc.returncode}): {proc.stdout[-800:]}")
    return staged_client, stage_dir / "home-selftest"


@dataclass
class LiveConfig:
    venv_python: Path
    godot_bin: Path
    ref_dir: Path
    debug_client: Path
    player_client: Path
    server_bin: Path
    isolation_mode: str
    work_dir: Path
    campaigns: set[str]
    n_c28: int
    n_c29: int
    n_c30: int
    n_c32: int
    n_c34: int
    n_c35: int
    timeout_s: float
    parallel_groups: bool = False


def run_live_campaigns(cfg: LiveConfig) -> dict[str, Any]:
    trials: list[dict[str, Any]] = []
    lock = threading.Lock()
    logs_dir = cfg.work_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    homes_dir = cfg.work_dir / "homes"
    homes_dir.mkdir(parents=True, exist_ok=True)

    git_head = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()

    orig_so = cfg.ref_dir / "game/libgraphwarrust.so"
    debug_so = cfg.debug_client / "libgw2_rebuild.so"
    player_so = cfg.player_client / "libgw2_rebuild.so"

    meta = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "git_head": git_head or "unknown",
        "isolation_mode": cfg.isolation_mode,
        "ifaces": current_ifaces(),
        "parallel_groups": cfg.parallel_groups,
        "artifacts": {
            "original_so_sha256": sha256_file(orig_so) if orig_so.is_file() else None,
            "debug_so_sha256": sha256_file(debug_so) if debug_so.is_file() else None,
            "player_so_sha256": sha256_file(player_so) if player_so.is_file() else None,
            "serve_match_sha256": sha256_file(cfg.server_bin) if cfg.server_bin.is_file() else None,
        },
        "counts_requested": {
            "n_c28": cfg.n_c28,
            "n_c29": cfg.n_c29,
            "n_c30": cfg.n_c30,
            "n_c32": cfg.n_c32,
            "n_c34": cfg.n_c34,
            "n_c35": cfg.n_c35,
        },
    }

    def record_trial(
        *,
        trial_id: str,
        campaign: str,
        conflicts: list[str],
        probe: str,
        target_build: str,
        trial_index: int,
        cmd: list[str],
        rc: int,
        timed_out: bool,
        duration_s: float,
        passed: bool,
        reasons: list[str],
        parsed: dict[str, Any],
        log_path: Path,
        output: str,
    ) -> None:
        clean = strip_ansi(output)
        entry = {
            "trial_id": trial_id,
            "campaign": campaign,
            "conflicts": conflicts,
            "probe": probe,
            "target_build": target_build,
            "trial_index": trial_index,
            "command": cmd,
            "isolation_mode": cfg.isolation_mode,
            "rc": rc,
            "timed_out": timed_out,
            "duration_s": duration_s,
            "passed": passed,
            "failure_reasons": reasons,
            "parsed": parsed,
            "log_path": str(log_path),
            "output_tail": clean[-2000:] if not passed else clean[-400:],
        }
        status = "PASS" if passed else "FAIL"
        with lock:
            trials.append(entry)
            print(
                f"[{status}] {trial_id} ({campaign} / {target_build}) rc={rc} "
                f"timed_out={timed_out} {duration_s:.1f}s"
                + (f" reasons={reasons}" if reasons else ""),
                flush=True,
            )

    def run_group_c28_c29() -> None:
        if "c28" in cfg.campaigns:
            for i in range(1, cfg.n_c28 + 1):
                trial_id = f"c28_bot_opening_wire_{i:02d}"
                raw_cmd = [
                    str(cfg.venv_python), "-B", str(HERE / "bot_opening_scene.py"),
                    "--check", "--wire-only", "--client", str(cfg.player_client),
                ]
                cmd = wrap_isolated_command(raw_cmd, cfg.isolation_mode)
                env = build_isolated_env(homes_dir / trial_id)
                log_path = logs_dir / f"{trial_id}.log"
                rc, timed_out, dur, out = _run_subprocess(cmd, cwd=REPO_ROOT, env=env, timeout_s=cfg.timeout_s, log_path=log_path)
                passed, reasons, parsed = parse_bot_opening_result(out, rc=rc, timed_out=timed_out, wire_only=True)
                record_trial(
                    trial_id=trial_id, campaign="c28_bot_opening_wire", conflicts=["C-28", "C-29"],
                    probe="bot_opening_scene.py --check --wire-only", target_build="player-release",
                    trial_index=i, cmd=raw_cmd, rc=rc, timed_out=timed_out, duration_s=dur,
                    passed=passed, reasons=reasons, parsed=parsed, log_path=log_path, output=out,
                )

            trial_id = "c28_bot_opening_debug_01"
            raw_cmd = [
                str(cfg.venv_python), "-B", str(HERE / "bot_opening_scene.py"),
                "--check", "--client", str(cfg.debug_client),
            ]
            cmd = wrap_isolated_command(raw_cmd, cfg.isolation_mode)
            env = build_isolated_env(homes_dir / trial_id)
            log_path = logs_dir / f"{trial_id}.log"
            rc, timed_out, dur, out = _run_subprocess(cmd, cwd=REPO_ROOT, env=env, timeout_s=cfg.timeout_s, log_path=log_path)
            passed, reasons, parsed = parse_bot_opening_result(out, rc=rc, timed_out=timed_out, wire_only=False)
            record_trial(
                trial_id=trial_id, campaign="c28_bot_opening_debug", conflicts=["C-28", "C-29"],
                probe="bot_opening_scene.py --check", target_build="dev-debug",
                trial_index=1, cmd=raw_cmd, rc=rc, timed_out=timed_out, duration_s=dur,
                passed=passed, reasons=reasons, parsed=parsed, log_path=log_path, output=out,
            )

        if "c29" in cfg.campaigns:
            for i in range(1, cfg.n_c29 + 1):
                trial_id = f"c29_paired_turn_wire_{i:02d}"
                raw_cmd = [
                    str(cfg.venv_python), "-B", str(HERE / "paired_turn_scene.py"),
                    "--check", "--wire-only", "--client", str(cfg.player_client),
                ]
                cmd = wrap_isolated_command(raw_cmd, cfg.isolation_mode)
                env = build_isolated_env(homes_dir / trial_id)
                log_path = logs_dir / f"{trial_id}.log"
                rc, timed_out, dur, out = _run_subprocess(cmd, cwd=REPO_ROOT, env=env, timeout_s=cfg.timeout_s, log_path=log_path)
                passed, reasons, parsed = parse_paired_turn_result(out, rc=rc, timed_out=timed_out)
                record_trial(
                    trial_id=trial_id, campaign="c29_paired_turn_wire", conflicts=["C-29"],
                    probe="paired_turn_scene.py --check --wire-only", target_build="player-release",
                    trial_index=i, cmd=raw_cmd, rc=rc, timed_out=timed_out, duration_s=dur,
                    passed=passed, reasons=reasons, parsed=parsed, log_path=log_path, output=out,
                )

    def run_group_c30() -> None:
        if "c30" not in cfg.campaigns:
            return
        targeted = ["p1_mid", "p4_same_room_skip", "p5_client_screens", "p3_bot_case1"]
        only_arg = ",".join(targeted)
        for i in range(1, cfg.n_c30 + 1):
            trial_id = f"c30_c31_c42_hashmap_debug_{i:02d}"
            raw_cmd = [
                str(cfg.venv_python), "-B", str(HERE / "hashmap_order_scene.py"),
                "--check", "--include-tier3", "--p1-tail", "--only", only_arg,
                "--client", str(cfg.debug_client),
            ]
            cmd = wrap_isolated_command(raw_cmd, cfg.isolation_mode)
            env = build_isolated_env(homes_dir / trial_id)
            log_path = logs_dir / f"{trial_id}.log"
            rc, timed_out, dur, out = _run_subprocess(cmd, cwd=REPO_ROOT, env=env, timeout_s=cfg.timeout_s, log_path=log_path)
            passed, reasons, parsed = parse_hashmap_order_result(
                out, rc=rc, timed_out=timed_out, expected_scenarios=targeted, strict_main=False,
            )
            record_trial(
                trial_id=trial_id, campaign="c30_c31_c42_hashmap_debug", conflicts=["C-30", "C-31", "C-42"],
                probe="hashmap_order_scene.py --check --include-tier3 --p1-tail", target_build="dev-debug",
                trial_index=i, cmd=raw_cmd, rc=rc, timed_out=timed_out, duration_s=dur,
                passed=passed, reasons=reasons, parsed=parsed, log_path=log_path, output=out,
            )

        player_runs = min(cfg.n_c30, max(1, cfg.n_c30 - 2)) if cfg.n_c30 >= 5 else cfg.n_c30
        for i in range(1, player_runs + 1):
            trial_id = f"c30_c31_c42_hashmap_player_{i:02d}"
            raw_cmd = [
                str(cfg.venv_python), "-B", str(HERE / "hashmap_order_scene.py"),
                "--check", "--strict-main", "--include-tier3", "--p1-tail", "--only", only_arg,
                "--client", str(cfg.player_client),
            ]
            cmd = wrap_isolated_command(raw_cmd, cfg.isolation_mode)
            env = build_isolated_env(homes_dir / trial_id)
            log_path = logs_dir / f"{trial_id}.log"
            rc, timed_out, dur, out = _run_subprocess(cmd, cwd=REPO_ROOT, env=env, timeout_s=cfg.timeout_s, log_path=log_path)
            passed, reasons, parsed = parse_hashmap_order_result(
                out, rc=rc, timed_out=timed_out, expected_scenarios=targeted, strict_main=True,
            )
            record_trial(
                trial_id=trial_id, campaign="c30_c31_c42_hashmap_player", conflicts=["C-30", "C-31", "C-42"],
                probe="hashmap_order_scene.py --check --strict-main --include-tier3 --p1-tail",
                target_build="player-release",
                trial_index=i, cmd=raw_cmd, rc=rc, timed_out=timed_out, duration_s=dur,
                passed=passed, reasons=reasons, parsed=parsed, log_path=log_path, output=out,
            )

    def run_group_c32_c34_c35() -> None:
        if "c32" in cfg.campaigns:
            for i in range(1, cfg.n_c32 + 1):
                trial_id = f"c32_audio_frame_debug_{i:02d}"
                raw_cmd = [
                    str(cfg.venv_python), "-B", str(HERE / "audio_frame_scene.py"),
                    "--check", "--negative", "--client", str(cfg.debug_client),
                ]
                cmd = wrap_isolated_command(raw_cmd, cfg.isolation_mode)
                env = build_isolated_env(homes_dir / trial_id)
                log_path = logs_dir / f"{trial_id}.log"
                rc, timed_out, dur, out = _run_subprocess(cmd, cwd=REPO_ROOT, env=env, timeout_s=cfg.timeout_s, log_path=log_path)
                passed, reasons, parsed = parse_audio_frame_result(
                    out, rc=rc, timed_out=timed_out, ui_only=False, negative=True,
                )
                record_trial(
                    trial_id=trial_id, campaign="c32_audio_frame_debug", conflicts=["C-32", "C-34"],
                    probe="audio_frame_scene.py --check --negative", target_build="dev-debug",
                    trial_index=i, cmd=raw_cmd, rc=rc, timed_out=timed_out, duration_s=dur,
                    passed=passed, reasons=reasons, parsed=parsed, log_path=log_path, output=out,
                )

            ui_runs = min(cfg.n_c32, 2)
            for i in range(1, ui_runs + 1):
                trial_id = f"c32_audio_frame_player_ui_{i:02d}"
                raw_cmd = [
                    str(cfg.venv_python), "-B", str(HERE / "audio_frame_scene.py"),
                    "--check", "--ui-only", "--client", str(cfg.player_client),
                ]
                cmd = wrap_isolated_command(raw_cmd, cfg.isolation_mode)
                env = build_isolated_env(homes_dir / trial_id)
                log_path = logs_dir / f"{trial_id}.log"
                rc, timed_out, dur, out = _run_subprocess(cmd, cwd=REPO_ROOT, env=env, timeout_s=cfg.timeout_s, log_path=log_path)
                passed, reasons, parsed = parse_audio_frame_result(
                    out, rc=rc, timed_out=timed_out, ui_only=True, negative=False,
                )
                record_trial(
                    trial_id=trial_id, campaign="c32_audio_frame_player_ui", conflicts=["C-32", "C-34"],
                    probe="audio_frame_scene.py --check --ui-only", target_build="player-release",
                    trial_index=i, cmd=raw_cmd, rc=rc, timed_out=timed_out, duration_s=dur,
                    passed=passed, reasons=reasons, parsed=parsed, log_path=log_path, output=out,
                )

        if "c34" in cfg.campaigns:
            for i in range(1, cfg.n_c34 + 1):
                trial_id = f"c34_audio_exit_debug_{i:02d}"
                raw_cmd = [
                    str(cfg.venv_python), "-B", str(HERE / "audio_exit_scene.py"),
                    "--check", "--client", str(cfg.debug_client),
                ]
                cmd = wrap_isolated_command(raw_cmd, cfg.isolation_mode)
                env = build_isolated_env(homes_dir / trial_id)
                log_path = logs_dir / f"{trial_id}.log"
                rc, timed_out, dur, out = _run_subprocess(cmd, cwd=REPO_ROOT, env=env, timeout_s=cfg.timeout_s, log_path=log_path)
                passed, reasons, parsed = parse_audio_exit_result(out, rc=rc, timed_out=timed_out, ui_only=False)
                record_trial(
                    trial_id=trial_id, campaign="c34_audio_exit_debug", conflicts=["C-34"],
                    probe="audio_exit_scene.py --check", target_build="dev-debug",
                    trial_index=i, cmd=raw_cmd, rc=rc, timed_out=timed_out, duration_s=dur,
                    passed=passed, reasons=reasons, parsed=parsed, log_path=log_path, output=out,
                )

            for i in range(1, cfg.n_c34 + 1):
                check_td = i == 1
                trial_id = f"c34_replay_life_player_{i:02d}"
                raw_cmd = [
                    str(cfg.venv_python), "-B", str(HERE / "replay_scene.py"),
                    "--check", "--check-life",
                    *(["--check-teardown"] if check_td else []),
                    "--client", str(cfg.player_client),
                ]
                cmd = wrap_isolated_command(raw_cmd, cfg.isolation_mode)
                env = build_isolated_env(homes_dir / trial_id)
                log_path = logs_dir / f"{trial_id}.log"
                rc, timed_out, dur, out = _run_subprocess(cmd, cwd=REPO_ROOT, env=env, timeout_s=cfg.timeout_s, log_path=log_path)
                passed, reasons, parsed = parse_replay_scene_result(
                    out, rc=rc, timed_out=timed_out, check_life=True, check_teardown=check_td,
                )
                record_trial(
                    trial_id=trial_id, campaign="c34_replay_life_player", conflicts=["C-34"],
                    probe="replay_scene.py --check --check-life" + (" --check-teardown" if check_td else ""),
                    target_build="player-release",
                    trial_index=i, cmd=raw_cmd, rc=rc, timed_out=timed_out, duration_s=dur,
                    passed=passed, reasons=reasons, parsed=parsed, log_path=log_path, output=out,
                )

        if "c35" in cfg.campaigns:
            for i in range(1, cfg.n_c35 + 1):
                trial_id = f"c35_selftest_uninstrumented_{i:02d}"
                with tempfile.TemporaryDirectory(prefix=f"{trial_id}-", dir=cfg.work_dir) as st_tmp:
                    staged_client, selftest_home = _stage_uninstrumented_selftest(
                        cfg.debug_client, cfg.ref_dir, Path(st_tmp), cfg.godot_bin, cfg.server_bin
                    )
                    raw_cmd = [
                        str(cfg.godot_bin), "--headless", "--path", str(staged_client),
                        "--script", "res://tools/selftest_runner.gd", "--", "--selftest",
                    ]
                    cmd = wrap_isolated_command(raw_cmd, cfg.isolation_mode)
                    env = build_isolated_env(selftest_home)
                    env["GW2_NET_SERVER"] = str(cfg.server_bin)
                    env["GW2_SNAPSHOT"] = str(cfg.ref_dir / "replays/gw2-replays-snapshot/replays")
                    log_path = logs_dir / f"{trial_id}.log"
                    rc, timed_out, dur, out = _run_subprocess(
                        cmd, cwd=REPO_ROOT, env=env, timeout_s=cfg.timeout_s, log_path=log_path
                    )
                    passed, reasons, parsed = parse_selftest_result(
                        out, rc=rc, timed_out=timed_out, watched=False,
                    )
                    record_trial(
                        trial_id=trial_id, campaign="c35_selftest_uninstrumented", conflicts=["C-35", "C-34"],
                        probe="godot --headless --script res://tools/selftest_runner.gd -- --selftest",
                        target_build="dev-debug",
                        trial_index=i, cmd=raw_cmd, rc=rc, timed_out=timed_out, duration_s=dur,
                        passed=passed, reasons=reasons, parsed=parsed, log_path=log_path, output=out,
                    )

            for i in range(1, cfg.n_c35 + 1):
                trial_id = f"c35_selftest_polygons_watch_{i:02d}"
                raw_cmd = [
                    str(cfg.venv_python), "-B", str(HERE / "selftest_polygons.py"),
                    "--client", str(cfg.debug_client),
                    "--server", str(cfg.server_bin),
                    "--watch",
                ]
                cmd = wrap_isolated_command(raw_cmd, cfg.isolation_mode)
                env = build_isolated_env(homes_dir / trial_id)
                log_path = logs_dir / f"{trial_id}.log"
                rc, timed_out, dur, out = _run_subprocess(
                    cmd, cwd=REPO_ROOT, env=env, timeout_s=cfg.timeout_s, log_path=log_path
                )
                watch_report = None
                for line in strip_ansi(out).splitlines():
                    m_priv = PRIVATE_FILES_RE.match(line.strip())
                    if m_priv:
                        rep_file = Path(m_priv.group(1).strip()) / "report.json"
                        if rep_file.is_file():
                            watch_report = json.loads(rep_file.read_text(encoding="utf-8"))
                        break
                passed, reasons, parsed = parse_selftest_result(
                    out, rc=rc, timed_out=timed_out, watched=True, watch_report=watch_report,
                )
                record_trial(
                    trial_id=trial_id, campaign="c35_selftest_polygons_watch", conflicts=["C-35"],
                    probe="selftest_polygons.py --watch", target_build="dev-debug",
                    trial_index=i, cmd=raw_cmd, rc=rc, timed_out=timed_out, duration_s=dur,
                    passed=passed, reasons=reasons, parsed=parsed, log_path=log_path, output=out,
                )

    with temporary_reference_link(REPO_ROOT, cfg.ref_dir):
        if cfg.parallel_groups:
            with ThreadPoolExecutor(max_workers=3) as pool:
                futs = [
                    pool.submit(run_group_c28_c29),
                    pool.submit(run_group_c30),
                    pool.submit(run_group_c32_c34_c35),
                ]
                for fut in futs:
                    fut.result()
        else:
            run_group_c28_c29()
            run_group_c30()
            run_group_c32_c34_c35()

    return summarize_report(trials, meta)


def _require_contract(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(f"contract check failed: {message}")


def run_contract_self_check(*, negative: bool = True) -> dict[str, Any]:
    """Fast deterministic -O -B contract & negative-control verification."""
    checks_passed = 0

    def ok(cond: bool, msg: str) -> None:
        nonlocal checks_passed
        _require_contract(cond, msg)
        checks_passed += 1

    # 0. Source hygiene: zero bare `assert` nodes in this tool
    src_text = Path(__file__).read_text(encoding="utf-8")
    tree = ast.parse(src_text)
    assert_lines = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Assert)]
    ok(not assert_lines, f"bare assert statements found at lines {assert_lines}")

    # 1. Positive + negative controls for C-28 / C-29 bot_opening
    digest_a = "a" * 64
    bot_good = "\n".join(
        [
            f"1 x hit [230] next soldier 451 reference accept ids [228, 449] reference allocation digest {digest_a} deaths in replay [[(230, 120)], [(230, 120)]]",
            f"2 x hit [230] next soldier 451 reference accept ids [228, 449] reference allocation digest {digest_a} deaths in replay [[(230, 120)], [(230, 120)]]",
            f"3 x hit [230] next soldier 451 reference accept ids [228, 449] reference allocation digest {digest_a} deaths in replay [[(230, 120)], [(230, 120)]]",
            f"4 x hit [230, 231] next soldier 451 reference accept ids [228, 449] reference allocation digest {digest_a} deaths in replay [[(230, 120)], [(230, 120)]]",
            "original setup and popup exit replay sizes (events) [[156, 142], [156, 0, 142]]",
            "rebuilt setup and popup exit replay sizes (events) [[156, 142], [156, 0, 142]]",
            "4 paired searches matched for server notifications",
        ]
    )
    passed, reasons, parsed = parse_bot_opening_result(
        bot_good, rc=0, timed_out=False, wire_only=True, expected_accept_ids=[228, 449], expected_digests={1: digest_a}
    )
    ok(passed and not reasons and len(parsed["cases"]) == 4, f"bot_opening positive failed: {reasons}")

    if negative:
        p, r, _ = parse_bot_opening_result(bot_good, rc=0, timed_out=True, wire_only=True)
        ok(not p and any("timed out" in x for x in r), "bot_opening timeout not rejected")
        p, r, _ = parse_bot_opening_result(bot_good, rc=1, timed_out=False, wire_only=True)
        ok(not p and any("non-zero" in x for x in r), "bot_opening rc=1 not rejected")
        p, r, _ = parse_bot_opening_result("\n".join(bot_good.splitlines()[1:]), rc=0, timed_out=False, wire_only=True)
        ok(not p and any("expected 4" in x for x in r), "bot_opening missing case not rejected")
        bad_digest = "b" * 64
        bot_diff = bot_good.replace(digest_a, bad_digest, 1) + (
            "\nValueError: observations differ from the reference on row 1 at offset 42: "
            "expected 'aaa', observed 'bbb'"
        )
        p, r, d = parse_bot_opening_result(
            bot_diff, rc=1, timed_out=False, wire_only=True, expected_digests={1: digest_a}
        )
        ok(
            not p
            and d["first_divergence"] is not None
            and d["first_divergence"]["row"] == 1
            and d["first_divergence"]["offset"] == 42
            and any("digest mismatch" in x for x in r),
            f"bot_opening hash mismatch / divergence not rejected: {r}, {d}",
        )

    # 2. Positive + negative controls for C-29 paired_turn
    pt_good = "\n".join(
        [
            "Tick observations per room: ...",
            "1 original [(1, 2)]",
            "1 rebuilt [(1, 2)]",
            "2 original [(3, 4)]",
            "2 rebuilt [(3, 4)]",
            "4 rooms matched, 180 normalized notifications per build",
        ]
    )
    p, r, _ = parse_paired_turn_result(pt_good, rc=0, timed_out=False)
    ok(p and not r, f"paired_turn positive failed: {r}")
    if negative:
        pt_diag = pt_good + '\n{"case": 1, "room": 1, "digests": {"commands": {"original": "a", "rebuilt": "b"}}}'
        p, r, d = parse_paired_turn_result(pt_diag, rc=0, timed_out=False)
        ok(not p and len(d["diagnoses"]) == 1, "paired_turn mismatch diagnosis not rejected")

    # 3. Positive + negative controls for C-30 / C-31 / C-42 hashmap_order
    expected_hm = ["p1_mid", "p4_same_room_skip", "p5_client_screens", "p3_bot_case1"]
    hm_good = "\n".join(
        [
            "p1_mid               servers=[server#1=137, server#2=140] searches=[] main_biz=402/402 non_rx=399 gdext=32/32 dev_diag=0",
            "p4_same_room_skip    servers=[server#1=191] searches=[] main_biz=226/226 non_rx=226 gdext=32/32 dev_diag=0",
            "p5_client_screens    servers=[] searches=[] main_biz=212/212 non_rx=212 gdext=32/32 dev_diag=0",
            "p3_bot_case1         servers=[server#1=150, server#2=140] searches=[search#1=31000] main_biz=410/410 non_rx=407 gdext=32/32 dev_diag=0",
            "4 scenarios matched hashmap_order_truth.jsonl with 0 conservation gaps and 0 server/search/business diffs",
        ]
    )
    p, r, _ = parse_hashmap_order_result(hm_good, rc=0, timed_out=False, expected_scenarios=expected_hm, strict_main=True)
    ok(p and not r, f"hashmap_order positive failed: {r}")
    if negative:
        hm_missing = "\n".join(hm_good.splitlines()[:-2]) + "\nTraceFailure: signal 11 at offset 0x412340 phase=m1_play_active"
        p, r, d = parse_hashmap_order_result(hm_missing, rc=1, timed_out=False, expected_scenarios=expected_hm)
        ok(
            not p and "p3_bot_case1" in d["missing_scenarios"] and len(d["signal_or_offset_lines"]) == 1,
            f"hashmap_order crash/missing scenario not rejected: {r}, {d}",
        )

    # 4. Positive + negative controls for C-32 / C-34 audio_frame, audio_exit, replay_scene
    af_good = "\n".join(
        [
            "flat original ['pop.mp3', 'explosion.mp3', 'humm', 'spark.mp3', 'unpop.mp3']",
            "rejected 5 frame deletions and 6 shifted callbacks",
            "flat original 24 direct weak callbacks matched to root frames",
            "flat original ok 4991 stereo frames",
            "flat rebuilt ['pop.mp3', 'explosion.mp3', 'humm', 'spark.mp3', 'unpop.mp3']",
            "rejected 5 frame deletions and 6 shifted callbacks",
            "flat rebuilt 24 direct weak callbacks matched to root frames",
            "flat rebuilt ok 4991 stereo frames",
            "flat 4991 common stereo frames matched bit for bit",
            "slope original ['pop.mp3', 'explosion.mp3', 'humm', 'spark.mp3', 'unpop.mp3']",
            "rejected 5 frame deletions and 6 shifted callbacks",
            "slope original 24 direct weak callbacks matched to root frames",
            "slope original ok 10879 stereo frames",
            "slope rebuilt ['pop.mp3', 'explosion.mp3', 'humm', 'spark.mp3', 'unpop.mp3']",
            "rejected 5 frame deletions and 6 shifted callbacks",
            "slope rebuilt 24 direct weak callbacks matched to root frames",
            "slope rebuilt ok 10879 stereo frames",
            "slope 10879 common stereo frames matched bit for bit",
        ]
    )
    p, r, _ = parse_audio_frame_result(af_good, rc=0, timed_out=False, ui_only=False, negative=True)
    ok(p and not r, f"audio_frame positive failed: {r}")
    p, r, _ = parse_audio_frame_result(af_good, rc=0, timed_out=False, ui_only=True, negative=False)
    ok(p and not r, f"audio_frame ui_only positive failed: {r}")
    if negative:
        p, r, _ = parse_audio_frame_result(
            af_good.replace("'spark.mp3', ", "", 1), rc=0, timed_out=False, ui_only=True, negative=False
        )
        ok(not p, "audio_frame ui_only missing spark.mp3 not rejected")
        p, r, d = parse_audio_frame_result(af_good + "\nLive audio after teardown: [['pop.mp3'], 1]", rc=0, timed_out=False, negative=True)
        ok(not p and d["audio_leak_or_timeout"], "audio_frame leak not rejected")
        p, r, d = parse_audio_frame_result(af_good.replace("slope 10879 common stereo frames matched bit for bit", ""), rc=0, timed_out=False, negative=True)
        ok(not p and any("slope" in x for x in r), "audio_frame missing slope PCM not rejected")

    ae_good = "\n".join(
        [
            "original 5 snapshots, same generator after 221 frames in lobby, released on replay start (2 queued without a client)",
            "rebuilt 5 snapshots, same generator after 221 frames in lobby, released on replay start (2 queued without a client)",
        ]
    )
    p, r, _ = parse_audio_exit_result(ae_good, rc=0, timed_out=False)
    ok(p and not r, f"audio_exit positive failed: {r}")
    if negative:
        p, r, _ = parse_audio_exit_result(ae_good + "\nprevious playback still alive", rc=0, timed_out=False)
        ok(not p, "audio_exit leaked playback not rejected")

    rs_good = "\n".join(
        [
            "LifeInfo absent: layer creation order and both visibility checkpoints matched",
            "LifeInfo late: layer creation order and both visibility checkpoints matched",
            "LifeInfo dead: layer creation order and both visibility checkpoints matched",
            "1782640359 15 replay UI samples matched",
            "1782640520 15 replay UI samples matched",
            "1782640836 15 replay UI samples matched",
            "1782640520: all five streams released in 16 runs per client",
        ]
    )
    p, r, _ = parse_replay_scene_result(rs_good, rc=0, timed_out=False, check_life=True, check_teardown=True)
    ok(p and not r, f"replay_scene positive failed: {r}")
    if negative:
        p, r, _ = parse_replay_scene_result(rs_good.replace("1782640520: all five streams released in 16 runs per client", ""), rc=0, timed_out=False, check_life=True, check_teardown=True)
        ok(not p, "replay_scene missing teardown not rejected")

    # 5. Positive + negative controls for C-35 selftest (including ANSI polygon error despite rc=0)
    st_good = "\n".join(
        [
            "@@SELFTEST_GROUP boot checks=10 fails=0 skips=0 total=10",
            "@@SELFTEST_GROUP fire_fx checks=20 fails=0 skips=0 total=30",
            "@@SELFTEST_GROUP play_flow checks=30 fails=0 skips=0 total=60",
            "@@SELFTEST_COVERAGE groups=3 checks=60 expected=60 missing=0(claimed 0 / degraded 0 / silent 0)",
            "SELFTEST 60 passed, 0 failed",
            "@@SELFTEST_DONE code=0",
        ]
    )
    p, r, d = parse_selftest_result(st_good, rc=0, timed_out=False, watched=False)
    ok(p and not r and d["polygon_error_count"] == 0, f"selftest positive failed: {r}")
    if negative:
        st_poly = st_good.replace(
            "@@SELFTEST_GROUP play_flow",
            f"\x1b[31mERROR: {POLYGON_ERROR}\x1b[0m\n@@SELFTEST_GROUP play_flow",
        )
        p, r, d = parse_selftest_result(st_poly, rc=0, timed_out=False, watched=False)
        ok(
            not p
            and d["polygon_error_count"] == 1
            and d["polygon_error_contexts"][0]["previous_group_end"] == "fire_fx"
            and d["polygon_error_contexts"][0]["next_group_end"] == "play_flow",
            f"selftest ANSI polygon error not rejected with group context: {r}, {d}",
        )

    # 6. Loopback isolation + report validator negative controls
    if negative:
        rejected_iface = False
        try:
            resolve_isolation_mode("verify-lo", ifaces=["lo", "eth0"], unshare_ok=False)
        except RuntimeError:
            rejected_iface = True
        ok(rejected_iface, "non-loopback interface list was not rejected")

        rep = summarize_report(
            [
                {
                    "trial_id": "t1", "campaign": "c35_selftest_uninstrumented", "conflicts": ["C-35"],
                    "trial_index": 1, "rc": 0, "passed": True, "timed_out": False,
                    "failure_reasons": [], "parsed": {"polygon_error_count": 0},
                },
                {
                    "trial_id": "t2", "campaign": "c35_selftest_uninstrumented", "conflicts": ["C-35"],
                    "trial_index": 2, "rc": 0, "passed": False, "timed_out": False,
                    "failure_reasons": ["polygon triangulation error(s) detected: count=2"],
                    "parsed": {"polygon_error_count": 2},
                },
            ],
            {"git_head": "HEAD", "isolation_mode": "pre-isolated-loopback-only", "ifaces": ["lo"]},
        )
        validate_forensic_report(rep, repo_root=REPO_ROOT)
        ok(
            rep["totals"]["passed"] == 1
            and rep["totals"]["failed"] == 1
            and rep["totals"]["all_passed"] is False
            and rep["campaigns"]["c35_selftest_uninstrumented"]["polygon_errors_total"] == 2
            and rep["campaigns"]["c35_selftest_uninstrumented"]["trials_with_polygon_errors"] == 1,
            f"non-swallowing aggregator contract violated: {rep}",
        )

        # Forged all_passed=True and bool count must be rejected by validate_forensic_report
        for label, mutator in (
            ("forged_all_passed", lambda x: x["totals"].__setitem__("all_passed", True)),
            ("bool_total", lambda x: x["totals"].__setitem__("passed", True)),
            ("forged_trial_pass_on_poly", lambda x: (x["trials"][1].__setitem__("passed", True), x["trials"][1].__setitem__("failure_reasons", []))),
            ("bogus_git_head", lambda x: x["meta"].__setitem__("git_head", "deadbeef" * 5)),
            ("non_lo_iface", lambda x: x["meta"].__setitem__("ifaces", ["lo", "eth0"])),
            (
                "tampered_forensics_rollup",
                lambda x: x["forensics"]["c35_polygon_incidence"].__setitem__("watched_polygon_errors", 999),
            ),
            (
                "bool_in_forensics_rollup",
                lambda x: x["forensics"]["c35_polygon_incidence"].__setitem__("uninstrumented_polygon_trials", True),
            ),
        ):
            bad_rep = json.loads(json.dumps(rep))
            mutator(bad_rep)
            rejected = False
            try:
                validate_forensic_report(bad_rep, repo_root=REPO_ROOT)
            except ValueError:
                rejected = True
            ok(rejected, f"validate_forensic_report failed to reject {label}")

    return {"ok": True, "checks_passed": checks_passed, "negative": negative}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-contract", action="store_true", help="Run fast deterministic contract checks")
    mode.add_argument("--check-report", type=Path, help="Validate an existing forensic JSON report")
    mode.add_argument("--run", action="store_true", help="Execute live loopback-isolated paired stress campaigns")
    ap.add_argument("--negative", action="store_true", help="Include negative controls with --check-contract")
    ap.add_argument("--debug-client", type=Path, help="Staged Godot client directory with debug gdext-bindings .so")
    ap.add_argument("--player-client", type=Path, help="Staged Godot client directory with release player-build .so")
    ap.add_argument("--server", type=Path, help="Path to compiled serve_match binary")
    ap.add_argument("--work-dir", type=Path, help="Private working directory for logs/staging (defaults to temp dir)")
    ap.add_argument("--out-json", type=Path, help="Output JSON forensic report path")
    ap.add_argument("--out-md", type=Path, help="Output Markdown forensic summary path")
    ap.add_argument("--campaigns", default="c28,c29,c30,c32,c34,c35", help="Comma-separated campaigns to run")
    ap.add_argument("--isolation", choices=("auto", "unshare", "verify-lo"), default="auto")
    ap.add_argument("--parallel-groups", action="store_true", help="Run disjoint campaign groups concurrently")
    ap.add_argument("--n-c28", type=int, default=5)
    ap.add_argument("--n-c29", type=int, default=5)
    ap.add_argument("--n-c30", type=int, default=5)
    ap.add_argument("--n-c32", type=int, default=5)
    ap.add_argument("--n-c34", type=int, default=5)
    ap.add_argument("--n-c35", type=int, default=5)
    ap.add_argument("--timeout-s", type=float, default=300.0)
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)

    if args.check_contract:
        res = run_contract_self_check(negative=args.negative)
        print(json.dumps(res, sort_keys=True))
        return 0

    if args.check_report is not None:
        report = json.loads(args.check_report.read_text(encoding="utf-8"))
        validate_forensic_report(report, repo_root=REPO_ROOT)
        print(
            json.dumps(
                {
                    "ok": True,
                    "report": str(args.check_report),
                    "totals": report["totals"],
                    "isolation_mode": report["meta"]["isolation_mode"],
                },
                sort_keys=True,
            )
        )
        return 0

    ref_dir = resolve_reference_dir(REPO_ROOT)
    venv_python = ref_dir / "venv/bin/python"
    godot_bin = ref_dir / "godot/Godot_v4.7.2-stable_linux.x86_64"
    for label, path in (("venv python", venv_python), ("Godot 4.7.2", godot_bin)):
        if not path.is_file():
            raise SystemExit(f"error: missing {label} at {path}")
    if not args.debug_client or not (args.debug_client / "libgw2_rebuild.so").is_file():
        raise SystemExit("error: --debug-client with libgw2_rebuild.so is required for --run")
    if not args.player_client or not (args.player_client / "libgw2_rebuild.so").is_file():
        raise SystemExit("error: --player-client with libgw2_rebuild.so is required for --run")
    if not args.server or not args.server.is_file():
        raise SystemExit("error: --server path to serve_match binary is required for --run")

    valid_campaigns = {"c28", "c29", "c30", "c32", "c34", "c35"}
    selected = {c.strip() for c in args.campaigns.split(",") if c.strip()}
    unknown = selected - valid_campaigns
    if not selected or unknown:
        raise SystemExit(f"error: invalid --campaigns {args.campaigns!r}; allowed={sorted(valid_campaigns)}")

    isolation_mode = resolve_isolation_mode(args.isolation)
    work_dir = args.work_dir.resolve() if args.work_dir else Path(tempfile.mkdtemp(prefix="gw2-c28-c42-"))
    work_dir.mkdir(parents=True, exist_ok=True)

    cfg = LiveConfig(
        venv_python=venv_python,
        godot_bin=godot_bin,
        ref_dir=ref_dir,
        debug_client=args.debug_client.resolve(),
        player_client=args.player_client.resolve(),
        server_bin=args.server.resolve(),
        isolation_mode=isolation_mode,
        work_dir=work_dir,
        campaigns=selected,
        n_c28=args.n_c28,
        n_c29=args.n_c29,
        n_c30=args.n_c30,
        n_c32=args.n_c32,
        n_c34=args.n_c34,
        n_c35=args.n_c35,
        timeout_s=args.timeout_s,
        parallel_groups=args.parallel_groups,
    )
    report = run_live_campaigns(cfg)
    validate_forensic_report(report, repo_root=REPO_ROOT)
    md = render_markdown_summary(report)

    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.out_md:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md, encoding="utf-8")

    print(
        f"SUMMARY total={report['totals']['total']} passed={report['totals']['passed']} "
        f"failed={report['totals']['failed']} isolation={isolation_mode}",
        flush=True,
    )
    return 0 if report["totals"]["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
