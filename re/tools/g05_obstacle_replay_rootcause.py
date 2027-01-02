#!/usr/bin/env python3
"""Root-cause pixel decomposition and unhooked control experiments for live obstacle replay 1783413739.

Separates per-process RNG particle clouds, wall-clock turn-ring/timer/caret phase,
and spectator formula selection from the static battlefield/obstacle/crater/HUD frame
on both original Linux 2.0.60 and the rebuilt player.
"""

from __future__ import annotations

import argparse
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import frame_capture as fc
import replay_frame_evidence as rfe
from xvfb_screen import screen_args

EXPECT_W = 1920
EXPECT_H = 1160
TOTAL_PX = EXPECT_W * EXPECT_H

# Exact replay button centers on 1920x1160 (measured from original Linux 2.0.60 frames).
PLAY_PAUSE_BTN = (149, 629)
NEXT_CHECKPOINT_BTN = (250, 629)

# Replay 1783413739 dynamic-region bounding boxes (x0, y0, x1, y1), half-open.
# Derived from replay event coordinates mapped through GraphwarPlane (scale ~25.52 px/unit,
# center ~(940.4, 579.0)):
# - Effects 180491 (Ash), 180492 (Death), 180493 (Death): max particle radius <= 22.2 px -> 50x50 box.
# - Soldier 180469 ("Wolfram") rotating turn ring: outer radius 23.0 px -> 50x50 box.
PARTICLE_REGIONS: dict[str, tuple[int, int, int, int]] = {
    "effect_180491_ash": (1294, 804, 1344, 854),
    "effect_180492_death": (857, 850, 907, 900),
    "effect_180493_death": (470, 514, 520, 564),
}
RING_REGION = (1336, 692, 1386, 742)
TIMER_BOX = (0, 1066, 220, 1156)
FORMULA_BOX = (310, 1066, 1734, 1156)
CARET_BOXES: dict[str, tuple[int, int, int, int]] = {
    "linear": (1202, 1066, 1205, 1156),
    "cosine": (1382, 1066, 1385, 1156),
}

CRATER_CENTERS = ((363, 527), (1429, 835))
CRATER_HALF = 24
POST_EXPIRY_WAIT_S = 16.5


def require(ok: bool, detail: str) -> None:
    if not ok:
        raise ValueError(detail)


def resolve_reference_dir(repo_root: Path | None = None) -> Path:
    root = repo_root or HERE.parents[1]
    local_ref = root / ".reference"
    if local_ref.is_dir():
        return local_ref.resolve()
    proc = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        common = Path(proc.stdout.strip())
        if not common.is_absolute():
            common = (root / common).resolve()
        cand = common.parent / ".reference"
        if cand.is_dir():
            return cand.resolve()
    return local_ref


def load_rgb(path: Path) -> np.ndarray:
    with Image.open(path) as img:
        if img.size != (EXPECT_W, EXPECT_H):
            raise ValueError(f"expected {EXPECT_W}x{EXPECT_H}, got {img.size} for {path}")
        return np.asarray(img.convert("RGB"), dtype=np.uint8)


def rect_mask(box: tuple[int, int, int, int]) -> np.ndarray:
    x0, y0, x1, y1 = box
    require(0 <= x0 < x1 <= EXPECT_W and 0 <= y0 < y1 <= EXPECT_H, f"invalid box {box}")
    mask = np.zeros((EXPECT_H, EXPECT_W), dtype=bool)
    mask[y0:y1, x0:x1] = True
    return mask


