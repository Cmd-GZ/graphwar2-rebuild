#!/usr/bin/env python3
"""Live dual-end Bot AI cross-interop + PlayerScreen/player.config/MuteButton truth verification.

Compares unmodified Original Linux 2.0.60 (`libgraphwarrust.so` + `Graphwar.pck`)
against verified release `player-build` (`libgw2_rebuild.so`, ELF64 x86-64, exact
2 dynamic exports `__cxa_thread_atexit_impl` and `gdext_rust_init`, rejecting
`ORIG_SO_SHA256`, verified live via `/proc/self/maps` + ClassDB) inside a
loopback-only network namespace (`{lo}`):

  - Suite A (`bot`): Live Bot AI Cross-Interop across BOTH directions:
      1. `bot_orig_server_rebuilt_peer`: Original 2.0.60 hosts LAN room & adds
         lowest-difficulty Bot (`AddBotButton` -> `AddBotPopUp` -> `add_bot_0`,
         3 generations); Rebuilt `player-build` joins via passive transparent
         `LoopbackWireTap` (`injected_bytes == 0`, `modified_bytes == 0`).
      2. `bot_rebuilt_server_orig_peer`: Rebuilt `player-build` hosts LAN room &
         adds Bot; Original 2.0.60 joins via passive `LoopbackWireTap`.
    Verifies Bot appearance in `GameSetup` player lists on BOTH Host and Peer,
    `PlayerInfo` + `SoldierInfo` + `NameInfo` + `SkinGraphicsInfo("bot_0")` on
    passive wire, live Bot AI turn calculation (`FunctionInfo` + `FunctionFire`
    for Bot's soldier, `injected=0, modified=0`), and bit-exact identical `Line2D`
    (`host_line_sha256 == peer_line_sha256`) for the Bot's fired curve.

  - Suite B (`profile`): Live `PlayerScreen` + `player.config` + Audio `MuteButton`:
    Starting from clean isolated temp `HOME` on BOTH Original 2.0.60 and Rebuilt
    `player-build`, edits name via `PlayerNameLineEdit` (`"DualTest42"`), clicks
    skin/face/hat buttons (`blue` / `anime_eyes` / `crown`), verifies live
    `PlayerShowcase` & grid UI state + byte-for-byte identical persisted
    `user://player.config` (exact bytes & SHA-256), and toggles `MuteButton`
    twice (mute ON -> mute OFF) verifying `AudioServer.is_bus_mute(master_idx)`,
    icon basename, and 128x128 icon pixel SHA-256 parity.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from dual_end_physics_room import LoopbackControlServer, _pick_free_loopback_port  # noqa: E402
from dual_end_physics_wire import (  # noqa: E402
    COMPUTATION_SOURCE_REAL_WIRE,
    SHA256_HEX_RE,
    LoopbackWireTap,
    extract_room_wire_state,
    extract_wire_trajectory_summaries,
    simulate_curve,
)
import dual_end_pilot as pilot  # noqa: E402
import dual_end_replay_truth as replay_truth  # noqa: E402

WORK_BASE = REPO_ROOT / '.agent-work/dual-end-bot-profile-truth'
DEFAULT_DISPLAY_NUM = 88

SCENARIO_BOT_ORIG_HOST = 'bot_orig_server_rebuilt_peer'
SCENARIO_BOT_REBUILT_HOST = 'bot_rebuilt_server_orig_peer'
ALL_BOT_SCENARIOS = (SCENARIO_BOT_ORIG_HOST, SCENARIO_BOT_REBUILT_HOST)
ALL_SUITES = ('bot', 'profile')

BOT_NAMES = frozenset({
    'Deep Thought',
    'HAL',
    'Skynet',
    'Agent Smith',
    'Multivac',
    'Deep Blue',
    'Cleverbot',
    'Alpha Zordon',
    'Wolfram',
    'ChatGPT',
})

PROFILE_TEST_NAME = 'DualTest42'
PROFILE_TEST_SKIN = 'blue'
PROFILE_TEST_FACE = 'anime_eyes'
PROFILE_TEST_HAT = 'crown'
EXPECTED_SKIN_COUNT = 15
EXPECTED_FACE_COUNT = 15
EXPECTED_HAT_COUNT = 27
MAX_BOT_WAIT_TURNS = 6


# ---------------------------------------------------------------------------
# GDScript Harness: Suite A (Live Bot Cross-Interop Host & Peer Client)
# ---------------------------------------------------------------------------

BOT_INTEROP_CLIENT_GD = r'''extends SceneTree
## Real-server Bot AI cross-interop probe (Linux 2.0.60 & rebuilt player-build).
## Uses ONLY standard Godot scene-tree APIs (zero dev diagnostics).

var role := ""
var ctl := StreamPeerTCP.new()
var ctl_buf := PackedByteArray()
var scene: Node
var setup: Control
var play: Control
var add_bot_popup: Control
var edit: LineEdit
var runtime_probe: Dictionary = {}

# Continuous zero-race Line2D shot recorder across all turns.
var record_shots := false
var active_line_to_shot := {}
var recorded_shots: Array = []

func _initialize() -> void:
	main_loop.call_deferred()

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

func send_json(obj: Dictionary) -> void:
	var raw := (JSON.stringify(obj) + "\n").to_utf8_buffer()
	ctl.put_data(raw)

func sample_shots_frame() -> void:
	if not record_shots or play == null:
		return
	var board = play.find_child("GraphwarPlane", true, false)
	if board == null:
		return
	var present_ids := {}
	for node in board.find_children("*", "Line2D", true, false):
		var l2 := node as Line2D
		if l2 == null or not l2.visible:
			continue
		var cnt := l2.get_point_count()
		if cnt <= 0:
			continue
		var iid := l2.get_instance_id()
		present_ids[iid] = true
		var need_new := false
		if not active_line_to_shot.has(iid):
			need_new = true
		else:
			var existing_idx := int(active_line_to_shot[iid])
			var existing: Dictionary = recorded_shots[existing_idx]
			if cnt < int(existing["last_count"]):
				need_new = true
		if need_new:
			var idx := recorded_shots.size()
			recorded_shots.append({
				"shot_index": idx,
				"instance_id": iid,
				"peak_pts": l2.get_points(),
				"last_count": cnt,
			})
			active_line_to_shot[iid] = idx
		else:
			var idx := int(active_line_to_shot[iid])
			var rec: Dictionary = recorded_shots[idx]
			rec["last_count"] = cnt
			var peak: PackedVector2Array = rec["peak_pts"]
			if cnt > peak.size():
				rec["peak_pts"] = l2.get_points()
	for iid in active_line_to_shot.keys():
		if not present_ids.has(iid):
			active_line_to_shot.erase(iid)

func step_frame() -> void:
	await process_frame
	sample_shots_frame()

func pause_ms(ms: int) -> void:
	var deadline := Time.get_ticks_msec() + ms
	while Time.get_ticks_msec() < deadline:
		await step_frame()

func wait_until(pred: Callable, timeout_ms: int) -> bool:
	var deadline := Time.get_ticks_msec() + timeout_ms
	while Time.get_ticks_msec() < deadline:
		if pred.call():
			return true
		await step_frame()
	return false

func find_button(parent: Node, cmd: String) -> BaseButton:
	for node in parent.find_children("*", "GraphwarButton", true, false):
		if node.get("input_text") == cmd:
			return node
	return null

func tex_basename(node) -> Variant:
	if node == null:
		return null
	if node.has_method("get_texture"):
		var t = node.get_texture()
		return t.resource_path.get_file().get_basename() if t != null else null
	if "icon" in node and node.icon != null:
		return node.icon.resource_path.get_file().get_basename()
	return null

func dump_setup_players() -> Dictionary:
	var result := {"Team1": [], "Team2": []}
	if setup == null:
		return result
	for team_key in ["Team1", "Team2"]:
		var box = setup.find_child(team_key + "Container", true, false)
		if box == null:
			continue
		var rows: Array = []
		for child in box.get_children():
			var name_lbl = child.find_child("PlayerNameLabel", true, false)
			if name_lbl == null:
				continue
			var skins: Array = []
			var icon_box = child.find_child("SoldierIconContainer", true, false)
			if icon_box != null:
				for slot in icon_box.get_children():
					var sk = slot.find_child("SkinIcon", true, false)
					if sk != null and sk.visible and sk.texture != null:
						skins.append(tex_basename(sk))
			rows.append({
				"name": String(name_lbl.text),
				"soldier_count": skins.size(),
				"soldier_skins": skins,
			})
		rows.sort_custom(func(a, b): return JSON.stringify(a) < JSON.stringify(b))
		result[team_key] = rows
	return result

func serialize_recorded_shots() -> Array:
	var out: Array = []
	for rec in recorded_shots:
		var pts: PackedVector2Array = rec["peak_pts"]
		var cnt := pts.size()
		if cnt <= 0:
			out.append({
				"shot_index": int(rec["shot_index"]),
				"line_present": false,
				"point_count": 0,
				"first_point": null,
				"last_point": null,
				"points_sha256": null,
			})
			continue
		var spb := StreamPeerBuffer.new()
		spb.big_endian = false
		for i in range(cnt):
			var p: Vector2 = pts[i]
			spb.put_float(p.x)
			spb.put_float(p.y)
		var ctx := HashingContext.new()
		ctx.start(HashingContext.HASH_SHA256)
		ctx.update(spb.data_array)
		out.append({
			"shot_index": int(rec["shot_index"]),
			"line_present": true,
			"point_count": cnt,
			"first_point": [pts[0].x, pts[0].y],
			"last_point": [pts[cnt - 1].x, pts[cnt - 1].y],
			"points_sha256": ctx.finish().hex_encode(),
		})
	return out

func read_next_cmd() -> Variant:
	while true:
		ctl.poll()
		var st := ctl.get_status()
		if st != StreamPeerTCP.STATUS_CONNECTED:
			return null
		var avail := ctl.get_available_bytes()
		if avail > 0:
			var got := ctl.get_data(avail)
			if got[0] != OK:
				return null
			ctl_buf.append_array(got[1])
		var nl := ctl_buf.find(10)
		if nl >= 0:
			var line := ctl_buf.slice(0, nl).get_string_from_utf8()
			ctl_buf = ctl_buf.slice(nl + 1)
			return JSON.parse_string(line)
		await step_frame()
	return null

func handle_cmd(msg: Dictionary) -> Dictionary:
	var cmd := String(msg.get("cmd", ""))
	if cmd == "host_create_room":
		var mp := find_button(scene, "multiplayer")
		if mp == null:
			return {"ok": false, "error": "missing multiplayer button"}
		mp.emit_signal("pressed")
		await pause_ms(120)
		var cg := find_button(scene, "create_game")
		if cg == null:
			return {"ok": false, "error": "missing create_game button"}
		cg.emit_signal("pressed")
		var ok_setup := await wait_until(func():
			if setup == null or not setup.is_visible_in_tree():
				return false
			var t1 = setup.find_child("Team1Container", true, false)
			return t1 != null and t1.find_child("RemoveSoldierButton", true, false) != null
		, 10000)
		if not ok_setup:
			return {"ok": false, "error": "timed out entering GameSetup as host"}
		return {"ok": true}

	elif cmd == "peer_join_room":
		var proxy_addr := String(msg.get("proxy_addr", ""))
		var mp := find_button(scene, "multiplayer")
		if mp == null:
			return {"ok": false, "error": "missing multiplayer button"}
		mp.emit_signal("pressed")
		await pause_ms(120)
		var ji := find_button(scene, "join_ip")
		if ji == null:
			return {"ok": false, "error": "missing join_ip button"}
		ji.emit_signal("pressed")
		await pause_ms(120)
		var addr_edit = scene.find_child("JoinIpIpLineEdit", true, false)
		if addr_edit == null:
			return {"ok": false, "error": "missing JoinIpIpLineEdit"}
		addr_edit.text = proxy_addr
		var jji := find_button(scene, "join_join_ip")
		if jji == null:
			return {"ok": false, "error": "missing join_join_ip button"}
		jji.emit_signal("pressed")
		var ok_setup := await wait_until(func():
			return setup != null and setup.is_visible_in_tree()
		, 10000)
		if not ok_setup:
			return {"ok": false, "error": "timed out entering GameSetup as peer"}
		return {"ok": true}

	elif cmd == "host_add_bot_lowest":
		var add_btn := find_button(setup, "add_bot")
		if add_btn == null:
			return {"ok": false, "error": "missing AddBotButton (input_text=add_bot)"}
		add_btn.emit_signal("pressed")
		var ok_pop := await wait_until(func():
			return add_bot_popup != null and add_bot_popup.is_visible_in_tree()
		, 5000)
		if not ok_pop:
			return {"ok": false, "error": "AddBotPopUp did not open after clicking AddBotButton"}
		await pause_ms(80)
		var bot0_btn := find_button(add_bot_popup, "add_bot_0")
		if bot0_btn == null:
			return {"ok": false, "error": "missing add_bot_0 button inside AddBotPopUp"}
		bot0_btn.emit_signal("pressed")
		var ok_closed := await wait_until(func():
			return add_bot_popup != null and not add_bot_popup.is_visible_in_tree()
		, 5000)
		if not ok_closed:
			return {"ok": false, "error": "AddBotPopUp did not close after clicking add_bot_0"}
		await pause_ms(200)
		return {"ok": true, "popup_opened_and_closed": true}

	elif cmd == "dump_setup_players":
		await pause_ms(200)
		return {
			"ok": true,
			"setup_visible": setup.is_visible_in_tree() if setup else false,
			"players_by_team": dump_setup_players(),
		}

	elif cmd == "enable_shot_recorder":
		record_shots = true
		active_line_to_shot.clear()
		recorded_shots.clear()
		return {"ok": true}

	elif cmd == "host_start_game":
		var sb := find_button(setup, "start_game")
		if sb == null:
			return {"ok": false, "error": "missing start_game button"}
		sb.emit_signal("pressed")
		var ok_play := await wait_until(func():
			return play != null and play.is_visible_in_tree()
		, 10000)
		if not ok_play:
			return {"ok": false, "error": "timed out entering PlayScreen"}
		return {"ok": true}

	elif cmd == "wait_play_visible":
		var ok_play := await wait_until(func():
			return play != null and play.is_visible_in_tree()
		, 10000)
		if not ok_play:
			return {"ok": false, "error": "PlayScreen did not become visible"}
		var vbtn := find_button(play, "toggle_view_functions")
		if vbtn != null:
			vbtn.emit_signal("pressed")
		await pause_ms(120)
		return {"ok": true}

	elif cmd == "submit_expression":
		var expr := String(msg.get("expr", ""))
		var ok_ed := await wait_until(func():
			return edit != null and edit.editable
		, 8000)
		if not ok_ed:
			return {"ok": false, "error": "GraphwarFunctionInput never became editable"}
		edit.text = expr
		edit.emit_signal("text_changed", edit.text)
		for _i in range(6):
			await step_frame()
		edit.emit_signal("text_submitted", edit.text)
		return {"ok": true, "submitted_expr": expr}

	elif cmd == "collect_recorded_shots":
		await pause_ms(280)
		var view_lbl = play.find_child("ViewFunctionsLabel", true, false)
		return {
			"ok": true,
			"shots": serialize_recorded_shots(),
			"view_functions_visible": view_lbl.is_visible_in_tree() if view_lbl else null,
			"view_functions_text": view_lbl.get_parsed_text() if view_lbl else null,
		}

	elif cmd == "quit":
		return {"ok": true, "quitting": true}

	return {"ok": false, "error": "unknown cmd: " + cmd}

func main_loop() -> void:
	if DisplayServer.get_name() == "headless":
		root.size = Vector2i(1920, 1160)
		root.content_scale_size = root.size

	role = OS.get_environment("BOT_ROOM_ROLE")
	var ctl_port := int(OS.get_environment("BOT_ROOM_CTL_PORT"))
	if ctl.connect_to_host("127.0.0.1", ctl_port) != OK:
		print("FAIL cannot connect to control server")
		quit(1)
		return
	var conn_deadline := Time.get_ticks_msec() + 5000
	while Time.get_ticks_msec() < conn_deadline:
		ctl.poll()
		if ctl.get_status() == StreamPeerTCP.STATUS_CONNECTED:
			break
		await process_frame
	if ctl.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		print("FAIL control connect timeout")
		quit(1)
		return
	ctl.set_no_delay(true)

	var scene_path := "res://main.tscn" if FileAccess.file_exists("res://Graphwar.gdextension") else "res://scenes/main.tscn"
	scene = load(scene_path).instantiate()
	root.add_child(scene)
	current_scene = scene
	runtime_probe = inspect_runtime_library()
	setup = scene.find_child("GameSetup", true, false)
	play = scene.find_child("PlayScreen", true, false)
	add_bot_popup = scene.find_child("AddBotPopUp", true, false)
	edit = play.find_child("GraphwarFunctionInput", true, false) if play else null
	await pause_ms(120)

	send_json({
		"role": role,
		"event": "booted",
		"runtime_probe": runtime_probe,
	})

	while true:
		var msg = await read_next_cmd()
		if msg == null or typeof(msg) != TYPE_DICTIONARY:
			break
		var resp := await handle_cmd(msg)
		resp["role"] = role
		send_json(resp)
		if bool(resp.get("quitting", false)):
			break

	ctl.disconnect_from_host()
	if scene != null:
		scene.queue_free()
	await create_timer(0.15).timeout
	print("DONE")
	quit(0)
'''


# ---------------------------------------------------------------------------
# GDScript Harness: Suite B (Live PlayerScreen + player.config + MuteButton)
# ---------------------------------------------------------------------------

PROFILE_AUDIO_GD = r'''extends SceneTree
## Live PlayerScreen + player.config + Audio MuteButton probe.
## Uses ONLY standard Godot scene-tree APIs (zero dev diagnostics).

const CONFIG_PATH := "user://player.config"

var scene: Node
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

func wait_frames(n: int) -> void:
	for _i in range(n):
		await process_frame

func read_config_snapshot() -> Dictionary:
	if not FileAccess.file_exists(CONFIG_PATH):
		return {"exists": false, "bytes_b64": null, "sha256": null, "text": null}
	var raw := FileAccess.get_file_as_bytes(CONFIG_PATH)
	var ctx := HashingContext.new()
	ctx.start(HashingContext.HASH_SHA256)
	ctx.update(raw)
	return {
		"exists": true,
		"size_bytes": raw.size(),
		"bytes_b64": Marshalls.raw_to_base64(raw),
		"sha256": ctx.finish().hex_encode(),
		"text": raw.get_string_from_utf8(),
	}

func find_button(parent: Node, cmd: String) -> BaseButton:
	for b in parent.find_children("*", "GraphwarButton", true, false):
		if b.get("input_text") == cmd:
			return b
	return null

func find_cosmetic_button(vbox: Node, item_name: String) -> BaseButton:
	for b in vbox.find_children("*", "GraphwarButton", true, false):
		if b.get("input_text") == item_name:
			return b
	return null

func count_cosmetic_buttons(vbox: Node) -> int:
	var n := 0
	for b in vbox.find_children("*", "GraphwarButton", true, false):
		var it = b.get("input_text")
		if it != null and String(it) != "":
			n += 1
	return n

func collect_bg_icon_basenames(vbox: Node) -> Array:
	var names: Array = []
	for b in vbox.find_children("SkinBackgroundButton", "", true, false):
		var icon_name = b.icon.resource_path.get_file().get_basename() if ("icon" in b and b.icon != null) else null
		names.append(icon_name)
	return names

func dump_mute_state() -> Dictionary:
	var btn = scene.find_child("MuteButton", true, false)
	var master_idx := AudioServer.get_bus_index("Master")
	if btn == null or master_idx < 0 or btn.icon == null:
		stop_test("MuteButton or Master audio bus missing")
		return {}
	var img = btn.icon.get_image()
	var ctx := HashingContext.new()
	ctx.start(HashingContext.HASH_SHA256)
	ctx.update(img.get_data())
	return {
		"master_bus_index": master_idx,
		"is_bus_mute": AudioServer.is_bus_mute(master_idx),
		"icon_basename": btn.icon.resource_path.get_file().get_basename(),
		"icon_size": [img.get_width(), img.get_height()],
		"icon_format": img.get_format(),
		"icon_pixels_sha256": ctx.finish().hex_encode(),
	}

func run() -> void:
	if DisplayServer.get_name() == "headless":
		root.size = Vector2i(1920, 1160)
		root.content_scale_size = root.size

	var target_name := OS.get_environment("PROFILE_TEST_NAME")
	var target_skin := OS.get_environment("PROFILE_TEST_SKIN")
	var target_face := OS.get_environment("PROFILE_TEST_FACE")
	var target_hat := OS.get_environment("PROFILE_TEST_HAT")

	var scene_path := "res://main.tscn" if FileAccess.file_exists("res://Graphwar.gdextension") else "res://scenes/main.tscn"
	scene = load(scene_path).instantiate()
	root.add_child(scene)
	current_scene = scene
	runtime_probe = inspect_runtime_library()
	await wait_frames(8)

	var player_screen := scene.find_child("PlayerScreen", true, false) as Control
	var showcase := scene.find_child("PlayerShowcase", true, false) as Control
	var name_edit := scene.find_child("PlayerNameLineEdit", true, false) as LineEdit
	var skins_vbox := scene.find_child("SkinsVbox", true, false)
	var faces_vbox := scene.find_child("FacesVbox", true, false)
	var hats_vbox := scene.find_child("HatsVbox", true, false)
	var skin_block := scene.find_child("SkinBlock", true, false) as Control
	var pending_block := scene.find_child("PendingBlock", true, false) as Control
	if player_screen == null or showcase == null or name_edit == null or skins_vbox == null or faces_vbox == null or hats_vbox == null:
		stop_test("missing required PlayerScreen/PlayerShowcase nodes")
		return

	var initial_state := {
		"display_server": DisplayServer.get_name(),
		"name_text": name_edit.text,
		"config": read_config_snapshot(),
		"mute": dump_mute_state(),
	}

	# 1. Open PlayerScreen
	var ps_btn := find_button(scene, "player_settings")
	if ps_btn == null:
		stop_test("missing player_settings button")
		return
	ps_btn.emit_signal("pressed")
	await wait_frames(8)

	var opened_state := {
		"player_screen_visible": player_screen.is_visible_in_tree(),
		"showcase_visible": showcase.is_visible_in_tree(),
		"skin_block_visible": skin_block.visible if skin_block else null,
		"pending_block_visible": pending_block.visible if pending_block else null,
		"skin_button_count": count_cosmetic_buttons(skins_vbox),
		"face_button_count": count_cosmetic_buttons(faces_vbox),
		"hat_button_count": count_cosmetic_buttons(hats_vbox),
		"faces_bg_before": collect_bg_icon_basenames(faces_vbox),
		"hats_bg_before": collect_bg_icon_basenames(hats_vbox),
	}

	# 2. Edit player name via PlayerNameLineEdit
	name_edit.text = target_name
	name_edit.emit_signal("text_changed", name_edit.text)
	await wait_frames(6)
	var after_rename := {
		"name_text": name_edit.text,
		"config": read_config_snapshot(),
	}

	# 3. Click Skin, Face, and Hat selection buttons
	var skin_btn := find_cosmetic_button(skins_vbox, target_skin)
	var face_btn := find_cosmetic_button(faces_vbox, target_face)
	var hat_btn := find_cosmetic_button(hats_vbox, target_hat)
	if skin_btn == null or face_btn == null or hat_btn == null:
		stop_test("missing cosmetic buttons skin=%s face=%s hat=%s" % [target_skin, target_face, target_hat])
		return
	skin_btn.emit_signal("pressed")
	await wait_frames(6)
	face_btn.emit_signal("pressed")
	await wait_frames(6)
	hat_btn.emit_signal("pressed")
	await wait_frames(8)

	var showcase_render := {}
	if DisplayServer.get_name() != "headless":
		await RenderingServer.frame_post_draw
		var img := root.get_texture().get_image()
		var rect := Rect2i(
			int(showcase.global_position.x),
			int(showcase.global_position.y),
			maxi(1, int(showcase.size.x)),
			maxi(1, int(showcase.size.y))
		)
		var crop := img.get_region(rect)
		crop.convert(Image.FORMAT_RGBA8)
		var ctx := HashingContext.new()
		ctx.start(HashingContext.HASH_SHA256)
		ctx.update(crop.get_data())
		showcase_render = {
			"rect": [rect.position.x, rect.position.y, rect.size.x, rect.size.y],
			"crop_rgba_sha256": ctx.finish().hex_encode(),
		}

	var after_cosmetics := {
		"name_text": name_edit.text,
		"showcase_visible": showcase.is_visible_in_tree(),
		"showcase_size": [int(showcase.size.x), int(showcase.size.y)],
		"faces_bg_after": collect_bg_icon_basenames(faces_vbox),
		"hats_bg_after": collect_bg_icon_basenames(hats_vbox),
		"showcase_render": showcase_render,
		"config": read_config_snapshot(),
	}

	# 4. Toggle MuteButton twice (mute ON -> mute OFF)
	var mute_btn := find_button(scene, "toggle_mute")
	if mute_btn == null:
		stop_test("missing toggle_mute button")
		return
	mute_btn.emit_signal("pressed")
	await wait_frames(6)
	var after_mute_on := {
		"mute": dump_mute_state(),
		"config": read_config_snapshot(),
	}

	mute_btn.emit_signal("pressed")
	await wait_frames(6)
	var after_mute_off := {
		"mute": dump_mute_state(),
		"config": read_config_snapshot(),
	}

	var report := {
		"initial": initial_state,
		"player_screen_opened": opened_state,
		"after_rename": after_rename,
		"after_cosmetics": after_cosmetics,
		"after_mute_on": after_mute_on,
		"after_mute_off": after_mute_off,
		"runtime_probe": runtime_probe,
	}
	print("PROFILE_REPORT ", JSON.stringify(report))

	scene.queue_free()
	await wait_frames(6)
	print("DONE")
	quit(0)
'''


# ---------------------------------------------------------------------------
# Pure Wire Extractors, Safe-Miss Helper & Contract Validators (Unit-Testable)
# ---------------------------------------------------------------------------

def extract_bot_wire_details(events: list[dict]) -> dict:
    """Extract room players/soldiers plus skin/face/hat cosmetics and bot identity from s2c wire events."""
    base = extract_room_wire_state(events)
    skins: dict[int, str] = {}
    faces: dict[int, str] = {}
    hats: dict[int, str] = {}
    player_info_events: list[dict] = []
    soldier_info_events: list[dict] = []
    function_fires: list[dict] = []

    for ev in events:
        if ev.get('direction') != 's2c':
            continue
        kind = ev['kind']
        body = ev['body']
        if not isinstance(body, dict):
            continue
        if kind == 'SkinGraphicsInfo' and isinstance(body.get('entity_id'), int):
            skins[body['entity_id']] = str(body.get('graphics_str', ''))
        elif kind == 'FaceGraphicsInfo' and isinstance(body.get('entity_id'), int):
            faces[body['entity_id']] = str(body.get('graphics_str', ''))
        elif kind == 'HatGraphicsInfo' and isinstance(body.get('entity_id'), int):
            hats[body['entity_id']] = str(body.get('graphics_str', ''))
        elif kind == 'PlayerInfo' and isinstance(body.get('player_id'), int):
            player_info_events.append(dict(body, seq=ev['seq']))
        elif kind == 'SoldierInfo' and isinstance(body.get('soldier_id'), int):
            soldier_info_events.append(dict(body, seq=ev['seq']))
        elif kind == 'FunctionFire' and isinstance(body.get('soldier_id'), int):
            function_fires.append({'seq': ev['seq'], 'soldier_id': body['soldier_id']})

    peer_cid = base['peer_connection_id']
    bot_player_ids: list[int] = []
    for pid, pinfo in sorted(base['players'].items()):
        pinfo['skin'] = skins.get(pid)
        pinfo['face'] = faces.get(pid)
        pinfo['hat'] = hats.get(pid)
        is_bot = (
            (skins.get(pid, '').startswith('bot_'))
            or (
                peer_cid is not None
                and pinfo['connection_id'] != peer_cid
                and len([
                    other for other in base['players'].values()
                    if other['connection_id'] == pinfo['connection_id']
                ]) >= 2
                and pinfo.get('name') in BOT_NAMES
            )
        )
        pinfo['is_bot'] = is_bot
        if is_bot:
            bot_player_ids.append(pid)

    bot_pid = bot_player_ids[0] if bot_player_ids else None
    bot_soldiers = sorted(
        sid for sid, s in base['soldiers'].items()
        if bot_pid is not None and s['player_id'] == bot_pid
    )
    base['skins'] = skins
    base['faces'] = faces
    base['hats'] = hats
    base['player_info_events'] = player_info_events
    base['soldier_info_events'] = soldier_info_events
    base['function_fires'] = function_fires
    base['bot_player_id'] = bot_pid
    base['bot_soldier_ids'] = bot_soldiers
    return base


def choose_safe_human_miss(
    shooter: dict,
    other_soldiers: list[dict],
    *,
    flip: bool,
    obstacles: list[dict],
    craters: list[dict] = (),
) -> str:
    """Pick a fast, guaranteed non-lethal miss avoiding ALL other alive soldiers."""
    x0, y0 = float(shooter['pos_x']), float(shooter['pos_y'])
    candidates = [
        ('25*x', lambda u: 25.0 * u),
        ('-25*x', lambda u: -25.0 * u),
        ('20*x', lambda u: 20.0 * u),
        ('-20*x', lambda u: -20.0 * u),
        ('15*x', lambda u: 15.0 * u),
        ('-15*x', lambda u: -15.0 * u),
        ('10*x', lambda u: 10.0 * u),
        ('-10*x', lambda u: -10.0 * u),
    ]
    best_expr = '25*x'
    best_min_dist = -1.0
    for expr, fn in candidates:
        worst_dist = 999.0
        hit_any = False
        for tgt in other_soldiers:
            sim = simulate_curve(
                fn,
                x0=x0,
                y0=y0,
                flip=flip,
                obstacles=obstacles,
                craters=craters,
                target_xy=(float(tgt['pos_x']), float(tgt['pos_y'])),
                target_radius=float(tgt['radius']) + 0.5,
                step=0.02,
                obstacle_pad=0.05,
            )
            if sim['hit_target']:
                hit_any = True
                break
            worst_dist = min(worst_dist, sim['min_target_dist'])
        if not hit_any and worst_dist >= 2.0:
            return expr
        if not hit_any and worst_dist > best_min_dist:
            best_min_dist = worst_dist
            best_expr = expr
    return best_expr


def validate_bot_scenario_evidence(entry: dict) -> list[str]:
    """Validate strict passive-wire + live Bot AI + bit-exact Host==Peer Line2D contract."""
    errors: list[str] = []
    if entry.get('computation_source') != COMPUTATION_SOURCE_REAL_WIRE:
        errors.append(f'computation_source must be {COMPUTATION_SOURCE_REAL_WIRE!r}')

    tap = entry.get('wire_tap') or {}
    if tap.get('injected_bytes') != 0:
        errors.append(f'wire_tap.injected_bytes must be 0, got {tap.get("injected_bytes")!r}')
    if tap.get('modified_bytes') != 0:
        errors.append(f'wire_tap.modified_bytes must be 0, got {tap.get("modified_bytes")!r}')
    if tap.get('parse_errors'):
        errors.append(f'wire_tap.parse_errors non-empty: {tap.get("parse_errors")!r}')
    if (tap.get('s2c_frame_count') or 0) <= 0 or (tap.get('c2s_frame_count') or 0) <= 0:
        errors.append('wire_tap must observe real bidirectional traffic')

    bot = entry.get('bot') or {}
    if not isinstance(bot.get('player_id'), int):
        errors.append('missing bot.player_id')
    if bot.get('name') not in BOT_NAMES:
        errors.append(f'unexpected bot name {bot.get("name")!r}')
    if bot.get('skin') != 'bot_0':
        errors.append(f'expected lowest-difficulty bot skin "bot_0", got {bot.get("skin")!r}')
    if not (bot.get('soldier_ids') or []):
        errors.append('missing bot.soldier_ids')

    setup_parity = entry.get('setup_parity') or {}
    if setup_parity.get('ok') is not True:
        errors.append(f'GameSetup bot roster parity failed: {setup_parity!r}')

    shot = entry.get('bot_shot') or {}
    if not isinstance(shot.get('shooter_id'), int) or shot['shooter_id'] not in (bot.get('soldier_ids') or []):
        errors.append(f'bot_shot.shooter_id {shot.get("shooter_id")!r} does not belong to bot')
    if not isinstance(shot.get('raw_function'), str) or not shot['raw_function'].strip():
        errors.append('bot_shot missing non-empty raw_function from live Bot AI')
    if not isinstance(shot.get('corrected_function'), str) or not shot['corrected_function'].strip():
        errors.append('bot_shot missing non-empty corrected_function from real server')
    if shot.get('host_line_present') is not True or shot.get('peer_line_present') is not True:
        errors.append('bot_shot Line2D missing on host or peer')
    if (shot.get('host_point_count') or 0) <= 0 or shot.get('host_point_count') != shot.get('peer_point_count'):
        errors.append(
            f'bot_shot point_count invalid or mismatched: '
            f'host={shot.get("host_point_count")!r} peer={shot.get("peer_point_count")!r}'
        )
    h_sha = shot.get('host_points_sha256')
    p_sha = shot.get('peer_points_sha256')
    if not (isinstance(h_sha, str) and SHA256_HEX_RE.match(h_sha)):
        errors.append(f'invalid host_points_sha256: {h_sha!r}')
    if h_sha != p_sha:
        errors.append(f'bot_shot Line2D SHA-256 mismatch: host={h_sha!r} != peer={p_sha!r}')
    if shot.get('host_first_point') != shot.get('peer_first_point'):
        errors.append('bot_shot first_point mismatch between host and peer')
    if shot.get('host_last_point') != shot.get('peer_last_point'):
        errors.append('bot_shot last_point mismatch between host and peer')
    return errors


def compare_profile_audio_reports(
    orig_rep: dict,
    rebuilt_rep: dict,
    *,
    orig_disk_bytes: bytes | None,
    rebuilt_disk_bytes: bytes | None,
) -> dict:
    """Compare Suite B PlayerScreen + player.config (byte-exact) + MuteButton parity."""
    errors: list[str] = []
    divergences: list[dict] = []

    for label, rep, disk_bytes in (
        ('original', orig_rep, orig_disk_bytes),
        ('rebuilt', rebuilt_rep, rebuilt_disk_bytes),
    ):
        opened = rep.get('player_screen_opened') or {}
        if opened.get('player_screen_visible') is not True:
            errors.append(f'{label}: PlayerScreen did not open')
        if opened.get('showcase_visible') is not True:
            errors.append(f'{label}: PlayerShowcase not visible')
        if opened.get('skin_button_count') != EXPECTED_SKIN_COUNT:
            errors.append(f'{label}: expected {EXPECTED_SKIN_COUNT} skins, got {opened.get("skin_button_count")}')
        if opened.get('face_button_count') != EXPECTED_FACE_COUNT:
            errors.append(f'{label}: expected {EXPECTED_FACE_COUNT} faces, got {opened.get("face_button_count")}')
        if opened.get('hat_button_count') != EXPECTED_HAT_COUNT:
            errors.append(f'{label}: expected {EXPECTED_HAT_COUNT} hats, got {opened.get("hat_button_count")}')

        cos = rep.get('after_cosmetics') or {}
        if cos.get('name_text') != PROFILE_TEST_NAME:
            errors.append(f'{label}: PlayerNameLineEdit text={cos.get("name_text")!r} != {PROFILE_TEST_NAME!r}')
        if set(cos.get('faces_bg_after') or []) != {PROFILE_TEST_SKIN}:
            errors.append(f'{label}: FacesVbox SkinBackgroundButton did not update to {PROFILE_TEST_SKIN!r}')
        if set(cos.get('hats_bg_after') or []) != {PROFILE_TEST_SKIN}:
            errors.append(f'{label}: HatsVbox SkinBackgroundButton did not update to {PROFILE_TEST_SKIN!r}')

        m_init = (rep.get('initial') or {}).get('mute') or {}
        m_on = (rep.get('after_mute_on') or {}).get('mute') or {}
        m_off = (rep.get('after_mute_off') or {}).get('mute') or {}
        if m_init.get('is_bus_mute') is not False or m_init.get('icon_basename') != 'unmute':
            errors.append(f'{label}: unexpected initial mute state {m_init!r}')
        if m_on.get('is_bus_mute') is not True or m_on.get('icon_basename') != 'mute':
            errors.append(f'{label}: first MuteButton toggle did not mute Master bus: {m_on!r}')
        if m_off.get('is_bus_mute') is not False or m_off.get('icon_basename') != 'unmute':
            errors.append(f'{label}: second MuteButton toggle did not unmute Master bus: {m_off!r}')
        if m_on.get('icon_pixels_sha256') == m_off.get('icon_pixels_sha256'):
            errors.append(f'{label}: mute vs unmute icon pixel SHA-256 did not change')

        if disk_bytes is None or not disk_bytes:
            errors.append(f'{label}: persisted user://player.config missing or empty on disk')
        else:
            expected_text = (
                f'name: {PROFILE_TEST_NAME}\n'
                f'skin: {PROFILE_TEST_SKIN}\n'
                f'face: {PROFILE_TEST_FACE}\n'
                f'hat: {PROFILE_TEST_HAT}\n'
                'muted: false\n'
            ).encode('utf-8')
            if disk_bytes != expected_text:
                errors.append(
                    f'{label}: persisted player.config bytes mismatch expected layout: {disk_bytes!r}'
                )
            final_cfg_b64 = ((rep.get('after_mute_off') or {}).get('config') or {}).get('bytes_b64')
            if final_cfg_b64 is None or base64.b64decode(final_cfg_b64) != disk_bytes:
                errors.append(f'{label}: in-process player.config bytes != on-disk player.config bytes')

    orig_sha = hashlib.sha256(orig_disk_bytes).hexdigest() if orig_disk_bytes is not None else None
    rebuilt_sha = hashlib.sha256(rebuilt_disk_bytes).hexdigest() if rebuilt_disk_bytes is not None else None
    disk_bytes_identical = (
        orig_disk_bytes is not None
        and rebuilt_disk_bytes is not None
        and orig_disk_bytes == rebuilt_disk_bytes
    )
    if not disk_bytes_identical:
        divergences.append({
            'field': 'disk_player_config.bytes',
            'orig_value': orig_sha,
            'rebuilt_value': rebuilt_sha,
        })

    for section in (
        'initial',
        'player_screen_opened',
        'after_rename',
        'after_cosmetics',
        'after_mute_on',
        'after_mute_off',
    ):
        orig_flat = dict(pilot.flatten_fields(orig_rep.get(section) or {}))
        rebuilt_flat = dict(pilot.flatten_fields(rebuilt_rep.get(section) or {}))
        keys = list(orig_flat.keys())
        for k in rebuilt_flat:
            if k not in orig_flat:
                keys.append(k)
        for k in keys:
            ov = orig_flat.get(k, '<MISSING>')
            rv = rebuilt_flat.get(k, '<MISSING>')
            if ov != rv:
                divergences.append({
                    'field': f'{section}.{k}',
                    'orig_value': ov,
                    'rebuilt_value': rv,
                })

    ok = (not errors) and (not divergences) and disk_bytes_identical
    return {
        'ok': ok,
        'validation_errors': errors,
        'disk_player_config': {
            'byte_identical': disk_bytes_identical,
            'orig_sha256': orig_sha,
            'rebuilt_sha256': rebuilt_sha,
            'orig_size_bytes': len(orig_disk_bytes) if orig_disk_bytes is not None else 0,
            'rebuilt_size_bytes': len(rebuilt_disk_bytes) if rebuilt_disk_bytes is not None else 0,
        },
        'divergence_count': len(divergences),
        'divergences': divergences,
    }


# ---------------------------------------------------------------------------
# Subprocess Runners (Suite A & Suite B)
# ---------------------------------------------------------------------------

def _build_godot_cmd_and_env(
    *,
    side: str,
    side_dir: Path,
    godot_exe: Path,
    script_path: Path,
    home: Path,
    extra_env: dict[str, str],
    game_args: list[str],
    display: str | None,
    headless: bool,
) -> tuple[list[str], dict[str, str]]:
    for sub in ('.local/share', '.config', '.cache'):
        (home / sub).mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.pop('WAYLAND_DISPLAY', None)
    env.pop('USERNAME', None)
    env.update({
        'HOME': str(home),
        'USER': 'pilot',
        'XDG_DATA_HOME': str(home / '.local/share'),
        'XDG_CONFIG_HOME': str(home / '.config'),
        'XDG_CACHE_HOME': str(home / '.cache'),
        'GODOT_SILENCE_ROOT_WARNING': '1',
        'GW2_BROKER_ADDR': 'off',
    })
    env.update(extra_env)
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
        *game_args,
    ])
    return cmd, env


def _finish_proc(proc: subprocess.Popen, log_path: Path, *, tag: str) -> str:
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
    finally:
        fh = getattr(proc, '_gw2_log_fh', None)
        if fh is not None:
            fh.close()
    text = log_path.read_text(encoding='utf-8', errors='replace') if log_path.is_file() else ''
    lines = text.splitlines()
    bad = [
        ln for ln in lines
        if any(tok in ln for tok in ('ERROR:', 'SCRIPT ERROR:', 'panicked at', 'FAIL '))
        and 'Invalid polygon data, triangulation failed.' not in ln
    ]
    if proc.returncode != 0 or 'DONE' not in lines or bad:
        raise RuntimeError(
            f'Godot process {tag} failed (rc={proc.returncode}, bad={bad[:3]}):\n{text[-2000:]}'
        )
    return text


def _turn_finished_after(events: list[dict], *, seq_after: int, prev_turn_count: int) -> bool:
    saw_exec = False
    saw_endgame = False
    saw_next_waiting = False
    turn_infos_total = 0
    for ev in events:
        if ev.get('direction') != 's2c':
            continue
        kind = ev['kind']
        body = ev['body']
        if kind == 'TurnInfo':
            turn_infos_total += 1
        if ev['seq'] <= seq_after:
            continue
        if kind == 'GameStateInfo' and isinstance(body, dict):
            gs = body.get('game_state')
            if gs == 'ExecutingResults':
                saw_exec = True
            elif gs == 'EndingGame' and saw_exec:
                saw_endgame = True
            elif gs == 'WaitingForFunctions' and saw_exec:
                saw_next_waiting = True
    return saw_endgame or (saw_next_waiting and turn_infos_total > prev_turn_count)


def run_bot_interop_scenario(
    *,
    scenario_name: str,
    host_side: str,
    peer_side: str,
    work: Path,
    orig_dir: Path,
    client_dir: Path,
    godot_bin: Path,
    orig_so_sha: str,
    rebuilt_so: Path,
    rebuilt_so_sha: str,
    script_path: Path,
    display: str | None,
    headless: bool,
) -> tuple[dict, dict]:
    """Run one live Bot AI cross-interop room through passive transparent LoopbackWireTap."""
    server_port = _pick_free_loopback_port()
    host_proc: subprocess.Popen | None = None
    peer_proc: subprocess.Popen | None = None
    host_log: Path | None = None
    peer_log: Path | None = None
    rebuilt_runtime: dict | None = None

    def _side_paths(side: str) -> tuple[Path, Path, Path, str]:
        if side == 'original':
            return orig_dir, orig_dir / 'Graphwar.x86_64', orig_dir / 'libgraphwarrust.so', orig_so_sha
        return client_dir, godot_bin, rebuilt_so, rebuilt_so_sha

    def _spawn(role: str, side: str, ctl_port: int, srv_port: int | None) -> tuple[subprocess.Popen, Path]:
        side_dir, gexe, _, _ = _side_paths(side)
        tag = f'{scenario_name}-{role}-{side}'
        home = work / f'home-{tag}'
        game_args = [
            '--broadcast-port=0',
            '--broker-address=127.0.0.1:9',
            '--crash-report-address=127.0.0.1:9',
        ]
        if srv_port is not None:
            game_args.append(f'--server-port={srv_port}')
        cmd, env = _build_godot_cmd_and_env(
            side=side,
            side_dir=side_dir,
            godot_exe=gexe,
            script_path=script_path,
            home=home,
            extra_env={
                'BOT_ROOM_ROLE': role,
                'BOT_ROOM_CTL_PORT': str(ctl_port),
                'USER': f'{role}_{side[:4]}',
            },
            game_args=game_args,
            display=display,
            headless=headless,
        )
        log_path = work / f'{tag}.log'
        log_fh = log_path.open('w', encoding='utf-8')
        proc = subprocess.Popen(
            cmd, cwd=side_dir, env=env, stdout=log_fh, stderr=subprocess.STDOUT, text=True,
        )
        proc._gw2_log_fh = log_fh  # type: ignore[attr-defined]
        return proc, log_path

    def _verify_rt(side: str, probe: dict) -> dict:
        side_dir, gexe, exp_so, exp_sha = _side_paths(side)
        return pilot.verify_runtime_library_probe(
            probe,
            side=side,
            expected_so=exp_so,
            expected_sha256=exp_sha,
            project_dir=side_dir,
            godot_exe=gexe,
        )

    with LoopbackControlServer() as ctl, LoopbackWireTap(server_port) as tap:
        exc_occurred = False
        try:
            host_proc, host_log = _spawn('host', host_side, ctl.port, server_port)
            host_boot = ctl.wait_booted('host', timeout=30.0)
            host_rt = _verify_rt(host_side, host_boot.get('runtime_probe'))
            if host_side == 'rebuilt':
                rebuilt_runtime = host_rt
            ctl.call('host', 'host_create_room', timeout=15.0)

            peer_proc, peer_log = _spawn('peer', peer_side, ctl.port, None)
            peer_boot = ctl.wait_booted('peer', timeout=30.0)
            peer_rt = _verify_rt(peer_side, peer_boot.get('runtime_probe'))
            if peer_side == 'rebuilt':
                rebuilt_runtime = peer_rt
            ctl.call('peer', 'peer_join_room', {'proxy_addr': tap.proxy_addr}, timeout=15.0)

            tap.wait_for(
                lambda evs: (
                    len(extract_bot_wire_details(evs)['players']) == 2
                    and len(extract_bot_wire_details(evs)['soldiers']) == 4
                    and extract_bot_wire_details(evs)['peer_connection_id'] is not None
                ),
                timeout=15.0,
                desc='2 human players + 4 soldiers on passive wire',
            )

            # Host clicks AddBotButton -> AddBotPopUp -> add_bot_0 (lowest difficulty, 3 generations).
            ctl.call('host', 'host_add_bot_lowest', timeout=12.0)

            bot_ready_evs = tap.wait_for(
                lambda evs: (
                    (d := extract_bot_wire_details(evs))['bot_player_id'] is not None
                    and len(d['bot_soldier_ids']) >= 2
                    and d['players'][d['bot_player_id']].get('name') in BOT_NAMES
                    and d['players'][d['bot_player_id']].get('skin') == 'bot_0'
                    and d['players'][d['bot_player_id']].get('team') in ('Team1', 'Team2')
                ),
                timeout=15.0,
                desc='Bot PlayerInfo + SoldierInfo + NameInfo + SkinGraphicsInfo(bot_0) on wire',
            )
            bot_setup_wire = extract_bot_wire_details(bot_ready_evs)
            bot_pid = bot_setup_wire['bot_player_id']
            bot_info_wire = bot_setup_wire['players'][bot_pid]
            bot_soldiers = list(bot_setup_wire['bot_soldier_ids'])

            # Verify GameSetup player list UI on BOTH Host and Peer includes the Bot identically.
            host_setup_ui = ctl.call('host', 'dump_setup_players', timeout=10.0)
            peer_setup_ui = ctl.call('peer', 'dump_setup_players', timeout=10.0)
            bot_team = bot_info_wire['team']
            bot_name = bot_info_wire['name']
            host_team_rows = (host_setup_ui.get('players_by_team') or {}).get(bot_team) or []
            peer_team_rows = (peer_setup_ui.get('players_by_team') or {}).get(bot_team) or []
            bot_in_host_ui = any(
                r.get('name') == bot_name and 'bot_0' in (r.get('soldier_skins') or [])
                for r in host_team_rows
            )
            bot_in_peer_ui = any(
                r.get('name') == bot_name and 'bot_0' in (r.get('soldier_skins') or [])
                for r in peer_team_rows
            )
            setup_parity = {
                'ok': bool(
                    bot_in_host_ui
                    and bot_in_peer_ui
                    and host_setup_ui.get('players_by_team') == peer_setup_ui.get('players_by_team')
                ),
                'bot_in_host_ui': bot_in_host_ui,
                'bot_in_peer_ui': bot_in_peer_ui,
                'host_players_by_team': host_setup_ui.get('players_by_team'),
                'peer_players_by_team': peer_setup_ui.get('players_by_team'),
            }

            # Arm zero-race continuous Line2D shot recorder BEFORE starting match.
            ctl.call('host', 'enable_shot_recorder', timeout=10.0)
            ctl.call('peer', 'enable_shot_recorder', timeout=10.0)

            ctl.call('host', 'host_start_game', timeout=15.0)
            ctl.call('peer', 'wait_play_visible', timeout=15.0)
            ctl.call('host', 'wait_play_visible', timeout=15.0)

            tap.wait_for(
                lambda evs: (
                    (d := extract_bot_wire_details(evs))['latest_game_state'] in ('WaitingForFunctions', 'CalculatingResults', 'SynchronizingResults', 'ExecutingResults')
                    and len(d['initial_entities']) >= 6
                    and bool(d['turn_transitions'])
                ),
                timeout=15.0,
                desc='match start PosInfo + TurnInfo on passive wire',
            )

            # Advance human turns cleanly with safe misses until the live Bot AI takes its turn.
            bot_turn_observed = False
            bot_fire_index: int | None = None
            bot_shooter_id: int | None = None
            human_turns_played: list[dict] = []

            for turn_step in range(1, MAX_BOT_WAIT_TURNS + 1):
                cur_events = tap.snapshot_events()
                cur_state = extract_bot_wire_details(cur_events)
                cur_turn = cur_state['current_turn']
                if cur_turn is None:
                    raise RuntimeError(f'{scenario_name}: missing TurnInfo on turn {turn_step}')
                active_pid = cur_turn['player_id']
                active_sid = cur_turn['soldier_id']

                if active_pid == bot_pid:
                    # Bot's live turn! Note the Bot may already have started/fired while PlayScreen initialized.
                    bot_shooter_id = active_sid
                    prev_turn_count = len(cur_state['turn_transitions'])
                    turn_seq = cur_turn['seq']
                    # Wait until Bot's FunctionFire + corrected FunctionInfo + execution completion appear on wire.
                    post_evs = tap.wait_for(
                        lambda evs, ts=turn_seq, sid=active_sid, pt=prev_turn_count: (
                            any(
                                e['direction'] == 's2c'
                                and e['seq'] > ts
                                and e['kind'] == 'FunctionFire'
                                and isinstance(e['body'], dict)
                                and e['body'].get('soldier_id') == sid
                                for e in evs
                            )
                            and any(
                                e['direction'] == 's2c'
                                and e['seq'] > ts
                                and e['kind'] == 'FunctionInfo'
                                and isinstance(e['body'], dict)
                                and e['body'].get('owner_id') == sid
                                and bool(e['body'].get('corrected_function'))
                                for e in evs
                            )
                            and _turn_finished_after(evs, seq_after=ts, prev_turn_count=pt)
                        ),
                        timeout=35.0,
                        desc=f'live Bot AI (player={bot_pid}, soldier={active_sid}) computation & fire on passive wire',
                    )
                    fires = extract_bot_wire_details(post_evs)['function_fires']
                    bot_fire_indices = [
                        idx for idx, f in enumerate(fires)
                        if f['seq'] > turn_seq and f['soldier_id'] == active_sid
                    ]
                    if not bot_fire_indices:
                        raise RuntimeError(f'{scenario_name}: Bot FunctionFire missing from fire list')
                    bot_fire_index = bot_fire_indices[0]
                    bot_turn_observed = True
                    break

                # Human turn: submit a quick guaranteed safe miss avoiding ALL alive soldiers.
                active_role = cur_state['players'][active_pid]['role']
                shooter_team = cur_state['soldiers'][active_sid]['team']
                shooter_pos = cur_state['soldiers'][active_sid]['pos']
                flip = shooter_team == 'Team2'
                other_alive = [
                    s['pos']
                    for sid, s in cur_state['soldiers'].items()
                    if sid != active_sid and s.get('alive') is not False and 'pos' in s
                ]
                miss_expr = choose_safe_human_miss(
                    shooter_pos, other_alive,
                    flip=flip, obstacles=cur_state['obstacles'], craters=cur_state['craters'],
                )
                seq_before = cur_events[-1]['seq'] if cur_events else 0
                prev_turns = len(cur_state['turn_transitions'])
                ctl.call(active_role, 'submit_expression', {'expr': miss_expr}, timeout=12.0)
                human_turns_played.append({
                    'turn_step': turn_step,
                    'role': active_role,
                    'player_id': active_pid,
                    'soldier_id': active_sid,
                    'expr': miss_expr,
                })
                tap.wait_for(
                    lambda evs, sb=seq_before, pt=prev_turns: _turn_finished_after(
                        evs, seq_after=sb, prev_turn_count=pt,
                    ),
                    timeout=25.0,
                    desc=f'human turn {turn_step} ({active_role}) completion on wire',
                )

            if not bot_turn_observed or bot_fire_index is None or bot_shooter_id is None:
                raise RuntimeError(
                    f'{scenario_name}: Bot turn never occurred within {MAX_BOT_WAIT_TURNS} turns'
                )

            host_shots_resp = ctl.call('host', 'collect_recorded_shots', timeout=15.0)
            peer_shots_resp = ctl.call('peer', 'collect_recorded_shots', timeout=15.0)
            final_events = tap.snapshot_events()

            ctl.call('peer', 'quit', timeout=10.0)
            ctl.call('host', 'quit', timeout=10.0)
        except Exception as exc:
            exc_occurred = True
            for proc in (peer_proc, host_proc):
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
                fh = getattr(proc, '_gw2_log_fh', None) if proc is not None else None
                if fh is not None:
                    fh.close()
            host_tail = host_log.read_text(encoding='utf-8', errors='replace')[-700:] if (host_log and host_log.is_file()) else ''
            peer_tail = peer_log.read_text(encoding='utf-8', errors='replace')[-700:] if (peer_log and peer_log.is_file()) else ''
            raise RuntimeError(
                f'{scenario_name} failed: {exc}\n--- host log ---\n{host_tail}\n--- peer log ---\n{peer_tail}'
            ) from exc
        finally:
            if not exc_occurred:
                if peer_proc is not None and peer_log is not None:
                    _finish_proc(peer_proc, peer_log, tag=f'{scenario_name}-peer-{peer_side}')
                if host_proc is not None and host_log is not None:
                    _finish_proc(host_proc, host_log, tag=f'{scenario_name}-host-{host_side}')

        wire_tap_integrity = tap.integrity_summary()

    assert rebuilt_runtime is not None

    host_shots = host_shots_resp.get('shots') or []
    peer_shots = peer_shots_resp.get('shots') or []
    trajs = extract_wire_trajectory_summaries(final_events)
    if bot_fire_index >= len(trajs):
        raise RuntimeError(f'{scenario_name}: bot_fire_index={bot_fire_index} >= wire trajectories={len(trajs)}')
    bot_traj = trajs[bot_fire_index]

    host_bot_shot = host_shots[bot_fire_index] if bot_fire_index < len(host_shots) else {}
    peer_bot_shot = peer_shots[bot_fire_index] if bot_fire_index < len(peer_shots) else {}

    bot_shot_summary = {
        'bot_fire_index': bot_fire_index,
        'shooter_id': bot_traj['shooter_id'],
        'raw_function': bot_traj['raw_function'],
        'corrected_function': bot_traj['corrected_function'],
        'wire_start_point': bot_traj['wire_start_point'],
        'wire_end_x': bot_traj['wire_end_x'],
        'wire_active_tick': bot_traj['wire_active_tick'],
        'host_line_present': bool(host_bot_shot.get('line_present')),
        'peer_line_present': bool(peer_bot_shot.get('line_present')),
        'host_point_count': host_bot_shot.get('point_count', 0),
        'peer_point_count': peer_bot_shot.get('point_count', 0),
        'host_first_point': host_bot_shot.get('first_point'),
        'peer_first_point': peer_bot_shot.get('first_point'),
        'host_last_point': host_bot_shot.get('last_point'),
        'peer_last_point': peer_bot_shot.get('last_point'),
        'host_points_sha256': host_bot_shot.get('points_sha256'),
        'peer_points_sha256': peer_bot_shot.get('points_sha256'),
        'line_sha256_bit_exact': (
            bool(host_bot_shot.get('points_sha256'))
            and host_bot_shot.get('points_sha256') == peer_bot_shot.get('points_sha256')
        ),
        'host_view_functions_text': host_shots_resp.get('view_functions_text'),
        'peer_view_functions_text': peer_shots_resp.get('view_functions_text'),
    }

    entry = {
        'scenario': scenario_name,
        'host_side': host_side,
        'peer_side': peer_side,
        'computation_source': COMPUTATION_SOURCE_REAL_WIRE,
        'wire_tap': wire_tap_integrity,
        'bot': {
            'player_id': bot_pid,
            'connection_id': bot_info_wire['connection_id'],
            'name': bot_name,
            'team': bot_team,
            'skin': bot_info_wire.get('skin'),
            'face': bot_info_wire.get('face'),
            'hat': bot_info_wire.get('hat'),
            'soldier_ids': bot_soldiers,
        },
        'setup_parity': setup_parity,
        'human_turns_before_bot': human_turns_played,
        'bot_shot': bot_shot_summary,
        'runtime_probes_verified': {
            'host_side': host_side,
            'host_loaded_so_sha256': host_rt['actual_loaded_so_sha256'],
            'host_runtime_maps_verified': host_rt['runtime_maps_verified'],
            'peer_side': peer_side,
            'peer_loaded_so_sha256': peer_rt['actual_loaded_so_sha256'],
            'peer_runtime_maps_verified': peer_rt['runtime_maps_verified'],
        },
    }
    contract_errors = validate_bot_scenario_evidence(entry)
    entry['contract_errors'] = contract_errors
    entry['match'] = not contract_errors
    return entry, rebuilt_runtime


def _run_side_profile_probe(
    *,
    side: str,
    side_dir: Path,
    godot_exe: Path,
    script_path: Path,
    work_dir: Path,
    expected_so: Path,
    expected_so_sha256: str,
    display: str | None,
    headless: bool,
) -> tuple[dict, dict, bytes | None]:
    home = work_dir / f'home-profile-{side}'
    cmd, env = _build_godot_cmd_and_env(
        side=side,
        side_dir=side_dir,
        godot_exe=godot_exe,
        script_path=script_path,
        home=home,
        extra_env={
            'PROFILE_TEST_NAME': PROFILE_TEST_NAME,
            'PROFILE_TEST_SKIN': PROFILE_TEST_SKIN,
            'PROFILE_TEST_FACE': PROFILE_TEST_FACE,
            'PROFILE_TEST_HAT': PROFILE_TEST_HAT,
        },
        game_args=[
            '--broker-address=127.0.0.1:9',
            '--crash-report-address=127.0.0.1:9',
        ],
        display=display,
        headless=headless,
    )
    proc = subprocess.run(
        cmd,
        cwd=side_dir,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=60,
    )
    lines = proc.stdout.splitlines()
    reports = [
        json.loads(ln[len('PROFILE_REPORT '):])
        for ln in lines
        if ln.startswith('PROFILE_REPORT ')
    ]
    bad = [
        ln for ln in lines
        if any(tok in ln for tok in ('ERROR:', 'SCRIPT ERROR:', 'panicked at', 'FAIL '))
    ]
    if proc.returncode != 0 or 'DONE' not in lines or len(reports) != 1 or bad:
        raise RuntimeError(
            f'profile probe failed for {side} (rc={proc.returncode}, bad={bad[:3]}):\n'
            + proc.stdout[-2000:]
        )
    rep = reports[0]
    rt = pilot.verify_runtime_library_probe(
        rep.get('runtime_probe'),
        side=side,
        expected_so=expected_so,
        expected_sha256=expected_so_sha256,
        project_dir=side_dir,
        godot_exe=godot_exe,
    )
    app_name = replay_truth.ORIGINAL_APP_USERDATA if side == 'original' else replay_truth.REBUILT_APP_USERDATA
    cfg_path = home / '.local/share/godot/app_userdata' / app_name / 'player.config'
    disk_bytes = cfg_path.read_bytes() if cfg_path.is_file() else None
    return rep, rt, disk_bytes


def run_profile_audio_suite(
    *,
    work: Path,
    orig_dir: Path,
    client_dir: Path,
    godot_bin: Path,
    orig_so_sha: str,
    rebuilt_so: Path,
    rebuilt_so_sha: str,
    script_path: Path,
    display: str | None,
    headless: bool,
) -> tuple[dict, dict]:
    """Run Suite B (PlayerScreen + player.config + MuteButton) on Original vs Rebuilt."""
    orig_rep, orig_rt, orig_bytes = _run_side_profile_probe(
        side='original',
        side_dir=orig_dir,
        godot_exe=orig_dir / 'Graphwar.x86_64',
        script_path=script_path,
        work_dir=work,
        expected_so=orig_dir / 'libgraphwarrust.so',
        expected_so_sha256=orig_so_sha,
        display=display,
        headless=headless,
    )
    rebuilt_rep, rebuilt_rt, rebuilt_bytes = _run_side_profile_probe(
        side='rebuilt',
        side_dir=client_dir,
        godot_exe=godot_bin,
        script_path=script_path,
        work_dir=work,
        expected_so=rebuilt_so,
        expected_so_sha256=rebuilt_so_sha,
        display=display,
        headless=headless,
    )
    parity = compare_profile_audio_reports(
        orig_rep, rebuilt_rep,
        orig_disk_bytes=orig_bytes,
        rebuilt_disk_bytes=rebuilt_bytes,
    )
    suite_entry = {
        'suite': 'B_player_screen_config_audio',
        'profile_inputs': {
            'name': PROFILE_TEST_NAME,
            'skin': PROFILE_TEST_SKIN,
            'face': PROFILE_TEST_FACE,
            'hat': PROFILE_TEST_HAT,
        },
        'parity': parity,
        'original': orig_rep,
        'rebuilt': rebuilt_rep,
        'runtime_probes_verified': {
            'original': orig_rt,
            'rebuilt': rebuilt_rt,
        },
        'match': parity['ok'],
    }
    return suite_entry, rebuilt_rt


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------

def parse_suite_selection(raw: str) -> list[str]:
    if raw == 'all':
        return list(ALL_SUITES)
    out: list[str] = []
    for part in raw.split(','):
        tok = part.strip().lower()
        if not tok:
            continue
        if tok not in ALL_SUITES:
            raise ValueError(f'unknown suite {tok!r}; expected one of {ALL_SUITES} or "all"')
        if tok not in out:
            out.append(tok)
    if not out:
        raise ValueError('empty --suites selection')
    return out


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
        '--suites',
        default='all',
        help='Suites to run: "all", "bot", "profile", or comma-separated (default: all)',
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
    try:
        selected_suites = parse_suite_selection(args.suites)
    except ValueError as exc:
        parser.error(str(exc))

    ref_dir = replay_truth.resolve_reference_dir(REPO_ROOT)
    try:
        net_ifaces = pilot.verify_loopback_only_net()
        orig_so_sha, pck_sha, orig_so_path, pck_path, godot_bin = replay_truth.verify_original_assets_at(ref_dir)
        client_ctx, identity, artifact_identity = replay_truth.resolve_client_and_identity(
            client_arg=args.client,
            rebuilt_so_arg=args.rebuilt_so,
            no_build=args.no_build,
            ref_dir=ref_dir,
            pck_path=pck_path,
            godot_bin=godot_bin,
        )
    except (pilot.PlayerBuildIdentityError, pilot.NetworkIsolationError, FileNotFoundError, RuntimeError) as exc:
        print(f'[bot-profile-truth] ERROR: {exc}', file=sys.stderr, flush=True)
        return 1

    print(
        '[bot-profile-truth] ARTIFACT_IDENTITY '
        f'path={identity["path"]} label={artifact_identity["rebuilt_so_path"]} '
        f'sha256={identity["sha256"]} source={artifact_identity["rebuilt_so_source"]} '
        f'platform={artifact_identity["platform"]} '
        f'exports={artifact_identity["defined_exports"]} '
        f'exports_verified={artifact_identity["exports_verified"]} '
        f'net={net_ifaces}',
        flush=True,
    )

    bot_results: list[dict] = []
    profile_result: dict | None = None
    rebuilt_runtimes: list[dict] = []
    try:
        WORK_BASE.mkdir(parents=True, exist_ok=True)
        display_ctx = nullcontext(None) if args.headless else replay_truth.xvfb_display(args.display_num)
        with client_ctx as (client_dir, expected_rebuilt_so), display_ctx as display:
            with tempfile.TemporaryDirectory(dir=WORK_BASE, prefix='run-') as tmp:
                work = Path(tmp).resolve()
                orig_dir = replay_truth.stage_original_at(
                    work, orig_so=orig_so_path, pck_path=pck_path, godot_bin=godot_bin,
                )

                if 'bot' in selected_suites:
                    bot_script = work / 'bot_interop_client.gd'
                    bot_script.write_text(BOT_INTEROP_CLIENT_GD, encoding='utf-8')
                    for sc_name, (h_side, p_side) in (
                        (SCENARIO_BOT_ORIG_HOST, ('original', 'rebuilt')),
                        (SCENARIO_BOT_REBUILT_HOST, ('rebuilt', 'original')),
                    ):
                        entry, rt = run_bot_interop_scenario(
                            scenario_name=sc_name,
                            host_side=h_side,
                            peer_side=p_side,
                            work=work,
                            orig_dir=orig_dir,
                            client_dir=client_dir,
                            godot_bin=godot_bin,
                            orig_so_sha=orig_so_sha,
                            rebuilt_so=expected_rebuilt_so,
                            rebuilt_so_sha=identity['sha256'],
                            script_path=bot_script,
                            display=display,
                            headless=args.headless,
                        )
                        bot_results.append(entry)
                        rebuilt_runtimes.append(rt)
                        shot = entry['bot_shot']
                        tap = entry['wire_tap']
                        print(
                            f'[bot-profile-truth] Suite A ({sc_name}): '
                            f'bot={entry["bot"]["name"]!r}({entry["bot"]["skin"]}) '
                            f'expr={shot["raw_function"]!r} '
                            f'pts={shot["host_point_count"]}/{shot["peer_point_count"]} '
                            f'sha_eq={shot["line_sha256_bit_exact"]} '
                            f'injected={tap["injected_bytes"]} modified={tap["modified_bytes"]} '
                            f'match={entry["match"]}',
                            flush=True,
                        )
                        for cerr in entry['contract_errors']:
                            print(f'  CONTRACT_ERROR {cerr}', flush=True)

                if 'profile' in selected_suites:
                    prof_script = work / 'profile_audio_probe.gd'
                    prof_script.write_text(PROFILE_AUDIO_GD, encoding='utf-8')
                    profile_result, rt = run_profile_audio_suite(
                        work=work,
                        orig_dir=orig_dir,
                        client_dir=client_dir,
                        godot_bin=godot_bin,
                        orig_so_sha=orig_so_sha,
                        rebuilt_so=expected_rebuilt_so,
                        rebuilt_so_sha=identity['sha256'],
                        script_path=prof_script,
                        display=display,
                        headless=args.headless,
                    )
                    rebuilt_runtimes.append(rt)
                    par = profile_result['parity']
                    cfg = par['disk_player_config']
                    print(
                        f'[bot-profile-truth] Suite B (PlayerScreen + player.config + MuteButton): '
                        f'config_byte_identical={cfg["byte_identical"]} '
                        f'sha256={cfg["orig_sha256"]} '
                        f'divergences={par["divergence_count"]} match={profile_result["match"]}',
                        flush=True,
                    )
                    for err in par['validation_errors']:
                        print(f'  VALIDATION_ERROR {err}', flush=True)
                    for div in par['divergences']:
                        print(
                            f'  DIVERGENCE {div["field"]}: orig={div["orig_value"]!r} rebuilt={div["rebuilt_value"]!r}',
                            flush=True,
                        )
    except (
        pilot.PlayerBuildIdentityError,
        pilot.NetworkIsolationError,
        FileNotFoundError,
        RuntimeError,
        TimeoutError,
        ValueError,
    ) as exc:
        print(f'[bot-profile-truth] ERROR: {exc}', file=sys.stderr, flush=True)
        return 1

    if not rebuilt_runtimes:
        print('[bot-profile-truth] ERROR: no rebuilt probes executed', file=sys.stderr, flush=True)
        return 1
    loaded_paths = {rt['actual_loaded_so_path'] for rt in rebuilt_runtimes}
    loaded_shas = {rt['actual_loaded_so_sha256'] for rt in rebuilt_runtimes}
    if len(loaded_paths) != 1 or loaded_shas != {identity['sha256']}:
        print(
            f'[bot-profile-truth] ERROR: inconsistent runtime loaded libraries: '
            f'paths={sorted(loaded_paths)} shas={sorted(loaded_shas)}',
            file=sys.stderr,
            flush=True,
        )
        return 1
    artifact_identity.update(rebuilt_runtimes[0])
    artifact_identity['runtime_verified_probes'] = len(rebuilt_runtimes)
    print(
        '[bot-profile-truth] RUNTIME_VERIFIED '
        f'actual_loaded_so_path={artifact_identity["actual_loaded_so_path"]} '
        f'actual_loaded_so_sha256={artifact_identity["actual_loaded_so_sha256"]} '
        f'runtime_classdb_dev_diagnostics={artifact_identity["runtime_classdb_dev_diagnostics"]} '
        f'runtime_maps_verified={artifact_identity["runtime_maps_verified"]} '
        f'probes={artifact_identity["runtime_verified_probes"]}',
        flush=True,
    )

    bot_ok = all(r['match'] for r in bot_results)
    profile_ok = (profile_result['match'] if profile_result is not None else True)
    overall_ok = bot_ok and profile_ok
    report = {
        'suites_run': selected_suites,
        'display_mode': 'headless' if args.headless else f'xvfb:{args.display_num}',
        'orig_so_sha256': orig_so_sha,
        'pck_sha256': pck_sha,
        'net_interfaces': net_ifaces,
        'artifact_identity': artifact_identity,
        'suite_a_bot_interop': bot_results,
        'suite_b_profile_audio': profile_result,
        'ok': overall_ok,
    }
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    if args.emit_json:
        print(json.dumps(report, indent=2, sort_keys=True), flush=True)

    status = 'PASS' if overall_ok else 'FAIL'
    print(
        f'[bot-profile-truth] {status} '
        f'(bot={sum(1 for r in bot_results if r["match"])}/{len(bot_results)}, '
        f'profile={"PASS" if profile_ok else "FAIL" if profile_result is not None else "SKIP"})',
        flush=True,
    )
    return 0 if overall_ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
