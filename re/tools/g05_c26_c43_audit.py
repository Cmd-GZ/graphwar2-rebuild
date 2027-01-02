#!/usr/bin/env python3
"""Standalone G05 verifier for C-26, C-43, and 16-client §120/§121 closure.

Supports:
  --check            Run static/offline invariants and §120 comparator negative controls.
  --negative         Run negative-control mutation suites across C-26, C-43, §120, §121.
  --live             Run live paired loopback-only checks against original Linux 2.0.60
                     and a staged player-build client (--client <dir>).
                     Optionally select subsets with --c26, --c43, --s121, and --gdb.

Safe under `python3 -O -B`: contains zero bare `assert` statements and zero hardcoded
host paths. Resolves `.reference` via `re/tools/ref_paths.py`.
"""

from __future__ import annotations

import argparse
import concurrent.futures
from contextlib import redirect_stderr
from copy import deepcopy
import gzip
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from ref_paths import resolve_reference_dir  # noqa: E402

ORIGINAL_FILES = {
    "Graphwar.pck": "24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a",
    "libgraphwarrust.so": "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
}
PINNED_REPLAY_NAME = "1783012445"
PINNED_REPLAY_SHA256 = "756b4f38a977787b03fd206c37bdd0ad094cc40ed1f6c93434667286c4663820"
TEN_SKINS = (
    "blue",
    "gray",
    "pink",
    "purple",
    "red",
    "green",
    "yellow",
    "brown",
    "arrow",
    "calico",
)
EXPECTED_C26_OOM_MARKER = "Message queue out of memory"
EXPECTED_C26_SIGSEGV_RC = -11
EXPECTED_C26_CRASH_RIP = 0x461EE95


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


def _require_loopback_only() -> None:
    ifaces = {name for _, name in socket.if_nameindex()}
    require(
        ifaces == {"lo"},
        f"loopback-only network namespace required (only 'lo'), found {sorted(ifaces)}",
    )


# ---------------------------------------------------------------------------
# Pillar 1: C-26 (64x64 PlayScreen narrow-viewport oscillation & OOM SIGSEGV)
# ---------------------------------------------------------------------------


def extra_options_fits(width: float, height: float = 72.0, bar_height: float = 40.0) -> bool:
    """Exact visibility predicate from recovered ExtraOptionsHBox.gd."""
    return (height - width / 1.66667) >= bar_height


def verify_c26_source_formula(repo_root: Path = REPO_ROOT) -> dict:
    """Verify the original ExtraOptionsHBox.gd oscillation formula and width boundary."""
    view_path = repo_root / "re" / "recovered-src" / "ExtraOptionsHBox.gd"
    src = view_path.read_text(encoding="utf-8")
    require("plane_container.item_rect_changed.connect(_on_size_changed)" in src, "missing item_rect_changed connect")
    require("update_sizes.call_deferred()" in src, "missing deferred update_sizes")
    require("plane_container.size.x / 1.66667" in src, "missing 1.66667 divisor")
    require("if extra_y >= self.custom_minimum_size.y:" in src, "missing visibility threshold branch")

    # Mathematical boundary at height=72, bar_height=40:
    # 72 - w / 1.66667 >= 40  <=>  w <= 32 * 1.66667 = 53.33344
    fits_53 = extra_options_fits(53.0)
    fits_54 = extra_options_fits(54.0)
    natural_bar_w = 4 * 11 + 3 * 4  # 4 buttons (min 11 px) + 3 gaps (4 px) = 56 px
    fits_56 = extra_options_fits(float(natural_bar_w))
    require(fits_53 is True, "expected width=53 to satisfy visibility predicate")
    require(fits_54 is False, "expected width=54 to fail visibility predicate")
    require(natural_bar_w == 56 and fits_56 is False, "expected natural 56 px bar to exceed threshold")
    return {
        "fits_53": fits_53,
        "fits_54": fits_54,
        "natural_bar_width": natural_bar_w,
        "fits_natural": fits_56,
        "oscillation_possible": extra_options_fits(23.0) and not fits_56,
    }


def _is_strict_int(val) -> bool:
    return type(val) is int


def verify_c26_results(report: dict) -> dict:
    """Validate C-26 live findings across original, rebuilt, and pure-Godot zero-Rust runs."""
    require(isinstance(report, dict), "c26 report must be a dict")
    for side in ("original", "rebuilt"):
        s = report.get(side)
        require(isinstance(s, dict), f"c26 missing side {side}")
        raw = s.get("unintervened_64x64")
        require(isinstance(raw, dict), f"c26 {side} missing unintervened_64x64")
        require(
            _is_strict_int(raw.get("returncode")) and raw.get("returncode") == EXPECTED_C26_SIGSEGV_RC,
            f"c26 {side} expected SIGSEGV ({EXPECTED_C26_SIGSEGV_RC}), got {raw.get('returncode')}",
        )
        require(
            EXPECTED_C26_OOM_MARKER in str(raw.get("oom_line", "")),
            f"c26 {side} missing MessageQueue OOM marker: {raw}",
        )
        bounds = s.get("boundaries")
        require(isinstance(bounds, dict), f"c26 {side} missing boundaries")
        for key, exp_w, exp_vis in (
            ("min53", 56, False),
            ("min54", 54, False),
            ("800x600", 511, True),
        ):
            b = bounds.get(key)
            require(isinstance(b, dict), f"c26 {side} missing boundary {key}")
            require(
                _is_strict_int(b.get("returncode")) and b.get("returncode") == 0 and b.get("survived") is True,
                f"c26 {side} {key} did not survive: {b}",
            )
            require(_is_strict_int(b.get("sig_count")) and b["sig_count"] >= 0, f"c26 {side} {key} invalid sig_count")
            require(
                type(b.get("outer_w")) in (int, float) and int(round(float(b["outer_w"]))) == exp_w,
                f"c26 {side} {key} outer_w={b.get('outer_w')} != {exp_w}",
            )
            require(b.get("extra_visible") is exp_vis, f"c26 {side} {key} extra_visible={b.get('extra_visible')} != {exp_vis}")

        gdb_info = s.get("gdb")
        if gdb_info is not None:
            require(isinstance(gdb_info, dict), f"c26 {side} invalid gdb record")
            require(
                _is_strict_int(gdb_info.get("so_frames")) and gdb_info["so_frames"] == 0,
                f"c26 {side} unexpected .so frame in crash stack: {gdb_info}",
            )
            require(
                _is_strict_int(gdb_info.get("engine_frames")) and gdb_info["engine_frames"] >= 15,
                f"c26 {side} expected full Godot engine stack, got {gdb_info}",
            )
            require(
                _is_strict_int(gdb_info.get("crash_rip")) and gdb_info["crash_rip"] == EXPECTED_C26_CRASH_RIP,
                f"c26 {side} unexpected crash RIP {gdb_info.get('crash_rip')}",
            )

    # Paired boundary parity between original and rebuilt
    for key in ("min53", "min54", "800x600"):
        o_b = report["original"]["boundaries"][key]
        r_b = report["rebuilt"]["boundaries"][key]
        require(
            o_b.get("sig_count") == r_b.get("sig_count")
            and o_b.get("outer_w") == r_b.get("outer_w")
            and o_b.get("extra_visible") == r_b.get("extra_visible"),
            f"c26 paired boundary mismatch on {key}: orig={o_b} rebuilt={r_b}",
        )
    if report["original"].get("gdb") and report["rebuilt"].get("gdb"):
        require(
            report["original"]["gdb"].get("bt_addrs") == report["rebuilt"]["gdb"].get("bt_addrs"),
            "c26 GDB engine backtrace addresses diverged between original and rebuilt",
        )

    pure = report.get("pure_godot_zero_rust")
    require(isinstance(pure, dict), "c26 missing pure_godot_zero_rust control")
    require(
        _is_strict_int(pure.get("returncode"))
        and pure.get("returncode") == EXPECTED_C26_SIGSEGV_RC
        and EXPECTED_C26_OOM_MARKER in str(pure.get("oom_line", "")),
        f"c26 pure-Godot zero-Rust control did not reproduce OOM SIGSEGV: {pure}",
    )
    return {"ok": True, "sides": ["original", "rebuilt", "pure_godot_zero_rust"]}


def sample_valid_c26_report() -> dict:
    base_bounds = {
        "min53": {"returncode": 0, "survived": True, "sig_count": 19, "outer_w": 56.0, "extra_visible": False},
        "min54": {"returncode": 0, "survived": True, "sig_count": 9, "outer_w": 54.0, "extra_visible": False},
        "800x600": {"returncode": 0, "survived": True, "sig_count": 12, "outer_w": 511.0, "extra_visible": True},
    }
    gdb = {
        "crash_rip": EXPECTED_C26_CRASH_RIP,
        "engine_frames": 21,
        "so_frames": 0,
        "bt_addrs": [0x461EE95, 0x490DD49, 0x4E6C55B],
    }
    side = {
        "unintervened_64x64": {
            "returncode": EXPECTED_C26_SIGSEGV_RC,
            "oom_line": "Failed method: Control::_update_minimum_size. Message queue out of memory.",
        },
        "boundaries": deepcopy(base_bounds),
        "gdb": deepcopy(gdb),
    }
    return {
        "original": deepcopy(side),
        "rebuilt": deepcopy(side),
        "pure_godot_zero_rust": {
            "returncode": EXPECTED_C26_SIGSEGV_RC,
            "oom_line": "Failed method: Container::_sort_children. Message queue out of memory.",
        },
    }


