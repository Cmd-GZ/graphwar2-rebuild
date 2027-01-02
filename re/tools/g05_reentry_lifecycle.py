#!/usr/bin/env python3
"""Unhooked 15-screen re-entry, input, audio, and create->switch->exit ownership verifier.

Runs identical GDScript SceneTree interactions against both original Linux 2.0.60
(Graphwar.pck + libgraphwarrust.so) and the rebuilt clean player in Godot 4.7.2 headless,
inside a loopback-only network namespace, with zero binary hooks.
"""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import socket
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

ORIGINAL_FILES = {
    "Graphwar.pck": "24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a",
    "libgraphwarrust.so": "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
}
OBSTACLE_REPLAY = "1783413739"
OBSTACLE_SHA256 = "5ec7233c790be737122abd942553815d98254c2353ec2accd05a49011d749cb3"

ALL_SCREENS = (
    "MainMenu",
    "Campaign",
    "LanLobby",
    "GameSetup",
    "PlayScreen",
    "ReplayLobby",
    "PlayerScreen",
    "ChatPopUp",
    "JoinIpPopUp",
    "AddBotPopUp",
    "ConfirmPlayExitPopUp",
    "JoinLevelPopUp",
    "ConnectingPopUp",
    "EndGamePopUp",
    "DisconnectedPopUp",
)