def cluster_mask(mask: np.ndarray, cell: int = 20) -> list[dict]:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return []
    cells: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for x, y in zip(xs.tolist(), ys.tolist()):
        cells.setdefault((x // cell, y // cell), []).append((x, y))
    seen: set[tuple[int, int]] = set()
    clusters: list[dict] = []
    for c in cells:
        if c in seen:
            continue
        q = deque([c])
        seen.add(c)
        members: list[tuple[int, int]] = []
        while q:
            cx, cy = q.popleft()
            members.extend(cells[(cx, cy)])
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nc = (cx + dx, cy + dy)
                    if nc in cells and nc not in seen:
                        seen.add(nc)
                        q.append(nc)
        xs_m = [p[0] for p in members]
        ys_m = [p[1] for p in members]
        x0, y0, x1, y1 = min(xs_m), min(ys_m), max(xs_m) + 1, max(ys_m) + 1
        clusters.append(
            {
                "px": len(members),
                "bbox": [x0, y0, x1, y1],
                "center": [round((x0 + x1) / 2.0, 1), round((y0 + y1) / 2.0, 1)],
            }
        )
    clusters.sort(key=lambda item: (-item["px"], item["bbox"]))
    return clusters


def crater_digests(rgb: np.ndarray) -> dict[str, str]:
    out: dict[str, str] = {}
    for x, y in CRATER_CENTERS:
        patch = rgb[y - CRATER_HALF : y + CRATER_HALF, x - CRATER_HALF : x + CRATER_HALF]
        out[f"{x},{y}"] = hashlib.sha256(patch.tobytes()).hexdigest()
    return out


def decompose_pair(
    a_rgb: np.ndarray,
    b_rgb: np.ndarray,
    *,
    reference: dict,
    mode: str,
    require_same_text: bool = False,
) -> dict:
    """Decompose every differing pixel between two 1920x1160 replay_end frames."""
    require(mode in ("live_9s", "checkpoint_paused", "live_post_expiry"), f"unknown mode {mode}")
    require(a_rgb.shape == (EXPECT_H, EXPECT_W, 3) and b_rgb.shape == (EXPECT_H, EXPECT_W, 3), "shape mismatch")

    obs_ref = reference["obstacle"]
    label_a, caret_a = rfe.formula(a_rgb, obs_ref, loaded=False)
    label_b, caret_b = rfe.formula(b_rgb, obs_ref, loaded=False)
    require(label_a in ("linear", "cosine"), f"unrecognized formula A: {label_a}")
    require(label_b in ("linear", "cosine"), f"unrecognized formula B: {label_b}")
    same_text = label_a == label_b
    if require_same_text:
        require(same_text, f"expected same formula text, got {label_a} vs {label_b}")

    craters_a = crater_digests(a_rgb)
    craters_b = crater_digests(b_rgb)
    expected_played = {k: v["played"] for k, v in obs_ref["samples"].items()}
    craters_ok = (craters_a == expected_played) and (craters_b == expected_played)

    diff = np.any(a_rgb != b_rgb, axis=2)
    total_diff = int(diff.sum())

    region_counts: dict[str, int] = {}
    accounted = np.zeros((EXPECT_H, EXPECT_W), dtype=bool)

    for name, box in PARTICLE_REGIONS.items():
        rm = rect_mask(box)
        region_counts[name] = int((diff & rm).sum())
        accounted |= rm

    ring_m = rect_mask(RING_REGION)
    region_counts["soldier_180469_ring"] = int((diff & ring_m).sum())
    accounted |= ring_m

    timer_m = rect_mask(TIMER_BOX)
    region_counts["timer_label"] = int((diff & timer_m).sum())
    accounted |= timer_m

    caret_m = np.zeros((EXPECT_H, EXPECT_W), dtype=bool)
    if same_text:
        caret_m |= rect_mask(CARET_BOXES[label_a])
    else:
        caret_m |= rect_mask(CARET_BOXES["linear"]) | rect_mask(CARET_BOXES["cosine"])
    formula_m = rect_mask(FORMULA_BOX)
    formula_non_caret_m = formula_m & ~caret_m

    region_counts["caret"] = int((diff & caret_m).sum())
    region_counts["formula_text_non_caret"] = int((diff & formula_non_caret_m).sum())
    accounted |= formula_m

    unaccounted_m = diff & ~accounted
    unaccounted_px = int(unaccounted_m.sum())
    particle_total = sum(region_counts[k] for k in PARTICLE_REGIONS)

    violations: list[str] = []
    if not craters_ok:
        violations.append(
            f"crater digests mismatch: A={craters_a} B={craters_b} expected={expected_played}"
        )
    if unaccounted_px != 0:
        violations.append(f"unaccounted pixels outside dynamic boxes: {unaccounted_px}")
    if same_text and region_counts["formula_text_non_caret"] != 0:
        violations.append(
            f"unexpected formula pixels outside caret on same-text pair: "
            f"{region_counts['formula_text_non_caret']}"
        )

    if mode == "live_9s":
        for name in PARTICLE_REGIONS:
            if region_counts[name] == 0:
                violations.append(f"expected active RNG particle diff in {name} at t=9s, got 0")
    elif mode == "checkpoint_paused":
        if region_counts["soldier_180469_ring"] != 0:
            violations.append(
                f"expected 0 ring diff at exact paused checkpoint 511121, got "
                f"{region_counts['soldier_180469_ring']}"
            )
        if region_counts["timer_label"] != 0:
            violations.append(
                f"expected 0 timer diff at exact paused checkpoint 511121, got "
                f"{region_counts['timer_label']}"
            )
        if particle_total == 0:
            violations.append("expected active RNG particle clouds at checkpoint 511121, got 0")
    elif mode == "live_post_expiry":
        if particle_total != 0:
            violations.append(
                f"expected all 3 particle clouds expired (0 px) after 16.5s, got {particle_total} "
                f"({ {k: region_counts[k] for k in PARTICLE_REGIONS} })"
            )

    return {
        "mode": mode,
        "labels": {"a": [label_a, caret_a], "b": [label_b, caret_b]},
        "same_text": same_text,
        "craters_ok": craters_ok,
        "total_diff_px": total_diff,
        "particle_total_px": particle_total,
        "regions": region_counts,
        "unaccounted_px": unaccounted_px,
        "unaccounted_clusters": cluster_mask(unaccounted_m),
        "all_clusters": cluster_mask(diff),
        "violations": violations,
        "ok": len(violations) == 0,
    }


def verify_capture_manifest(folder: Path, expected_profile: str, reference: dict) -> dict:
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    require(manifest.get("ok") is True, f"capture failed in {folder}")
    for key in rfe.CONDITIONS:
        require(
            manifest.get(key) == reference[key],
            f"condition {key} mismatch in {folder}: {manifest.get(key)!r} != {reference[key]!r}",
        )
    require(
        manifest.get("replays_seeded") == [fc.OBSTACLE_REPLAY],
        f"wrong replay seeded in {folder}: {manifest.get('replays_seeded')}",
    )
    require(
        manifest.get("obstacle_replay_sha256") == fc.OBSTACLE_SHA256,
        f"wrong obstacle digest in {folder}",
    )
    return manifest


def capture_control_run(
    *,
    side: str,
    mode: str,
    out_dir: Path,
    display_num: int,
    profile: str,
    game_dir: Path,
    snapshot_dir: Path,
    client_dir: Path | None = None,
    engine_bin: Path | None = None,
    break_play_click: bool = False,
) -> dict:
    """Run an unhooked Xvfb 1920x1160 capture for checkpoint_paused or live_post_expiry."""
    require(mode in ("checkpoint_paused", "live_post_expiry"), f"unsupported capture mode {mode}")
    require(side in ("original", "ours"), f"unsupported side {side}")
    require(profile in ("vulkan", "opengl"), f"unsupported profile {profile}")

    out_dir = out_dir.resolve()
    frames_dir = out_dir / "frames"
    home_dir = out_dir / "home"
    for d in (out_dir, frames_dir, home_dir):
        d.mkdir(parents=True, exist_ok=True)

    expected = fc.frozen_digests([fc.OBSTACLE_REPLAY])
    require(expected[fc.OBSTACLE_REPLAY] == fc.OBSTACLE_SHA256, "frozen obstacle digest mismatch")
    seeded = fc.seed_replays(side, str(home_dir), str(snapshot_dir), [fc.OBSTACLE_REPLAY], expected=expected)

    extra_args = ["--rendering-driver", "opengl3"] if profile == "opengl" else []
    manifest: dict = {
        "side": side,
        "flow": "replay",
        "control_mode": mode,
        "frame_clock": "monotonic",
        "settle_boot_s": 4.0,
        "display": f":{display_num}",
        "game_args": extra_args,
        "replays_seeded": seeded,
        "replay_sha256": expected,
        "obstacle_replay_sha256": fc.OBSTACLE_SHA256,
        "frames_per_screen": fc.FRAMES_PER_SCREEN,
        "frame_gap_s": fc.FRAME_GAP_S,
        "frames": [],
        "steps": [],
    }

    xvfb = game = None
    xlog = flog = None
    ok = False
    started = time.monotonic()
    try:
        xvfb, display, env, xlog = fc.start_xvfb(display_num, str(out_dir / "xvfb.log"))
        require(fc.wait_display(display, env) and xvfb.poll() is None, f"Xvfb :{display_num} failed")

        game, genv, title, flog = fc.start_game(
            side,
            display,
            str(home_dir),
            str(out_dir / "game.log"),
            extra_args,
            engine=str(engine_bin.resolve()) if engine_bin else None,
            game_dir=str(game_dir.resolve()),
            ours_mode="project",
            client=str(client_dir.resolve()) if client_dir else None,
        )
        win = fc.wait_window(display, genv, title)
        require(bool(win), "game window did not appear")
        time.sleep(4.0)

        # Open ReplayLobby -> load 1783413739 (paused at checkpoint 0 = tick 510842).
        fc.click(genv, fc.REPLAYS_BTN, 2.0)
        fc.click(genv, fc.REPLAY_ROW1_PLAY[side], 2.0)
        for i in range(1, fc.FRAMES_PER_SCREEN + 1):
            rec = fc.snap(genv, win, str(frames_dir / f"replay_play_{i}.png"))
            rec.update(screen="replay_play", index=i, t_rel_s=round(time.monotonic() - started, 6))
            manifest["frames"].append(rec)
            if i < fc.FRAMES_PER_SCREEN:
                time.sleep(fc.FRAME_GAP_S)

        if break_play_click:
            # Deliberate negative wiring control: click empty board area so replay stays paused
            # on PlayScreen (same screen, valid formula, but craters uncarved and soldiers alive).
            fc.click(genv, (960, 400), 2.0)
            manifest["steps"].append({"action": "broken_click", "xy": [960, 400], "settle_s": 2.0})
        elif mode == "checkpoint_paused":
            # Step 3 checkpoints: 510842 -> 510992 -> 511070 -> 511121 (EndingGame, paused).
            for step_idx in range(3):
                fc.click(genv, NEXT_CHECKPOINT_BTN, 1.0)
                manifest["steps"].append(
                    {"action": "next_checkpoint", "step": step_idx + 1, "xy": list(NEXT_CHECKPOINT_BTN)}
                )
            time.sleep(1.5)
        elif mode == "live_post_expiry":
            # Unpause and let all 5 effect groups spawn, step, and naturally expire (> tick 511711).
            fc.click(genv, PLAY_PAUSE_BTN, POST_EXPIRY_WAIT_S)
            manifest["steps"].append(
                {"action": "play_post_expiry", "xy": list(PLAY_PAUSE_BTN), "settle_s": POST_EXPIRY_WAIT_S}
            )

        for i in range(1, fc.FRAMES_PER_SCREEN + 1):
            rec = fc.snap(genv, win, str(frames_dir / f"replay_end_{i}.png"))
            rec.update(screen="replay_end", index=i, t_rel_s=round(time.monotonic() - started, 6))
            manifest["frames"].append(rec)
            if i < fc.FRAMES_PER_SCREEN:
                time.sleep(fc.FRAME_GAP_S)
        ok = True
    except Exception as exc:
        manifest["error"] = str(exc)
    finally:
        for proc in (game, xvfb):
            fc.kill_proc(proc)
        for fh in (flog, xlog):
            if fh is not None:
                fh.close()

    game_log = (out_dir / "game.log").read_text(encoding="utf-8", errors="replace")
    renderer = ""
    for line in game_log.splitlines():
        if " - Using Device" in line:
            renderer = line.strip()
            break
    manifest["renderer"] = renderer
    manifest["msaa_2d_unsupported"] = "2D MSAA is not yet supported" in game_log
    manifest["ok"] = ok
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def analyze_directories(
    dir_a: Path,
    dir_b: Path,
    *,
    profile: str,
    mode: str,
    require_same_text: bool = False,
    frame_index: int = 1,
) -> dict:
    ref_all = json.loads(rfe.FIXTURE.read_text(encoding="utf-8"))
    reference = ref_all[profile]
    man_a = verify_capture_manifest(dir_a, profile, reference)
    man_b = verify_capture_manifest(dir_b, profile, reference)
    a_rgb = load_rgb(dir_a / "frames" / f"replay_end_{frame_index}.png")
    b_rgb = load_rgb(dir_b / "frames" / f"replay_end_{frame_index}.png")
    report = decompose_pair(a_rgb, b_rgb, reference=reference, mode=mode, require_same_text=require_same_text)
    report["profile"] = profile
    report["frame_index"] = frame_index
    report["sides"] = {"a": man_a["side"], "b": man_b["side"]}
    report["renderer"] = man_a["renderer"]
    return report


def main(argv: list[str] | None = None) -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="cmd", required=True)

    an = sub.add_parser("analyze", help="decompose exact pixel diffs between two captured runs")
    an.add_argument("--a", type=Path, required=True)
    an.add_argument("--b", type=Path, required=True)
    an.add_argument("--profile", choices=("vulkan", "opengl"), required=True)
    an.add_argument("--mode", choices=("live_9s", "checkpoint_paused", "live_post_expiry"), required=True)
    an.add_argument("--require-same-text", action="store_true")
    an.add_argument("--frame-index", type=int, default=1, choices=(1, 2, 3))

    cap = sub.add_parser("capture-pair", help="run live unhooked control experiment on original and rebuilt player")
    cap.add_argument("--client", type=Path, required=True)
    cap.add_argument("--out", type=Path, required=True)
    cap.add_argument("--profile", choices=("vulkan", "opengl"), required=True)
    cap.add_argument("--mode", choices=("checkpoint_paused", "live_post_expiry"), required=True)
    cap.add_argument("--display-base", type=int, default=240)
    cap.add_argument("--reference", type=Path, default=None)
    cap.add_argument("--break-ours-wiring", action="store_true", help="negative control: click wrong coord on ours")

    args = cli.parse_args(argv)
    try:
        if args.cmd == "analyze":
            report = analyze_directories(
                args.a,
                args.b,
                profile=args.profile,
                mode=args.mode,
                require_same_text=args.require_same_text,
                frame_index=args.frame_index,
            )
            print(json.dumps(report, indent=2))
            return 0 if report["ok"] else 1

        ref_dir = args.reference.resolve() if args.reference else resolve_reference_dir()
        game_dir = ref_dir / "game"
        snap_dir = ref_dir / "replays" / "gw2-replays-snapshot" / "replays"
        godot = ref_dir / "godot" / "Godot_v4.7.2-stable_linux.x86_64"
        orig_out = args.out / "original"
        ours_out = args.out / "ours"
        m_orig = capture_control_run(
            side="original",
            mode=args.mode,
            out_dir=orig_out,
            display_num=args.display_base,
            profile=args.profile,
            game_dir=game_dir,
            snapshot_dir=snap_dir,
        )
        require(m_orig.get("ok") is True, f"original capture failed: {m_orig.get('error')}")
        m_ours = capture_control_run(
            side="ours",
            mode=args.mode,
            out_dir=ours_out,
            display_num=args.display_base + 1,
            profile=args.profile,
            game_dir=game_dir,
            snapshot_dir=snap_dir,
            client_dir=args.client,
            engine_bin=godot,
            break_play_click=args.break_ours_wiring,
        )
        require(m_ours.get("ok") is True, f"ours capture failed: {m_ours.get('error')}")
        report = analyze_directories(orig_out, ours_out, profile=args.profile, mode=args.mode)
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