def run_c26_negative_controls() -> dict:
    base = sample_valid_c26_report()
    verify_c26_results(base)

    def mutate_wrong_rc(d):
        d["rebuilt"]["unintervened_64x64"]["returncode"] = 0

    def mutate_missing_oom(d):
        d["original"]["unintervened_64x64"]["oom_line"] = "timeout"

    def mutate_so_frame(d):
        d["rebuilt"]["gdb"]["so_frames"] = 1

    def mutate_boundary_vis(d):
        d["original"]["boundaries"]["min54"]["extra_visible"] = True
        d["rebuilt"]["boundaries"]["min54"]["extra_visible"] = True

    def mutate_sig_drift(d):
        d["rebuilt"]["boundaries"]["min53"]["sig_count"] = 20

    def mutate_pure_godot_pass(d):
        d["pure_godot_zero_rust"]["returncode"] = 0

    cases = (
        ("wrong_exit_code", mutate_wrong_rc),
        ("missing_oom_marker", mutate_missing_oom),
        ("rust_so_frame_in_crash", mutate_so_frame),
        ("min54_extra_visible", mutate_boundary_vis),
        ("paired_sig_count_drift", mutate_sig_drift),
        ("pure_godot_did_not_reproduce", mutate_pure_godot_pass),
    )
    rejected = []
    for name, fn in cases:
        cand = deepcopy(base)
        fn(cand)
        failed = False
        try:
            verify_c26_results(cand)
        except ValueError:
            failed = True
        require(failed, f"c26 negative control {name!r} falsely passed")
        rejected.append(name)
    return {"ok": True, "rejected": rejected}


# ---------------------------------------------------------------------------
# Pillar 2: C-43 (Campaign level_10 & adjacent obstacle levels readiness)
# ---------------------------------------------------------------------------


def verify_c43_results(report: dict, *, max_ready_ms: int = 3000) -> dict:
    """Validate paired warm & cold campaign level-switch readiness across both binaries."""
    require(isinstance(report, dict), "c43 report must be a dict")
    summary: dict[str, dict] = {}
    for side in ("original", "rebuilt"):
        s = report.get(side)
        require(isinstance(s, dict), f"c43 missing side {side}")
        side_summary: dict[str, dict] = {}
        for mode in ("warm", "cold"):
            rows = s.get(mode)
            require(isinstance(rows, list) and len(rows) > 0, f"c43 {side} {mode} empty")
            by_lvl: dict[str, list[dict]] = {}
            for row in rows:
                require(isinstance(row, dict), f"c43 {side} {mode} bad row")
                lvl = row.get("level")
                require(isinstance(lvl, str) and lvl.startswith("level_"), f"c43 invalid level {lvl!r}")
                require(row.get("popup_ok") is True, f"c43 {side} {mode} {lvl} JoinLevelPopUp not shown")
                require(row.get("timed_out") is False, f"c43 {side} {mode} {lvl} timed out: {row}")
                play_ms = row.get("play_ms")
                play_f = row.get("play_f")
                ents_f = row.get("ents_f")
                obs_f = row.get("obs_f")
                final_ents = row.get("final_ents")
                final_occ = row.get("final_occ")
                require(
                    _is_strict_int(play_ms) and 0 <= play_ms < max_ready_ms,
                    f"c43 {side} {mode} {lvl} play_ms out of range: {play_ms}",
                )
                require(_is_strict_int(play_f) and play_f >= 1, f"c43 {side} {mode} {lvl} invalid play_f: {play_f}")
                require(
                    _is_strict_int(ents_f) and ents_f == play_f,
                    f"c43 {side} {mode} {lvl} entity readiness frame {ents_f} != play_f {play_f}",
                )
                if lvl == "level_0":
                    require(
                        _is_strict_int(final_occ) and final_occ == 0,
                        f"c43 {side} {mode} level_0 expected 0 obstacle pixels, got {final_occ}",
                    )
                    require(
                        _is_strict_int(final_ents) and final_ents == 4,
                        f"c43 {side} {mode} level_0 expected 4 sprites, got {final_ents}",
                    )
                else:
                    require(
                        _is_strict_int(final_occ) and final_occ > 0,
                        f"c43 {side} {mode} {lvl} expected >0 obstacle texture pixels, got {final_occ}",
                    )
                    require(
                        _is_strict_int(obs_f) and obs_f == play_f,
                        f"c43 {side} {mode} {lvl} obstacle texture frame {obs_f} != play_f {play_f}",
                    )
                    if lvl == "level_10":
                        require(
                            _is_strict_int(final_ents) and final_ents == 5,
                            f"c43 {side} {mode} level_10 expected 5 sprites, got {final_ents}",
                        )
                    else:
                        require(
                            _is_strict_int(final_ents) and final_ents >= 9,
                            f"c43 {side} {mode} {lvl} expected >=9 sprites, got {final_ents}",
                        )
                by_lvl.setdefault(lvl, []).append(row)
            require("level_10" in by_lvl, f"c43 {side} {mode} missing level_10 trials")
            mode_stats = {}
            for lvl, grp in sorted(by_lvl.items()):
                pms = [r["play_ms"] for r in grp]
                pfs = [r["play_f"] for r in grp]
                occs = [r["final_occ"] for r in grp]
                mode_stats[lvl] = {
                    "n": len(grp),
                    "timeouts": 0,
                    "play_ms_min": min(pms),
                    "play_ms_p50": round(float(statistics.median(pms)), 1),
                    "play_ms_max": max(pms),
                    "play_f_min": min(pfs),
                    "play_f_max": max(pfs),
                    "occ_min": min(occs),
                    "occ_max": max(occs),
                }
            side_summary[mode] = mode_stats
        summary[side] = side_summary
    return {"ok": True, "summary": summary}


def sample_valid_c43_report() -> dict:
    row0 = {
        "idx": 0, "level": "level_0", "popup_ok": True, "click_ms": 0,
        "play_ms": 220, "play_f": 2, "ents_ms": 220, "ents_f": 2,
        "obs_ms": -1, "obs_f": -1, "final_ents": 4, "final_occ": 0, "timed_out": False,
    }
    row10 = {
        "idx": 1, "level": "level_10", "popup_ok": True, "click_ms": 0,
        "play_ms": 420, "play_f": 2, "ents_ms": 420, "ents_f": 2,
        "obs_ms": 420, "obs_f": 2, "final_ents": 5, "final_occ": 96967, "timed_out": False,
    }
    row9 = {
        "idx": 2, "level": "level_9", "popup_ok": True, "click_ms": 0,
        "play_ms": 410, "play_f": 2, "ents_ms": 410, "ents_f": 2,
        "obs_ms": 410, "obs_f": 2, "final_ents": 9, "final_occ": 62100, "timed_out": False,
    }
    side = {"warm": [row0, row10, row9], "cold": [deepcopy(row10)]}
    return {"original": deepcopy(side), "rebuilt": deepcopy(side)}


def run_c43_negative_controls() -> dict:
    base = sample_valid_c43_report()
    verify_c43_results(base)

    def mut_timeout(d):
        d["rebuilt"]["warm"][1]["timed_out"] = True

    def mut_over_3s(d):
        d["rebuilt"]["cold"][0]["play_ms"] = 3050

    def mut_empty_mask(d):
        d["rebuilt"]["warm"][1]["final_occ"] = 0

    def mut_delayed_tex(d):
        d["original"]["warm"][1]["obs_f"] = 5

    def mut_no_popup(d):
        d["rebuilt"]["warm"][0]["popup_ok"] = False

    def mut_wrong_ents(d):
        d["rebuilt"]["warm"][1]["final_ents"] = 2

    cases = (
        ("timeout_flag", mut_timeout),
        ("latency_exceeds_3000ms", mut_over_3s),
        ("zero_obstacle_texture_pixels", mut_empty_mask),
        ("delayed_obstacle_texture_frame", mut_delayed_tex),
        ("missing_join_level_popup", mut_no_popup),
        ("wrong_level10_entity_count", mut_wrong_ents),
    )
    rejected = []
    for name, fn in cases:
        cand = deepcopy(base)
        fn(cand)
        failed = False
        try:
            verify_c43_results(cand)
        except ValueError:
            failed = True
        require(failed, f"c43 negative control {name!r} falsely passed")
        rejected.append(name)
    return {"ok": True, "rejected": rejected}


# ---------------------------------------------------------------------------
# Pillar 3A: 16-client §120 full-screen comparator negative-control audit
# ---------------------------------------------------------------------------