HARNESS_GD = r'''extends SceneTree

class FakeAdHolder extends Control:
	signal ad_loaded
	var ad_size := Vector2i.ZERO
	func create_ad_view(): pass
	func destroy_ad_view(): pass

const ALL_SCREENS := [
	"MainMenu", "Campaign", "LanLobby", "GameSetup", "PlayScreen",
	"ReplayLobby", "PlayerScreen", "ChatPopUp", "JoinIpPopUp", "AddBotPopUp",
	"ConfirmPlayExitPopUp", "JoinLevelPopUp", "ConnectingPopUp",
	"EndGamePopUp", "DisconnectedPopUp",
]
const GRIDS := ["SkinsVbox", "FacesVbox", "HatsVbox"]

var scene: Node
var screens_ctrl: Control
var plane: Control
var entity_drawer: Control
var tracked_refs := {}
var exit_counts := {}
var perm_before := 0
var seen_screens := {}
var break_mode := ""
var replay_entered_count := 0

func _initialize():
	start.call_deferred()

func emit_record(tag: String, data):
	print("LIFECYCLE ", JSON.stringify([tag, data]))

func fail_now(code: int, msg: String):
	push_error("LIFECYCLE_FAIL: " + msg)
	quit(code)

func track_node(node: Node):
	if node == null:
		return
	var id := node.get_instance_id()
	if not tracked_refs.has(id):
		tracked_refs[id] = weakref(node)
		exit_counts[id] = 0
		node.tree_exited.connect(_on_node_exit.bind(id))

func _on_node_exit(id: int):
	exit_counts[id] = int(exit_counts.get(id, 0)) + 1

func track_subtree(root_node: Node):
	if root_node == null:
		return
	track_node(root_node)
	for child in root_node.get_children():
		track_subtree(child)

func perm_count() -> int:
	return get_signal_connection_list("on_request_permissions_result").size()

func visible_screens() -> Array:
	var out := []
	for name in ALL_SCREENS:
		var node = screens_ctrl.get_node_or_null(name)
		if node != null and node.is_visible_in_tree():
			out.append(name)
			seen_screens[name] = true
	return out

func find_action(container: Node, key: String):
	for b in container.find_children("*", "GraphwarButton", true, false):
		if b.input_text == key:
			return b
	fail_now(2, "Missing GraphwarButton input_text=" + key + " under " + container.name)
	return null

func press_action(container: Node, key: String, settle_frames: int = 3):
	var btn = find_action(container, key)
	if btn == null:
		return
	btn.emit_signal("pressed")
	for _i in range(settle_frames):
		await process_frame

func press_node_button(btn: Node, settle_frames: int = 3):
	btn.emit_signal("pressed")
	for _i in range(settle_frames):
		await process_frame

func wait_frames(n: int):
	for _i in range(n):
		await process_frame

func wait_until(pred: Callable, max_frames: int, desc: String) -> bool:
	for _i in range(max_frames):
		if pred.call():
			return true
		await process_frame
	fail_now(3, "Timeout waiting for: " + desc)
	return false

func live_node_counts() -> Array:
	var alive := 0
	var valid_ids := 0
	var exited := 0
	for id in tracked_refs:
		if tracked_refs[id].get_ref() != null:
			alive += 1
		if is_instance_id_valid(id):
			valid_ids += 1
		if int(exit_counts.get(id, 0)) >= 1:
			exited += 1
	return [tracked_refs.size(), alive, valid_ids, exited]

func count_class(container: Node, cls: String) -> int:
	return container.find_children("*", cls, true, false).size()

func non_queued_children(node: Node) -> int:
	var n := 0
	for c in node.get_children():
		if not c.is_queued_for_deletion():
			n += 1
	return n

func team_player_rows(node: Node) -> int:
	# Team1Container and Team2Container each have 1 static header MarginContainer child.
	return maxi(0, non_queued_children(node) - 1)

func snapshot(tag: String):
	track_subtree(scene)
	var team1 = scene.find_child("Team1Container", true, false)
	var team2 = scene.find_child("Team2Container", true, false)
	var replays = scene.find_child("ReplaysContainer", true, false)
	var chat_box = scene.find_child("ChatBox", true, false)
	var chat_play = scene.find_child("ChatButtonPlay", true, false)
	var disc_label = scene.find_child("DisconnectedLabel", true, false)
	var team_win = scene.find_child("TeamVictoryLabel", true, false)
	var self_win = scene.find_child("SelfVictoryLabel", true, false)
	var mute_btn = scene.find_child("MuteButton", true, false)
	var grids := []
	for g in GRIDS:
		var box = scene.find_child(g, true, false)
		var rows := []
		for row in box.get_children():
			rows.append(row.get_child_count())
		grids.append(rows)
	var win_slots := 0
	for idx in range(1, 11):
		var c = scene.find_child("VictoryPlayerContainer" + str(idx), true, false)
		if c != null and c.visible:
			win_slots += 1
	var bus := AudioServer.get_bus_index("Master")
	var master_muted := AudioServer.is_bus_mute(bus)
	var cfg_text := ""
	if FileAccess.file_exists("user://player.config"):
		cfg_text = FileAccess.get_file_as_string("user://player.config")
	var rec := {
		"visible": visible_screens(),
		"team1_rows": team_player_rows(team1),
		"team2_rows": team_player_rows(team2),
		"replay_rows": non_queued_children(replays),
		"plane_lines": count_class(plane, "Line2D"),
		"entity_sprites": count_class(entity_drawer, "Sprite2D"),
		"entity_labels": count_class(entity_drawer, "RichTextLabel"),
		"chat_play_disabled": chat_play.disabled,
		"chat_text": chat_box.get_parsed_text(),
		"disc_label": disc_label.text,
		"team_victory": team_win.text,
		"self_victory": self_win.text,
		"victory_slots": win_slots,
		"master_muted": master_muted,
		"mute_icon_valid": mute_btn.icon != null,
		"player_grids": grids,
		"player_config": cfg_text,
		"perm_delta": perm_count() - perm_before,
	}
	emit_record(tag, rec)

func active_generators(container: Node) -> Array:
	var ids := []
	for player in container.find_children("*", "AudioStreamPlayer", true, false):
		if player.playing and player.stream is AudioStreamGenerator:
			var pb = player.get_stream_playback()
			if pb != null:
				ids.append(pb.get_instance_id())
	return ids

func start():
	break_mode = OS.get_environment("GW2_LIFECYCLE_BREAK")
	var side := OS.get_environment("GW2_LIFECYCLE_SIDE")
	var silent_addr := OS.get_environment("GW2_SILENT_ADDR")
	var dead_addr := OS.get_environment("GW2_DEAD_ADDR")
	var endgame_addr := OS.get_environment("GW2_ENDGAME_ADDR")
	var original := FileAccess.file_exists("res://Graphwar.gdextension")
	if original != (side == "original"):
		fail_now(4, "Side mismatch: original=" + str(original) + " side=" + side)
		return
	if mini(root.size.x, root.size.y) < 100:
		root.size = Vector2i(1920, 1160)

	# Write deterministic initial player.config so both sides start identically.
	var f = FileAccess.open("user://player.config", FileAccess.WRITE)
	f.store_string("name: tester\nskin: blue\nface: regular_eyes\nhat: no_hat\nmuted: false\n")
	f.close()

	perm_before = perm_count()
	scene = load("res://main.tscn" if original else "res://scenes/main.tscn").instantiate()
	scene.get_node("Ad_holder").set_script(FakeAdHolder)
	root.add_child(scene)
	screens_ctrl = scene.find_child("ScreensControl", true, false)
	plane = scene.find_child("GraphwarPlane", true, false)
	entity_drawer = plane.find_children("*", "EntityDrawer", true, false)[0]
	await wait_frames(4)
	snapshot("00_boot_main_menu")

	var main_menu := screens_ctrl.get_node("MainMenu")
	var campaign := screens_ctrl.get_node("Campaign")
	var join_level := screens_ctrl.get_node("JoinLevelPopUp")
	var play_screen := screens_ctrl.get_node("PlayScreen")
	var confirm_exit := screens_ctrl.get_node("ConfirmPlayExitPopUp")
	var lan_lobby := screens_ctrl.get_node("LanLobby")
	var game_setup := screens_ctrl.get_node("GameSetup")
	var add_bot := screens_ctrl.get_node("AddBotPopUp")
	var chat_popup := screens_ctrl.get_node("ChatPopUp")
	var join_ip := screens_ctrl.get_node("JoinIpPopUp")
	var connecting := screens_ctrl.get_node("ConnectingPopUp")
	var disconnected := screens_ctrl.get_node("DisconnectedPopUp")
	var endgame := screens_ctrl.get_node("EndGamePopUp")
	var replay_lobby := screens_ctrl.get_node("ReplayLobby")
	var player_screen := screens_ctrl.get_node("PlayerScreen")

	if break_mode == "break_button":
		find_action(campaign, "exit_campaign").input_text = "broken_cmd"

	# === LOOP 1: ReplayLobby -> Play -> Unpause -> Exit -> Re-entry -> Checkpoints -> Exit ===
	# Run before Campaign/EndGame so user://replays contains only the deterministic frozen 1783413739.
	var replays_box = replay_lobby.find_child("ReplaysContainer", true, false)
	await press_action(main_menu, "replay")
	await wait_until(func(): return non_queued_children(replays_box) == 1, 120, "replay list populated 1")
	await wait_frames(3)
	snapshot("01_replay_lobby_1")
	var play_rep_1 = find_action(replays_box, "play_replay")
	await press_node_button(play_rep_1)
	await wait_until(func(): return play_screen.is_visible_in_tree() and count_class(entity_drawer, "Sprite2D") >= 4, 120, "replay play 1")
	await wait_frames(3)
	snapshot("02_replay_play_1_paused")
	# Unpause briefly so audio/clock tick, then exit while playing!
	await press_action(play_screen, "play_pause", 15)
	await press_action(play_screen, "ask_exit_play")
	await wait_frames(4)
	if break_mode == "leak_node":
		var leaked := Control.new()
		replays_box.add_child(leaked)
	snapshot("03_replay_lobby_reentry")
	# Second replay entry from the same ReplayLobby -> NextCheckpoint -> PrevCheckpoint -> Exit
	var play_rep_2 = find_action(replays_box, "play_replay")
	await press_node_button(play_rep_2)
	await wait_until(func(): return play_screen.is_visible_in_tree() and count_class(entity_drawer, "Sprite2D") >= 4, 120, "replay play 2")
	await press_action(play_screen, "⏭", 5)
	await press_action(play_screen, "⏮︎", 5)
	snapshot("04_replay_play_2_after_seek")
	await press_action(play_screen, "ask_exit_play")
	await wait_frames(4)
	snapshot("05_replay_lobby_after_exit_2")
	await press_action(replay_lobby, "exit_replay_lobby")
	await wait_frames(3)
	snapshot("06_main_menu_after_replay")

	# === LOOP 2: Campaign -> Level -> Play -> Mute -> ConfirmExit -> Cancel -> Exit -> Re-entry ===
	await press_action(main_menu, "campaign")
	snapshot("07_campaign_1")
	await press_action(campaign, "level_0")
	snapshot("08_join_level_popup_1")
	await press_action(join_level, "cancel_level")
	snapshot("09_campaign_after_cancel")
	await press_action(campaign, "level_0")
	await press_action(join_level, "start_level")
	await wait_until(func(): return play_screen.is_visible_in_tree() and count_class(entity_drawer, "Sprite2D") >= 2, 180, "campaign play entry 1")
	await wait_frames(4)
	snapshot("10_campaign_play_1")
	await press_action(play_screen, "toggle_mute")
	snapshot("11_campaign_muted")
	await press_action(play_screen, "toggle_mute")
	if break_mode == "stale_mute":
		AudioServer.set_bus_mute(AudioServer.get_bus_index("Master"), true)
	snapshot("12_campaign_unmuted")
	await press_action(play_screen, "ask_exit_play")
	snapshot("13_confirm_exit_popup")
	await press_action(confirm_exit, "cancel_exit_play")
	snapshot("14_confirm_exit_cancelled")
	await press_action(play_screen, "ask_exit_play")
	await press_action(confirm_exit, "exit_play")
	await wait_frames(4)
	snapshot("15_campaign_after_exit_1")
	# Second entry into level_0 -> Play -> Exit -> Campaign -> MainMenu
	await press_action(campaign, "level_0")
	await press_action(join_level, "start_level")
	await wait_until(func(): return play_screen.is_visible_in_tree() and count_class(entity_drawer, "Sprite2D") >= 2, 180, "campaign play entry 2")
	await wait_frames(4)
	snapshot("16_campaign_play_2")
	await press_action(play_screen, "ask_exit_play")
	await press_action(confirm_exit, "exit_play")
	await wait_frames(4)
	snapshot("17_campaign_after_exit_2")
	await press_action(campaign, "exit_campaign")
	snapshot("18_main_menu_after_campaign")

	# === LOOP 3: LanLobby -> CreateGame -> GameSetup -> AddBot -> Chat -> Exit -> Re-entry ===
	await press_action(main_menu, "multiplayer")
	snapshot("19_lan_lobby_1")
	var team1_box = game_setup.find_child("Team1Container", true, false)
	var team2_box = game_setup.find_child("Team2Container", true, false)
	await press_action(lan_lobby, "create_game")
	await wait_until(func(): return game_setup.is_visible_in_tree() and team_player_rows(team1_box) == 1, 180, "game_setup entry 1")
	await wait_frames(3)
	snapshot("20_game_setup_1")
	await press_action(game_setup, "add_bot")
	snapshot("21_add_bot_popup")
	await press_action(add_bot, "cancel_add_bot")
	snapshot("22_game_setup_after_cancel_bot")
	await press_action(game_setup, "add_bot")
	await press_action(add_bot, "add_bot_0")
	await wait_until(func(): return game_setup.is_visible_in_tree() and team_player_rows(team2_box) == 1, 180, "bot row added")
	await wait_frames(3)
	snapshot("23_game_setup_with_bot")
	var chat_btn_setup = game_setup.find_child("ChatButtonSetup", true, false)
	await press_node_button(chat_btn_setup)
	snapshot("24_chat_popup_open")
	var chat_edit = chat_popup.find_child("ChatLineEdit", true, false)
	chat_edit.text = "hello_reentry"
	chat_edit.emit_signal("text_submitted", "hello_reentry")
	await wait_until(func(): return "hello_reentry" in chat_popup.find_child("ChatBox", true, false).get_parsed_text(), 120, "chat message rendered")
	snapshot("25_chat_message_rendered")
	await press_node_button(chat_btn_setup)
	snapshot("26_chat_popup_closed")
	await press_action(game_setup, "exit_game_setup")
	await wait_frames(4)
	snapshot("27_lan_lobby_after_setup_1")
	# Second CreateGame re-entry: must NOT retain old bot row or chat text!
	await press_action(lan_lobby, "create_game")
	await wait_until(func(): return game_setup.is_visible_in_tree() and team_player_rows(team1_box) == 1 and team_player_rows(team2_box) == 0, 180, "game_setup entry 2 clean")
	await wait_frames(3)
	snapshot("28_game_setup_2_clean")
	await press_action(game_setup, "exit_game_setup")
	await wait_frames(4)
	snapshot("29_lan_lobby_after_setup_2")

	# === LOOP 4: JoinIp -> Cancel / ConnectingPopUp / DisconnectedPopUp / EndGamePopUp ===
	await press_action(lan_lobby, "join_ip")
	snapshot("30_join_ip_popup")
	await press_action(join_ip, "cancel_join_ip")
	snapshot("31_lan_lobby_after_join_cancel")
	# Silent listener -> ConnectingPopUp -> CancelConnecting
	await press_action(lan_lobby, "join_ip")
	var ip_edit = join_ip.find_child("JoinIpIpLineEdit", true, false)
	ip_edit.text = silent_addr
	await press_action(join_ip, "join_join_ip")
	await wait_until(func(): return connecting.is_visible_in_tree(), 120, "connecting popup")
	snapshot("32_connecting_popup")
	await press_action(connecting, "cancel_connecting")
	await wait_frames(4)
	snapshot("33_lan_lobby_after_cancel_connecting")
	# Dead port -> DisconnectedPopUp -> OkDisconnected
	await press_action(lan_lobby, "join_ip")
	ip_edit.text = dead_addr
	await press_action(join_ip, "join_join_ip")
	await wait_until(func(): return disconnected.is_visible_in_tree(), 180, "disconnected popup")
	await wait_frames(3)
	snapshot("34_disconnected_popup")
	await press_action(disconnected, "ok_disconnected")
	await wait_frames(4)
	snapshot("35_lan_lobby_after_disconnected")
	# Scripted endgame server -> PlayScreen -> EndGamePopUp -> ExitPlay -> LanLobby -> MainMenu
	await press_action(lan_lobby, "join_ip")
	ip_edit.text = endgame_addr
	await press_action(join_ip, "join_join_ip")
	await wait_until(func(): return endgame.is_visible_in_tree(), 240, "endgame popup")
	await wait_frames(4)
	snapshot("36_endgame_popup")
	await press_action(endgame, "exit_play")
	await wait_frames(4)
	snapshot("37_lan_lobby_after_endgame")
	await press_action(lan_lobby, "exit_lan_lobby")
	await wait_frames(3)
	snapshot("38_main_menu_after_lan")

	# === LOOP 5: PlayerScreen -> Edit Cosmetics -> MainMenu -> PlayerScreen Re-entry -> Exit ===
	await press_action(main_menu, "player_settings")
	snapshot("39_player_screen_1")
	await press_action(player_screen, "pink")
	await press_action(player_screen, "blue_eyes")
	await press_action(player_screen, "mohawk")
	snapshot("40_player_screen_edited")
	await press_action(player_screen, "exit_player_settings")
	snapshot("41_main_menu_after_player_1")
	await press_action(main_menu, "player_settings")
	snapshot("42_player_screen_reentry")
	await press_action(player_screen, "exit_player_settings")
	snapshot("43_main_menu_final")

	var saved_dir := DirAccess.open("user://replays")
	var replay_files_saved := saved_dir.get_files().size() if saved_dir != null else 0
	var seen_list := seen_screens.keys()
	seen_list.sort()
	emit_record("44_screen_coverage", {
		"count": seen_list.size(),
		"screens": seen_list,
		"auto_saved_replays_present": replay_files_saved >= 2,
	})

	# === TEARDOWN & OWNERSHIP CHECK (G03) ===
	track_subtree(scene)
	var playing_gens := active_generators(scene)
	var sounds: Array[String] = []
	for prefix in ["res://sounds/", "res://assets/sounds/"]:
		for sname in ["pop", "unpop", "squash", "spark", "explosion"]:
			var path = prefix + sname + ".mp3"
			if ResourceLoader.has_cached(path):
				sounds.append(path)
	var pre_free := live_node_counts()
	scene.queue_free()
	var deadline := Time.get_ticks_msec() + 2000
	while Time.get_ticks_msec() < deadline:
		await process_frame
		for i in range(sounds.size() - 1, -1, -1):
			if not ResourceLoader.has_cached(sounds[i]):
				sounds.remove_at(i)
		for i in range(playing_gens.size() - 1, -1, -1):
			if not is_instance_id_valid(playing_gens[i]):
				playing_gens.remove_at(i)
		var post = live_node_counts()
		if post[1] == 0 and post[2] == 0 and sounds.is_empty() and playing_gens.is_empty():
			break
	var final_counts := live_node_counts()
	emit_record("45_teardown", {
		"pre_free_total_ge_200": pre_free[0] >= 200,
		"alive_after_free": final_counts[1],
		"valid_ids_after_free": final_counts[2],
		"all_tracked_exited": final_counts[0] == final_counts[3],
		"leaked_sounds": sounds.size(),
		"leaked_generators": playing_gens.size(),
		"perm_delta_after_free": perm_count() - perm_before,
	})
	print("LIFECYCLE_DONE")
	quit(0)
'''


