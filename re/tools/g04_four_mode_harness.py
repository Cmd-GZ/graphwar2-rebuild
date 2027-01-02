#!/usr/bin/env python3
"""Headless Godot harness, loopback IPC/TCP clients, and solvers for `g04_four_mode_parity.py`.

Split out of `g04_four_mode_parity.py` to keep every committed tool cleanly under
the 100 KB Tier-1 file-size budget while remaining strictly `-O -B`-safe.
"""


from __future__ import annotations

import argparse
import ast
import base64
from dataclasses import dataclass
import gzip
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import queue
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import dual_end_pilot as pilot  # noqa: E402
from dual_end_physics_wire import (  # noqa: E402
    FrameStreamParser,
    LoopbackWireTap,
    SHOT_STEP,
    _point_hits_obstacle,
    encode_wire_frame,
    extract_room_wire_state,
    simulate_curve,
    solve_hitting_expression,
)
from dual_end_replay_truth import (  # noqa: E402
    resolve_reference_dir,
    stage_original_at,
    stage_rebuilt_at,
    verify_original_assets_at,
)

ALL_SUITES = ("campaign", "lan_tcp", "replay", "negative")

BIND_ERROR_LINE = (
    "src/graphwar_game_server.rs:175 - Server failed to bind: Address already in use (os error 98)"
)
LOCAL_ERROR_LINE = (
    "src/graphwar_backend.rs:142 - Server failed to start, cannot connect client."
)
REASON_INCOMPATIBLE_VERSION = "Incompatible version."
REASON_KICKED = "You have been kicked."
EXPECTED_AXIS_CYCLE = ("EveryFive", "OnlyMain", "NoAxis", "EveryUnit")
EXPECTED_FUNCTION_CYCLE = ("DiffEqFunction", "NormalFunction")
EXPECTED_TURN_CYCLE = ("SimultaneousTurns", "SequentialTurns")
EXPECTED_TIME_CYCLE = ("Timer2m", "Timer3m", "Timer5m", "TimerInf", "Timer30s", "Timer1m")

RECORDER_SUBSCRIPTIONS = frozenset({
    "PlayerInfo",
    "EntityRemoved",
    "SoldierInfo",
    "TargetInfo",
    "TeamInfo",
    "RemoveTeam",
    "PosInfo",
    "LifeInfo",
    "GameStateInfo",
    "FunctionFire",
    "FunctionInfo",
    "FunctionActive",
    "FunctionPoints",
    "ClearObstacles",
    "AddObstacle",
    "DestroyObstacle",
    "TurnInfo",
    "EffectInfo",
    "AxisModeInfo",
    "FunctionModeInfo",
    "TurnModeInfo",
    "TimeModeInfo",
    "EndOfTurnInfo",
    "GameNameInfo",
    "SkinGraphicsInfo",
    "FaceGraphicsInfo",
    "HatGraphicsInfo",
    "EntityEffectInfo",
    "TurnLimitInfo",
    "TurnCountInfo",
    "NameInfo",
    "ColorInfo",
})

GRID_W = 1000
GRID_H = 600
TARGET_RADIUS = 0.65


class G04ParityError(RuntimeError):
    """Raised when a live or offline G04 parity invariant fails."""


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise G04ParityError(msg)


def verify_loopback_only() -> None:
    ifaces = {name for _, name in socket.if_nameindex()}
    require(ifaces == {"lo"}, f"loopback-only network namespace required, found {sorted(ifaces)}")


def pick_free_port() -> int:
    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("::", 0))
        return int(s.getsockname()[1])


def app_userdata_dir(home: Path, side: str) -> Path:
    app_dir = "Graphwar" if side == "original" else "Graphwar II — Client Rebuild"
    return home / "DATA" / "godot" / "app_userdata" / app_dir


def build_isolated_env(home: Path, *, role: str, ctl_port: int, busy_port: int = 0) -> dict[str, str]:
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
        GW2_G04_ROLE=role,
        GW2_G04_CTL_PORT=str(ctl_port),
        GW2_G04_BUSY_PORT=str(busy_port),
    )
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("DISPLAY", None)
    return env


# ---------------------------------------------------------------------------
# Loopback Control Server & Direct TCP Protocol Client
# ---------------------------------------------------------------------------