def audit_s120_negative_controls() -> dict:
    """Exercise frame_diff.main() across missing-frame, wrong-size, swapped-screen, and diff cases."""
    import numpy as np
    from PIL import Image
    import frame_diff as diff
    import frame_capture as fc

    def make_png(size: tuple[int, int] = (1920, 1160), fill=(0, 0, 0)) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", size, fill).save(buf, format="PNG")
        return buf.getvalue()

    def make_pixels_png(n: int, value: int = 1) -> bytes:
        img = Image.new("RGB", (1920, 1160), (0, 0, 0))
        rows, rem = divmod(n, 1920)
        if rows:
            img.paste((0, 0, value), (0, 0, 1920, rows))
        if rem:
            img.paste((0, 0, value), (0, rows, rem, rows + 1))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    def make_block_shift_png(delta: int) -> bytes:
        arr = np.zeros((1160, 1920, 3), dtype=np.uint8)
        # Single top-left 6x4 block is [0:290, 0:320]
        arr[0:290, 0:320, 0] = delta
        buf = io.BytesIO()
        Image.fromarray(arr, mode="RGB").save(buf, format="PNG")
        return buf.getvalue()

    def build_manifest(side: str, screens: tuple[str, ...]) -> dict:
        plan = fc.steps_for("campaign", side)
        steps = []
        frames = []
        t = 4.0
        for name, actions in plan:
            for act in actions:
                kind, *rest = act
                row = {"screen": name, "action": kind}
                if kind in ("click", "hold"):
                    row["xy"] = list(rest[0])
                    row["settle_s"] = rest[-1]
                    if kind == "hold":
                        row["hold_s"] = rest[1]
                    t += rest[-1] + (rest[1] if kind == "hold" else 0)
                elif kind == "wait":
                    row["seconds"] = rest[0]
                    t += rest[0]
                steps.append(row)
            if name in screens:
                for idx in (1, 2, 3):
                    frames.append(
                        {
                            "screen": name,
                            "index": idx,
                            "file": f"{name}_{idx}.png",
                            "t_rel_s": round(t + (idx - 1) * fc.FRAME_GAP_S, 3),
                        }
                    )
            t += 2 * fc.FRAME_GAP_S + 0.5
        return {
            "flow": "campaign",
            "side": side,
            "ok": True,
            "frames_per_screen": 3,
            "frame_gap_s": fc.FRAME_GAP_S,
            "settle_boot_s": 4.0,
            "frame_clock": "monotonic",
            "renderer": "Synthetic - Using Device 0",
            "msaa_2d_unsupported": False,
            "game_args": [],
            "steps": steps,
            "frames": frames,
        }

    def put_frame(root: Path, rec: dict, data: bytes) -> None:
        (root / "frames" / rec["file"]).write_bytes(data)
        rec["bytes"] = len(data)
        rec["sha256"] = sha256(data).hexdigest()

    black = make_png(fill=(0, 0, 0))
    blue_screen = make_png(fill=(10, 40, 120))
    small = make_png(size=(960, 580), fill=(0, 0, 0))

    results: dict[str, int] = {}

    def run_case(label: str, mutate_fn, expected_rc: int, screens: str = "menu,prep", extra_args: tuple[str, ...] = ()) -> None:
        with tempfile.TemporaryDirectory(prefix="gw2-s120-") as tmp:
            base = Path(tmp)
            orig, mine = base / "orig", base / "mine"
            (orig / "frames").mkdir(parents=True)
            (mine / "frames").mkdir(parents=True)
            ma = build_manifest("original", ("menu", "prep"))
            mb = build_manifest("ours", ("menu", "prep"))
            for m, root in ((ma, orig), (mb, mine)):
                for rec in m["frames"]:
                    blob = black if rec["screen"] == "menu" else blue_screen
                    put_frame(root, rec, blob)
            if mutate_fn is not None:
                mutate_fn(orig, mine, ma, mb)
            (orig / "manifest.json").write_text(json.dumps(ma), encoding="utf-8")
            (mine / "manifest.json").write_text(json.dumps(mb), encoding="utf-8")
            args = [
                "--orig", str(orig),
                "--mine", str(mine),
                "--out", str(base / "out.tsv"),
                "--json", str(base / "out.json"),
                "--screens", screens,
                *extra_args,
            ]
            buf = io.StringIO()
            with redirect_stderr(buf):
                rc = diff.main(args)
            report = json.loads((base / "out.json").read_text(encoding="utf-8"))
            require(
                rc == expected_rc and report.get("exit_code") == expected_rc,
                f"s120 case {label!r}: expected rc={expected_rc}, got rc={rc} report_rc={report.get('exit_code')} log={buf.getvalue()}",
            )
            results[label] = rc

    # Baseline identical pair must pass (rc=0)
    run_case("baseline_identical_pass", None, 0)

    # 1. Missing frame controls (frame 1, 2, or 3 missing on either side -> rc=2)
    run_case("missing_frame_1_mine", lambda o, m, ma, mb: (m / "frames" / "menu_1.png").unlink(), 2)
    run_case("missing_frame_2_mine", lambda o, m, ma, mb: (m / "frames" / "menu_2.png").unlink(), 2)
    run_case("missing_frame_3_orig", lambda o, m, ma, mb: (o / "frames" / "prep_3.png").unlink(), 2)

    # 2. Wrong dimensions controls (valid PNG + updated hash, non-1920x1160 -> rc=2)
    run_case("wrong_dimensions_mine", lambda o, m, ma, mb: put_frame(m, mb["frames"][0], small), 2)
    run_case("wrong_dimensions_orig", lambda o, m, ma, mb: put_frame(o, ma["frames"][0], small), 2)
    run_case(
        "wrong_dimensions_both",
        lambda o, m, ma, mb: (put_frame(o, ma["frames"][0], small), put_frame(m, mb["frames"][0], small)),
        2,
    )

    # 3. Swapped screen controls:
    # 3a. Raw file swap without updating manifest hashes -> rc=2
    def swap_raw_files(o, m, ma, mb):
        a = (m / "frames" / "menu_1.png").read_bytes()
        b = (m / "frames" / "prep_1.png").read_bytes()
        (m / "frames" / "menu_1.png").write_bytes(b)
        (m / "frames" / "prep_1.png").write_bytes(a)

    run_case("swapped_screen_files_raw", swap_raw_files, 2)

    # 3b. Swapped screen pixel content with rewritten valid manifest hashes -> rc=1 (pixel diff caught!)
    def swap_content_rehashed(o, m, ma, mb):
        put_frame(m, mb["frames"][0], blue_screen)
        put_frame(m, mb["frames"][3], black)

    run_case("swapped_screen_content_rehashed", swap_content_rehashed, 1)

    # 3c. Swapped screen order in manifest -> rc=2
    def swap_manifest_order(o, m, ma, mb):
        mb["frames"] = mb["frames"][3:] + mb["frames"][:3]

    run_case("swapped_screen_manifest_order", swap_manifest_order, 2)

    # 4. Non-zero diff controls (exact boundaries, masked max-diff>8, L2 block diff, full mask):
    p_2227 = make_pixels_png(2227, 1)
    p_2228 = make_pixels_png(2228, 1)
    p_1px_ch9 = make_pixels_png(1, 9)
    p_l2_block = make_block_shift_png(3)

    run_case("l3_boundary_2227px_ch1_pass", lambda o, m, ma, mb: put_frame(m, mb["frames"][0], p_2227), 0, screens="menu")
    run_case("l3_boundary_2228px_ch1_fail", lambda o, m, ma, mb: put_frame(m, mb["frames"][0], p_2228), 1, screens="menu")
    run_case("nonzero_1px_ch9_unmasked_fail", lambda o, m, ma, mb: put_frame(m, mb["frames"][0], p_1px_ch9), 1, screens="menu")
    run_case(
        "nonzero_1px_ch9_inside_mask_fail",
        lambda o, m, ma, mb: put_frame(m, mb["frames"][0], p_1px_ch9),
        1,
        screens="menu",
        extra_args=("--exclude-rect", "0,0,10,10"),
    )
    run_case("nonzero_l2_single_block_fail", lambda o, m, ma, mb: put_frame(m, mb["frames"][0], p_l2_block), 1, screens="menu")
    run_case(
        "full_screen_exclude_mask_rejected",
        None,
        2,
        screens="menu",
        extra_args=("--exclude-rect", "0,0,1920,1160"),
    )

    return {"ok": True, "cases_checked": len(results), "exit_codes": results}


# ---------------------------------------------------------------------------
# Pillar 3B: 16-client §121 EndGamePopUp exact frame + replay suppression
# ---------------------------------------------------------------------------


