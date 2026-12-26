#!/usr/bin/env python3
"""Live dual-end `.gwr` replay playback truth verification (Linux 2.0.60 vs rebuilt player-build).

Runs the exact same pinned replay file from the frozen read-only replay snapshot
on BOTH:
  1. Unmodified original Linux 2.0.60 (`libgraphwarrust.so` + `Graphwar.pck`)
  2. Verified release `player-build` (`libgw2_rebuild.so` with exact 2 original
     exports `__cxa_thread_atexit_impl` and `gdext_rust_init`, 0 `gw2_*` exports,
     rejecting `ORIG_SO_SHA256`, and verified live via `/proc/self/maps` + ClassDB)

inside a private loopback-only network namespace (`{lo}`), seeding the replay
into isolated per-side temporary `HOME` user-data directories (`--seed-replays`
discipline, never mutating the frozen snapshot) and driving live Godot UI across:
  1. `MainMenu -> ReplayLobby`: identical entry count, timestamp/title labels,
     mode icons, and `PlayReplayButton` presence (fail-closed if list is empty).
  2. `PlayReplayButton -> PlayScreen`: live playback starts at Checkpoint 0 with
     `PlayScreen` visible, `PlayPauseButton` visible, non-empty entity set.
  3. Checkpoint 1 (`⏭`): deterministic `Line2D` point array SHA-256 parity,
     `ViewFunctionsLabel` toggle state & text parity, `TimerLabel`, entity count.
  4. Live Pause / Resume (`PlayPauseButton`): real-time `TimerLabel` countdown
     freezes across a 1.6 s pause window and resumes advancing afterward.
  5. Checkpoint 3 (Turn 2 `Line2D` SHA-256 parity) -> Checkpoint 4 (final
     `EndingGame` checkpoint: verifies Original 2.0.60's `AppMode::Replay`
     suppression of `EndGamePopUp`) -> Rewind (`⏮︎` back to Checkpoint 0 reset parity).
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from build_client import stage_views  # noqa: E402
import dual_end_pilot as pilot  # noqa: E402
from extract_assets import prepare_assets  # noqa: E402
from xvfb_screen import screen_args  # noqa: E402

WORK_BASE = REPO_ROOT / '.agent-work/dual-end-replay-truth'
DEFAULT_DISPLAY_NUM = 86

# Pinned compact, multi-turn, timed, complete replay in the read-only frozen snapshot:
#   US Room 1 (DiffEqFunction, SequentialTurns, Timer2m, cmdgz vs Multivac, 2 turns -> EndingGame)
#   Checkpoints: [5732, 6353, 6903, 7203, 7246]
PINNED_REPLAY_NAME = '1783012445'
PINNED_REPLAY_SHA256 = '756b4f38a977787b03fd206c37bdd0ad094cc40ed1f6c93434667286c4663820'
PINNED_REPLAY_GAME_NAME = 'US Room 1'
PINNED_REPLAY_UTC = datetime.datetime.fromtimestamp(
    int(PINNED_REPLAY_NAME), tz=datetime.timezone.utc
).strftime('%Y-%m-%d %H:%M:%S')

ORIGINAL_APP_USERDATA = 'Graphwar'
REBUILT_APP_USERDATA = 'Graphwar II — Client Rebuild'

SHA256_HEX_RE = re.compile(r'^[0-9a-f]{64}$')
TIMER_MMSS_RE = re.compile(r'^\d{2}:\d{2}$')

REPLAY_TRUTH_GD = r'''extends SceneTree
## Live dual-end replay playback probe (Linux 2.0.60 & rebuilt player-build).
## Uses ONLY standard Godot scene-tree APIs (zero dev diagnostics).

var scene: Node
var lobby: Control
var play: Control
var popup: Control
var edit: LineEdit
var runtime_probe: Dictionary = {}

func _initialize() -> void:
	run.call_deferred()

func stop_test(msg: String) -> void:
	print("FAIL ", msg)
	quit(1)

func inspect_runtime_library() -> Dictionary:
	var mapped_exec_paths: Array = []
	var seen := {}
	var maps_readable := false
	var f = FileAccess.open("/proc/self/maps", FileAccess.READ)
	if f != null:
		maps_readable = true
		var exe_path := OS.get_executable_path()
		while not f.eof_reached():
			var line := f.get_line()
			if line == "":
				continue
			var sp1 := line.find(" ")
			if sp1 <= 0:
				continue
			var sp2 := line.find(" ", sp1 + 1)
			if sp2 <= sp1 + 1:
				continue
			var perms := line.substr(sp1 + 1, sp2 - sp1 - 1)
			if not perms.contains("x"):
				continue
			var slash := line.find("/", sp2 + 1)
			if slash < 0:
				continue
			var path := line.substr(slash).strip_edges()
			if path == exe_path:
				continue
			if path.begins_with("/usr/") or path.begins_with("/lib/") or path.begins_with("/lib64/"):
				continue
			if not seen.has(path):
				seen[path] = true
				mapped_exec_paths.append(path)
		f.close()
	mapped_exec_paths.sort()
	return {
		"has_graphwar_root_node": ClassDB.class_exists("GraphwarRootNode"),
		"has_dev_diagnostics": ClassDB.class_has_method("GraphwarRootNode", "live_state_snapshot"),
		"maps_readable": maps_readable,
		"mapped_exec_paths": mapped_exec_paths,
	}

func find_button(parent: Node, cmd: String) -> BaseButton:
	for b in parent.find_children("*", "GraphwarButton", true, false):
		if b.get("input_text") == cmd:
			return b
	return null

func press_button(parent: Node, cmd: String) -> bool:
	var b := find_button(parent, cmd)
	if b == null:
		stop_test("missing GraphwarButton input_text=" + cmd)
		return false
	b.emit_signal("pressed")
	return true

func wait_frames(n: int) -> void:
	for _i in range(n):
		await process_frame

func wait_until(pred: Callable, timeout_ms: int) -> bool:
	var deadline := Time.get_ticks_msec() + timeout_ms
	while Time.get_ticks_msec() < deadline:
		if pred.call():
			return true
		await process_frame
	return false

func tex_basename(node) -> Variant:
	if node == null:
		return null
	if "icon" in node and node.icon != null:
		return node.icon.resource_path.get_file().get_basename()
	if node.has_method("get_texture"):
		var t = node.get_texture()
		return t.resource_path.get_file().get_basename() if t != null else null
	return null

func visible_entity_positions() -> Array:
	var out: Array = []
	var seen := {}
	if play == null:
		return out
	var board = play.find_child("GraphwarPlane", true, false)
	if board == null:
		return out
	for spr in board.find_children("*", "Sprite2D", true, false):
		if not spr.visible or not spr.is_visible_in_tree():
			continue
		var parent = spr.get_parent()
		if parent == null or not parent.is_class("EntityDrawer"):
			continue
		var sz: Vector2 = parent.size
		if sz.x <= 0.0 or sz.y <= 0.0:
			continue
		var k: float = sz.x / 50.0
		var s: float = -1.0 if spr.scale.x < 0.0 else 1.0
		var bx: float = (spr.position.x - sz.x * 0.5) / (s * k)
		var by: float = (sz.y * 0.5 - spr.position.y) / k
		var key := "%.2f,%.2f" % [bx, by]
		if not seen.has(key):
			seen[key] = true
			out.append([snappedf(bx, 0.01), snappedf(by, 0.01)])
	out.sort()
	return out

func dump_lines() -> Dictionary:
	var lines_out: Array = []
	if play == null:
		return {"line_count": 0, "total_points": 0, "lines": lines_out}
	var board = play.find_child("GraphwarPlane", true, false)
	if board == null:
		return {"line_count": 0, "total_points": 0, "lines": lines_out}
	var total_pts := 0
	for node in board.find_children("*", "Line2D", true, false):
		var l2 := node as Line2D
		if l2 == null or not l2.visible:
			continue
		var pts := l2.get_points()
		var cnt := pts.size()
		if cnt <= 0:
			continue
		total_pts += cnt
		var spb := StreamPeerBuffer.new()
		spb.big_endian = false
		for i in range(cnt):
			var p: Vector2 = pts[i]
			spb.put_float(p.x)
			spb.put_float(p.y)
		var ctx := HashingContext.new()
		ctx.start(HashingContext.HASH_SHA256)
		ctx.update(spb.data_array)
		lines_out.append({
			"point_count": cnt,
			"first_point": [pts[0].x, pts[0].y],
			"last_point": [pts[cnt - 1].x, pts[cnt - 1].y],
			"points_sha256": ctx.finish().hex_encode(),
		})
	lines_out.sort_custom(func(a, b): return String(a["points_sha256"]) < String(b["points_sha256"]))
	return {
		"line_count": lines_out.size(),
		"total_points": total_pts,
		"lines": lines_out,
	}

func dump_endgame_popup() -> Dictionary:
	var team_lbl = popup.find_child("TeamVictoryLabel", true, false)
	var self_lbl = popup.find_child("SelfVictoryLabel", true, false)
	var visible_slots: Array = []
	for i in range(1, 11):
		var slot = popup.find_child("VictoryPlayerContainer%d" % i, true, false)
		if slot != null and slot.is_visible_in_tree():
			var items: Array = []
			for key in ["SkinIcon", "FaceIcon", "HatIcon"]:
				var icon = slot.find_child(key, true, false)
				items.append(icon.texture.resource_path.get_file().get_basename() if (icon and icon.texture) else null)
			visible_slots.append({
				"slot": i,
				"cosmetics": items,
			})
	return {
		"popup_visible": popup.is_visible_in_tree(),
		"team_label": team_lbl.text if team_lbl else null,
		"self_label": self_lbl.text if self_lbl else null,
		"visible_victory_slots": visible_slots,
	}

func dump_play_state() -> Dictionary:
	var timer_lbl = play.find_child("TimerLabel", true, false)
	var offset_lbl = play.find_child("OffsetLabel", true, false)
	var view_lbl = play.find_child("ViewFunctionsLabel", true, false)
	var view_btn = play.find_child("ViewFunctionButton", true, false)
	var pp_btn = play.find_child("PlayPauseButton", true, false)
	var entities := visible_entity_positions()
	return {
		"play_visible": play.is_visible_in_tree(),
		"popup_visible": popup.is_visible_in_tree(),
		"play_pause_visible": pp_btn.is_visible_in_tree() if pp_btn else false,
		"play_pause_icon": tex_basename(pp_btn),
		"input_text": edit.text if edit else null,
		"input_editable": edit.editable if edit else null,
		"timer_label": timer_lbl.text if timer_lbl else null,
		"offset_label": offset_lbl.text if offset_lbl else null,
		"view_functions_visible": view_lbl.is_visible_in_tree() if view_lbl else null,
		"view_functions_text": view_lbl.get_parsed_text() if view_lbl else null,
		"view_btn_icon": tex_basename(view_btn),
		"entity_count": entities.size(),
		"entities": entities,
		"line_summary": dump_lines(),
	}

func parse_mmss_seconds(text: String) -> int:
	var s := text.strip_edges()
	if s.length() != 5 or s[2] != ":":
		return -1
	var m_str := s.substr(0, 2)
	var sec_str := s.substr(3, 2)
	if not m_str.is_valid_int() or not sec_str.is_valid_int():
		return -1
	return int(m_str) * 60 + int(sec_str)

func run() -> void:
	if DisplayServer.get_name() == "headless":
		root.size = Vector2i(1920, 1160)
		root.content_scale_size = root.size

	var scene_path := "res://main.tscn" if FileAccess.file_exists("res://Graphwar.gdextension") else "res://scenes/main.tscn"
	scene = load(scene_path).instantiate()
	root.add_child(scene)
	current_scene = scene
	runtime_probe = inspect_runtime_library()
	lobby = scene.find_child("ReplayLobby", true, false)
	play = scene.find_child("PlayScreen", true, false)
	popup = scene.find_child("EndGamePopUp", true, false)
	edit = play.find_child("GraphwarFunctionInput", true, false) if play else null
	await wait_frames(10)

	# 1. MainMenu -> ReplayLobby
	if not press_button(scene, "replay"):
		return
	var rows_box = scene.find_child("ReplaysContainer", true, false)
	if rows_box == null:
		stop_test("missing ReplaysContainer")
		return
	var ok_lobby := await wait_until(func():
		return lobby != null and lobby.is_visible_in_tree() and rows_box.get_child_count() >= 1
	, 8000)
	await wait_frames(12)
	if not ok_lobby or rows_box.get_child_count() == 0:
		stop_test("ReplayLobby empty (seed-replays failed; count=%d)" % rows_box.get_child_count())
		return

	var lobby_entries: Array = []
	for row in rows_box.get_children():
		var rname = row.find_child("ReplayName", true, false)
		var gname = row.find_child("GameName", true, false)
		var pbtn = row.find_child("PlayReplayButton", true, false)
		var mode_icons := {}
		for mname in ["AxisModeButton", "FunctionModeButton", "TurnModeButton", "TimeModeButton"]:
			var mb = row.find_child(mname, true, false)
			mode_icons[mname] = {
				"icon": tex_basename(mb),
				"text": mb.text if mb else null,
			}
		lobby_entries.append({
			"replay_name": rname.text if rname else null,
			"game_name": gname.text if gname else null,
			"mode_icons": mode_icons,
			"play_replay_button_present": pbtn != null,
			"play_replay_button_visible": pbtn.is_visible_in_tree() if pbtn else false,
			"play_replay_button_icon": tex_basename(pbtn),
		})
	var lobby_info := {
		"display_server": DisplayServer.get_name(),
		"lobby_visible": lobby.is_visible_in_tree(),
		"entry_count": lobby_entries.size(),
		"entries": lobby_entries,
	}

	# 2. Click PlayReplayButton -> PlayScreen at Checkpoint 0 (paused)
	var first_play_btn = rows_box.get_child(0).find_child("PlayReplayButton", true, false)
	if first_play_btn == null:
		stop_test("missing PlayReplayButton on row 0")
		return
	first_play_btn.emit_signal("pressed")
	var ok_play := await wait_until(func():
		var pp = play.find_child("PlayPauseButton", true, false)
		return play.is_visible_in_tree() and pp != null and pp.is_visible_in_tree() and visible_entity_positions().size() >= 1
	, 8000)
	if not ok_play:
		stop_test("timed out entering PlayScreen from PlayReplayButton")
		return
	await wait_frames(12)
	var cp0 := dump_play_state()

	# 3. Seek to Checkpoint 1 (Turn 1 curve complete, paused) + ViewFunctionsLabel toggle
	if not press_button(play, "⏭"):
		return
	await wait_frames(15)
	var cp1_before_vf := dump_play_state()
	if not press_button(play, "toggle_view_functions"):
		return
	await wait_frames(8)
	var cp1_after_vf := dump_play_state()

	# 4. Live Pause / Resume check during real-time WaitingForFunctions countdown
	var timer_lbl := play.find_child("TimerLabel", true, false) as Label
	var pp_btn := play.find_child("PlayPauseButton", true, false)
	var timer_before_resume: String = timer_lbl.text if timer_lbl != null else ""
	if not press_button(play, "play_pause"):
		return
	await wait_frames(4)
	var icon_after_initial_resume = tex_basename(pp_btn)

	# Wait for Turn 2 WaitingForFunctions to start (TimerLabel changes from CP 1's frozen value
	# to the fresh turn countdown e.g. 02:00), then tick down at least 1 second (e.g. 02:00 -> 01:59).
	var first_mmss := ""
	var first_mmss_sec := -1
	var ticked_mmss := ""
	var ticked_mmss_sec := -1
	var saw_turn_timer_start := false
	var countdown_deadline := Time.get_ticks_msec() + 8000
	while Time.get_ticks_msec() < countdown_deadline:
		var t: String = timer_lbl.text if timer_lbl != null else ""
		var sec := parse_mmss_seconds(t)
		if sec >= 0:
			if not saw_turn_timer_start:
				if t != timer_before_resume:
					saw_turn_timer_start = true
					first_mmss = t
					first_mmss_sec = sec
			elif sec < first_mmss_sec:
				ticked_mmss = t
				ticked_mmss_sec = sec
				break
			elif sec > first_mmss_sec:
				# Timer reset upward to a fresh turn timer; track from the new start.
				first_mmss = t
				first_mmss_sec = sec
		await process_frame
	if ticked_mmss == "":
		stop_test("TimerLabel never ticked down after turn timer start (before=%s, first=%s, last=%s)" % [
			timer_before_resume, first_mmss, timer_lbl.text if timer_lbl != null else "null"
		])
		return

	# Pause playback and verify TimerLabel stays strictly frozen over 1,600 ms.
	if not press_button(play, "play_pause"):
		return
	await wait_frames(4)
	var icon_when_paused = tex_basename(pp_btn)
	var timer_at_pause: String = timer_lbl.text if timer_lbl != null else ""
	var sec_at_pause := parse_mmss_seconds(timer_at_pause)
	var pause_samples: Array = [timer_at_pause]
	var pause_frames := 0
	var pause_start_ms := Time.get_ticks_msec()
	var pause_end_ms := pause_start_ms + 1600
	while Time.get_ticks_msec() < pause_end_ms:
		await process_frame
		pause_frames += 1
		var cur_t: String = timer_lbl.text if timer_lbl != null else ""
		if not pause_samples.has(cur_t):
			pause_samples.append(cur_t)
	var pause_window_ms := Time.get_ticks_msec() - pause_start_ms
	var timer_after_pause_window: String = timer_lbl.text if timer_lbl != null else ""

	# Resume playback and verify TimerLabel advances (decrements) again.
	if not press_button(play, "play_pause"):
		return
	await wait_frames(4)
	var icon_after_second_resume = tex_basename(pp_btn)
	var resume_start_ms := Time.get_ticks_msec()
	var resume_deadline := resume_start_ms + 3500
	var timer_after_resume: String = timer_at_pause
	var sec_after_resume: int = sec_at_pause
	while Time.get_ticks_msec() < resume_deadline:
		await process_frame
		var cur_t: String = timer_lbl.text if timer_lbl != null else ""
		var cur_sec := parse_mmss_seconds(cur_t)
		if cur_t != timer_at_pause and cur_sec >= 0 and cur_sec < sec_at_pause:
			timer_after_resume = cur_t
			sec_after_resume = cur_sec
			break
	var resume_advance_ms := Time.get_ticks_msec() - resume_start_ms

	var pause_resume_info := {
		"icon_after_initial_resume": icon_after_initial_resume,
		"first_mmss": first_mmss,
		"ticked_mmss": ticked_mmss,
		"icon_when_paused": icon_when_paused,
		"timer_at_pause": timer_at_pause,
		"timer_after_pause_window": timer_after_pause_window,
		"pause_samples": pause_samples,
		"pause_frames": pause_frames,
		"pause_window_ms": pause_window_ms,
		"timer_frozen_while_paused": (pause_samples.size() == 1 and timer_after_pause_window == timer_at_pause),
		"icon_after_second_resume": icon_after_second_resume,
		"timer_after_resume": timer_after_resume,
		"resume_advance_ms": resume_advance_ms,
		"timer_advanced_after_resume": (timer_after_resume != timer_at_pause and sec_after_resume >= 0 and sec_after_resume < sec_at_pause),
	}

	# 5. Deterministic Checkpoint 3 (Turn 2 curve) -> Checkpoint 4 (EndGame) -> Rewind to CP 0
	# Currently playing inside [6407, 6903) before CP 2 (6903); step twice forward to CP 3 (7203).
	if not press_button(play, "⏭"):
		return
	await wait_frames(10)
	if not press_button(play, "⏭"):
		return
	await wait_frames(15)
	var cp3_turn2 := dump_play_state()

	# Step once more to CP 4 (7246 = final EndingGame checkpoint) and capture state on BOTH ends.
	# Original Linux 2.0.60 (0x3a6f50..0x3a6f5e) suppresses EndGamePopUp in AppMode::Replay;
	# capturing both popup_visible and play state faithfully surfaces any divergence.
	if not press_button(play, "⏭"):
		return
	await wait_frames(15)
	var cp4_endgame := dump_endgame_popup()
	cp4_endgame["play_visible"] = play.is_visible_in_tree()
	cp4_endgame["timer_label"] = timer_lbl.text if timer_lbl != null else null
	cp4_endgame["entity_count"] = visible_entity_positions().size()
	cp4_endgame["line_summary"] = dump_lines()

	# Rewind back to CP 0 via 4x "⏮︎" presses (7246 -> 7203 -> 6903 -> 6353 -> 5732).
	for _r in range(4):
		if not press_button(play, "⏮︎"):
			return
		await wait_frames(10)
	await wait_frames(12)
	var after_rewind_cp0 := dump_play_state()

	var report := {
		"replay_lobby": lobby_info,
		"checkpoint_0": cp0,
		"checkpoint_1_before_vf": cp1_before_vf,
		"checkpoint_1_after_vf": cp1_after_vf,
		"pause_resume": pause_resume_info,
		"checkpoint_3_turn2": cp3_turn2,
		"checkpoint_4_endgame": cp4_endgame,
		"after_rewind_cp0": after_rewind_cp0,
		"runtime_probe": runtime_probe,
	}
	print("REPLAY_REPORT ", JSON.stringify(report))

	# Clean exit.
	press_button(play, "ask_exit_play")
	await wait_frames(6)
	press_button(scene, "exit_play")
	await wait_frames(6)
	scene.queue_free()
	await wait_frames(8)
	print("DONE")
	quit(0)
'''


# ---------------------------------------------------------------------------
# Worktree-Safe Reference & Staging Helpers (reusing dual_end_pilot gates)
# ---------------------------------------------------------------------------

def resolve_reference_dir(repo_root: Path = REPO_ROOT) -> Path:
    """Locate `.reference` in repo root or parent common git dir (worktree-safe)."""
    local_ref = repo_root / '.reference'
    if local_ref.exists():
        return local_ref.resolve()
    proc = subprocess.run(
        ['git', '-C', str(repo_root), 'rev-parse', '--git-common-dir'],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        common = Path(proc.stdout.strip())
        if not common.is_absolute():
            common = (repo_root / common).resolve()
        candidate = common.parent / '.reference'
        if candidate.exists():
            return candidate.resolve()
    return local_ref


def verify_original_assets_at(ref_dir: Path) -> tuple[str, str, Path, Path, Path]:
    """Verify original Linux 2.0.60 assets and Godot binary SHA-256."""
    game_dir = ref_dir / 'game'
    so_path = game_dir / 'libgraphwarrust.so'
    pck_path = game_dir / 'Graphwar.pck'
    godot_bin = ref_dir / 'godot/Godot_v4.7.2-stable_linux.x86_64'
    if not so_path.is_file():
        raise FileNotFoundError(f'missing original library: {so_path}')
    if not pck_path.is_file():
        raise FileNotFoundError(f'missing original pck: {pck_path}')
    if not godot_bin.is_file():
        raise FileNotFoundError(f'missing Godot binary: {godot_bin}')
    so_hash = pilot.sha256_file(so_path)
    pck_hash = pilot.sha256_file(pck_path)
    if so_hash != pilot.ORIG_SO_SHA256:
        raise RuntimeError(f'libgraphwarrust.so sha256 mismatch: {so_hash}')
    if pck_hash != pilot.PCK_SHA256:
        raise RuntimeError(f'Graphwar.pck sha256 mismatch: {pck_hash}')
    return so_hash, pck_hash, so_path, pck_path, godot_bin


def build_cargo_env_at(ref_dir: Path, target_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env['CARGO_TARGET_DIR'] = str(target_dir.resolve())
    if not env.get('CARGO_HOME'):
        cargo_home = ref_dir / 'cargo-home'
        if cargo_home.is_dir():
            env['CARGO_HOME'] = str(cargo_home.resolve())
    if not env.get('RUSTUP_HOME'):
        rustup_home = ref_dir / 'rustup'
        if rustup_home.is_dir():
            env['RUSTUP_HOME'] = str(rustup_home.resolve())
    tc_bin = ref_dir / 'rustup/toolchains/stable-x86_64-unknown-linux-gnu/bin'
    if tc_bin.is_dir():
        parts = [p for p in env.get('PATH', '').split(os.pathsep) if p]
        tc_str = str(tc_bin.resolve())
        if tc_str not in parts:
            env['PATH'] = os.pathsep.join([tc_str, *parts])
    return env


def resolve_rebuilt_so_at(
    explicit: Path | None,
    *,
    no_build: bool,
    ref_dir: Path,
) -> tuple[Path, str]:
    if explicit is not None:
        p = explicit.resolve()
        if not p.is_file():
            raise FileNotFoundError(f'--rebuilt-so/--reuse-so not found: {p}')
        return p, 'explicit_rebuilt_so'
    target_dir_env = os.environ.get('CARGO_TARGET_DIR')
    if no_build:
        candidates: list[Path] = []
        if target_dir_env:
            candidates.append(Path(target_dir_env) / 'release/libgw2_rebuild.so')
        candidates.extend([
            REPO_ROOT / '.agent-work/target/release/libgw2_rebuild.so',
            REPO_ROOT / 'target/release/libgw2_rebuild.so',
        ])
        for cand in candidates:
            if cand.is_file():
                return cand.resolve(), 'reused_no_build'
        raise FileNotFoundError(
            'no existing release libgw2_rebuild.so found with --no-build; '
            'pass --rebuilt-so/--reuse-so <path> or omit --no-build'
        )
    target_dir = Path(target_dir_env) if target_dir_env else (REPO_ROOT / '.agent-work/target')
    env = build_cargo_env_at(ref_dir, target_dir)
    cmd = [
        'cargo', 'build', '--frozen', '--release',
        '-p', 'gw2-rebuild', '--lib',
        '--no-default-features', '--features', 'player-build',
    ]
    print('[replay-truth] building release player-build:', ' '.join(cmd), flush=True)
    subprocess.run(cmd, cwd=REPO_ROOT, env=env, check=True)
    built = (target_dir / 'release/libgw2_rebuild.so').resolve()
    if not built.is_file():
        raise FileNotFoundError(f'expected built library missing: {built}')
    return built, 'cargo_player_build'


def stage_original_at(work: Path, *, orig_so: Path, pck_path: Path, godot_bin: Path) -> Path:
    orig_dir = work / 'orig_game'
    orig_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(godot_bin, orig_dir / 'Graphwar.x86_64')
    shutil.copy2(pck_path, orig_dir / 'Graphwar.pck')
    shutil.copy2(orig_so, orig_dir / 'libgraphwarrust.so')
    return orig_dir


def stage_rebuilt_at(work: Path, rebuilt_so: Path, *, pck_path: Path, godot_bin: Path) -> Path:
    stage = work / 'rebuilt_client'
    stage.mkdir(parents=True, exist_ok=True)
    stage_views(REPO_ROOT / 'client', stage)
    prepare_assets(pck_path, stage / 'assets')
    shutil.copyfile(rebuilt_so, stage / 'libgw2_rebuild.so')
    import_home = work / 'home_rebuilt_import'
    env = os.environ.copy()
    env.pop('WAYLAND_DISPLAY', None)
    for k, sub in (
        ('HOME', ''),
        ('XDG_DATA_HOME', '.local/share'),
        ('XDG_CONFIG_HOME', '.config'),
        ('XDG_CACHE_HOME', '.cache'),
    ):
        d = import_home / sub if sub else import_home
        d.mkdir(parents=True, exist_ok=True)
        env[k] = str(d)
    env['GODOT_SILENCE_ROOT_WARNING'] = '1'
    env['GW2_BROKER_ADDR'] = 'off'
    proc = subprocess.run(
        [str(godot_bin), '--headless', '--path', str(stage), '--import'],
        cwd=stage,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=180,
    )
    if proc.returncode != 0:
        raise RuntimeError(f'Godot --import failed (rc={proc.returncode}):\n' + proc.stdout[-2500:])
    return stage


def resolve_client_and_identity(
    *,
    client_arg: Path | None,
    rebuilt_so_arg: Path | None,
    no_build: bool,
    ref_dir: Path,
    pck_path: Path,
    godot_bin: Path,
):
    """Validate player-build identity & GDExtension binding and prepare client directory."""
    if client_arg is not None:
        binding = pilot.verify_client_gdextension_binding(client_arg)
        identity = binding['identity']
        artifact_identity = pilot.build_artifact_identity(
            identity,
            source='explicit_client_dir',
            strict_rebuilt_sha=False,
            requested_client=str(binding['client_dir']),
            requested_library=binding['requested_library'],
            resolved_gdextension_library=str(binding['resolved_library']),
            used_controlled_stage_copy=False,
        )
        return (
            nullcontext((binding['client_dir'], binding['resolved_library'])),
            identity,
            artifact_identity,
        )

    so_path, source = resolve_rebuilt_so_at(rebuilt_so_arg, no_build=no_build, ref_dir=ref_dir)
    identity = pilot.verify_player_build_so(so_path)
    artifact_identity = pilot.build_artifact_identity(
        identity,
        source=source,
        strict_rebuilt_sha=False,
        requested_library=str(so_path),
        used_controlled_stage_copy=True,
    )

    class _StagedClient:
        def __enter__(self):
            WORK_BASE.mkdir(parents=True, exist_ok=True)
            self._tmp = tempfile.TemporaryDirectory(dir=WORK_BASE, prefix='stage-')
            work = Path(self._tmp.name).resolve()
            staged_dir = stage_rebuilt_at(work, so_path, pck_path=pck_path, godot_bin=godot_bin)
            staged_binding = pilot.verify_client_gdextension_binding(staged_dir)
            if staged_binding['identity']['sha256'] != identity['sha256']:
                raise pilot.PlayerBuildIdentityError(
                    f'staged client library sha256 mismatch: '
                    f'{staged_binding["identity"]["sha256"]} != {identity["sha256"]}'
                )
            artifact_identity['resolved_gdextension_library'] = str(
                staged_binding['resolved_library']
            )
            return staged_dir, staged_binding['resolved_library']

        def __exit__(self, exc_type, exc, tb):
            self._tmp.cleanup()
            return False

    return _StagedClient(), identity, artifact_identity


def _x11_display_reachable(display_num: int) -> bool:
    """Return True if X11 display `:<display_num>` accepts Unix-domain or abstract socket connections."""
    for addr in (f'\0/tmp/.X11-unix/X{display_num}', f'/tmp/.X11-unix/X{display_num}'):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(0.2)
                s.connect(addr)
            return True
        except OSError:
            continue
    return False


@contextmanager
def xvfb_display(display_num: int):
    """Run an isolated Xvfb server on `:<display_num>` and tear it down cleanly."""
    if display_num <= 0:
        raise ValueError(f'display_num must be positive, got {display_num}')
    lock_path = Path(f'/tmp/.X{display_num}-lock')
    sock_path = Path(f'/tmp/.X11-unix/X{display_num}')
    if lock_path.exists() or sock_path.exists() or _x11_display_reachable(display_num):
        raise RuntimeError(
            f'X display :{display_num} is already in use; choose another --display-num'
        )
    proc = subprocess.Popen(
        ['Xvfb', f':{display_num}', *screen_args(), '-nolisten', 'tcp'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                err = proc.stderr.read() if proc.stderr else ''
                raise RuntimeError(f'Xvfb :{display_num} exited early (rc={proc.returncode}): {err}')
            if _x11_display_reachable(display_num):
                break
            time.sleep(0.05)
        else:
            raise TimeoutError(f'timed out waiting for Xvfb :{display_num} to accept connections')
        yield f':{display_num}'
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        if proc.stderr:
            proc.stderr.close()


# ---------------------------------------------------------------------------
# Read-Only Replay Seeding & Pure Validators/Comparators (Unit-Testable)
# ---------------------------------------------------------------------------

def seed_pinned_replay(
    *,
    snapshot_dir: Path,
    home: Path,
    side: str,
    replay_name: str = PINNED_REPLAY_NAME,
    expected_sha256: str | None = PINNED_REPLAY_SHA256,
) -> dict:
    """Copy a pinned replay read-only from the frozen snapshot into an isolated temp HOME."""
    if not replay_name or not replay_name.isdigit():
        raise ValueError(f'invalid replay filename: {replay_name!r}')
    src = (snapshot_dir / replay_name).resolve()
    if not src.is_file():
        raise FileNotFoundError(f'pinned replay not found in frozen snapshot: {src}')
    actual_sha = pilot.sha256_file(src)
    if expected_sha256 is not None and actual_sha != expected_sha256:
        raise RuntimeError(
            f'pinned replay {replay_name} sha256 mismatch: expected {expected_sha256}, got {actual_sha}'
        )
    app_name = ORIGINAL_APP_USERDATA if side == 'original' else REBUILT_APP_USERDATA
    dst_dir = home / '.local/share/godot/app_userdata' / app_name / 'replays'
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / replay_name
    shutil.copyfile(src, dst)
    return {
        'replay_name': replay_name,
        'source_path': str(src),
        'seeded_path': str(dst),
        'sha256': actual_sha,
        'size_bytes': src.stat().st_size,
    }


def _mmss_to_seconds(val: object) -> int | None:
    if not isinstance(val, str):
        return None
    s = val.strip()
    if not TIMER_MMSS_RE.match(s):
        return None
    return int(s[:2]) * 60 + int(s[3:5])


def validate_replay_side_report(rep: dict, *, side: str) -> list[str]:
    """Positive-control checks ensuring a replay probe genuinely ran playback, pause/resume, curves, endgame & rewind."""
    errors: list[str] = []
    if not isinstance(rep, dict):
        return [f'{side}: report must be a dict']

    lobby = rep.get('replay_lobby') or {}
    if not lobby.get('lobby_visible'):
        errors.append(f'{side}: ReplayLobby was not visible')
    entries = lobby.get('entries') or []
    if lobby.get('entry_count') != 1 or len(entries) != 1:
        errors.append(f'{side}: expected exactly 1 seeded replay row, got count={lobby.get("entry_count")}')
    else:
        e0 = entries[0]
        if not e0.get('play_replay_button_present') or not e0.get('play_replay_button_visible'):
            errors.append(f'{side}: PlayReplayButton missing or hidden in ReplayLobby')
        if not isinstance(e0.get('replay_name'), str) or not e0['replay_name'].strip():
            errors.append(f'{side}: empty ReplayName in ReplayLobby')
        if not isinstance(e0.get('game_name'), str) or not e0['game_name'].strip():
            errors.append(f'{side}: empty GameName in ReplayLobby')

    cp0 = rep.get('checkpoint_0') or {}
    if not cp0.get('play_visible'):
        errors.append(f'{side}: PlayScreen not visible at checkpoint_0')
    if not cp0.get('play_pause_visible'):
        errors.append(f'{side}: PlayPauseButton not visible at checkpoint_0')
    if cp0.get('play_pause_icon') != 'play_option':
        errors.append(f'{side}: expected PlayPauseButton icon play_option at paused checkpoint_0, got {cp0.get("play_pause_icon")!r}')
    if (cp0.get('entity_count') or 0) < 2:
        errors.append(f'{side}: expected >=2 rendered entities at checkpoint_0, got {cp0.get("entity_count")!r}')

    for cp_key in ('checkpoint_1_after_vf', 'checkpoint_3_turn2'):
        cp = rep.get(cp_key) or {}
        ls = cp.get('line_summary') or {}
        lines = ls.get('lines') or []
        if (ls.get('line_count') or 0) < 1 or not lines:
            errors.append(f'{side}: {cp_key} missing rendered Line2D')
        else:
            ln0 = lines[0]
            if (ln0.get('point_count') or 0) <= 0:
                errors.append(f'{side}: {cp_key} Line2D point_count <= 0')
            sha = ln0.get('points_sha256')
            if not isinstance(sha, str) or not SHA256_HEX_RE.match(sha):
                errors.append(f'{side}: {cp_key} invalid Line2D points_sha256: {sha!r}')

    cp1_before = rep.get('checkpoint_1_before_vf') or {}
    cp1_after = rep.get('checkpoint_1_after_vf') or {}
    if cp1_before.get('view_btn_icon') == cp1_after.get('view_btn_icon'):
        errors.append(
            f'{side}: ViewFunctionButton icon did not toggle '
            f'({cp1_before.get("view_btn_icon")!r} -> {cp1_after.get("view_btn_icon")!r})'
        )
    if (cp1_before.get('view_functions_text') or '').strip():
        errors.append(f'{side}: expected empty ViewFunctionsLabel before toggle_view_functions')
    if not (cp1_after.get('view_functions_text') or '').strip():
        errors.append(f'{side}: ViewFunctionsLabel text empty after toggle_view_functions')

    pr = rep.get('pause_resume') or {}
    if pr.get('icon_after_initial_resume') != 'pause_option':
        errors.append(f'{side}: PlayPauseButton did not flip to pause_option on initial resume')
    if pr.get('icon_when_paused') != 'play_option':
        errors.append(f'{side}: PlayPauseButton did not flip to play_option when paused')
    if pr.get('timer_frozen_while_paused') is not True:
        errors.append(
            f'{side}: TimerLabel did not freeze while paused '
            f'(at_pause={pr.get("timer_at_pause")!r}, samples={pr.get("pause_samples")!r})'
        )
    if (pr.get('pause_window_ms') or 0) < 1400:
        errors.append(f'{side}: pause observation window too short: {pr.get("pause_window_ms")} ms')
    if pr.get('icon_after_second_resume') != 'pause_option':
        errors.append(f'{side}: PlayPauseButton did not flip to pause_option on second resume')
    if pr.get('timer_advanced_after_resume') is not True:
        errors.append(
            f'{side}: TimerLabel did not advance after resume '
            f'(at_pause={pr.get("timer_at_pause")!r}, after_resume={pr.get("timer_after_resume")!r})'
        )
    if _mmss_to_seconds(pr.get('timer_at_pause')) is None or _mmss_to_seconds(pr.get('timer_after_resume')) is None:
        errors.append(f'{side}: invalid MM:SS timer format in pause_resume')

    # Original Linux 2.0.60 gates EndingGame EndGamePopUp to Campaign|Multiplayer only
    # (AppMode::Replay suppresses EndGamePopUp and stays on PlayScreen).
    cp4 = rep.get('checkpoint_4_endgame') or {}
    if cp4.get('play_visible') is not True:
        errors.append(f'{side}: PlayScreen not visible at final replay checkpoint')
    if cp4.get('popup_visible') is not False:
        errors.append(f'{side}: EndGamePopUp must remain hidden in AppMode::Replay at final checkpoint')
    if not isinstance(cp4.get('timer_label'), str) or not cp4['timer_label'].strip():
        errors.append(f'{side}: TimerLabel empty at final replay checkpoint')
    if (cp4.get('entity_count') or 0) < 1:
        errors.append(f'{side}: expected surviving winner entity at final replay checkpoint')

    rw = rep.get('after_rewind_cp0') or {}
    if rw.get('popup_visible') is not False:
        errors.append(f'{side}: EndGamePopUp still visible after rewind to checkpoint_0')
    if rw.get('play_visible') is not True:
        errors.append(f'{side}: PlayScreen not visible after rewind to checkpoint_0')
    if rw.get('play_pause_icon') != 'play_option':
        errors.append(f'{side}: PlayPauseButton not paused (play_option) after rewind')
    if rw.get('entity_count') != cp0.get('entity_count'):
        errors.append(
            f'{side}: entity_count after rewind ({rw.get("entity_count")}) != checkpoint_0 ({cp0.get("entity_count")})'
        )
    if ((rw.get('line_summary') or {}).get('line_count') or 0) != 0:
        errors.append(f'{side}: Line2D not cleared after rewind to checkpoint_0')
    return errors


def normalize_pause_resume_for_parity(pr: dict) -> dict:
    """Extract deterministic behavior/format invariants from real-time pause/resume window."""
    sec_first = _mmss_to_seconds(pr.get('first_mmss'))
    sec_ticked = _mmss_to_seconds(pr.get('ticked_mmss'))
    sec_pause = _mmss_to_seconds(pr.get('timer_at_pause'))
    sec_resume = _mmss_to_seconds(pr.get('timer_after_resume'))
    return {
        'icon_after_initial_resume': pr.get('icon_after_initial_resume'),
        'icon_when_paused': pr.get('icon_when_paused'),
        'icon_after_second_resume': pr.get('icon_after_second_resume'),
        'first_mmss_format_ok': sec_first is not None,
        'ticked_mmss_decreased': (sec_first is not None and sec_ticked is not None and sec_ticked < sec_first),
        'pause_mmss_format_ok': sec_pause is not None,
        'timer_frozen_while_paused': bool(pr.get('timer_frozen_while_paused')),
        'resume_mmss_format_ok': sec_resume is not None,
        'timer_advanced_after_resume': bool(pr.get('timer_advanced_after_resume')),
        'timer_decreased_after_resume': (sec_pause is not None and sec_resume is not None and sec_resume < sec_pause),
    }


def _diff_dicts(prefix: str, orig_obj: dict, rebuilt_obj: dict) -> list[dict]:
    orig_flat = dict(pilot.flatten_fields(orig_obj))
    rebuilt_flat = dict(pilot.flatten_fields(rebuilt_obj))
    keys = list(orig_flat.keys())
    for k in rebuilt_flat:
        if k not in orig_flat:
            keys.append(k)
    diffs = []
    for k in keys:
        ov = orig_flat.get(k, '<MISSING>')
        rv = rebuilt_flat.get(k, '<MISSING>')
        if ov != rv:
            diffs.append({
                'field': f'{prefix}.{k}' if prefix else k,
                'orig_value': ov,
                'rebuilt_value': rv,
            })
    return diffs


def compare_replay_reports(orig_rep: dict, rebuilt_rep: dict) -> dict:
    """Compare Original vs Rebuilt replay playback reports across all 5 phases."""
    orig_errors = validate_replay_side_report(orig_rep, side='original')
    rebuilt_errors = validate_replay_side_report(rebuilt_rep, side='rebuilt')
    divergences: list[dict] = []

    exact_sections = (
        'replay_lobby',
        'checkpoint_0',
        'checkpoint_1_before_vf',
        'checkpoint_1_after_vf',
        'checkpoint_3_turn2',
        'checkpoint_4_endgame',
        'after_rewind_cp0',
    )
    for sec in exact_sections:
        divergences.extend(_diff_dicts(sec, orig_rep.get(sec) or {}, rebuilt_rep.get(sec) or {}))

    orig_pr_norm = normalize_pause_resume_for_parity(orig_rep.get('pause_resume') or {})
    rebuilt_pr_norm = normalize_pause_resume_for_parity(rebuilt_rep.get('pause_resume') or {})
    divergences.extend(_diff_dicts('pause_resume_normalized', orig_pr_norm, rebuilt_pr_norm))

    ok = (not orig_errors) and (not rebuilt_errors) and (not divergences)
    return {
        'ok': ok,
        'orig_validation_errors': orig_errors,
        'rebuilt_validation_errors': rebuilt_errors,
        'divergence_count': len(divergences),
        'divergences': divergences,
        'pause_resume_normalized': {
            'original': orig_pr_norm,
            'rebuilt': rebuilt_pr_norm,
        },
    }


# ---------------------------------------------------------------------------
# Live Godot Execution
# ---------------------------------------------------------------------------

def _run_side_replay_probe(
    *,
    side: str,
    side_dir: Path,
    godot_exe: Path,
    script_path: Path,
    work_dir: Path,
    snapshot_dir: Path,
    replay_name: str,
    expected_replay_sha256: str | None,
    expected_so: Path,
    expected_so_sha256: str,
    display: str | None,
    headless: bool,
) -> tuple[dict, dict, dict]:
    home = work_dir / f'home-{side}'
    for sub in ('.local/share', '.config', '.cache'):
        (home / sub).mkdir(parents=True, exist_ok=True)
    seed_info = seed_pinned_replay(
        snapshot_dir=snapshot_dir,
        home=home,
        side=side,
        replay_name=replay_name,
        expected_sha256=expected_replay_sha256,
    )
    env = os.environ.copy()
    env.pop('WAYLAND_DISPLAY', None)
    env.update({
        'HOME': str(home),
        'USER': 'pilot',
        'USERNAME': 'pilot',
        'XDG_DATA_HOME': str(home / '.local/share'),
        'XDG_CONFIG_HOME': str(home / '.config'),
        'XDG_CACHE_HOME': str(home / '.cache'),
        'GODOT_SILENCE_ROOT_WARNING': '1',
        'GW2_BROKER_ADDR': 'off',
    })
    if side == 'original':
        cmd = [str(godot_exe), '--main-pack', str(side_dir / 'Graphwar.pck')]
    else:
        cmd = [str(godot_exe), '--path', str(side_dir)]

    if headless:
        cmd.extend(['--headless', '--max-fps', '60'])
    else:
        assert display is not None
        env.update({
            'DISPLAY': display,
            '__EGL_VENDOR_LIBRARY_FILENAMES': '/usr/share/glvnd/egl_vendor.d/50_mesa.json',
            'LIBGLX_VENDOR_LIBRARY_NAME': 'mesa',
            'LIBGL_ALWAYS_SOFTWARE': '1',
            'GALLIUM_DRIVER': 'llvmpipe',
        })
        cmd.extend([
            '--rendering-driver', 'opengl3',
            '--resolution', '1920x1160',
            '--max-fps', '60',
        ])
    cmd.extend([
        '--audio-driver', 'Dummy',
        '--disable-crash-handler',
        '--script', str(script_path),
        '--',
        '--broker-address=127.0.0.1:9',
        '--crash-report-address=127.0.0.1:9',
    ])

    proc = subprocess.run(
        cmd,
        cwd=side_dir,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=90,
    )
    lines = proc.stdout.splitlines()
    reports = [
        json.loads(ln[len('REPLAY_REPORT '):])
        for ln in lines
        if ln.startswith('REPLAY_REPORT ')
    ]
    bad = [
        ln for ln in lines
        if any(tok in ln for tok in ('ERROR:', 'SCRIPT ERROR:', 'panicked at', 'FAIL '))
        and 'Invalid polygon data, triangulation failed.' not in ln
    ]
    if proc.returncode != 0 or 'DONE' not in lines or len(reports) != 1 or bad:
        raise RuntimeError(
            f'replay probe failed for {side} (rc={proc.returncode}, bad={bad[:3]}):\n'
            + proc.stdout[-2500:]
        )
    rep = reports[0]
    runtime_info = pilot.verify_runtime_library_probe(
        rep.get('runtime_probe'),
        side=side,
        expected_so=expected_so,
        expected_sha256=expected_so_sha256,
        project_dir=side_dir,
        godot_exe=godot_exe,
    )
    return rep, runtime_info, seed_info


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--rebuilt-so',
        '--reuse-so',
        dest='rebuilt_so',
        type=Path,
        default=None,
        help='Path to rebuilt player-build libgw2_rebuild.so (validated via ELF + nm -D + ORIG_SO_SHA256 gate)',
    )
    parser.add_argument(
        '--client',
        type=Path,
        default=None,
        help='Path to an already-imported client directory (validated via project.godot + gw2rebuild.gdextension + nm -D)',
    )
    parser.add_argument(
        '--build',
        action='store_true',
        help='Build release player-build incrementally before staging',
    )
    parser.add_argument(
        '--no-build',
        action='store_true',
        help='Reuse existing release libgw2_rebuild.so without running cargo build',
    )
    parser.add_argument(
        '--display-num',
        type=int,
        default=DEFAULT_DISPLAY_NUM,
        help=f'Xvfb X11 display number (default: {DEFAULT_DISPLAY_NUM})',
    )
    parser.add_argument(
        '--headless',
        action='store_true',
        help='Run Godot in --headless mode instead of Xvfb OpenGL3',
    )
    parser.add_argument(
        '--replay',
        default=PINNED_REPLAY_NAME,
        help=f'Pinned replay filename from read-only snapshot (default: {PINNED_REPLAY_NAME})',
    )
    parser.add_argument(
        '--out-json',
        '--json-out',
        dest='out_json',
        type=Path,
        default=None,
        help='Optional path to write full JSON verification report',
    )
    parser.add_argument(
        '--json',
        dest='emit_json',
        action='store_true',
        help='Print full JSON report to stdout',
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.client is not None and args.rebuilt_so is not None:
        parser.error('--client cannot be combined with --rebuilt-so/--reuse-so')
    if args.build and (args.no_build or args.rebuilt_so is not None or args.client is not None):
        parser.error('--build cannot be combined with --no-build, --rebuilt-so/--reuse-so, or --client')

    ref_dir = resolve_reference_dir(REPO_ROOT)
    snapshot_dir = ref_dir / 'replays/gw2-replays-snapshot/replays'
    expected_replay_sha = PINNED_REPLAY_SHA256 if args.replay == PINNED_REPLAY_NAME else None

    try:
        net_ifaces = pilot.verify_loopback_only_net()
        orig_so_sha, pck_sha, orig_so_path, pck_path, godot_bin = verify_original_assets_at(ref_dir)
        client_ctx, identity, artifact_identity = resolve_client_and_identity(
            client_arg=args.client,
            rebuilt_so_arg=args.rebuilt_so,
            no_build=args.no_build,
            ref_dir=ref_dir,
            pck_path=pck_path,
            godot_bin=godot_bin,
        )
    except (pilot.PlayerBuildIdentityError, pilot.NetworkIsolationError, FileNotFoundError, RuntimeError) as exc:
        print(f'[replay-truth] ERROR: {exc}', file=sys.stderr, flush=True)
        return 1

    print(
        '[replay-truth] ARTIFACT_IDENTITY '
        f'path={identity["path"]} label={artifact_identity["rebuilt_so_path"]} '
        f'sha256={identity["sha256"]} source={artifact_identity["rebuilt_so_source"]} '
        f'platform={artifact_identity["platform"]} '
        f'exports={artifact_identity["defined_exports"]} '
        f'exports_verified={artifact_identity["exports_verified"]} '
        f'net={net_ifaces}',
        flush=True,
    )

    try:
        WORK_BASE.mkdir(parents=True, exist_ok=True)
        display_ctx = nullcontext(None) if args.headless else xvfb_display(args.display_num)
        with client_ctx as (client_dir, expected_rebuilt_so), display_ctx as display:
            with tempfile.TemporaryDirectory(dir=WORK_BASE, prefix='run-') as tmp:
                work = Path(tmp).resolve()
                orig_dir = stage_original_at(
                    work, orig_so=orig_so_path, pck_path=pck_path, godot_bin=godot_bin,
                )
                script_path = work / 'replay_truth.gd'
                script_path.write_text(REPLAY_TRUTH_GD, encoding='utf-8')

                orig_rep, orig_rt, orig_seed = _run_side_replay_probe(
                    side='original',
                    side_dir=orig_dir,
                    godot_exe=orig_dir / 'Graphwar.x86_64',
                    script_path=script_path,
                    work_dir=work,
                    snapshot_dir=snapshot_dir,
                    replay_name=args.replay,
                    expected_replay_sha256=expected_replay_sha,
                    expected_so=orig_dir / 'libgraphwarrust.so',
                    expected_so_sha256=orig_so_sha,
                    display=display,
                    headless=args.headless,
                )
                rebuilt_rep, rebuilt_rt, rebuilt_seed = _run_side_replay_probe(
                    side='rebuilt',
                    side_dir=client_dir,
                    godot_exe=godot_bin,
                    script_path=script_path,
                    work_dir=work,
                    snapshot_dir=snapshot_dir,
                    replay_name=args.replay,
                    expected_replay_sha256=expected_replay_sha,
                    expected_so=expected_rebuilt_so,
                    expected_so_sha256=identity['sha256'],
                    display=display,
                    headless=args.headless,
                )
    except (
        pilot.PlayerBuildIdentityError,
        pilot.NetworkIsolationError,
        FileNotFoundError,
        RuntimeError,
        TimeoutError,
        ValueError,
    ) as exc:
        print(f'[replay-truth] ERROR: {exc}', file=sys.stderr, flush=True)
        return 1

    if orig_seed['sha256'] != rebuilt_seed['sha256']:
        print('[replay-truth] ERROR: seeded replay sha256 mismatch across sides', file=sys.stderr, flush=True)
        return 1

    artifact_identity.update(rebuilt_rt)
    artifact_identity['runtime_verified_probes'] = 1
    print(
        '[replay-truth] RUNTIME_VERIFIED '
        f'actual_loaded_so_path={artifact_identity["actual_loaded_so_path"]} '
        f'actual_loaded_so_sha256={artifact_identity["actual_loaded_so_sha256"]} '
        f'runtime_classdb_dev_diagnostics={artifact_identity["runtime_classdb_dev_diagnostics"]} '
        f'runtime_maps_verified={artifact_identity["runtime_maps_verified"]}',
        flush=True,
    )

    parity = compare_replay_reports(orig_rep, rebuilt_rep)
    cp1_o = (orig_rep.get('checkpoint_1_after_vf', {}).get('line_summary', {}).get('lines') or [{}])[0]
    cp1_r = (rebuilt_rep.get('checkpoint_1_after_vf', {}).get('line_summary', {}).get('lines') or [{}])[0]
    cp3_o = (orig_rep.get('checkpoint_3_turn2', {}).get('line_summary', {}).get('lines') or [{}])[0]
    cp3_r = (rebuilt_rep.get('checkpoint_3_turn2', {}).get('line_summary', {}).get('lines') or [{}])[0]
    lobby_entry = (orig_rep.get('replay_lobby', {}).get('entries') or [{}])[0]
    print(
        f'[replay-truth] replay={args.replay} sha256={orig_seed["sha256"]} '
        f'lobby={lobby_entry.get("game_name")!r}/'
        f'{lobby_entry.get("replay_name")!r} '
        f'cp1_pts={cp1_o.get("point_count", 0)}/{cp1_r.get("point_count", 0)} '
        f'cp1_sha_eq={bool(cp1_o.get("points_sha256")) and cp1_o.get("points_sha256") == cp1_r.get("points_sha256")} '
        f'cp3_pts={cp3_o.get("point_count", 0)}/{cp3_r.get("point_count", 0)} '
        f'cp3_sha_eq={bool(cp3_o.get("points_sha256")) and cp3_o.get("points_sha256") == cp3_r.get("points_sha256")} '
        f'endgame={orig_rep.get("checkpoint_4_endgame", {}).get("team_label")!r} '
        f'divergences={parity["divergence_count"]} ok={parity["ok"]}',
        flush=True,
    )
    for err in parity['orig_validation_errors']:
        print(f'  ORIG_VALIDATION_ERROR {err}', flush=True)
    for err in parity['rebuilt_validation_errors']:
        print(f'  REBUILT_VALIDATION_ERROR {err}', flush=True)
    for d in parity['divergences']:
        print(
            f'  DIVERGENCE {d["field"]}: orig={d["orig_value"]!r} rebuilt={d["rebuilt_value"]!r}',
            flush=True,
        )

    report = {
        'replay': {
            'filename': args.replay,
            'sha256': orig_seed['sha256'],
            'size_bytes': orig_seed['size_bytes'],
            'frozen_snapshot_readonly': True,
        },
        'display_mode': 'headless' if args.headless else f'xvfb:{args.display_num}',
        'orig_so_sha256': orig_so_sha,
        'pck_sha256': pck_sha,
        'net_interfaces': net_ifaces,
        'artifact_identity': artifact_identity,
        'runtime_probes_verified': {
            'original': orig_rt,
            'rebuilt': rebuilt_rt,
        },
        'parity': parity,
        'original': orig_rep,
        'rebuilt': rebuilt_rep,
        'ok': parity['ok'],
    }
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    if args.emit_json:
        print(json.dumps(report, indent=2, sort_keys=True), flush=True)

    status = 'PASS' if report['ok'] else 'FAIL'
    print(f'[replay-truth] {status} (divergences={parity["divergence_count"]})', flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