def require(ok: bool, detail: str) -> None:
    if not ok:
        raise ValueError(detail)


def resolve_reference_dir(repo_root: Path = REPO_ROOT) -> Path:
    local_ref = repo_root / ".reference"
    if local_ref.is_dir():
        return local_ref.resolve()
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        common = Path(proc.stdout.strip())
        if not common.is_absolute():
            common = (repo_root / common).resolve()
        cand = common.parent / ".reference"
        if cand.is_dir():
            return cand.resolve()
    return local_ref


def load_endgame_wire_frames() -> list[bytes]:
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
        # Strip inline comment outside the JSON payload via raw_decode.
        obj, end = json.JSONDecoder().raw_decode(s)
        require(isinstance(obj, dict), f"expected JSON object frame, got {type(obj)}")
        payload = s[:end].encode("utf-8")
        frames.append(struct.pack(">H", len(payload)) + payload)
    require(len(frames) == 70, f"expected 70 wire frames in frame_endgame_events.txt, got {len(frames)}")
    return frames


class LoopbackTestServers:
    """Self-contained loopback TCP servers for ConnectingPopUp, DisconnectedPopUp, and EndGamePopUp."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._sockets: list[socket.socket] = []
        self._threads: list[threading.Thread] = []
        self.silent_addr = ""
        self.dead_addr = ""
        self.endgame_addr = ""
        self._frames = load_endgame_wire_frames()

    def start(self) -> None:
        # 1. Silent listener: accept and hold open without sending anything.
        s_silent = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s_silent.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s_silent.bind(("127.0.0.1", 0))
        s_silent.listen(4)
        s_silent.settimeout(0.2)
        self.silent_addr = f"127.0.0.1:{s_silent.getsockname()[1]}"
        self._sockets.append(s_silent)
        t1 = threading.Thread(target=self._serve_silent, args=(s_silent,), daemon=True)
        t1.start()
        self._threads.append(t1)

        # 2. Closed port: bind ephemeral port and close immediately (guaranteed connection refused).
        s_dead = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s_dead.bind(("127.0.0.1", 0))
        dead_port = s_dead.getsockname()[1]
        s_dead.close()
        self.dead_addr = f"127.0.0.1:{dead_port}"

        # 3. Endgame server: accepts connection, streams all 70 real frames from frame_endgame_events.txt.
        s_end = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s_end.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s_end.bind(("127.0.0.1", 0))
        s_end.listen(4)
        s_end.settimeout(0.2)
        self.endgame_addr = f"127.0.0.1:{s_end.getsockname()[1]}"
        self._sockets.append(s_end)
        t2 = threading.Thread(target=self._serve_endgame, args=(s_end,), daemon=True)
        t2.start()
        self._threads.append(t2)

    def _serve_silent(self, srv: socket.socket) -> None:
        held: list[socket.socket] = []
        while not self._stop.is_set():
            try:
                conn, _ = srv.accept()
                held.append(conn)
            except socket.timeout:
                continue
            except OSError:
                break
        for c in held:
            try:
                c.close()
            except OSError:
                pass

    def _serve_endgame(self, srv: socket.socket) -> None:
        held: list[socket.socket] = []
        while not self._stop.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            held.append(conn)
            try:
                conn.settimeout(1.0)
                # Read initial client handshake packet (if sent) before streaming match frames.
                try:
                    _ = conn.recv(4096)
                except socket.timeout:
                    pass
                for frame in self._frames:
                    if self._stop.is_set():
                        break
                    conn.sendall(frame)
                    time.sleep(0.004)
            except OSError:
                pass
        for c in held:
            try:
                c.close()
            except OSError:
                pass

    def stop(self) -> None:
        self._stop.set()
        for s in self._sockets:
            try:
                s.close()
            except OSError:
                pass
        for t in self._threads:
            t.join(timeout=2.0)


def isolated_env(home: Path, side: str, servers: LoopbackTestServers, break_mode: str) -> dict[str, str]:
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
        GW2_LIFECYCLE_SIDE=side,
        GW2_SILENT_ADDR=servers.silent_addr,
        GW2_DEAD_ADDR=servers.dead_addr,
        GW2_ENDGAME_ADDR=servers.endgame_addr,
        GW2_LIFECYCLE_BREAK=break_mode,
    )
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("DISPLAY", None)
    return env


def seed_replay(home: Path, side: str, snapshot_dir: Path) -> None:
    src = snapshot_dir / OBSTACLE_REPLAY
    digest = sha256(src.read_bytes()).hexdigest()
    require(digest == OBSTACLE_SHA256, f"unexpected replay digest: {digest}")
    app_dir = "Graphwar" if side == "original" else "Graphwar II — Client Rebuild"
    dst = home / "DATA" / "godot" / "app_userdata" / app_dir / "replays"
    dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst / OBSTACLE_REPLAY)


def run_side(
    *,
    work: Path,
    program: list[str],
    side: str,
    servers: LoopbackTestServers,
    snapshot_dir: Path,
    break_mode: str = "",
) -> tuple[list[list], str]:
    home = work / f"{side}-home"
    env = isolated_env(home, side, servers, break_mode)
    seed_replay(home, side, snapshot_dir)
    cmd = [
        *program,
        "--headless",
        "--script",
        str(work / "lifecycle.gd"),
        "--max-fps",
        "60",
        "--",
        "--broker-address=127.0.0.1:9",
        "--logger-port=0",
        "--crash-report-address=127.0.0.1:9",
    ]
    proc = subprocess.run(
        cmd,
        cwd=home,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )
    lines = proc.stdout.splitlines()
    bad_lines = [
        ln
        for ln in lines
        if any(tok in ln for tok in ("ERROR:", "panicked at", "CrashHandlerException:", "LIFECYCLE_FAIL"))
    ]
    if proc.returncode != 0 or lines.count("LIFECYCLE_DONE") != 1 or bad_lines:
        raise ValueError(
            f"{side} failed (rc={proc.returncode}, done={lines.count('LIFECYCLE_DONE')}, "
            f"errors={bad_lines[:4]}):\n{proc.stdout[-2000:]}"
        )
    records = [json.loads(ln.removeprefix("LIFECYCLE ")) for ln in lines if ln.startswith("LIFECYCLE ")]
    require(len(records) > 0, f"{side} produced zero lifecycle records")
    return records, proc.stdout


def compare_traces(orig_records: list[list], ours_records: list[list]) -> dict:
    """Strictly compare every checkpoint, screen coverage, and teardown ownership record."""
    violations: list[str] = []
    if len(orig_records) != len(ours_records):
        violations.append(f"checkpoint count mismatch: orig={len(orig_records)} ours={len(ours_records)}")
    for idx, (o_row, m_row) in enumerate(zip(orig_records, ours_records)):
        o_tag, o_val = o_row[0], o_row[1]
        m_tag, m_val = m_row[0], m_row[1]
        if o_tag != m_tag:
            violations.append(f"step {idx}: tag mismatch {o_tag!r} != {m_tag!r}")
            continue
        if o_val != m_val:
            diffs = []
            if isinstance(o_val, dict) and isinstance(m_val, dict):
                for key in sorted(set(o_val) | set(m_val)):
                    if o_val.get(key) != m_val.get(key):
                        diffs.append(f"{key}: orig={o_val.get(key)!r} ours={m_val.get(key)!r}")
            else:
                diffs.append(f"orig={o_val!r} ours={m_val!r}")
            violations.append(f"step {o_tag}: " + "; ".join(diffs))

    # Enforce absolute invariants on BOTH traces (prevent symmetric mutual breakage!).
    for side_name, recs in (("original", orig_records), ("ours", ours_records)):
        by_tag = {row[0]: row[1] for row in recs}
        cov = by_tag.get("44_screen_coverage")
        if (
            not cov
            or cov.get("count") != 15
            or set(cov.get("screens", [])) != set(ALL_SCREENS)
            or cov.get("auto_saved_replays_present") is not True
        ):
            violations.append(f"{side_name}: incomplete 15-screen coverage or missing auto-saved replay: {cov}")
        td = by_tag.get("45_teardown")
        if not td:
            violations.append(f"{side_name}: missing teardown record")
        else:
            if not td.get("pre_free_total_ge_200"):
                violations.append(f"{side_name}: suspiciously low tracked node count before free")
            if td.get("alive_after_free") != 0 or td.get("valid_ids_after_free") != 0:
                violations.append(f"{side_name}: leaked Godot nodes after queue_free: {td}")
            if not td.get("all_tracked_exited"):
                violations.append(f"{side_name}: not all tracked nodes emitted tree_exited: {td}")
            if td.get("leaked_sounds") != 0 or td.get("leaked_generators") != 0:
                violations.append(f"{side_name}: leaked audio streams/generators after teardown: {td}")
            if td.get("perm_delta_after_free") != 0:
                violations.append(f"{side_name}: leaked MainLoop permission connection: {td}")
        # Verify re-entry cleanliness explicitly
        setup2 = by_tag.get("28_game_setup_2_clean")
        if not setup2 or setup2.get("team1_rows") != 1 or setup2.get("team2_rows") != 0 or setup2.get("chat_text") != "":
            violations.append(f"{side_name}: stale state on GameSetup re-entry: {setup2}")
        rep2 = by_tag.get("03_replay_lobby_reentry")
        if not rep2 or rep2.get("replay_rows") != 1:
            violations.append(f"{side_name}: stale/duplicate rows on ReplayLobby re-entry: {rep2}")
        muted = by_tag.get("11_campaign_muted")
        unmuted = by_tag.get("12_campaign_unmuted")
        if not muted or muted.get("master_muted") is not True or not unmuted or unmuted.get("master_muted") is not False:
            violations.append(f"{side_name}: audio mute toggle failed: muted={muted} unmuted={unmuted}")

    return {
        "checkpoints": len(orig_records),
        "screens_covered": orig_records[-2][1]["count"] if len(orig_records) >= 2 else 0,
        "teardown_original": orig_records[-1][1] if orig_records else None,
        "teardown_ours": ours_records[-1][1] if ours_records else None,
        "violations": violations,
        "ok": len(violations) == 0,
    }


def run_pair(
    *,
    client_dir: Path,
    reference_dir: Path,
    break_ours: str = "",
) -> dict:
    ifaces = {name for _, name in socket.if_nameindex()}
    require(ifaces == {"lo"}, f"loopback-only network namespace required, found {sorted(ifaces)}")

    game_dir = reference_dir / "game"
    godot_bin = reference_dir / "godot" / "Godot_v4.7.2-stable_linux.x86_64"
    snapshot_dir = reference_dir / "replays" / "gw2-replays-snapshot" / "replays"
    for req_file in ("project.godot", "libgw2_rebuild.so", ".godot/extension_list.cfg"):
        require((client_dir / req_file).is_file(), f"missing {client_dir / req_file}")

    servers = LoopbackTestServers()
    servers.start()
    try:
        with tempfile.TemporaryDirectory(prefix="gw2-g05-lifecycle-") as tmp:
            work = Path(tmp).resolve()
            engine = work / "Graphwar.x86_64"
            shutil.copy2(godot_bin, engine)
            for fname, expected_sha in ORIGINAL_FILES.items():
                dst = work / fname
                shutil.copy2(game_dir / fname, dst)
                actual_sha = sha256(dst.read_bytes()).hexdigest()
                require(actual_sha == expected_sha, f"original {fname} sha256 mismatch")
            client_copy = work / "client"
            shutil.copytree(client_dir, client_copy, symlinks=True)
            (work / "lifecycle.gd").write_text(HARNESS_GD, encoding="utf-8")

            orig_prog = [str(engine), "--main-pack", str(work / "Graphwar.pck")]
            ours_prog = [str(godot_bin), "--path", str(client_copy)]

            orig_recs, _ = run_side(
                work=work,
                program=orig_prog,
                side="original",
                servers=servers,
                snapshot_dir=snapshot_dir,
            )
            ours_recs, _ = run_side(
                work=work,
                program=ours_prog,
                side="ours",
                servers=servers,
                snapshot_dir=snapshot_dir,
                break_mode=break_ours,
            )
            report = compare_traces(orig_recs, ours_recs)
            report["client_so_sha256"] = sha256((client_copy / "libgw2_rebuild.so").read_bytes()).hexdigest()
            report["original_so_sha256"] = ORIGINAL_FILES["libgraphwarrust.so"]
            report["break_ours"] = break_ours or None
            return report
    finally:
        servers.stop()


def main(argv: list[str] | None = None) -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--client", type=Path, required=True, help="imported clean player client directory")
    cli.add_argument("--reference", type=Path, default=None, help="path to read-only .reference directory")
    cli.add_argument(
        "--break-ours",
        choices=("", "leak_node", "stale_mute", "break_button"),
        default="",
        help="deliberate negative control injected on rebuilt side only",
    )
    args = cli.parse_args(argv)
    try:
        ref_dir = args.reference.resolve() if args.reference else resolve_reference_dir()
        report = run_pair(client_dir=args.client.resolve(), reference_dir=ref_dir, break_ours=args.break_ours)
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