def verify_s121_results(report: dict) -> dict:
    """Validate EndGamePopUp exact-frame text/10-slot avatar reads and 0x3a6f50 replay suppression."""
    require(isinstance(report, dict), "s121 report must be a dict")
    for side in ("original", "rebuilt"):
        s = report.get(side)
        require(isinstance(s, dict), f"s121 missing side {side}")
        eg = s.get("endgame_cases")
        require(isinstance(eg, dict), f"s121 {side} missing endgame_cases")

        # 1. fixture70 (real 70-frame match ending)
        f70 = eg.get("fixture70")
        require(isinstance(f70, dict), f"s121 {side} missing fixture70")
        require(f70.get("same_frame_text_and_vis") is True, f"s121 {side} fixture70 text/vis frame mismatch: {f70}")
        require(
            _is_strict_int(f70.get("vis_signal_count")) and f70["vis_signal_count"] == 1,
            f"s121 {side} fixture70 vis_signal_count != 1: {f70}",
        )
        require(f70.get("vis_signal_matches_frame") is True, f"s121 {side} fixture70 vis signal stale: {f70}")
        require(f70.get("frame_matches_next") is True, f"s121 {side} fixture70 unstable next frame: {f70}")
        require(f70.get("team") == "Team 1 Victory!" and f70.get("self") == "YOU WON", f"s121 {side} fixture70 labels: {f70}")
        require(
            _is_strict_int(f70.get("active_slots")) and f70["active_slots"] == 1,
            f"s121 {side} fixture70 active_slots != 1: {f70}",
        )
        require(
            isinstance(f70.get("slots"), list)
            and len(f70["slots"]) == 10
            and f70["slots"][0]
            == [True, "res://skins/face_paint_2.svg", "res://faces/asian.svg", "res://hats/asian_hat.svg"],
            f"s121 {side} fixture70 slot1 mismatch: {f70.get('slots', [[]])[0]}",
        )
        require(
            all(slot == [False, "", "", ""] for slot in f70["slots"][1:]),
            f"s121 {side} fixture70 inactive slots not cleared",
        )

        # 2. ten_winners (all 10 VictoryPlayerContainer slots)
        ten = eg.get("ten_winners")
        require(isinstance(ten, dict), f"s121 {side} missing ten_winners")
        require(ten.get("same_frame_text_and_vis") is True, f"s121 {side} ten_winners text/vis mismatch: {ten}")
        require(
            _is_strict_int(ten.get("vis_signal_count")) and ten["vis_signal_count"] == 1,
            f"s121 {side} ten_winners vis_signal_count != 1: {ten}",
        )
        require(ten.get("vis_signal_matches_frame") is True, f"s121 {side} ten_winners vis signal stale: {ten}")
        require(ten.get("frame_matches_next") is True, f"s121 {side} ten_winners unstable next frame: {ten}")
        require(
            ten.get("team") == "Team 1 Victory!" and ten.get("self") == "",
            f"s121 {side} ten_winners labels: {ten}",
        )
        require(
            _is_strict_int(ten.get("active_slots"))
            and ten["active_slots"] == 10
            and isinstance(ten.get("slots"), list)
            and len(ten["slots"]) == 10,
            f"s121 {side} ten_winners slots != 10",
        )
        skins_seen = sorted(slot[1] for slot in ten["slots"])
        expected_skins = sorted(f"res://skins/{name}.svg" for name in TEN_SKINS)
        require(skins_seen == expected_skins, f"s121 {side} ten_winners skins mismatch: {skins_seen}")
        require(
            all(
                slot[0] is True
                and slot[2] == "res://faces/regular_eyes.svg"
                and slot[3] == "res://hats/soldier_helmet.svg"
                for slot in ten["slots"]
            ),
            f"s121 {side} ten_winners face/hat mismatch",
        )

        # 3. tie (empty_set fallback icon)
        tie = eg.get("tie")
        require(isinstance(tie, dict), f"s121 {side} missing tie")
        require(tie.get("same_frame_text_and_vis") is True, f"s121 {side} tie text/vis mismatch")
        require(
            _is_strict_int(tie.get("vis_signal_count")) and tie["vis_signal_count"] == 1,
            f"s121 {side} tie vis_signal_count != 1: {tie}",
        )
        require(tie.get("vis_signal_matches_frame") is True, f"s121 {side} tie vis signal stale")
        require(tie.get("frame_matches_next") is True, f"s121 {side} tie unstable next frame: {tie}")
        require(tie.get("team") == "Tie!" and tie.get("self") == "YOU DID NOT WIN", f"s121 {side} tie labels: {tie}")
        require(_is_strict_int(tie.get("active_slots")) and tie["active_slots"] == 1, f"s121 {side} tie active_slots != 1")
        require(
            isinstance(tie.get("slots"), list)
            and len(tie["slots"]) == 10
            and tie["slots"][0] == [True, "res://empty_set.svg", "", ""]
            and all(slot == [False, "", "", ""] for slot in tie["slots"][1:]),
            f"s121 {side} tie slots mismatch: {tie}",
        )

        # 4. Unscored replay ending suppression (0x3a6f50)
        rep = s.get("replay_end")
        require(isinstance(rep, dict), f"s121 {side} missing replay_end")
        require(rep.get("endgame_vis_at_end") is False, f"s121 {side} replay showed EndGamePopUp: {rep}")
        require(rep.get("endgame_labels_untouched") is True, f"s121 {side} replay mutated EndGamePopUp labels: {rep}")
        require(
            _is_strict_int(rep.get("vis_events_during_replay")) and rep["vis_events_during_replay"] == 0,
            f"s121 {side} replay fired EndGamePopUp visibility: {rep}",
        )
        require(rep.get("play_still_vis") is True and rep.get("lobby_vis_during") is False, f"s121 {side} replay play state: {rep}")
        require(
            rep.get("lobby_vis_after_exit") is True
            and rep.get("play_vis_after_exit") is False
            and _is_strict_int(rep.get("rows_before"))
            and _is_strict_int(rep.get("rows_after_exit"))
            and rep["rows_before"] == 1
            and rep["rows_after_exit"] == 1,
            f"s121 {side} replay post-exit lobby state: {rep}",
        )

    # Cross-side parity on all three EndGamePopUp cases (sorted slots for HashMap-ordered ten_winners)
    for key in ("fixture70", "tie"):
        o_c = report["original"]["endgame_cases"][key]
        r_c = report["rebuilt"]["endgame_cases"][key]
        require(
            o_c["team"] == r_c["team"] and o_c["self"] == r_c["self"] and o_c["slots"] == r_c["slots"],
            f"s121 cross-side mismatch on {key}",
        )
    o_ten = report["original"]["endgame_cases"]["ten_winners"]
    r_ten = report["rebuilt"]["endgame_cases"]["ten_winners"]
    require(
        o_ten["team"] == r_ten["team"]
        and o_ten["self"] == r_ten["self"]
        and o_ten["active_slots"] == r_ten["active_slots"]
        and sorted(o_ten["slots"]) == sorted(r_ten["slots"]),
        "s121 cross-side mismatch on ten_winners",
    )
    require(
        report["original"]["replay_end"] == report["rebuilt"]["replay_end"],
        "s121 cross-side replay_end mismatch",
    )
    return {"ok": True, "endgame_cases": ["fixture70", "ten_winners", "tie"], "replay_suppression_ok": True}


def sample_valid_s121_report() -> dict:
    f70_slots = [[True, "res://skins/face_paint_2.svg", "res://faces/asian.svg", "res://hats/asian_hat.svg"]] + [
        [False, "", "", ""] for _ in range(9)
    ]
    ten_slots = [
        [True, f"res://skins/{skin}.svg", "res://faces/regular_eyes.svg", "res://hats/soldier_helmet.svg"]
        for skin in TEN_SKINS
    ]
    tie_slots = [[True, "res://empty_set.svg", "", ""]] + [[False, "", "", ""] for _ in range(9)]
    side = {
        "endgame_cases": {
            "fixture70": {
                "same_frame_text_and_vis": True,
                "vis_signal_count": 1,
                "vis_signal_matches_frame": True,
                "frame_matches_next": True,
                "team": "Team 1 Victory!",
                "self": "YOU WON",
                "active_slots": 1,
                "slots": f70_slots,
            },
            "ten_winners": {
                "same_frame_text_and_vis": True,
                "vis_signal_count": 1,
                "vis_signal_matches_frame": True,
                "frame_matches_next": True,
                "team": "Team 1 Victory!",
                "self": "",
                "active_slots": 10,
                "slots": ten_slots,
            },
            "tie": {
                "same_frame_text_and_vis": True,
                "vis_signal_count": 1,
                "vis_signal_matches_frame": True,
                "frame_matches_next": True,
                "team": "Tie!",
                "self": "YOU DID NOT WIN",
                "active_slots": 1,
                "slots": tie_slots,
            },
        },
        "replay_end": {
            "rows_before": 1,
            "endgame_vis_at_end": False,
            "endgame_labels_untouched": True,
            "vis_events_during_replay": 0,
            "play_still_vis": True,
            "lobby_vis_during": False,
            "lobby_vis_after_exit": True,
            "play_vis_after_exit": False,
            "rows_after_exit": 1,
        },
    }
    return {"original": deepcopy(side), "rebuilt": deepcopy(side)}


def run_s121_negative_controls() -> dict:
    base = sample_valid_s121_report()
    verify_s121_results(base)

    def mut_delayed_label(d):
        d["rebuilt"]["endgame_cases"]["fixture70"]["same_frame_text_and_vis"] = False

    def mut_stale_vis(d):
        d["rebuilt"]["endgame_cases"]["ten_winners"]["vis_signal_matches_frame"] = False

    def mut_missing_10th_slot(d):
        d["rebuilt"]["endgame_cases"]["ten_winners"]["slots"][9][0] = False
        d["rebuilt"]["endgame_cases"]["ten_winners"]["active_slots"] = 9

    def mut_replay_popup_shown(d):
        d["rebuilt"]["replay_end"]["endgame_vis_at_end"] = True

    def mut_replay_mutated_labels(d):
        d["rebuilt"]["replay_end"]["endgame_labels_untouched"] = False

    def mut_replay_dup_rows(d):
        d["rebuilt"]["replay_end"]["rows_after_exit"] = 2

    cases = (
        ("delayed_label_frame", mut_delayed_label),
        ("stale_avatar_on_vis_signal", mut_stale_vis),
        ("missing_tenth_winner_slot", mut_missing_10th_slot),
        ("replay_popup_not_suppressed", mut_replay_popup_shown),
        ("replay_mutated_hidden_labels", mut_replay_mutated_labels),
        ("replay_lobby_duplicate_rows", mut_replay_dup_rows),
    )
    rejected = []
    for name, fn in cases:
        cand = deepcopy(base)
        fn(cand)
        failed = False
        try:
            verify_s121_results(cand)
        except ValueError:
            failed = True
        require(failed, f"s121 negative control {name!r} falsely passed")
        rejected.append(name)
    return {"ok": True, "rejected": rejected}


# ---------------------------------------------------------------------------
# Live loopback-only runners (Original Linux 2.0.60 vs rebuilt player-build)
# ---------------------------------------------------------------------------