class LoopbackControlServer:
    """Loopback JSONL IPC server coordinating headless Godot instances."""

    def __init__(self) -> None:
        self._listener: socket.socket | None = None
        self.port = 0
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._conns: dict[str, socket.socket] = {}
        self._queues: dict[str, queue.Queue[dict]] = {}
        self._ready = threading.Condition(self._lock)
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        sock.settimeout(0.1)
        self._listener = sock
        self.port = int(sock.getsockname()[1])
        t = threading.Thread(target=self._accept_loop, name="gw2-g04-ctl", daemon=True)
        self._threads.append(t)
        t.start()

    def _accept_loop(self) -> None:
        listener = self._listener
        if listener is None:
            return
        while not self._stop.is_set():
            try:
                conn, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            t = threading.Thread(target=self._reader, args=(conn,), daemon=True)
            self._threads.append(t)
            t.start()

    def _reader(self, conn: socket.socket) -> None:
        buf = bytearray()
        role: str | None = None
        try:
            while not self._stop.is_set():
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                while True:
                    nl = buf.find(b"\n")
                    if nl < 0:
                        break
                    line = bytes(buf[:nl]).decode("utf-8")
                    del buf[: nl + 1]
                    if not line.strip():
                        continue
                    msg = json.loads(line)
                    if role is None:
                        role = str(msg.get("role"))
                        with self._ready:
                            self._conns[role] = conn
                            self._queues[role] = queue.Queue()
                            self._queues[role].put(msg)
                            self._ready.notify_all()
                    else:
                        with self._lock:
                            q = self._queues.get(role)
                        if q is not None:
                            q.put(msg)
        except OSError:
            pass
        finally:
            if role is not None:
                with self._lock:
                    q = self._queues.get(role)
                if q is not None:
                    q.put({"event": "eof", "role": role})

    def wait_booted(self, role: str, *, timeout: float = 25.0) -> dict:
        deadline = time.monotonic() + timeout
        with self._ready:
            while role not in self._queues:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    raise TimeoutError(f"timed out waiting for Godot role={role!r} to boot")
                self._ready.wait(timeout=min(rem, 0.25))
            q = self._queues[role]
        msg = q.get(timeout=max(0.2, deadline - time.monotonic()))
        require(msg.get("event") == "booted", f"unexpected boot msg for {role}: {msg!r}")
        return msg

    def call(self, role: str, cmd: str, params: dict | None = None, *, timeout: float = 35.0) -> dict:
        with self._lock:
            conn = self._conns.get(role)
            q = self._queues.get(role)
        require(conn is not None and q is not None, f"control connection missing for {role}")
        payload = {"cmd": cmd}
        if params:
            payload.update(params)
        conn.sendall((json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8"))
        try:
            resp = q.get(timeout=timeout)
        except queue.Empty as exc:
            raise TimeoutError(f"timed out waiting for {role} reply to {cmd!r}") from exc
        if resp.get("event") == "eof":
            raise G04ParityError(f"Godot {role} disconnected before replying to {cmd!r}")
        if resp.get("ok") is not True:
            raise G04ParityError(f"Godot {role} command {cmd!r} failed: {resp!r}")
        return resp

    def stop(self) -> None:
        self._stop.set()
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
            self._listener = None
        with self._lock:
            conns = list(self._conns.values())
            self._conns.clear()
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                c.close()
            except OSError:
                pass
        for t in self._threads:
            t.join(timeout=1.5)

    def __enter__(self) -> LoopbackControlServer:
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.stop()
        return False


class DirectTcpClient:
    """Direct loopback TCP protocol client for exact wire-level handshake testing."""

    def __init__(self, host: str, port: int, *, timeout: float = 5.0) -> None:
        require(host in ("127.0.0.1", "::1"), f"DirectTcpClient must use loopback, got {host!r}")
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((host, int(port)))
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        self._sock = sock
        self._parser = FrameStreamParser()

    def send_event(self, variant: str, body: dict) -> None:
        self._sock.sendall(encode_wire_frame({variant: body}))

    def read_until_eof(self, *, timeout: float = 5.0) -> tuple[list[tuple[str, Any, dict]], bool]:
        frames: list[tuple[str, Any, dict]] = []
        eof = False
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rem = max(0.05, deadline - time.monotonic())
            self._sock.settimeout(min(rem, 0.3))
            try:
                chunk = self._sock.recv(65536)
            except socket.timeout:
                continue
            except ConnectionResetError:
                eof = True
                break
            if not chunk:
                eof = True
                break
            frames.extend(self._parser.feed(chunk))
        return frames, eof

    def read_until_variant(self, target_variant: str, *, timeout: float = 6.0) -> list[tuple[str, Any, dict]]:
        frames: list[tuple[str, Any, dict]] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rem = max(0.05, deadline - time.monotonic())
            self._sock.settimeout(min(rem, 0.25))
            try:
                chunk = self._sock.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                break
            batch = self._parser.feed(chunk)
            frames.extend(batch)
            if any(kind == target_variant for kind, _, _ in batch):
                return frames
        return frames

    def close(self) -> None:
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self._sock.close()
        except OSError:
            pass

    def __enter__(self) -> DirectTcpClient:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.close()
        return False


# ---------------------------------------------------------------------------
# Unified Unhooked GDScript Harness (runs identically on Original & Rebuilt)
# ---------------------------------------------------------------------------

G04_CLIENT_GD = r'''extends SceneTree

var role := ""
var ctl := StreamPeerTCP.new()
var ctl_buf := PackedByteArray()
var scene: Node
var play: Control
var setup: Control
var campaign: Control
var lobby: Control
var replay_lobby: Control
var popup: Control
var edit: LineEdit
var tracked_refs := {}
var exit_counts := {}

var watch_active := false
var watch_line_present := false
var watch_peak_line_count := 0
var watch_peak_pts := PackedVector2Array()
var watch_offset_during_shot = null

func _initialize() -> void:
	main_loop.call_deferred()

func send_json(obj: Dictionary) -> void:
	var raw := (JSON.stringify(obj) + "\n").to_utf8_buffer()
	ctl.put_data(raw)

func track_subtree(node: Node) -> void:
	if node == null:
		return
	var id := node.get_instance_id()
	if not tracked_refs.has(id):
		tracked_refs[id] = weakref(node)
		exit_counts[id] = 0
		node.tree_exited.connect(_on_exit.bind(id))
	for child in node.get_children():
		track_subtree(child)

func _on_exit(id: int) -> void:
	exit_counts[id] = int(exit_counts.get(id, 0)) + 1

func watch_sample_frame() -> void:
	if not watch_active or play == null:
		return
	var board = play.find_child("GraphwarPlane", true, false)
	if board == null:
		return
	var lines := board.find_children("*", "Line2D", true, false)
	if lines.size() > 0:
		watch_line_present = true
		if lines.size() > watch_peak_line_count:
			watch_peak_line_count = lines.size()
		for ln in lines:
			var l2 := ln as Line2D
			if l2 != null and l2.get_point_count() > watch_peak_pts.size():
				watch_peak_pts = l2.get_points()
		if watch_offset_during_shot == null:
			var off = play.find_child("OffsetLabel", true, false)
			if off != null:
				watch_offset_during_shot = off.text

func step_frame() -> void:
	await process_frame
	watch_sample_frame()

func wait_frames(n: int) -> void:
	for _i in range(n):
		await step_frame()

func wait_until(pred: Callable, timeout_ms: int) -> bool:
	var deadline := Time.get_ticks_msec() + timeout_ms
	while Time.get_ticks_msec() < deadline:
		if pred.call():
			return true
		await step_frame()
	return false

func find_button(cmd: String, root_node: Node = null) -> BaseButton:
	var base := root_node if root_node != null else scene
	for node in base.find_children("*", "GraphwarButton", true, false):
		if node.get("input_text") == cmd:
			return node
	return null

func press_cmd(cmd: String, root_node: Node = null) -> bool:
	var btn := find_button(cmd, root_node)
	if btn == null:
		return false
	btn.emit_signal("pressed")
	return true

func tex_basename(btn: Node):
	if btn == null:
		return null
	if btn.get("icon") != null:
		return btn.icon.resource_path.get_file().get_basename()
	return null

func read_next_cmd() -> Variant:
	while true:
		ctl.poll()
		if ctl.get_status() != StreamPeerTCP.STATUS_CONNECTED:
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

func rendered_entities() -> Array:
	var out: Array = []
	var seen := {}
	if play == null:
		return out
	var board = play.find_child("GraphwarPlane", true, false)
	if board == null:
		return out
	for spr in board.find_children("*", "Sprite2D", true, false):
		if not spr.visible:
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
		var tex_name := ""
		if spr.texture != null:
			tex_name = spr.texture.resource_path.get_file().get_basename()
		if not seen.has(key):
			seen[key] = true
			out.append({
				"board_x": bx,
				"board_y": by,
				"mirrored": s < 0.0,
				"is_target": tex_name.contains("target"),
				"tex": tex_name,
			})
		elif tex_name.contains("target"):
			for item in out:
				if ("%.2f,%.2f" % [item["board_x"], item["board_y"]]) == key:
					item["is_target"] = true
					item["tex"] = tex_name
	out.sort_custom(func(a, b):
		if abs(a["board_x"] - b["board_x"]) > 1e-4:
			return a["board_x"] < b["board_x"]
		return a["board_y"] < b["board_y"]
	)
	return out

func dump_obstacle_mask_gz_b64() -> String:
	var board = play.find_child("GraphwarPlane", true, false)
	if board == null:
		return ""
	for child in board.get_children():
		if child is Sprite2D and child.texture != null:
			var img: Image = child.texture.get_image()
			if img != null and img.get_width() == 1000 and img.get_height() == 600:
				var raw: PackedByteArray = img.get_data()
				var alpha := PackedByteArray()
				alpha.resize(600000)
				if raw.size() == 1200000:
					for i in range(600000):
						alpha[i] = 1 if raw[2 * i + 1] > 0 else 0
				else:
					img.convert(Image.FORMAT_LA8)
					var la8 := img.get_data()
					for i in range(600000):
						alpha[i] = 1 if la8[2 * i + 1] > 0 else 0
				return Marshalls.raw_to_base64(alpha.compress(FileAccess.COMPRESSION_GZIP))
	return ""

func dump_lines() -> Dictionary:
	var board = play.find_child("GraphwarPlane", true, false)
	var lines_out: Array = []
	var total_pts := 0
	if board != null:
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
	return {"line_count": lines_out.size(), "total_points": total_pts, "lines": lines_out}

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
			visible_slots.append({"slot": i, "cosmetics": items})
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
	var pp_btn = play.find_child("PlayPauseButton", true, false)
	var ents := rendered_entities()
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
		"entity_count": ents.size(),
		"entities": ents,
		"line_summary": dump_lines(),
	}

func dump_campaign_save_hex() -> Dictionary:
	if not FileAccess.file_exists("user://campaign.save"):
		return {"exists": false, "hex": "", "text": ""}
	var raw := FileAccess.get_file_as_bytes("user://campaign.save")
	return {"exists": true, "hex": raw.hex_encode(), "text": raw.get_string_from_utf8()}

func parse_mmss(text: String) -> int:
	var s := text.strip_edges()
	if s.length() != 5 or s[2] != ":":
		return -1
	var m_s := s.substr(0, 2)
	var sec_s := s.substr(3, 2)
	if not m_s.is_valid_int() or not sec_s.is_valid_int():
		return -1
	return int(m_s) * 60 + int(sec_s)

func active_generators(container: Node) -> Array:
	var ids := []
	for player in container.find_children("*", "AudioStreamPlayer", true, false):
		if player.playing and player.stream is AudioStreamGenerator:
			var pb = player.get_stream_playback()
			if pb != null:
				ids.append(pb.get_instance_id())
	return ids

func handle_cmd(msg: Dictionary) -> Dictionary:
	var cmd := String(msg.get("cmd", ""))

	if cmd == "campaign_open_level":
		var lvl := String(msg.get("level", "level_0"))
		if not campaign.is_visible_in_tree():
			if not press_cmd("campaign"):
				return {"ok": false, "error": "missing campaign button"}
			var ok_c := await wait_until(func(): return campaign.is_visible_in_tree(), 6000)
			if not ok_c:
				return {"ok": false, "error": "Campaign screen did not open"}
		await wait_frames(4)
		if not press_cmd(lvl, campaign):
			return {"ok": false, "error": "missing level button " + lvl}
		await wait_frames(6)
		if not press_cmd("start_level"):
			return {"ok": false, "error": "missing start_level button"}
		var ok_p := await wait_until(func():
			return play.is_visible_in_tree() and rendered_entities().size() >= 2
		, 12000)
		if not ok_p:
			return {"ok": false, "error": "timed out entering PlayScreen for " + lvl}
		await wait_frames(15)
		var mask_b64 := ""
		if bool(msg.get("want_mask", false)):
			var ok_m := await wait_until(func(): return dump_obstacle_mask_gz_b64() != "", 5000)
			if ok_m:
				mask_b64 = dump_obstacle_mask_gz_b64()
		return {
			"ok": true,
			"state": dump_play_state(),
			"mask_gz_b64": mask_b64,
			"save": dump_campaign_save_hex(),
		}

	elif cmd == "play_fire_and_wait":
		var expr := String(msg.get("expr", ""))
		var expect_end := bool(msg.get("expect_end", false))
		var wait_editable_again := bool(msg.get("wait_editable_again", true))
		var timeout_ms := int(msg.get("timeout_ms", 20000))
		var ok_ed := await wait_until(func(): return edit != null and edit.editable, 10000)
		if not ok_ed:
			return {"ok": false, "error": "FunctionInput not editable before fire"}
		edit.text = expr
		edit.emit_signal("text_changed", expr)
		await wait_frames(4)
		var offset_before = play.find_child("OffsetLabel", true, false).text
		watch_active = true
		watch_line_present = false
		watch_peak_line_count = 0
		watch_peak_pts = PackedVector2Array()
		watch_offset_during_shot = null
		edit.emit_signal("text_submitted", edit.text)
		if expect_end:
			var ok_pop := await wait_until(func(): return popup.is_visible_in_tree(), timeout_ms)
			await wait_frames(10)
			watch_active = false
			if not ok_pop:
				return {"ok": false, "error": "timed out waiting for EndGamePopUp", "state": dump_play_state()}
			return {
				"ok": true,
				"offset_before": offset_before,
				"watch_line_present": watch_line_present,
				"watch_peak_points": watch_peak_pts.size(),
				"state": dump_play_state(),
				"endgame": dump_endgame_popup(),
				"save": dump_campaign_save_hex(),
			}
		else:
			# Wait for edit.editable to become false (execution started) or popup, then back to true.
			await wait_until(func(): return (not edit.editable) or popup.is_visible_in_tree(), 6000)
			if wait_editable_again:
				var ok_next := await wait_until(func():
					return (edit.editable and not popup.is_visible_in_tree()) or popup.is_visible_in_tree()
				, timeout_ms)
				await wait_frames(10)
				watch_active = false
				if not ok_next:
					return {"ok": false, "error": "timed out waiting for next turn", "state": dump_play_state()}
			else:
				await wait_frames(12)
				watch_active = false
			return {
				"ok": true,
				"offset_before": offset_before,
				"watch_line_present": watch_line_present,
				"watch_peak_points": watch_peak_pts.size(),
				"state": dump_play_state(),
				"endgame": dump_endgame_popup(),
				"save": dump_campaign_save_hex(),
			}

	elif cmd == "play_wait_bot_turn":
		var timeout_ms := int(msg.get("timeout_ms", 45000))
		var view_lbl = play.find_child("ViewFunctionsLabel", true, false)
		# Toggle ViewFunctionMode from Recent (clears between turns) to All (retains full history).
		press_cmd("toggle_view_functions", play)
		await wait_frames(4)
		var human_fired := false
		var text_after_human := ""
		# If human goes first (edit.editable == true), fire a safe shot so the bot takes Turn 2.
		if edit != null and edit.editable:
			edit.text = "0"
			edit.emit_signal("text_changed", "0")
			await wait_frames(4)
			edit.emit_signal("text_submitted", "0")
			human_fired = true
			await wait_until(func(): return (not edit.editable) or popup.is_visible_in_tree(), 6000)
			# Wait until human's function appears in ViewFunctionsLabel history.
			await wait_until(func():
				var cur: String = view_lbl.get_parsed_text() if view_lbl != null else ""
				return cur.strip_edges() != "" or popup.is_visible_in_tree()
			, 12000)
			text_after_human = view_lbl.get_parsed_text() if view_lbl != null else ""
		# Wait for the bot turn to complete (either human becomes editable again with new history, or EndGamePopUp).
		var ok_bot := await wait_until(func():
			if popup.is_visible_in_tree():
				return true
			var cur: String = view_lbl.get_parsed_text() if view_lbl != null else ""
			return edit != null and edit.editable and cur != text_after_human and cur.strip_edges() != ""
		, timeout_ms)
		await wait_frames(8)
		var final_text: String = view_lbl.get_parsed_text() if view_lbl != null else ""
		if not ok_bot:
			return {"ok": false, "error": "bot turn did not complete", "view_text": final_text, "state": dump_play_state()}
		return {
			"ok": true,
			"human_fired": human_fired,
			"view_text_before_bot": text_after_human,
			"view_text_after_bot": final_text,
			"state": dump_play_state(),
		}

	elif cmd == "play_exit_to_campaign":
		var via_confirm := bool(msg.get("via_confirm", false))
		var confirm_seen := false
		if via_confirm:
			if not press_cmd("ask_exit_play", play):
				return {"ok": false, "error": "missing ask_exit_play"}
			var confirm_pop = scene.find_child("ConfirmPlayExitPopUp", true, false)
			confirm_seen = await wait_until(func(): return confirm_pop != null and confirm_pop.is_visible_in_tree(), 4000)
			if not confirm_seen:
				return {"ok": false, "error": "ConfirmPlayExitPopUp did not appear"}
		if not press_cmd("exit_play"):
			return {"ok": false, "error": "missing exit_play"}
		var ok_back := await wait_until(func(): return campaign.is_visible_in_tree() and not play.is_visible_in_tree(), 8000)
		await wait_frames(8)
		if not ok_back:
			return {"ok": false, "error": "did not return to Campaign after exit_play"}
		var next_lvl := String(msg.get("check_visible_level", ""))
		var next_vis = null
		if next_lvl != "":
			var b = campaign.find_child(next_lvl, true, false)
			next_vis = b.visible if b != null else null
		return {
			"ok": true,
			"confirm_seen": confirm_seen,
			"next_level_visible": next_vis,
			"save": dump_campaign_save_hex(),
		}

	elif cmd == "host_port_retry_step1":
		if not press_cmd("multiplayer"):
			return {"ok": false, "error": "missing multiplayer"}
		await wait_until(func(): return lobby.is_visible_in_tree(), 5000)
		await wait_frames(6)
		var before_lobby := lobby.is_visible_in_tree() and not setup.is_visible_in_tree()
		press_cmd("create_game")
		await wait_frames(24)
		var failed_stayed_lobby := lobby.is_visible_in_tree() and not setup.is_visible_in_tree()
		return {
			"ok": true,
			"before_lobby": before_lobby,
			"failed_stayed_lobby": failed_stayed_lobby,
		}

	elif cmd == "host_port_retry_step2":
		press_cmd("create_game")
		var ok_retry := await wait_until(func():
			var t1 = setup.find_child("Team1Container", true, false)
			return setup.is_visible_in_tree() and t1 != null and t1.find_child("RemoveSoldierButton", true, false) != null
		, 10000)
		await wait_frames(8)
		if not ok_retry:
			return {"ok": false, "error": "retry create_game did not enter GameSetup"}
		press_cmd("exit_game_setup")
		var ok_exit := await wait_until(func(): return lobby.is_visible_in_tree() and not setup.is_visible_in_tree(), 6000)
		await wait_frames(8)
		press_cmd("exit_lan_lobby")
		await wait_frames(8)
		return {
			"ok": true,
			"retry_entered_setup": ok_retry,
			"exited_cleanly": ok_exit,
		}

	elif cmd == "host_create_room":
		if not lobby.is_visible_in_tree():
			if not press_cmd("multiplayer"):
				return {"ok": false, "error": "missing multiplayer"}
			await wait_until(func(): return lobby.is_visible_in_tree(), 5000)
			await wait_frames(6)
		if not press_cmd("create_game"):
			return {"ok": false, "error": "missing create_game"}
		var ok_s := await wait_until(func():
			var t1 = setup.find_child("Team1Container", true, false)
			return setup.is_visible_in_tree() and t1 != null and t1.find_child("RemoveSoldierButton", true, false) != null
		, 10000)
		await wait_frames(6)
		if not ok_s:
			return {"ok": false, "error": "timed out entering GameSetup"}
		return {"ok": true}

	elif cmd == "peer_join_room":
		var addr := String(msg.get("addr", ""))
		if not lobby.is_visible_in_tree():
			if not press_cmd("multiplayer"):
				return {"ok": false, "error": "missing multiplayer"}
			await wait_until(func(): return lobby.is_visible_in_tree(), 5000)
			await wait_frames(6)
		if not press_cmd("join_ip"):
			return {"ok": false, "error": "missing join_ip"}
		await wait_frames(6)
		var ip_edit = scene.find_child("JoinIpIpLineEdit", true, false)
		if ip_edit == null:
			return {"ok": false, "error": "missing JoinIpIpLineEdit"}
		ip_edit.text = addr
		if not press_cmd("join_join_ip"):
			return {"ok": false, "error": "missing join_join_ip"}
		var ok_j := await wait_until(func():
			var t2 = setup.find_child("Team2Container", true, false)
			return setup.is_visible_in_tree() and t2 != null and t2.find_child("RemoveSoldierButton", true, false) != null
		, 10000)
		await wait_frames(6)
		if not ok_j:
			return {"ok": false, "error": "peer timed out joining GameSetup"}
		return {"ok": true}

	elif cmd == "setup_wait_team2":
		var ok_t2 := await wait_until(func():
			var t2 = setup.find_child("Team2Container", true, false)
			return t2 != null and t2.find_child("RemovePlayerButton", true, false) != null
		, 8000)
		await wait_frames(4)
		return {"ok": ok_t2}

	elif cmd == "setup_kick_team2":
		var t2 = setup.find_child("Team2Container", true, false)
		var btn = t2.find_child("RemovePlayerButton", true, false) if t2 != null else null
		if btn == null:
			return {"ok": false, "error": "missing Team2 RemovePlayerButton"}
		btn.emit_signal("pressed")
		var ok_gone := await wait_until(func():
			return t2.find_child("RemovePlayerButton", true, false) == null
		, 6000)
		await wait_frames(6)
		return {"ok": ok_gone}

	elif cmd == "setup_toggle_lock":
		var btn = setup.find_child("LockButton", true, false)
		if btn == null:
			return {"ok": false, "error": "missing LockButton"}
		btn.emit_signal("pressed")
		await wait_frames(8)
		return {"ok": true, "lock_icon": tex_basename(btn)}

	elif cmd == "setup_press_named":
		var name_str := String(msg.get("name", ""))
		var count := int(msg.get("count", 1))
		var btn = setup.find_child(name_str, true, false)
		if btn == null:
			return {"ok": false, "error": "missing setup button " + name_str}
		var icons: Array = []
		for _i in range(count):
			btn.emit_signal("pressed")
			await wait_frames(6)
			icons.append(tex_basename(btn))
		return {"ok": true, "icons": icons}

	elif cmd == "setup_set_one_soldier_each":
		for cname in ["Team1Container", "Team2Container"]:
			var cont = setup.find_child(cname, true, false)
			var btn = cont.find_child("RemoveSoldierButton", true, false) if cont != null else null
			if btn == null:
				return {"ok": false, "error": "missing RemoveSoldierButton in " + cname}
			btn.emit_signal("pressed")
			await wait_frames(6)
		return {"ok": true}

	elif cmd == "setup_start_game":
		if not press_cmd("start_game", setup):
			return {"ok": false, "error": "missing start_game"}
		var ok_p := await wait_until(func(): return play.is_visible_in_tree(), 10000)
		await wait_frames(12)
		if not ok_p:
			return {"ok": false, "error": "did not enter PlayScreen after start_game"}
		return {"ok": true, "state": dump_play_state()}

	elif cmd == "wait_play_visible":
		var ok_p := await wait_until(func(): return play.is_visible_in_tree(), 10000)
		await wait_frames(12)
		if not ok_p:
			return {"ok": false, "error": "PlayScreen not visible"}
		return {"ok": true, "state": dump_play_state()}

	elif cmd == "play_submit_only":
		var expr := String(msg.get("expr", ""))
		var ok_ed := await wait_until(func(): return edit != null and edit.editable, 10000)
		if not ok_ed:
			return {"ok": false, "error": "FunctionInput not editable"}
		edit.text = expr
		edit.emit_signal("text_changed", expr)
		await wait_frames(4)
		edit.emit_signal("text_submitted", expr)
		await wait_frames(6)
		return {"ok": true}

	elif cmd == "wait_endgame":
		var timeout_ms := int(msg.get("timeout_ms", 20000))
		var ok_pop := await wait_until(func(): return popup.is_visible_in_tree(), timeout_ms)
		await wait_frames(10)
		if not ok_pop:
			return {"ok": false, "error": "timed out waiting for EndGamePopUp", "state": dump_play_state()}
		return {"ok": true, "state": dump_play_state(), "endgame": dump_endgame_popup()}

	elif cmd == "exit_room_clean":
		if play.is_visible_in_tree():
			press_cmd("exit_play")
			await wait_frames(12)
		if setup.is_visible_in_tree():
			press_cmd("exit_game_setup")
			await wait_frames(12)
		if lobby.is_visible_in_tree():
			press_cmd("exit_lan_lobby")
			await wait_frames(8)
		var main_menu = scene.find_child("MainMenu", true, false)
		return {"ok": true, "main_menu_visible": main_menu != null and main_menu.is_visible_in_tree()}

	elif cmd == "replay_full_parity":
		var num_checkpoints := int(msg.get("num_checkpoints", 2))
		var tail_ticks := int(msg.get("tail_ticks", 120))
		if not press_cmd("replay"):
			return {"ok": false, "error": "missing replay button"}
		var rows_box = scene.find_child("ReplaysContainer", true, false)
		var ok_rl := await wait_until(func():
			return replay_lobby.is_visible_in_tree() and rows_box != null and rows_box.get_child_count() >= 1
		, 8000)
		await wait_frames(10)
		if not ok_rl:
			return {"ok": false, "error": "ReplayLobby empty"}
		var row0 = rows_box.get_child(0)
		var rname = row0.find_child("ReplayName", true, false)
		var gname = row0.find_child("GameName", true, false)
		var mode_icons := {}
		for mname in ["AxisModeButton", "FunctionModeButton", "TurnModeButton", "TimeModeButton"]:
			var mb = row0.find_child(mname, true, false)
			mode_icons[mname] = {"icon": tex_basename(mb), "text": mb.text if mb else null}
		var lobby_meta := {
			"entry_count": rows_box.get_child_count(),
			"replay_name": rname.text if rname else null,
			"game_name": gname.text if gname else null,
			"mode_icons": mode_icons,
		}
		var play_btn = row0.find_child("PlayReplayButton", true, false)
		play_btn.emit_signal("pressed")
		var ok_play := await wait_until(func():
			var pp = play.find_child("PlayPauseButton", true, false)
			return play.is_visible_in_tree() and pp != null and pp.is_visible_in_tree() and rendered_entities().size() >= 1
		, 8000)
		if not ok_play:
			return {"ok": false, "error": "failed to enter PlayScreen from ReplayLobby"}
		await wait_frames(10)
		var checkpoints: Array = [dump_play_state()]
		for _step in range(maxi(0, num_checkpoints - 1)):
			if not press_cmd("⏭", play):
				return {"ok": false, "error": "missing next checkpoint button"}
			await wait_frames(12)
			checkpoints.append(dump_play_state())
		# Jump backward once ("⏮︎" with variation selector U+FE0E) then forward once ("⏭") to verify seek determinism.
		var after_prev = null
		var after_rejump = null
		if num_checkpoints >= 2:
			if not press_cmd("⏮︎", play):
				return {"ok": false, "error": "missing prev checkpoint button"}
			await wait_frames(12)
			after_prev = dump_play_state()
			if not press_cmd("⏭", play):
				return {"ok": false, "error": "missing next checkpoint button on re-jump"}
			await wait_frames(12)
			after_rejump = dump_play_state()
		# Unpause briefly at the final checkpoint so events stamped AT last.tick are drained
		# (inject_events stops at tick >= until_tick while paused; process() delivers tick <= last.tick).
		press_cmd("play_pause", play)
		await wait_frames(8)
		var after_final_drain := dump_play_state()
		press_cmd("play_pause", play)
		await wait_frames(4)
		# Exit back to ReplayLobby via ask_exit_play -> exit_play, relaunch, and test real-time playback + pause freeze.
		press_cmd("ask_exit_play", play)
		await wait_frames(6)
		press_cmd("exit_play")
		var ok_rl2 := await wait_until(func(): return replay_lobby.is_visible_in_tree(), 6000)
		await wait_frames(10)
		if not ok_rl2:
			return {"ok": false, "error": "failed to return to ReplayLobby"}
		var row0_b = rows_box.get_child(0)
		row0_b.find_child("PlayReplayButton", true, false).emit_signal("pressed")
		await wait_until(func(): return play.is_visible_in_tree() and rendered_entities().size() >= 1, 8000)
		await wait_frames(10)
		# Jump to penultimate checkpoint, then unpause -> pause freeze -> resume past final tick!
		if num_checkpoints >= 2:
			for _k in range(num_checkpoints - 2):
				press_cmd("⏭", play)
				await wait_frames(8)
		var pp_btn = play.find_child("PlayPauseButton", true, false)
		var icon_before_unpause = tex_basename(pp_btn)
		press_cmd("play_pause", play)
		await wait_frames(4)
		var icon_playing = tex_basename(pp_btn)
		await wait_frames(12)
		press_cmd("play_pause", play)
		await wait_frames(4)
		var icon_paused = tex_basename(pp_btn)
		var snap_pause_a := dump_play_state()
		await wait_frames(30)
		var snap_pause_b := dump_play_state()
		var pause_frozen: bool = (snap_pause_a["timer_label"] == snap_pause_b["timer_label"]
			and snap_pause_a["line_summary"] == snap_pause_b["line_summary"]
			and snap_pause_a["entities"] == snap_pause_b["entities"])
		press_cmd("play_pause", play)
		# Advance real-time clock strictly past the final replay tick (+ 400ms margin)
		var wait_ms := maxi(600, int(tail_ticks * 1000 / 60) + 500)
		var rt_deadline := Time.get_ticks_msec() + wait_ms
		while Time.get_ticks_msec() < rt_deadline:
			await step_frame()
		var final_realtime := dump_play_state()
		press_cmd("ask_exit_play", play)
		await wait_frames(6)
		press_cmd("exit_play")
		await wait_until(func(): return replay_lobby.is_visible_in_tree(), 6000)
		await wait_frames(8)
		press_cmd("exit_replay_lobby")
		await wait_frames(8)
		return {
			"ok": true,
			"lobby_meta": lobby_meta,
			"checkpoint_count": checkpoints.size(),
			"checkpoints": checkpoints,
			"after_prev": after_prev,
			"after_rejump": after_rejump,
			"after_final_drain": after_final_drain,
			"pause_icons": [icon_before_unpause, icon_playing, icon_paused],
			"pause_frozen": pause_frozen,
			"final_realtime": final_realtime,
		}

	elif cmd == "quit_clean":
		track_subtree(scene)
		var playing := active_generators(scene)
		var sounds: Array[String] = []
		for p in ["res://sounds/", "res://assets/sounds/"]:
			for sname in ["pop", "unpop", "squash", "spark", "explosion"]:
				var fn: String = p + sname + ".mp3"
				if ResourceLoader.has_cached(fn):
					sounds.append(fn)
		var pre_total := tracked_refs.size()
		scene.queue_free()
		var deadline := Time.get_ticks_msec() + 1800
		while Time.get_ticks_msec() < deadline:
			await process_frame
			for i in range(sounds.size() - 1, -1, -1):
				if not ResourceLoader.has_cached(sounds[i]):
					sounds.remove_at(i)
			for i in range(playing.size() - 1, -1, -1):
				if not is_instance_id_valid(playing[i]):
					playing.remove_at(i)
			var alive_now := 0
			for id in tracked_refs:
				if tracked_refs[id].get_ref() != null:
					alive_now += 1
			if alive_now == 0 and sounds.is_empty() and playing.is_empty():
				break
		var alive := 0
		var valid_ids := 0
		for id in tracked_refs:
			if tracked_refs[id].get_ref() != null:
				alive += 1
			if is_instance_id_valid(id):
				valid_ids += 1
		return {
			"ok": true,
			"quit_after": true,
			"teardown": {
				"pre_total": pre_total,
				"alive_after_free": alive,
				"valid_ids_after_free": valid_ids,
				"leaked_sounds": sounds.size(),
				"leaked_generators": playing.size(),
			},
		}

	return {"ok": false, "error": "unknown cmd " + cmd}

func main_loop() -> void:
	role = OS.get_environment("GW2_G04_ROLE")
	var ctl_port := int(OS.get_environment("GW2_G04_CTL_PORT"))
	root.size = Vector2i(1920, 1160)
	root.content_scale_size = root.size
	var scene_path := "res://main.tscn" if FileAccess.file_exists("res://Graphwar.gdextension") else "res://scenes/main.tscn"
	scene = load(scene_path).instantiate()
	root.add_child(scene)
	current_scene = scene
	play = scene.find_child("PlayScreen", true, false)
	setup = scene.find_child("GameSetup", true, false)
	campaign = scene.find_child("Campaign", true, false)
	lobby = scene.find_child("LanLobby", true, false)
	replay_lobby = scene.find_child("ReplayLobby", true, false)
	popup = scene.find_child("EndGamePopUp", true, false)
	edit = play.find_child("GraphwarFunctionInput", true, false) if play else null
	await wait_frames(8)

	if ctl.connect_to_host("127.0.0.1", ctl_port) != OK:
		push_error("G04 control connect failed")
		quit(2)
		return
	var ok_conn := await wait_until(func():
		ctl.poll()
		return ctl.get_status() == StreamPeerTCP.STATUS_CONNECTED
	, 8000)
	if not ok_conn:
		push_error("G04 control handshake timeout")
		quit(3)
		return

	send_json({
		"event": "booted",
		"role": role,
		"is_original_pack": FileAccess.file_exists("res://Graphwar.gdextension"),
	})

	while true:
		var msg = await read_next_cmd()
		if msg == null or typeof(msg) != TYPE_DICTIONARY:
			break
		var resp := await handle_cmd(msg)
		send_json(resp)
		if bool(resp.get("quit_after", false)):
			break
	quit(0)
'''


# ---------------------------------------------------------------------------
# Process Management Helpers
# ---------------------------------------------------------------------------

@dataclass
class GodotInstance:
    side: str
    role: str
    proc: subprocess.Popen
    home: Path
    log_path: Path
    log_file: Any

    def close_and_read_log(self, *, terminate: bool = False, timeout: float = 12.0) -> tuple[int, str]:
        if terminate and self.proc.poll() is None:
            self.proc.kill()
        try:
            rc = self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            rc = self.proc.wait(timeout=5.0)
        try:
            self.log_file.flush()
            self.log_file.close()
        except OSError:
            pass
        text = self.log_path.read_text(encoding="utf-8", errors="replace") if self.log_path.is_file() else ""
        return rc, text


def launch_godot(
    *,
    program: list[str],
    script_path: Path,
    home: Path,
    side: str,
    role: str,
    ctl_port: int,
    server_port: int | None = None,
    seed_save: bytes | None = None,
    seed_replay_bytes: tuple[str, bytes] | None = None,
    use_xvfb: bool = False,
) -> GodotInstance:
    env = build_isolated_env(home, role=role, ctl_port=ctl_port)
    userdata = app_userdata_dir(home, side)
    userdata.mkdir(parents=True, exist_ok=True)
    if seed_save is not None:
        (userdata / "campaign.save").write_bytes(seed_save)
    if seed_replay_bytes is not None:
        rdir = userdata / "replays"
        rdir.mkdir(parents=True, exist_ok=True)
        (rdir / seed_replay_bytes[0]).write_bytes(seed_replay_bytes[1])
    if use_xvfb:
        env["LIBGL_ALWAYS_SOFTWARE"] = "1"
        cmd = [
            "xvfb-run",
            "-a",
            "-s",
            "-screen 0 1920x1160x24 -nolisten tcp",
            *program,
            "--rendering-driver",
            "opengl3",
            "--audio-driver",
            "Dummy",
            "--disable-crash-handler",
            "--script",
            str(script_path),
            "--max-fps",
            "60",
            "--",
            "--broker-address=127.0.0.1:9",
            "--logger-port=0",
            "--crash-report-address=127.0.0.1:9",
        ]
    else:
        cmd = [
            *program,
            "--headless",
            "--disable-crash-handler",
            "--script",
            str(script_path),
            "--max-fps",
            "60",
            "--",
            "--broker-address=127.0.0.1:9",
            "--logger-port=0",
            "--crash-report-address=127.0.0.1:9",
        ]
    if server_port is not None:
        cmd.append(f"--server-port={int(server_port)}")
    log_path = home / f"{role}.log"
    log_file = log_path.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        cwd=home,
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    return GodotInstance(side=side, role=role, proc=proc, home=home, log_path=log_path, log_file=log_file)


def list_auto_saved_replays(home: Path, side: str) -> list[Path]:
    rdir = app_userdata_dir(home, side) / "replays"
    if not rdir.is_dir():
        return []
    return sorted(p for p in rdir.iterdir() if p.is_file())


# ---------------------------------------------------------------------------
# Deterministic Geometry & Trajectory Solvers (Obstacle Mask + Crater Pass)
# ---------------------------------------------------------------------------

def decode_mask_gz_b64(b64: str) -> bytes:
    require(bool(b64), "empty obstacle mask payload")
    raw = gzip.decompress(base64.b64decode(b64))
    require(len(raw) == GRID_W * GRID_H, f"unexpected obstacle mask size: {len(raw)}")
    return raw


def mask_is_solid(mask: bytes, wx: float, wy: float, pad_px: int = 0) -> bool:
    px = int(wx * 1000.0 / 50.0 + 500.0)
    py = int(wy * 1000.0 / 50.0 + 300.0)
    if px < 0 or px >= GRID_W or py < 0 or py >= GRID_H:
        return True
    if pad_px <= 0:
        return mask[py * GRID_W + px] != 0
    for dy in range(-pad_px, pad_px + 1):
        ry = py + dy
        if ry < 0 or ry >= GRID_H:
            continue
        row_off = ry * GRID_W
        for dx in range(-pad_px, pad_px + 1):
            rx = px + dx
            if 0 <= rx < GRID_W and mask[row_off + rx] != 0:
                return True
    return False


def simulate_normal_on_mask(
    fn,
    *,
    x0: float,
    y0: float,
    mask: bytes,
    targets: list[tuple[float, float]],
    step: float = 0.02,
    pad_px: int = 2,
) -> dict:
    """Trace NormalFunction y = y0 + fn(x) - fn(x0) against exact 1000x600 obstacle mask."""
    y_off = round(y0 - fn(x0), 3)
    if not math.isfinite(y_off):
        return {"hit_targets": [], "min_dists": [99.0 for _ in targets], "hit_obstacle": True, "points": 0}
    x = x0
    y = y0
    hit_targets: set[int] = set()
    min_dists = [math.hypot(x0 - tx, y0 - ty) for tx, ty in targets]
    hit_obs = False
    max_steps = int(200.0 / step)
    pts = 1
    for _ in range(max_steps):
        lo = x
        hi = x + step
        found = False
        mid = x
        ny = y
        for _b in range(40):
            mid = 0.5 * (lo + hi)
            ny = fn(mid) + y_off
            if not math.isfinite(ny):
                hi = mid
                continue
            chord = math.hypot(mid - x, ny - y)
            if abs(chord - step) < 0.002:
                found = True
                break
            if chord > step:
                hi = mid
            else:
                lo = mid
        if not found or abs(mid) > 25.0 or abs(ny) > 15.0:
            break
        pts += 1
        if mask_is_solid(mask, mid, ny, pad_px=pad_px):
            hit_obs = True
            break
        for idx, (tx, ty) in enumerate(targets):
            d = math.hypot(mid - tx, ny - ty)
            if d < min_dists[idx]:
                min_dists[idx] = d
            if d < TARGET_RADIUS * 0.85:
                hit_targets.add(idx)
        x, y = mid, ny
    return {
        "hit_targets": sorted(hit_targets),
        "min_dists": min_dists,
        "hit_obstacle": hit_obs,
        "points": pts,
    }


def _fmt_num(val: float, decimals: int = 5) -> str:
    s = f"{val:.{decimals}f}"
    if s in ("-0.00000", "-0.0000", "-0.000"):
        s = s[1:]
    return s


def solve_level6_partial_hit(
    soldier: tuple[float, float],
    targets: list[tuple[float, float]],
    mask: bytes,
) -> str:
    """Solve a NormalFunction expression hitting EXACTLY ONE of the two targets on level_6."""
    sx, sy = soldier
    for target_idx in (0, 1):
        tx, ty = targets[target_idx]
        other_idx = 1 - target_idx
        dx = tx - sx
        if abs(dx) < 0.5:
            continue
        base_m = (ty - sy) / dx
        for amp in (0.0, 2.0, -2.0, 4.0, -4.0, 6.0, -6.0, 8.0, -8.0, 10.0, -10.0, 12.0, -12.0):
            for k_mul in (1.0, 2.0):
                k = k_mul * math.pi / dx
                expr_m = _fmt_num(base_m, 6)
                if abs(amp) < 1e-6:
                    expr = f"{expr_m}*x"
                    fn = lambda x, m=float(expr_m): m * x
                else:
                    a_s = _fmt_num(amp, 3)
                    k_s = _fmt_num(k, 5)
                    sx_s = _fmt_num(-sx, 4) if sx < 0 else _fmt_num(sx, 4)
                    shift = f"x+{sx_s}" if sx < 0 else f"x-{sx_s}"
                    sign = "+" if amp >= 0 else ""
                    expr = f"{expr_m}*x{sign}{a_s}*sin({k_s}*({shift}))"
                    fn = lambda x, m=float(expr_m), a=float(a_s), kk=float(k_s), x0=sx: m * x + a * math.sin(kk * (x - x0))
                res = simulate_normal_on_mask(fn, x0=sx, y0=sy, mask=mask, targets=targets, step=0.05, pad_px=2)
                if res["hit_targets"] == [target_idx] and res["min_dists"][other_idx] > 1.5:
                    exact = simulate_normal_on_mask(fn, x0=sx, y0=sy, mask=mask, targets=targets, step=0.02, pad_px=0)
                    if exact["hit_targets"] == [target_idx] and exact["min_dists"][other_idx] > 1.2:
                        return expr
    raise G04ParityError(f"failed to solve level_6 partial hit for soldier={soldier}, targets={targets}")


def solve_level6_dual_hit(
    soldier: tuple[float, float],
    targets: list[tuple[float, float]],
    mask: bytes,
) -> str:
    """Solve a NormalFunction expression hitting BOTH targets in a single shot on level_6.

    Uses an overshoot-free linear + sigmoid basis solved exactly at `(sx, sy)`, `(x1, y1)`,
    and `(x2, y2)`, plus smooth obstacle-dodging bumps that stay within `|y| < 15`.
    """
    sx, sy = soldier
    ordered = sorted(targets, key=lambda p: p[0])
    (x1, y1), (x2, y2) = ordered[0], ordered[1]
    require(abs(x2 - x1) > 0.25 and abs(x1 - sx) > 0.25 and abs(x2 - sx) > 0.25,
            f"degenerate x-coordinates on level_6: soldier={soldier}, targets={targets}")

    xm = 0.5 * (x1 + x2)
    # Steepness k chosen so sigmoid transitions cleanly between x1 and x2 without vertical cliff.
    dx12 = max(0.5, x2 - x1)
    k = min(6.0, max(1.8, 7.0 / dx12))
    k_s = _fmt_num(k, 4)
    kk = float(k_s)
    xm_s = _fmt_num(-xm, 4) if xm < 0 else _fmt_num(xm, 4)
    xm_shift = f"x+{xm_s}" if xm < 0 else f"x-{xm_s}"

    def sig(x: float) -> float:
        arg = -kk * (x - xm)
        if arg > 60.0:
            return 0.0
        if arg < -60.0:
            return 1.0
        return 1.0 / (1.0 + math.exp(arg))

    # Solve exact 2x2 system for f(x) = m*x + c*sig(x) + bump(x) such that
    # f(x1) - f(sx) = y1 - sy and f(x2) - f(sx) = y2 - sy!
    dx1 = x1 - sx
    dx2 = x2 - sx
    ds1 = sig(x1) - sig(sx)
    ds2 = sig(x2) - sig(sx)
    det = dx1 * ds2 - dx2 * ds1
    require(abs(det) > 1e-8, f"singular sigmoid basis det={det}")

    # Localized bumps on [sx, x1] (for dodging obstacles before target 1) and [x1, x2] (between targets)
    m1 = 0.5 * (sx + x1)
    w1 = max(1.0, (x1 - sx) * 0.28)
    m2 = xm
    w2 = max(0.6, dx12 * 0.28)

    def try_candidate(a1: float, a2: float, freq_mult: float = 0.0) -> tuple[str, Any] | None:
        def bump(x: float) -> float:
            val = 0.0
            if abs(a1) > 1e-4:
                val += a1 * math.exp(-((x - m1) / w1) ** 2)
            if abs(a2) > 1e-4:
                val += a2 * math.exp(-((x - m2) / w2) ** 2)
            if abs(freq_mult) > 1e-4:
                val += freq_mult * math.sin(2.0 * math.pi * (x - sx) / dx1) * (1.0 - sig(x))
            return val

        r1 = (y1 - sy) - (bump(x1) - bump(sx))
        r2 = (y2 - sy) - (bump(x2) - bump(sx))
        m = (r1 * ds2 - r2 * ds1) / det
        c = (dx1 * r2 - dx2 * r1) / det
        m_s = _fmt_num(m, 6)
        c_s = _fmt_num(c, 5)
        mm, cc = float(m_s), float(c_s)

        parts = [f"{m_s}*x"]
        if abs(cc) > 1e-6:
            sign = "+" if cc >= 0 else ""
            parts.append(f"{sign}{c_s}/(1+exp(-{k_s}*({xm_shift})))")
        if abs(a1) > 1e-4:
            a1_s = _fmt_num(a1, 4)
            invw1_s = _fmt_num(1.0 / (w1 * w1), 5)
            m1_s = _fmt_num(-m1, 3) if m1 < 0 else _fmt_num(m1, 3)
            sh1 = f"x+{m1_s}" if m1 < 0 else f"x-{m1_s}"
            sign = "+" if float(a1_s) >= 0 else ""
            parts.append(f"{sign}{a1_s}*exp(-{invw1_s}*({sh1})^2)")
        if abs(a2) > 1e-4:
            a2_s = _fmt_num(a2, 4)
            invw2_s = _fmt_num(1.0 / (w2 * w2), 5)
            m2_s = _fmt_num(-m2, 3) if m2 < 0 else _fmt_num(m2, 3)
            sh2 = f"x+{m2_s}" if m2 < 0 else f"x-{m2_s}"
            sign = "+" if float(a2_s) >= 0 else ""
            parts.append(f"{sign}{a2_s}*exp(-{invw2_s}*({sh2})^2)")
        if abs(freq_mult) > 1e-4:
            fm_s = _fmt_num(freq_mult, 4)
            om_s = _fmt_num(2.0 * math.pi / dx1, 5)
            sx_s = _fmt_num(-sx, 3) if sx < 0 else _fmt_num(sx, 3)
            shx = f"x+{sx_s}" if sx < 0 else f"x-{sx_s}"
            sign = "+" if float(fm_s) >= 0 else ""
            parts.append(f"{sign}{fm_s}*sin({om_s}*({shx}))*(1-1/(1+exp(-{k_s}*({xm_shift}))))")

        expr = "".join(parts)
        invw1 = float(_fmt_num(1.0 / (w1 * w1), 5))
        invw2 = float(_fmt_num(1.0 / (w2 * w2), 5))
        a1f = float(_fmt_num(a1, 4)) if abs(a1) > 1e-4 else 0.0
        a2f = float(_fmt_num(a2, 4)) if abs(a2) > 1e-4 else 0.0
        fmf = float(_fmt_num(freq_mult, 4)) if abs(freq_mult) > 1e-4 else 0.0
        omf = float(_fmt_num(2.0 * math.pi / dx1, 5))

        def fn(x: float) -> float:
            s = sig(x)
            val = mm * x + cc * s
            if a1f != 0.0:
                val += a1f * math.exp(-invw1 * ((x - m1) ** 2))
            if a2f != 0.0:
                val += a2f * math.exp(-invw2 * ((x - m2) ** 2))
            if fmf != 0.0:
                val += fmf * math.sin(omf * (x - sx)) * (1.0 - s)
            return val

        return expr, fn

    # Phase 1: Pure linear+sigmoid, then single/dual Gaussian bumps across wide range.
    a1_grid = (0.0, 4.0, -4.0, 8.0, -8.0, 12.0, -12.0, 16.0, -16.0)
    a2_grid = (0.0, 3.0, -3.0, 6.0, -6.0)
    for a2 in a2_grid:
        for a1 in a1_grid:
            cand = try_candidate(a1, a2, 0.0)
            if cand is None:
                continue
            expr, fn = cand
            res = simulate_normal_on_mask(fn, x0=sx, y0=sy, mask=mask, targets=targets, step=0.06)
            if len(res["hit_targets"]) == 2:
                exact = simulate_normal_on_mask(fn, x0=sx, y0=sy, mask=mask, targets=targets, step=0.02)
                if len(exact["hit_targets"]) == 2:
                    return expr

    # Phase 2: S-curve wave on [sx, x1] or [x1, x2] combined with bumps for zig-zag obstacle corridors.
    for pad in (2, 1):
        for fm in (0.0, 5.0, -5.0, 9.0, -9.0, 13.0, -13.0):
            for a1 in (0.0, 5.0, -5.0, 10.0, -10.0):
                for a2 in (0.0, 4.0, -4.0, 8.0, -8.0, 12.0, -12.0):
                    cand = try_candidate(a1, a2, fm)
                    if cand is None:
                        continue
                    expr, fn = cand
                    res = simulate_normal_on_mask(fn, x0=sx, y0=sy, mask=mask, targets=targets, step=0.06, pad_px=pad)
                    if len(res["hit_targets"]) == 2:
                        exact = simulate_normal_on_mask(fn, x0=sx, y0=sy, mask=mask, targets=targets, step=0.02, pad_px=pad)
                        if len(exact["hit_targets"]) == 2:
                            return expr

    raise G04ParityError(f"failed to solve level_6 dual hit for soldier={soldier}, targets={targets}")


def _safe_compile_expr_fn(expr: str):
    """Compile a simple Graphwar II NormalFunction expression into a safe pure-Python callable f(x)."""
    tree = ast.parse(expr.replace("^", "**"), mode="eval")
    funcs = {"sin": math.sin, "cos": math.cos, "exp": math.exp, "sqrt": math.sqrt, "abs": abs}

    def _eval_node(node: ast.AST, x_val: float) -> float:
        if isinstance(node, ast.Expression):
            return _eval_node(node.body, x_val)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id == "x":
            return x_val
        if isinstance(node, ast.UnaryOp):
            v = _eval_node(node.operand, x_val)
            if isinstance(node.op, ast.UAdd):
                return +v
            if isinstance(node.op, ast.USub):
                return -v
        if isinstance(node, ast.BinOp):
            l = _eval_node(node.left, x_val)
            r = _eval_node(node.right, x_val)
            if isinstance(node.op, ast.Add):
                return l + r
            if isinstance(node.op, ast.Sub):
                return l - r
            if isinstance(node.op, ast.Mult):
                return l * r
            if isinstance(node.op, ast.Div):
                return l / r
            if isinstance(node.op, ast.Pow):
                return l ** r
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in funcs and len(node.args) == 1:
            return funcs[node.func.id](_eval_node(node.args[0], x_val))
        raise G04ParityError(f"unsupported expression AST node in {expr!r}: {ast.dump(node)}")

    # Validate AST upfront on a probe value
    _ = _eval_node(tree, 0.0)
    return lambda u: _eval_node(tree, u)


def solve_crater_drill_and_penetration(
    shooter: dict,
    target: dict,
    *,
    flip: bool,
    obstacles: list[dict],
) -> dict:
    """Find a single curve that carves a crater in Round A and passes THROUGH THAT CRATER to kill in Round B.

    Starts from an obstacle-clearing hitting curve (`solve_hitting_expression`) and adds a narrow
    localized Gaussian dip into the nearest obstacle rim so the EXACT SAME expression:
      - is BLOCKED by the obstacle when `craters=[]` (`hit_obstacle == True`, `hit_target == False`)
      - PASSES THROUGH the carved `r=0.5` crater and hits the target when `craters=[crater]`!
    """
    x0, y0 = float(shooter["pos_x"]), float(shooter["pos_y"])
    tx, ty, tr = float(target["pos_x"]), float(target["pos_y"]), float(target["radius"])
    u0 = -x0 if flip else x0
    ut = -tx if flip else tx
    require(ut > u0 + 1.0, f"shooter/target ordering invalid for crater test: u0={u0}, ut={ut}")

    hit_plan = solve_hitting_expression(shooter, target, flip=flip, obstacles=obstacles, craters=[])
    expr0 = hit_plan["expr"]
    base_fn = _safe_compile_expr_fn(expr0)
    y_off = y0 - base_fn(u0)

    cand: list[tuple[float, dict, float, float, float, float]] = []
    for obs in obstacles:
        ox, oy, rad = float(obs["pos_x"]), float(obs["pos_y"]), float(obs["radius"])
        uo = -ox if flip else ox
        if not (u0 + 1.0 < uo < ut - 1.0) or rad < 0.5:
            continue
        by = base_fn(uo) + y_off
        if not math.isfinite(by):
            continue
        pref_sign = 1.0 if by >= oy else -1.0
        for side_sign in (pref_sign, -pref_sign):
            rim_y = oy + side_sign * rad
            if abs(rim_y) <= 14.0:
                cand.append((abs(by - rim_y), obs, uo, by, side_sign, rim_y))
    cand.sort(key=lambda item: item[0])

    for _, obs, uo, by, side_sign, rim_y in cand[:14]:
        ox, oy, rad = float(obs["pos_x"]), float(obs["pos_y"]), float(obs["radius"])
        uo_s = _fmt_num(-uo, 4) if uo < 0 else _fmt_num(uo, 4)
        shift_s = f"x+{uo_s}" if uo < 0 else f"x-{uo_s}"
        for w in (0.45, 0.8, 1.4, 0.30):
            invw2 = float(f"{1.0 / (w * w):.4f}")
            g0 = math.exp(-invw2 * (u0 - uo) ** 2)
            gt = math.exp(-invw2 * (ut - uo) ** 2)
            eff = (1.0 - g0) - (gt - g0) * (uo - u0) / (ut - u0)
            if abs(eff) < 0.2:
                continue
            for dip in (0.18, 0.22, 0.14):
                delta = (rim_y - side_sign * dip) - by
                d_exact = delta / eff
                m_exact = -d_exact * (gt - g0) / (ut - u0)
                d_s = _fmt_num(d_exact, 5)
                m_s = _fmt_num(m_exact, 6)
                dd, mm = float(d_s), float(m_s)
                sign_d = "+" if dd >= 0 else ""
                parts = [expr0, f"{sign_d}{d_s}*exp(-{invw2:.4f}*({shift_s})^2)"]
                if abs(mm) > 1e-6:
                    sign_m = "+" if mm >= 0 else ""
                    parts.append(f"{sign_m}{m_s}*x")
                p_expr = "".join(parts)
                p_fn = lambda u, bf=base_fn, dd=dd, mm=mm, iw=invw2, u_o=uo: bf(u) + dd * math.exp(-iw * (u - u_o) ** 2) + mm * u

                # Require Round 1 to penetrate at least 0.08 units STRICTLY inside the analytical circle
                # (accounting for integer pixel truncation in GraphwarObstacleData::draw_circle)!
                sim1 = simulate_curve(
                    p_fn, x0=x0, y0=y0, flip=flip, obstacles=obstacles, craters=[],
                    target_xy=(tx, ty), target_radius=tr, step=0.03, obstacle_pad=-0.08,
                )
                if not sim1["hit_obstacle"] or sim1["hit_target"] or sim1["obstacle_point"] is None:
                    continue
                hx, hy = sim1["obstacle_point"]
                if math.hypot(hx - ox, hy - oy) > rad + 0.35:
                    continue
                cr = {"pos_x": hx, "pos_y": hy, "radius": 0.5}
                sim2 = simulate_curve(
                    p_fn, x0=x0, y0=y0, flip=flip, obstacles=obstacles, craters=[cr],
                    target_xy=(tx, ty), target_radius=tr * 0.85, step=0.03, obstacle_pad=0.03,
                )
                if not sim2["hit_target"] or sim2["hit_obstacle"]:
                    continue

                # Confirm BOTH Round A (strictly blocked inside rasterized circle) and Round B (penetrates crater & hits) at SHOT_STEP=0.01!
                ex1_strict = simulate_curve(
                    p_fn, x0=x0, y0=y0, flip=flip, obstacles=obstacles, craters=[],
                    target_xy=(tx, ty), target_radius=tr, step=SHOT_STEP, obstacle_pad=-0.08,
                )
                if not ex1_strict["hit_obstacle"] or ex1_strict["hit_target"]:
                    continue
                ex1 = simulate_curve(
                    p_fn, x0=x0, y0=y0, flip=flip, obstacles=obstacles, craters=[],
                    target_xy=(tx, ty), target_radius=tr, step=SHOT_STEP, obstacle_pad=0.0,
                )
                if not ex1["hit_obstacle"] or ex1["hit_target"] or ex1["obstacle_point"] is None:
                    continue
                ehx, ehy = ex1["obstacle_point"]
                ecr = {"pos_x": ehx, "pos_y": ehy, "radius": 0.5}
                ex2 = simulate_curve(
                    p_fn, x0=x0, y0=y0, flip=flip, obstacles=obstacles, craters=[ecr],
                    target_xy=(tx, ty), target_radius=tr * 0.85, step=SHOT_STEP, obstacle_pad=0.04,
                )
                if ex2["hit_target"] and not ex2["hit_obstacle"]:
                    return {
                        "drill_expr": p_expr,
                        "penetrate_expr": p_expr,
                        "expected_crater": ecr,
                        "obstacle": obs,
                        "sim_without_crater": ex1,
                        "sim_with_crater": ex2,
                    }
    raise G04ParityError("failed to find single-crater penetration curve on obstacle layout")