def _isolated_env(home: Path, extra: dict[str, str] | None = None, *, display: str | None = None) -> dict[str, str]:
    home.mkdir(parents=True, exist_ok=True)
    runtime = home / "runtime"
    runtime.mkdir(mode=0o700, exist_ok=True)
    env = dict(
        os.environ,
        HOME=str(home),
        XDG_DATA_HOME=str(home / "DATA"),
        XDG_CONFIG_HOME=str(home / "CONFIG"),
        XDG_CACHE_HOME=str(home / "CACHE"),
        XDG_STATE_HOME=str(home / "STATE"),
        XDG_RUNTIME_DIR=str(runtime),
        TMPDIR=str(home),
        GODOT_SILENCE_ROOT_WARNING="1",
        GW2_BROKER_ADDR="off",
    )
    env.pop("WAYLAND_DISPLAY", None)
    if display is None:
        env.pop("DISPLAY", None)
    else:
        env["DISPLAY"] = display
    if extra:
        env.update(extra)
    return env


def _stage_pair(work: Path, client_dir: Path, ref_dir: Path) -> tuple[list[str], list[str], Path]:
    godot = ref_dir / "godot" / "Godot_v4.7.2-stable_linux.x86_64"
    game = ref_dir / "game"
    require(godot.is_file(), f"missing Godot binary at {godot}")
    for req_file in ("project.godot", "libgw2_rebuild.so", ".godot/extension_list.cfg"):
        require((client_dir / req_file).is_file(), f"missing staged player file: {client_dir / req_file}")
    engine = work / "Graphwar.x86_64"
    shutil.copy2(godot, engine)
    for fname, expected_sha in ORIGINAL_FILES.items():
        dst = work / fname
        shutil.copy2(game / fname, dst)
        got_sha = sha256(dst.read_bytes()).hexdigest()
        require(got_sha == expected_sha, f"original {fname} digest mismatch")
    client_copy = work / "client"
    shutil.copytree(client_dir, client_copy, symlinks=True)
    orig_prog = [str(engine), "--main-pack", str(work / "Graphwar.pck")]
    rebuilt_prog = [str(godot), "--path", str(client_copy)]
    return orig_prog, rebuilt_prog, godot


def _make_c26_cases(cases_dir: Path) -> None:
    def ev(kind: str, field: str, val, tick: int = 1) -> dict:
        return {"event": {f"{kind}Info": {field: val}}, "tick": tick}

    def packed(events: list[dict]) -> bytes:
        body = "".join(json.dumps(e, separators=(",", ":")) + "\n" for e in events).encode("utf-8")
        return gzip.compress(body, mtime=0)

    cases_dir.mkdir(parents=True, exist_ok=True)
    for key, events in {
        "bad": [ev("GameName", "game_name", "No timestamp")],
        "9": [ev("GameName", "game_name", "Nine")],
        "-1": [ev("GameName", "game_name", "Old")],
        "10": [ev("GameName", "game_name", "Ten"), ev("TurnLimit", "turn_limit", 0)],
        "1767225600": [ev("GameName", "game_name", "First")],
        "1234": [],
    }.items():
        if events:
            events.append(ev("GameState", "game_state", "ExecutingResults", 2))
            for item in events:
                item["tick"] += 9
        (cases_dir / key).write_bytes(packed(events))


C26_BARE_GD = r'''extends SceneTree
var main
var box
func _initialize():
    run.call_deferred()
func press(key):
    for btn in main.find_children("*", "GraphwarButton", true, false):
        if btn.input_text == key:
            btn.emit_signal("pressed")
            return
    quit(4)
func run():
    var src = OS.get_environment("GW2_CASES")
    DirAccess.make_dir_recursive_absolute("user://replays")
    for name in DirAccess.get_files_at(src):
        DirAccess.copy_absolute(src + "/" + name, "user://replays/" + name)
    root.size = Vector2i(64, 64)
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    box = main.find_child("ReplaysContainer", true, false)
    for i in 8: await process_frame
    for visit in 2:
        press("replay")
        for i in 8:
            await process_frame
            if visit == 0 and i == 1:
                press("exit_replay_lobby")
        if visit == 0:
            DirAccess.remove_absolute("user://replays/1767225600")
    for i in 3: await process_frame
    box.get_child(1).find_child("PlayReplayButton", true, false).emit_signal("pressed")
    await process_frame
    quit(0)
'''

C26_BOUNDARY_GD = r'''extends SceneTree
var main
var box
var outer
var inner
var extra
var sig_count := 0
var click_phase := false
func _initialize():
    run.call_deferred()
func press(key):
    for btn in main.find_children("*", "GraphwarButton", true, false):
        if btn.input_text == key:
            btn.emit_signal("pressed")
            return
    quit(4)
func note(_tag):
    if click_phase:
        sig_count += 1
func run():
    var src = OS.get_environment("GW2_CASES")
    DirAccess.make_dir_recursive_absolute("user://replays")
    for name in DirAccess.get_files_at(src):
        DirAccess.copy_absolute(src + "/" + name, "user://replays/" + name)
    var w = int(OS.get_environment("GW2_WIN_W"))
    var h = int(OS.get_environment("GW2_WIN_H"))
    var min_w = int(OS.get_environment("GW2_MIN_W"))
    root.size = Vector2i(w, h)
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    var play = main.find_child("PlayMainHBox", true, false)
    outer = play.get_node("PlaneContainer")
    inner = outer.get_node("GamePlane/PlaneContainer")
    extra = outer.get_node("ExtraOptionsVBox/ExtraOptionsHBox")
    if min_w > 0:
        outer.custom_minimum_size.x = min_w
    outer.resized.connect(note.bind("outer"))
    inner.resized.connect(note.bind("inner"))
    extra.visibility_changed.connect(note.bind("bar"))
    root.add_child(main)
    current_scene = main
    box = main.find_child("ReplaysContainer", true, false)
    for i in 8: await process_frame
    for visit in 2:
        press("replay")
        for i in 8:
            await process_frame
            if visit == 0 and i == 1:
                press("exit_replay_lobby")
        if visit == 0:
            DirAccess.remove_absolute("user://replays/1767225600")
    for i in 3: await process_frame
    click_phase = true
    sig_count = 0
    note("before_click")
    box.get_child(1).find_child("PlayReplayButton", true, false).emit_signal("pressed")
    note("after_emit")
    for i in 5:
        await process_frame
        note("frame")
    print("C26_BOUND ", JSON.stringify({
        "survived": true,
        "sig_count": sig_count,
        "outer_w": outer.size.x,
        "outer_h": outer.size.y,
        "extra_visible": extra.visible,
    }))
    main.queue_free()
    for _i in 6: await process_frame
    quit(0)
'''

C26_PURE_GODOT_GD = r'''extends SceneTree
const EXTRA_SRC = """
extends HBoxContainer
var force_show = false
func _ready():
	var left_top = get_node("../../../LeftControls/LeftTopButtonsContainer")
	left_top.item_rect_changed.connect(_on_size_changed)
	var plane_container = get_node("../../../PlaneContainer")
	plane_container.item_rect_changed.connect(_on_size_changed)
	update_sizes()
	update_child_sizes()
func _on_size_changed():
	update_sizes.call_deferred()
	update_child_sizes.call_deferred()
func update_sizes():
	var left_top = get_node("../../../LeftControls/LeftTopButtonsContainer")
	self.custom_minimum_size.y = left_top.size.y
	var plane_container = get_node("../../../PlaneContainer")
	var minimum_y = plane_container.size.x / 1.66667
	var extra_y = plane_container.size.y - minimum_y
	if extra_y >= self.custom_minimum_size.y:
		self.visible = true
	else:
		self.visible = force_show
func update_child_sizes():
	var screen_size = get_viewport_rect().size
	var desired_size = Vector2(screen_size.x * 0.15 / 3.0, screen_size.x * 0.15 / 3.0)
	var font_size = screen_size.x / 30
	for node in get_children():
		node.custom_minimum_size = Vector2(maxf(desired_size.x, 11.0), maxf(desired_size.y, 11.0))
		node.add_theme_font_size_override("font_size", font_size)
"""
func _initialize():
	run.call_deferred()
func run():
	root.size = Vector2i(64, 64)
	var hbox = HBoxContainer.new()
	hbox.name = "PlayMainHBox"
	hbox.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	var left = VBoxContainer.new()
	left.name = "LeftControls"
	var left_top = HBoxContainer.new()
	left_top.name = "LeftTopButtonsContainer"
	left_top.custom_minimum_size = Vector2(36, 40)
	left.add_child(left_top)
	hbox.add_child(left)
	var plane_container = MarginContainer.new()
	plane_container.name = "PlaneContainer"
	plane_container.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	plane_container.size_flags_vertical = Control.SIZE_EXPAND_FILL
	plane_container.custom_minimum_size = Vector2(5, 72)
	var extra_vbox = VBoxContainer.new()
	extra_vbox.name = "ExtraOptionsVBox"
	var extra = HBoxContainer.new()
	extra.name = "ExtraOptionsHBox"
	var scr = GDScript.new()
	scr.source_code = EXTRA_SRC
	scr.reload()
	extra.set_script(scr)
	for i in 4:
		var b = Button.new()
		b.custom_minimum_size = Vector2(11, 11)
		extra.add_child(b)
	extra_vbox.add_child(extra)
	plane_container.add_child(extra_vbox)
	hbox.add_child(plane_container)
	root.add_child(hbox)
	await process_frame
	await process_frame
	quit(0)
'''


def _parse_gdb_bt(stdout: str) -> dict:
    bt_addrs: list[int] = []
    engine_frames = 0
    so_frames = 0
    for line in stdout.splitlines():
        m = re.match(r"^#(\d+)\s+0x([0-9a-fA-F]+)\s+(.*)$", line.strip())
        if not m:
            continue
        addr = int(m.group(2), 16)
        tail = m.group(3)
        if "libgraphwarrust" in tail or "libgw2_rebuild" in tail:
            so_frames += 1
        if addr < 0x10000000:
            engine_frames += 1
            bt_addrs.append(addr)
    m_rip = re.search(r"^rip\s+0x([0-9a-fA-F]+)", stdout, re.M)
    crash_rip = int(m_rip.group(1), 16) if m_rip else (bt_addrs[0] if bt_addrs else 0)
    return {
        "crash_rip": crash_rip,
        "engine_frames": engine_frames,
        "so_frames": so_frames,
        "bt_addrs": bt_addrs,
    }


def run_live_c26(work: Path, orig_prog: list[str], rebuilt_prog: list[str], godot: Path, *, with_gdb: bool = False) -> dict:
    cases_dir = work / "c26_cases"
    _make_c26_cases(cases_dir)
    bare_gd = work / "c26_bare.gd"
    bound_gd = work / "c26_bound.gd"
    bare_gd.write_text(C26_BARE_GD, encoding="utf-8")
    bound_gd.write_text(C26_BOUNDARY_GD, encoding="utf-8")

    out: dict[str, dict] = {}
    for side, prog in (("original", orig_prog), ("rebuilt", rebuilt_prog)):
        home = work / f"c26_{side}_bare"
        env = _isolated_env(home, {"GW2_CASES": str(cases_dir)})
        cmd = [
            *prog, "--headless", "--disable-crash-handler", "--script", str(bare_gd),
            "--max-fps", "60", "--", "--broker-address=127.0.0.1:9",
            "--logger-port=0", "--crash-report-address=127.0.0.1:9",
        ]
        t0 = time.monotonic()
        proc = subprocess.run(cmd, cwd=home, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=45)
        dt = round(time.monotonic() - t0, 2)
        oom_lines = [ln for ln in proc.stdout.splitlines() if EXPECTED_C26_OOM_MARKER in ln]
        gdb_info = None
        if with_gdb and shutil.which("gdb"):
            ghome = work / f"c26_{side}_gdb"
            genv = _isolated_env(ghome, {"GW2_CASES": str(cases_dir)})
            gcmd = [
                "gdb", "-q", "-batch", "-ex", "set pagination off", "-ex", "run",
                "-ex", "bt 25", "-ex", "info reg rip", "--args", *cmd,
            ]
            gp = subprocess.run(gcmd, cwd=ghome, env=genv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
            gdb_info = _parse_gdb_bt(gp.stdout)

        boundaries: dict[str, dict] = {}
        for key, w, h, min_w in (("min53", 64, 64, 53), ("min54", 64, 64, 54), ("800x600", 800, 600, 0)):
            bhome = work / f"c26_{side}_{key}"
            benv = _isolated_env(bhome, {"GW2_CASES": str(cases_dir), "GW2_WIN_W": str(w), "GW2_WIN_H": str(h), "GW2_MIN_W": str(min_w)})
            bcmd = [
                *prog, "--headless", "--disable-crash-handler", "--script", str(bound_gd),
                "--max-fps", "60", "--", "--broker-address=127.0.0.1:9",
                "--logger-port=0", "--crash-report-address=127.0.0.1:9",
            ]
            bp = subprocess.run(bcmd, cwd=bhome, env=benv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30)
            rows = [json.loads(ln[10:]) for ln in bp.stdout.splitlines() if ln.startswith("C26_BOUND ")]
            require(bp.returncode == 0 and len(rows) == 1, f"c26 boundary {side}/{key} failed rc={bp.returncode}")
            row = rows[0]
            row["returncode"] = bp.returncode
            boundaries[key] = row

        out[side] = {
            "unintervened_64x64": {
                "returncode": proc.returncode,
                "elapsed_s": dt,
                "oom_line": oom_lines[0] if oom_lines else "",
            },
            "boundaries": boundaries,
            "gdb": gdb_info,
        }

    # Pure Godot zero-Rust control
    pure_dir = work / "c26_pure_godot"
    pure_dir.mkdir(parents=True)
    (pure_dir / "project.godot").write_text('config_version=5\n[application]\nconfig/name="PureGodotC26"\n', encoding="utf-8")
    pure_gd = pure_dir / "pure.gd"
    pure_gd.write_text(C26_PURE_GODOT_GD, encoding="utf-8")
    phome = work / "c26_pure_home"
    penv = _isolated_env(phome)
    t0 = time.monotonic()
    pp = subprocess.run(
        [str(godot), "--path", str(pure_dir), "--headless", "--disable-crash-handler", "--script", str(pure_gd)],
        cwd=phome, env=penv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=45,
    )
    p_oom = [ln for ln in pp.stdout.splitlines() if EXPECTED_C26_OOM_MARKER in ln]
    out["pure_godot_zero_rust"] = {
        "returncode": pp.returncode,
        "elapsed_s": round(time.monotonic() - t0, 2),
        "oom_line": p_oom[0] if p_oom else "",
    }
    return out


C43_LIVE_GD = r'''extends SceneTree
class FakeAdHolder extends Control:
    signal ad_loaded
    var ad_size := Vector2i.ZERO
    func create_ad_view(): pass
    func destroy_ad_view(): pass

func _initialize():
    run.call_deferred()

func find_btn(parent: Node, key: String):
    for b in parent.find_children("*", "GraphwarButton", true, false):
        if b.input_text == key:
            return b
    return null

func obs_occupied(plane: Control) -> Array:
    var sprites = 0
    var occ = 0
    for c in plane.get_children():
        if c is Sprite2D:
            sprites += 1
            if c.texture != null:
                var img = c.texture.get_image()
                if img != null:
                    var data: PackedByteArray = img.get_data()
                    var n = data.size()
                    var i = 1
                    while i < n:
                        if data[i] != 0:
                            occ += 1
                        i += 2
    return [sprites, occ]

func run():
    var original := FileAccess.file_exists("res://Graphwar.gdextension")
    root.size = Vector2i(1280, 720)
    var sf = FileAccess.open("user://campaign.save", FileAccess.WRITE)
    sf.store_string("level_20")
    sf.close()
    var pf = FileAccess.open("user://player.config", FileAccess.WRITE)
    pf.store_string("name: tester\nskin: blue\nface: regular_eyes\nhat: no_hat\nmuted: false\n")
    pf.close()

    var main = load("res://main.tscn" if original else "res://scenes/main.tscn").instantiate()
    main.get_node("Ad_holder").set_script(FakeAdHolder)
    root.add_child(main)
    var screens = main.find_child("ScreensControl", true, false)
    var plane = main.find_child("GraphwarPlane", true, false)
    var ed = plane.find_children("*", "EntityDrawer", true, false)[0]
    var main_menu = screens.get_node("MainMenu")
    var campaign = screens.get_node("Campaign")
    var join_level = screens.get_node("JoinLevelPopUp")
    var play_screen = screens.get_node("PlayScreen")
    var confirm_exit = screens.get_node("ConfirmPlayExitPopUp")

    for _i in 3: await process_frame
    find_btn(main_menu, "campaign").emit_signal("pressed")
    for _i in 2: await process_frame

    var levels = OS.get_environment("GW2_LEVELS").split(",")
    for idx in range(levels.size()):
        var lvl = levels[idx]
        var expect_obs = (lvl != "level_0")
        find_btn(campaign, lvl).emit_signal("pressed")
        await process_frame
        var popup_ok = join_level.is_visible_in_tree()
        var t0 = Time.get_ticks_msec()
        var f0 = Engine.get_process_frames()
        find_btn(join_level, "start_level").emit_signal("pressed")
        var click_ms = Time.get_ticks_msec() - t0
        var play_ms = -1
        var play_f = -1
        var ents_ms = -1
        var ents_f = -1
        var obs_ms = -1
        var obs_f = -1
        var final_ents = 0
        var final_occ = 0
        var timed_out = true
        for _step in range(1, 240):
            await process_frame
            var dt = Time.get_ticks_msec() - t0
            var df = Engine.get_process_frames() - f0
            var pvis = play_screen.is_visible_in_tree()
            var ents = ed.find_children("*", "Sprite2D", true, false).size()
            var oi = obs_occupied(plane)
            if pvis and play_ms < 0:
                play_ms = dt; play_f = df
            if ents > 0 and ents_ms < 0:
                ents_ms = dt; ents_f = df
            if oi[1] > 0 and obs_ms < 0:
                obs_ms = dt; obs_f = df
            if pvis and ents > 0 and (not expect_obs or oi[1] > 0):
                final_ents = ents
                final_occ = oi[1]
                timed_out = false
                break
        print("C43_ROW ", JSON.stringify({
            "idx": idx, "level": lvl, "popup_ok": popup_ok, "click_ms": click_ms,
            "play_ms": play_ms, "play_f": play_f,
            "ents_ms": ents_ms, "ents_f": ents_f,
            "obs_ms": obs_ms, "obs_f": obs_f,
            "final_ents": final_ents, "final_occ": final_occ, "timed_out": timed_out,
        }))
        find_btn(play_screen, "ask_exit_play").emit_signal("pressed")
        await process_frame
        find_btn(confirm_exit, "exit_play").emit_signal("pressed")
        for _i in 3: await process_frame
    main.queue_free()
    for _i in 6: await process_frame
    print("C43_DONE")
    quit(0)
'''


def run_live_c43(
    work: Path,
    orig_prog: list[str],
    rebuilt_prog: list[str],
    *,
    warm_n: int = 5,
    cold_n: int = 3,
) -> dict:
    require(shutil.which("Xvfb") is not None, "Xvfb is required for live C-43 ImageTexture pixel readout")
    script = work / "c43_live.gd"
    script.write_text(C43_LIVE_GD, encoding="utf-8")

    def run_side(side: str, prog: list[str], display_num: int) -> dict:
        xvfb = subprocess.Popen(
            ["Xvfb", f":{display_num}", "-screen", "0", "1280x720x24", "-nolisten", "tcp"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        time.sleep(0.5)
        try:
            require(xvfb.poll() is None, f"Xvfb :{display_num} failed to start")
            warm_levels: list[str] = []
            for _ in range(warm_n):
                warm_levels.extend(["level_0", "level_10"])
            for _ in range(max(1, warm_n // 2)):
                warm_levels.extend(["level_9", "level_11"])
            whome = work / f"c43_warm_{side}"
            wenv = _isolated_env(whome, {"GW2_LEVELS": ",".join(warm_levels)}, display=f":{display_num}")
            cmd = [
                *prog, "--rendering-driver", "opengl3", "--script", str(script),
                "--max-fps", "60", "--", "--broker-address=127.0.0.1:9",
                "--logger-port=0", "--crash-report-address=127.0.0.1:9",
            ]
            wp = subprocess.run(cmd, cwd=whome, env=wenv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=max(120, warm_n * 12))
            require(wp.returncode == 0 and "C43_DONE" in wp.stdout, f"c43 warm {side} failed rc={wp.returncode}: {wp.stdout[-800:]}")
            warm_rows = [json.loads(ln[8:]) for ln in wp.stdout.splitlines() if ln.startswith("C43_ROW ")]

            cold_rows: list[dict] = []
            for idx in range(cold_n):
                chome = work / f"c43_cold_{side}_{idx}"
                cenv = _isolated_env(chome, {"GW2_LEVELS": "level_10"}, display=f":{display_num}")
                cp = subprocess.run(cmd, cwd=chome, env=cenv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30)
                require(cp.returncode == 0 and "C43_DONE" in cp.stdout, f"c43 cold {side}#{idx} failed rc={cp.returncode}")
                cold_rows.extend(json.loads(ln[8:]) for ln in cp.stdout.splitlines() if ln.startswith("C43_ROW "))
            return {"warm": warm_rows, "cold": cold_rows}
        finally:
            xvfb.terminate()
            xvfb.wait(timeout=5)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_o = pool.submit(run_side, "original", orig_prog, 91)
        f_r = pool.submit(run_side, "rebuilt", rebuilt_prog, 92)
        return {"original": f_o.result(), "rebuilt": f_r.result()}


S121_LIVE_GD = r'''extends SceneTree
class FakeAdHolder extends Control:
    signal ad_loaded
    var ad_size := Vector2i.ZERO
    func create_ad_view(): pass
    func destroy_ad_view(): pass

func _initialize():
    run.call_deferred()

func find_btn(parent: Node, key: String):
    for b in parent.find_children("*", "GraphwarButton", true, false):
        if b.input_text == key:
            return b
    return null

func read_endgame(popup: Node) -> Dictionary:
    var tl = popup.find_child("TeamVictoryLabel", true, false)
    var sl = popup.find_child("SelfVictoryLabel", true, false)
    var slots = []
    for i in range(1, 11):
        var c = popup.find_child("VictoryPlayerContainer" + str(i), true, false)
        var s = c.find_child("SkinIcon", true, false)
        var f = c.find_child("FaceIcon", true, false)
        var h = c.find_child("HatIcon", true, false)
        slots.append([
            c.visible,
            s.texture.resource_path if s.texture != null else "",
            f.texture.resource_path if f.texture != null else "",
            h.texture.resource_path if h.texture != null else "",
        ])
    return {"vis": popup.is_visible_in_tree(), "team": tl.text, "self": sl.text, "slots": slots}

func prefill_endgame(popup: Node, seed_tex: Texture2D):
    popup.find_child("TeamVictoryLabel", true, false).text = "SENTINEL_TEAM"
    popup.find_child("SelfVictoryLabel", true, false).text = "SENTINEL_SELF"
    for i in range(1, 11):
        var c = popup.find_child("VictoryPlayerContainer" + str(i), true, false)
        c.visible = true
        for k in ["SkinIcon", "FaceIcon", "HatIcon"]:
            c.find_child(k, true, false).texture = seed_tex

func run():
    var original := FileAccess.file_exists("res://Graphwar.gdextension")
    root.size = Vector2i(1920, 1160)
    var main = load("res://main.tscn" if original else "res://scenes/main.tscn").instantiate()
    main.get_node("Ad_holder").set_script(FakeAdHolder)
    root.add_child(main)
    var screens = main.find_child("ScreensControl", true, false)
    var main_menu = screens.get_node("MainMenu")
    var lan_lobby = screens.get_node("LanLobby")
    var join_ip = screens.get_node("JoinIpPopUp")
    var play_screen = screens.get_node("PlayScreen")
    var endgame = screens.get_node("EndGamePopUp")
    var replay_lobby = screens.get_node("ReplayLobby")
    var seed_tex = main.find_child("PlayPauseButton", true, false).icon
    for _i in 4: await process_frame

    var vis_events = []
    endgame.visibility_changed.connect(func():
        vis_events.append({"frame": Engine.get_process_frames(), "snap": read_endgame(endgame)})
    )

    # Run replay ending suppression FIRST before multiplayer EndGamePopUp matches
    # auto-save new replays into user://replays/ (avoiding 1-row/frame reload race).
    prefill_endgame(endgame, seed_tex)
    vis_events.clear()
    var replay_files_before = Array(DirAccess.get_files_at("user://replays"))
    replay_files_before.sort()
    find_btn(main_menu, "replay").emit_signal("pressed")
    var replays_box = replay_lobby.find_child("ReplaysContainer", true, false)
    for _i in 60:
        await process_frame
        if replays_box.get_child_count() >= 1:
            break
    for _i in 8: await process_frame
    var rows_before = 0
    for c in replays_box.get_children():
        if not c.is_queued_for_deletion():
            rows_before += 1
    find_btn(replays_box, "play_replay").emit_signal("pressed")
    for _i in 60:
        await process_frame
        if play_screen.is_visible_in_tree():
            break
    for _cp in 6:
        find_btn(play_screen, "⏭").emit_signal("pressed")
        for _i in 4: await process_frame
    find_btn(play_screen, "play_pause").emit_signal("pressed")
    for _i in 15: await process_frame
    var replay_end_snap = read_endgame(endgame)
    var play_still_vis = play_screen.is_visible_in_tree()
    var lobby_vis_during = replay_lobby.is_visible_in_tree()
    find_btn(play_screen, "ask_exit_play").emit_signal("pressed")
    for _i in 10: await process_frame
    var rows_after = 0
    var row_names = []
    for c in replays_box.get_children():
        if not c.is_queued_for_deletion():
            rows_after += 1
            var gn = c.find_child("GameName", true, false)
            row_names.append(gn.text if gn != null else c.name)
    var replay_end_rec = {
        "replay_files_before": replay_files_before,
        "rows_before": rows_before,
        "endgame_vis_at_end": replay_end_snap["vis"],
        "endgame_labels_untouched": replay_end_snap["team"] == "SENTINEL_TEAM" and replay_end_snap["self"] == "SENTINEL_SELF",
        "vis_events_during_replay": vis_events.size(),
        "play_still_vis": play_still_vis,
        "lobby_vis_during": lobby_vis_during,
        "lobby_vis_after_exit": replay_lobby.is_visible_in_tree(),
        "play_vis_after_exit": play_screen.is_visible_in_tree(),
        "rows_after_exit": rows_after,
        "row_names_after_exit": row_names,
    }
    find_btn(replay_lobby, "exit_replay_lobby").emit_signal("pressed")
    for _i in 3: await process_frame

    find_btn(main_menu, "multiplayer").emit_signal("pressed")
    for _i in 2: await process_frame
    var eg_results = {}
    for case_info in [
        ["fixture70", OS.get_environment("GW2_ADDR_70")],
        ["ten_winners", OS.get_environment("GW2_ADDR_10")],
        ["tie", OS.get_environment("GW2_ADDR_TIE")],
    ]:
        var cname = case_info[0]
        var addr = case_info[1]
        prefill_endgame(endgame, seed_tex)
        vis_events.clear()
        find_btn(lan_lobby, "join_ip").emit_signal("pressed")
        await process_frame
        join_ip.find_child("JoinIpIpLineEdit", true, false).text = addr
        find_btn(join_ip, "join_join_ip").emit_signal("pressed")
        var first_change_f = -1
        var first_vis_f = -1
        var frame_snap = null
        var next_snap = null
        for _step in range(1, 240):
            await process_frame
            var cur = read_endgame(endgame)
            var fnow = Engine.get_process_frames()
            if cur["team"] != "SENTINEL_TEAM" and first_change_f < 0:
                first_change_f = fnow
            if cur["vis"] and first_vis_f < 0:
                first_vis_f = fnow
                frame_snap = cur
                await process_frame
                next_snap = read_endgame(endgame)
                break
        var active_count = 0
        for sl in frame_snap["slots"]:
            if sl[0]: active_count += 1
        eg_results[cname] = {
            "first_change_f": first_change_f,
            "first_vis_f": first_vis_f,
            "same_frame_text_and_vis": first_change_f == first_vis_f,
            "vis_signal_count": vis_events.size(),
            "vis_signal_matches_frame": vis_events.size() > 0 and vis_events[0]["snap"] == frame_snap,
            "frame_matches_next": frame_snap == next_snap,
            "team": frame_snap["team"],
            "self": frame_snap["self"],
            "active_slots": active_count,
            "slots": frame_snap["slots"],
        }
        find_btn(endgame, "exit_play").emit_signal("pressed")
        for _i in 4: await process_frame
    find_btn(lan_lobby, "exit_lan_lobby").emit_signal("pressed")
    for _i in 3: await process_frame

    var payload = {
        "endgame_cases": eg_results,
        "replay_end": replay_end_rec,
    }
    print("S121_RESULT ", JSON.stringify(payload))
    main.queue_free()
    for _i in 12: await process_frame
    print("S121_DONE")
    quit(0)
'''


def _load_endgame_70_frames() -> list[bytes]:
    fixture = REPO_ROOT / "re" / "fixtures" / "frame_endgame_events.txt"
    frames: list[bytes] = []
    in_seq = False
    for line in fixture.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s == "[seq]":
            in_seq = True
            continue
        if s == "[endseq]":
            in_seq = False
            continue
        if not in_seq or not s or s.startswith("#"):
            continue
        _, end = json.JSONDecoder().raw_decode(s)
        payload = s[:end].encode("utf-8")
        frames.append(struct.pack(">H", len(payload)) + payload)
    require(len(frames) == 70, f"expected 70 endgame frames, got {len(frames)}")
    return frames


def _pack_events(events: list[dict]) -> list[bytes]:
    out = []
    for ev in events:
        payload = json.dumps(ev, separators=(",", ":")).encode("utf-8")
        out.append(struct.pack(">H", len(payload)) + payload)
    return out


def run_live_s121(work: Path, orig_prog: list[str], rebuilt_prog: list[str], ref_dir: Path) -> dict:
    snap_file = ref_dir / "replays" / "gw2-replays-snapshot" / "replays" / PINNED_REPLAY_NAME
    require(snap_file.is_file(), f"missing pinned replay {snap_file}")
    require(sha256(snap_file.read_bytes()).hexdigest() == PINNED_REPLAY_SHA256, "pinned replay digest mismatch")

    f70 = _load_endgame_70_frames()
    ten_events = []
    for pid, skin in enumerate(TEN_SKINS, 30):
        ten_events.extend([
            {"PlayerInfo": {"player_id": pid, "connection_id": pid + 50}},
            {"NameInfo": {"entity_id": pid, "name": f"P{pid}"}},
            {"TeamInfo": {"entity_id": pid, "team": "Team1"}},
            {"SkinGraphicsInfo": {"entity_id": pid, "graphics_str": skin}},
            {"FaceGraphicsInfo": {"entity_id": pid, "graphics_str": "regular_eyes"}},
            {"HatGraphicsInfo": {"entity_id": pid, "graphics_str": "soldier_helmet"}},
        ])
    ten_events.extend([
        {"TeamInfo": {"entity_id": 11, "team": "Team1"}},
        {"LifeInfo": {"entity_id": 11, "alive": True}},
        {"GameStateInfo": {"game_state": "WaitingForFunctions"}},
        {"GameStateInfo": {"game_state": "EndingGame"}},
    ])
    tie_events = [
        {"PlayerInfo": {"player_id": 10, "connection_id": 60}},
        {"NameInfo": {"entity_id": 10, "name": "P10"}},
        {"TeamInfo": {"entity_id": 10, "team": "Team1"}},
        {"SkinGraphicsInfo": {"entity_id": 10, "graphics_str": "yellow"}},
        {"GameStateInfo": {"game_state": "WaitingForFunctions"}},
        {"GameStateInfo": {"game_state": "EndingGame"}},
    ]

    stop_ev = threading.Event()
    servers = []
    threads = []

    def spawn_srv(wire_frames: list[bytes]) -> str:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(4)
        srv.settimeout(0.2)
        addr = f"127.0.0.1:{srv.getsockname()[1]}"
        servers.append(srv)

        def loop() -> None:
            held = []
            while not stop_ev.is_set():
                try:
                    conn, _ = srv.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                held.append(conn)
                try:
                    conn.settimeout(1.0)
                    try:
                        conn.recv(4096)
                    except socket.timeout:
                        pass
                    for fr in wire_frames:
                        if stop_ev.is_set():
                            break
                        conn.sendall(fr)
                        time.sleep(0.002)
                except OSError:
                    pass
            for c in held:
                try:
                    c.close()
                except OSError:
                    pass

        t = threading.Thread(target=loop, daemon=True)
        t.start()
        threads.append(t)
        return addr

    try:
        addr_70 = spawn_srv(f70)
        addr_10 = spawn_srv(_pack_events(ten_events))
        addr_tie = spawn_srv(_pack_events(tie_events))
        script = work / "s121_live.gd"
        script.write_text(S121_LIVE_GD, encoding="utf-8")
        out = {}
        for side, prog, app_dir in (
            ("original", orig_prog, "Graphwar"),
            ("rebuilt", rebuilt_prog, "Graphwar II — Client Rebuild"),
        ):
            home = work / f"s121_{side}"
            rdir = home / "DATA" / "godot" / "app_userdata" / app_dir / "replays"
            rdir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(snap_file, rdir / PINNED_REPLAY_NAME)
            env = _isolated_env(home, {"GW2_ADDR_70": addr_70, "GW2_ADDR_10": addr_10, "GW2_ADDR_TIE": addr_tie})
            cmd = [
                *prog, "--headless", "--script", str(script), "--max-fps", "60",
                "--", "--broker-address=127.0.0.1:9", "--logger-port=0", "--crash-report-address=127.0.0.1:9",
            ]
            proc = subprocess.run(cmd, cwd=home, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
            require(
                proc.returncode == 0 and "S121_DONE" in proc.stdout,
                f"s121 {side} failed rc={proc.returncode}: {proc.stdout[-800:]}",
            )
            rows = [json.loads(ln[12:]) for ln in proc.stdout.splitlines() if ln.startswith("S121_RESULT ")]
            require(len(rows) == 1, f"s121 {side} missing result record")
            out[side] = rows[0]
        return out
    finally:
        stop_ev.set()
        for srv in servers:
            try:
                srv.close()
            except OSError:
                pass
        for t in threads:
            t.join(timeout=2.0)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="run offline/static and §120 checks")
    ap.add_argument("--negative", action="store_true", help="run negative-control mutation suites")
    ap.add_argument("--live", action="store_true", help="run live loopback-only paired checks")
    ap.add_argument("--c26", action="store_true", help="select live C-26 check")
    ap.add_argument("--c43", action="store_true", help="select live C-43 check")
    ap.add_argument("--s121", action="store_true", help="select live §121 check")
    ap.add_argument("--gdb", action="store_true", help="attach GDB to live C-26 crash for stack proof")
    ap.add_argument("--c43-warm-n", type=int, default=5, help="warm level_0/level_10 cycles per binary in --live")
    ap.add_argument("--c43-cold-n", type=int, default=3, help="cold level_10 processes per binary in --live")
    ap.add_argument("--client", type=Path, help="staged clean player-build client directory (for --live)")
    ap.add_argument("--reference", type=Path, help="optional override for .reference directory")
    ap.add_argument("--json", type=Path, help="optional path to write JSON report")
    args = ap.parse_args(argv)

    if not (args.check or args.negative or args.live):
        ap.error("specify at least one of --check, --negative, or --live")
    if args.live and not args.client:
        ap.error("--client is required with --live")

    report: dict = {}
    try:
        if args.check:
            report["c26_source_formula"] = verify_c26_source_formula(REPO_ROOT)
            report["s120_negative_controls"] = audit_s120_negative_controls()
        if args.negative:
            report["c26_negative"] = run_c26_negative_controls()
            report["c43_negative"] = run_c43_negative_controls()
            report["s121_negative"] = run_s121_negative_controls()
            if "s120_negative_controls" not in report:
                report["s120_negative_controls"] = audit_s120_negative_controls()
        if args.live:
            _require_loopback_only()
            ref_dir = args.reference.resolve() if args.reference else resolve_reference_dir(REPO_ROOT)
            run_all = not (args.c26 or args.c43 or args.s121)
            with tempfile.TemporaryDirectory(prefix="gw2-g05-c26-c43-") as tmp:
                work = Path(tmp).resolve()
                orig_prog, rebuilt_prog, godot = _stage_pair(work, args.client.resolve(), ref_dir)
                live_out: dict = {}
                if run_all or args.c26:
                    c26_raw = run_live_c26(work, orig_prog, rebuilt_prog, godot, with_gdb=args.gdb)
                    live_out["c26"] = {"raw": c26_raw, "verified": verify_c26_results(c26_raw)}
                if run_all or args.c43:
                    c43_raw = run_live_c43(
                        work, orig_prog, rebuilt_prog, warm_n=args.c43_warm_n, cold_n=args.c43_cold_n
                    )
                    live_out["c43"] = {"verified": verify_c43_results(c43_raw)}
                if run_all or args.s121:
                    s121_raw = run_live_s121(work, orig_prog, rebuilt_prog, ref_dir)
                    live_out["s121"] = {"raw": s121_raw, "verified": verify_s121_results(s121_raw)}
                report["live"] = live_out
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"G05_AUDIT_FAIL: {exc}", file=sys.stderr)
        return 1

    text = json.dumps(report, indent=2, sort_keys=True)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
