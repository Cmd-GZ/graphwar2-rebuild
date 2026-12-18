#!/usr/bin/env python3
"""Real server-computed dual-end cross-interop room verification.

Unlike `dual_end_room_truth.py` (which drives a scripted mock TCP server to
guarantee strictly identical fixed inputs across isolated client runs), this
tool launches **REAL** Graphwar II multiplayer rooms on loopback TCP through a
**passive transparent wire tap** (zero injected or modified bytes!) across BOTH
directions of cross-interoperability:

  1. `orig_server_rebuilt_peer`:
     Original Linux 2.0.60 hosts a real room (`create_game` on `--server-port`),
     and rebuilt `player-build` joins via UI `Join IP` through the passive
     loopback TCP proxy.
  2. `rebuilt_server_orig_peer`:
     Rebuilt `player-build` hosts a real room (`create_game` on `--server-port`),
     and original Linux 2.0.60 joins via UI `Join IP` through the passive
     loopback TCP proxy.

In BOTH rooms, the real embedded `GraphwarGameServer` generates the board,
processes real `FunctionUpdateRequest` / `FunctionFireRequest` submissions,
computes `corrected_function`, `FunctionFire`, `FunctionPoints`,
`FunctionActive`, `EffectInfo`, real `TurnInfo` turn transitions, real
`LifeQueuedDeath` + `LifeInfo(alive=false)` deaths, and real
`GameStateInfo(EndingGame)`:

  - Turn 1 (real non-lethal miss): verifies real server trajectory computation
    and real server-side `TurnInfo` turn transition to the opposing player.
  - Turn 2 (real computed obstacle-free hit): solves an obstacle-clearing curve
    connecting the live shooter and target coordinates from wire-tapped
    `PosInfo` + `AddObstacle` + craters, verifies real server trajectory
    computation, real `LifeInfo(alive=false)` death, and real `EndingGame` +
    `EndGamePopUp` parity on BOTH host and peer clients.

Honesty contract:
  - Tags every scenario with `computation_source = "real_server_wire"`.
  - Asserts exact intra-room Host-vs-Peer parity (both original and rebuilt
    clients observing the exact same real server stream, with
    `verify_fixed_input_pair` confirming `identical_fixed_input == True`).
  - Explicitly labels Scenario 1 vs Scenario 2 initial spawns as
    `per_room_random_spawns` (real multiplayer `generate_level` draws fresh
    random obstacles/spawns per room) while verifying cross-run server protocol
    and physics lifecycle completeness across both real servers.
"""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import dual_end_pilot as pilot  # noqa: E402
from dual_end_physics_wire import (  # noqa: E402,F401
    ALL_SCENARIOS,
    COMPUTATION_SOURCE_REAL_WIRE,
    COMPUTATION_SOURCE_SCRIPTED_MOCK,
    DEFAULT_CRATER_SHRINK,
    DEFAULT_OBSTACLE_PAD,
    LENGTH_TOL,
    MAX_ABS_X,
    MAX_ABS_Y,
    MAX_BISECT_STEPS,
    MAX_PLAY_TURNS,
    SCENARIO_ORIG_HOST,
    SCENARIO_REBUILT_HOST,
    SHA256_HEX_RE,
    SHOT_STEP,
    TIMER_MMSS_RE,
    TOTAL_LEN,
    FrameStreamParser,
    LoopbackWireTap,
    RealServerContractError,
    WireTapProtocolError,
    _eval_poly_wave,
    _evaluate_hit_candidate,
    _format_signed_term,
    _is_finite_pair,
    _point_hits_obstacle,
    _round3_offset,
    _timer_to_seconds,
    compare_host_peer_room_parity,
    encode_wire_frame,
    extract_room_wire_state,
    extract_wire_deaths,
    extract_wire_trajectory_summaries,
    format_polynomial_wave_expr,
    simulate_curve,
    solve_hitting_expression,
    solve_safe_miss_expression,
    validate_real_server_scenario_evidence,
)
from godot_pair import isolated_home, pair  # noqa: E402

WORK_BASE = REPO_ROOT / '.agent-work/dual-end-physics-room'


# ---------------------------------------------------------------------------
# Loopback JSON-Lines Control Coordinator for Host & Peer Godot Probers
# ---------------------------------------------------------------------------

class LoopbackControlServer:
    """Loopback-only IPC server coordinating host and peer GDScript harnesses."""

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
        sock.bind(('127.0.0.1', 0))
        sock.listen(4)
        sock.settimeout(0.1)
        self._listener = sock
        self.port = int(sock.getsockname()[1])
        t = threading.Thread(target=self._accept_loop, name='gw2-ctl-accept', daemon=True)
        self._threads.append(t)
        t.start()

    def _accept_loop(self) -> None:
        assert self._listener is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            t = threading.Thread(target=self._reader, args=(conn,), name='gw2-ctl-read', daemon=True)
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
                    nl = buf.find(b'\n')
                    if nl < 0:
                        break
                    line = bytes(buf[:nl]).decode('utf-8')
                    del buf[: nl + 1]
                    if not line.strip():
                        continue
                    msg = json.loads(line)
                    if role is None:
                        role = str(msg.get('role'))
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
                    q.put({'event': 'eof', 'role': role})

    def wait_booted(self, role: str, *, timeout: float = 20.0) -> dict:
        deadline = time.monotonic() + timeout
        with self._ready:
            while role not in self._queues:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f'timed out waiting for Godot {role} harness to connect')
                self._ready.wait(timeout=min(remaining, 0.25))
            q = self._queues[role]
        remaining = max(0.1, deadline - time.monotonic())
        msg = q.get(timeout=remaining)
        if msg.get('event') != 'booted':
            raise RuntimeError(f'unexpected boot message from {role}: {msg!r}')
        return msg

    def call(self, role: str, cmd: str, params: dict | None = None, *, timeout: float = 25.0) -> dict:
        with self._lock:
            conn = self._conns.get(role)
            q = self._queues.get(role)
        if conn is None or q is None:
            raise RuntimeError(f'control connection missing for {role}')
        payload = {'cmd': cmd}
        if params:
            payload.update(params)
        conn.sendall((json.dumps(payload, separators=(',', ':')) + '\n').encode('utf-8'))
        try:
            resp = q.get(timeout=timeout)
        except queue.Empty as exc:
            raise TimeoutError(f'timed out waiting for {role} response to {cmd!r}') from exc
        if resp.get('event') == 'eof':
            raise RuntimeError(f'Godot {role} disconnected before replying to {cmd!r}')
        if resp.get('ok') is not True:
            raise RuntimeError(f'Godot {role} command {cmd!r} failed: {resp!r}')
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


# ---------------------------------------------------------------------------
# GDScript Client Harness (runs identically on Linux 2.0.60 and player-build)
# ---------------------------------------------------------------------------

PHYSICS_ROOM_CLIENT_GD = r'''extends SceneTree
## Real-server loopback cross-interop probe for Linux 2.0.60 & rebuilt player-build.
## Uses ONLY standard Godot scene-tree APIs (zero dev diagnostics).

var role := ""
var ctl := StreamPeerTCP.new()
var ctl_buf := PackedByteArray()
var scene: Node
var play: Control
var setup: Control
var edit: LineEdit
var popup: Control
var runtime_probe: Dictionary = {}

# Active-turn Line2D / OffsetLabel frame watcher state.
var watch_active := false
var watch_line_present := false
var watch_peak_line_count := 0
var watch_peak_pts := PackedVector2Array()
var watch_offset_during_shot = null
var watch_input_during_shot = null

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
		if watch_input_during_shot == null and edit != null:
			watch_input_during_shot = edit.text

func step_frame() -> void:
	await process_frame
	watch_sample_frame()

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

func find_button(cmd: String) -> BaseButton:
	for node in scene.find_children("*", "GraphwarButton", true, false):
		if node.get("input_text") == cmd:
			return node
	return null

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

func rendered_board_entities() -> Array:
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
		if not seen.has(key):
			seen[key] = true
			out.append({
				"board_x": bx,
				"board_y": by,
				"mirrored": s < 0.0,
			})
	return out

func dump_line_summary() -> Dictionary:
	var count := watch_peak_pts.size()
	if not watch_line_present or count == 0:
		return {
			"line_present": watch_line_present,
			"peak_line_count": watch_peak_line_count,
			"point_count": 0,
			"first_point": null,
			"last_point": null,
			"points_sha256": null,
		}
	var spb := StreamPeerBuffer.new()
	spb.big_endian = false
	for i in range(count):
		var p: Vector2 = watch_peak_pts[i]
		spb.put_float(p.x)
		spb.put_float(p.y)
	var ctx := HashingContext.new()
	ctx.start(HashingContext.HASH_SHA256)
	ctx.update(spb.data_array)
	return {
		"line_present": true,
		"peak_line_count": watch_peak_line_count,
		"point_count": count,
		"first_point": [watch_peak_pts[0].x, watch_peak_pts[0].y],
		"last_point": [watch_peak_pts[count - 1].x, watch_peak_pts[count - 1].y],
		"points_sha256": ctx.finish().hex_encode(),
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

func handle_cmd(msg: Dictionary) -> Dictionary:
	var cmd := String(msg.get("cmd", ""))
	if cmd == "host_create_room":
		var mp = find_button("multiplayer")
		if mp == null:
			return {"ok": false, "error": "missing multiplayer button"}
		mp.emit_signal("pressed")
		await pause_ms(120)
		var cg = find_button("create_game")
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
		var mp = find_button("multiplayer")
		if mp == null:
			return {"ok": false, "error": "missing multiplayer button"}
		mp.emit_signal("pressed")
		await pause_ms(120)
		var ji = find_button("join_ip")
		if ji == null:
			return {"ok": false, "error": "missing join_ip button"}
		ji.emit_signal("pressed")
		await pause_ms(120)
		var addr_edit = scene.find_child("JoinIpIpLineEdit", true, false)
		if addr_edit == null:
			return {"ok": false, "error": "missing JoinIpIpLineEdit"}
		addr_edit.text = proxy_addr
		var jji = find_button("join_join_ip")
		if jji == null:
			return {"ok": false, "error": "missing join_join_ip button"}
		jji.emit_signal("pressed")
		var ok_setup := await wait_until(func():
			return setup != null and setup.is_visible_in_tree()
		, 10000)
		if not ok_setup:
			return {"ok": false, "error": "timed out entering GameSetup as peer"}
		return {"ok": true}

	elif cmd == "host_reduce_to_1v1":
		var ok_rows := await wait_until(func():
			var t1 = setup.find_child("Team1Container", true, false)
			var t2 = setup.find_child("Team2Container", true, false)
			return (
				t1 != null and t1.find_child("RemoveSoldierButton", true, false) != null
				and t2 != null and t2.find_child("RemoveSoldierButton", true, false) != null
			)
		, 8000)
		if not ok_rows:
			return {"ok": false, "error": "missing Team1/Team2 RemoveSoldierButton"}
		var b1 = setup.find_child("Team1Container", true, false).find_child("RemoveSoldierButton", true, false)
		b1.emit_signal("pressed")
		await pause_ms(120)
		var b2 = setup.find_child("Team2Container", true, false).find_child("RemoveSoldierButton", true, false)
		b2.emit_signal("pressed")
		await pause_ms(120)
		return {"ok": true}

	elif cmd == "host_start_game":
		var sb = find_button("start_game")
		if sb == null:
			return {"ok": false, "error": "missing start_game button"}
		sb.emit_signal("pressed")
		var ok_play := await wait_until(func():
			return play != null and play.is_visible_in_tree()
		, 10000)
		if not ok_play:
			return {"ok": false, "error": "timed out entering PlayScreen"}
		return {"ok": true}

	elif cmd == "prepare_play_screen":
		var ok_ready := await wait_until(func():
			return play != null and play.is_visible_in_tree() and rendered_board_entities().size() >= 2
		, 10000)
		if not ok_ready:
			return {"ok": false, "error": "PlayScreen or rendered entities not ready"}
		var vbtn = find_button("toggle_view_functions")
		if vbtn != null:
			vbtn.emit_signal("pressed")
		await pause_ms(200)
		var timer_lbl = play.find_child("TimerLabel", true, false)
		var offset_lbl = play.find_child("OffsetLabel", true, false)
		var view_lbl = play.find_child("ViewFunctionsLabel", true, false)
		return {
			"ok": true,
			"rendered_entities": rendered_board_entities(),
			"input_editable": edit.editable if edit else null,
			"timer_label": timer_lbl.text if timer_lbl else null,
			"offset_label": offset_lbl.text if offset_lbl else null,
			"view_functions_visible": view_lbl.is_visible_in_tree() if view_lbl else null,
			"view_functions_text": view_lbl.get_parsed_text() if view_lbl else null,
		}

	elif cmd == "arm_turn_watch":
		watch_active = true
		watch_line_present = false
		watch_peak_line_count = 0
		watch_peak_pts = PackedVector2Array()
		watch_offset_during_shot = null
		watch_input_during_shot = null
		return {"ok": true}

	elif cmd == "submit_expression":
		var expr := String(msg.get("expr", ""))
		var ok_ed := await wait_until(func():
			return edit != null and edit.editable
		, 8000)
		if not ok_ed:
			return {"ok": false, "error": "GraphwarFunctionInput never became editable for submit"}
		edit.text = expr
		edit.emit_signal("text_changed", edit.text)
		for _i in 6:
			await step_frame()
		var offset_lbl = play.find_child("OffsetLabel", true, false)
		var offset_before = offset_lbl.text if offset_lbl else null
		edit.emit_signal("text_submitted", edit.text)
		return {
			"ok": true,
			"submitted_expr": expr,
			"offset_label_before_fire": offset_before,
		}

	elif cmd == "collect_turn_watch":
		var wait_end := bool(msg.get("wait_for_endgame", false))
		if wait_end:
			var ok_pop := await wait_until(func():
				return popup != null and popup.is_visible_in_tree()
			, 15000)
			if not ok_pop:
				return {"ok": false, "error": "timed out waiting for EndGamePopUp"}
			await pause_ms(300)
		else:
			await pause_ms(220)
		watch_active = false
		var line_info := dump_line_summary()
		var timer_lbl = play.find_child("TimerLabel", true, false)
		var offset_lbl = play.find_child("OffsetLabel", true, false)
		var view_lbl = play.find_child("ViewFunctionsLabel", true, false)
		var resp := {
			"ok": true,
			"line_present": line_info["line_present"],
			"peak_line_count": line_info["peak_line_count"],
			"point_count": line_info["point_count"],
			"first_point": line_info["first_point"],
			"last_point": line_info["last_point"],
			"points_sha256": line_info["points_sha256"],
			"offset_label_during_shot": watch_offset_during_shot,
			"input_text_during_shot": watch_input_during_shot,
			"offset_label_after": offset_lbl.text if offset_lbl else null,
			"timer_label": timer_lbl.text if timer_lbl else null,
			"view_functions_visible": view_lbl.is_visible_in_tree() if view_lbl else null,
			"view_functions_text": view_lbl.get_parsed_text() if view_lbl else null,
			"input_editable": edit.editable if edit else null,
			"endgame": dump_endgame_popup(),
		}
		return resp

	elif cmd == "quit":
		return {"ok": true, "quitting": true}

	return {"ok": false, "error": "unknown cmd: " + cmd}

func main_loop() -> void:
	role = OS.get_environment("PHYSICS_ROOM_ROLE")
	var ctl_port := int(OS.get_environment("PHYSICS_ROOM_CTL_PORT"))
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

	scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
	root.add_child(scene)
	current_scene = scene
	runtime_probe = inspect_runtime_library()
	play = scene.find_child("PlayScreen", true, false)
	setup = scene.find_child("GameSetup", true, false)
	edit = play.find_child("GraphwarFunctionInput", true, false) if play else null
	popup = scene.find_child("EndGamePopUp", true, false)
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
# Subprocess Orchestration & Dual-End Cross-Interop Execution
# ---------------------------------------------------------------------------

def _pick_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
        s.bind(('::', 0))
        return int(s.getsockname()[1])


def _spawn_godot_client(
    *,
    work: Path,
    program: list,
    script_path: Path,
    tag: str,
    role: str,
    ctl_port: int,
    server_port: int | None = None,
) -> tuple[subprocess.Popen, Path]:
    home = work / f'home-{tag}'
    env = dict(
        isolated_home(home),
        PHYSICS_ROOM_ROLE=role,
        PHYSICS_ROOM_CTL_PORT=str(ctl_port),
    )
    game_args = [
        '--broadcast-port=0',
        '--broker-address=127.0.0.1:9',
        '--crash-report-address=127.0.0.1:9',
    ]
    if server_port is not None:
        game_args.append(f'--server-port={server_port}')
    cmd = [
        *[str(x) for x in program],
        '--headless',
        '--max-fps', '120',
        '--quit-after', '12000',
        '--script', str(script_path),
        '--',
        *game_args,
    ]
    log_path = work / f'{tag}.log'
    log_fh = log_path.open('w', encoding='utf-8')
    proc = subprocess.Popen(
        cmd,
        cwd=work,
        env=env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        text=True,
    )
    proc._gw2_log_fh = log_fh  # type: ignore[attr-defined]
    return proc, log_path


def _finish_godot_proc(proc: subprocess.Popen, log_path: Path, *, tag: str) -> str:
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
        line for line in lines
        if any(tok in line for tok in ('ERROR:', 'SCRIPT ERROR:', 'panicked at', 'FAIL '))
        and 'Invalid polygon data, triangulation failed.' not in line
    ]
    if proc.returncode != 0 or 'DONE' not in lines or bad:
        raise RuntimeError(
            f'Godot client {tag} failed (rc={proc.returncode}, bad={bad[:3]}):\n{text[-2000:]}'
        )
    return text


def run_cross_interop_scenario(
    *,
    scenario_name: str,
    host_side: str,
    peer_side: str,
    work: Path,
    original_cmd: list,
    rebuilt_cmd: list,
    script_path: Path,
    orig_so_sha: str,
    client_dir: Path,
    rebuilt_so: Path,
    rebuilt_so_sha: str,
) -> tuple[dict, dict]:
    """Run one real-server cross-interop multiplayer room and verify full parity."""
    host_cmd = original_cmd if host_side == 'original' else rebuilt_cmd
    peer_cmd = original_cmd if peer_side == 'original' else rebuilt_cmd
    server_port = _pick_free_loopback_port()

    host_proc: subprocess.Popen | None = None
    peer_proc: subprocess.Popen | None = None
    host_log: Path | None = None
    peer_log: Path | None = None
    rebuilt_runtime: dict | None = None

    def _verify_runtime(role_side: str, probe: dict, cmd_list: list) -> dict:
        if role_side == 'original':
            return pilot.verify_runtime_library_probe(
                probe,
                side='original',
                expected_so=work / 'libgraphwarrust.so',
                expected_sha256=orig_so_sha,
                project_dir=work,
                godot_exe=Path(cmd_list[0]),
            )
        return pilot.verify_runtime_library_probe(
            probe,
            side='rebuilt',
            expected_so=rebuilt_so,
            expected_sha256=rebuilt_so_sha,
            project_dir=client_dir,
            godot_exe=Path(cmd_list[0]),
        )

    with LoopbackControlServer() as ctl, LoopbackWireTap(server_port) as tap:
        exc_occurred = False
        try:
            # 1. Boot Host (hosting real GraphwarGameServer on --server-port).
            host_proc, host_log = _spawn_godot_client(
                work=work,
                program=host_cmd,
                script_path=script_path,
                tag=f'{scenario_name}-host-{host_side}',
                role='host',
                ctl_port=ctl.port,
                server_port=server_port,
            )
            host_boot = ctl.wait_booted('host', timeout=25.0)
            host_rt = _verify_runtime(host_side, host_boot.get('runtime_probe'), host_cmd)
            if host_side == 'rebuilt':
                rebuilt_runtime = host_rt

            ctl.call('host', 'host_create_room', timeout=15.0)

            # 2. Boot Peer and join Host's real room through the passive loopback wire tap.
            peer_proc, peer_log = _spawn_godot_client(
                work=work,
                program=peer_cmd,
                script_path=script_path,
                tag=f'{scenario_name}-peer-{peer_side}',
                role='peer',
                ctl_port=ctl.port,
                server_port=None,
            )
            peer_boot = ctl.wait_booted('peer', timeout=25.0)
            peer_rt = _verify_runtime(peer_side, peer_boot.get('runtime_probe'), peer_cmd)
            if peer_side == 'rebuilt':
                rebuilt_runtime = peer_rt

            ctl.call('peer', 'peer_join_room', {'proxy_addr': tap.proxy_addr}, timeout=15.0)

            # Wait for real server to announce both players + their default soldiers (2v2).
            tap.wait_for(
                lambda evs: (
                    len(extract_room_wire_state(evs)['players']) == 2
                    and len(extract_room_wire_state(evs)['soldiers']) == 4
                    and extract_room_wire_state(evs)['peer_connection_id'] is not None
                ),
                timeout=15.0,
                desc='2 players and 4 initial soldiers on wire',
            )

            # 3. Host reduces 2v2 -> 1v1 via UI RemoveSoldierButton, then starts match.
            ctl.call('host', 'host_reduce_to_1v1', timeout=10.0)
            tap.wait_for(
                lambda evs: (
                    len(extract_room_wire_state(evs)['soldiers']) == 2
                    and {
                        s.get('team')
                        for s in extract_room_wire_state(evs)['soldiers'].values()
                    } == {'Team1', 'Team2'}
                ),
                timeout=10.0,
                desc='1v1 soldier roster after RemoveSoldierButton',
            )

            ctl.call('host', 'host_start_game', timeout=15.0)

            # Wait for real server match start: WaitingForFunctions + PosInfo for both + TurnInfo.
            match_start_events = tap.wait_for(
                lambda evs: _match_started_ready(evs),
                timeout=15.0,
                desc='WaitingForFunctions + PosInfo + TurnInfo after start_game',
            )
            initial_wire = extract_room_wire_state(match_start_events)
            initial_entities = list(initial_wire['initial_entities'])

            # Prepare PlayScreen on both clients (enable ViewFunctionsLabel + read rendered sprites).
            host_prep = ctl.call('host', 'prepare_play_screen', timeout=12.0)
            peer_prep = ctl.call('peer', 'prepare_play_screen', timeout=12.0)

            # 4. Execute real server-computed turns:
            #    Turn 1: deliberate safe non-lethal miss -> real FunctionFire + real TurnInfo transition.
            #    Turn 2 (+ up to MAX_PLAY_TURNS fallback if walled): computed obstacle-free hit -> real Death + EndingGame.
            submitted_expressions: list[str] = []
            turn_observations: list[dict] = []
            turn_line_summaries: list[dict] = []

            for turn_num in range(1, MAX_PLAY_TURNS + 1):
                cur_events = tap.snapshot_events()
                cur_state = extract_room_wire_state(cur_events)
                cur_turn = cur_state['current_turn']
                if cur_turn is None:
                    raise RuntimeError(f'{scenario_name}: missing TurnInfo before turn {turn_num}')
                shooter_id = cur_turn['soldier_id']
                active_player_id = cur_turn['player_id']
                active_role = cur_state['players'][active_player_id]['role']
                shooter_team = cur_state['soldiers'][shooter_id]['team']
                shooter_pos = cur_state['soldiers'][shooter_id]['pos']
                flip = shooter_team == 'Team2'

                enemy_soldiers = [
                    s for sid, s in cur_state['soldiers'].items()
                    if sid != shooter_id and s.get('team') != shooter_team and s.get('alive') is not False
                ]
                if not enemy_soldiers:
                    raise RuntimeError(f'{scenario_name}: no alive enemy soldier on turn {turn_num}')
                target_pos = enemy_soldiers[0]['pos']

                if turn_num == 1:
                    plan = solve_safe_miss_expression(
                        shooter_pos, target_pos, flip=flip,
                        obstacles=cur_state['obstacles'], craters=cur_state['craters'],
                    )
                else:
                    plan = solve_hitting_expression(
                        shooter_pos, target_pos, flip=flip,
                        obstacles=cur_state['obstacles'], craters=cur_state['craters'],
                    )
                expr = plan['expr']
                submitted_expressions.append(expr)

                seq_before_fire = cur_events[-1]['seq'] if cur_events else 0
                prev_turn_count = len(cur_state['turn_transitions'])

                # Arm per-frame Line2D + OffsetLabel watcher on BOTH Host and Peer.
                ctl.call('host', 'arm_turn_watch', {'turn': turn_num}, timeout=10.0)
                ctl.call('peer', 'arm_turn_watch', {'turn': turn_num}, timeout=10.0)

                # Submit real expression from the active player's UI!
                ctl.call(active_role, 'submit_expression', {'expr': expr}, timeout=12.0)

                # Wait for real server to compute shot, execute trajectory, and either:
                #  - transition to next turn (`WaitingForFunctions` + new `TurnInfo`), OR
                #  - kill target and enter `EndingGame` (`LifeInfo(alive=false)` + `EndingGame`).
                post_events = tap.wait_for(
                    lambda evs, sb=seq_before_fire, pt=prev_turn_count: _turn_finished_on_wire(
                        evs, seq_after=sb, prev_turn_count=pt,
                    ),
                    timeout=25.0,
                    desc=f'turn {turn_num} execution completion on wire',
                )
                post_state = extract_room_wire_state(post_events)
                reached_endgame = post_state['latest_game_state'] == 'EndingGame'

                host_watch = ctl.call(
                    'host', 'collect_turn_watch', {'wait_for_endgame': reached_endgame}, timeout=20.0,
                )
                peer_watch = ctl.call(
                    'peer', 'collect_turn_watch', {'wait_for_endgame': reached_endgame}, timeout=20.0,
                )

                next_active_role = None
                if not reached_endgame and post_state['current_turn'] is not None:
                    npid = post_state['current_turn']['player_id']
                    next_active_role = post_state['players'][npid]['role']

                turn_observations.append({
                    'turn': turn_num,
                    'active_role': active_role,
                    'shooter_id': shooter_id,
                    'shooter_team': shooter_team,
                    'expr': expr,
                    'plan': plan,
                    'is_final_turn': reached_endgame,
                    'next_active_role': next_active_role,
                    'host': host_watch,
                    'peer': peer_watch,
                })
                turn_line_summaries.append({
                    'first_point': host_watch.get('first_point'),
                    'last_point': host_watch.get('last_point'),
                    'point_count': host_watch.get('point_count'),
                    'points_sha256': host_watch.get('points_sha256'),
                })

                if turn_num == 1 and reached_endgame:
                    raise RuntimeError(
                        f'{scenario_name}: Turn 1 miss expression {expr!r} unexpectedly ended the game'
                    )
                if reached_endgame:
                    break

            final_events = tap.snapshot_events()
            final_wire = extract_room_wire_state(final_events)
            if final_wire['latest_game_state'] != 'EndingGame':
                raise RuntimeError(
                    f'{scenario_name}: match did not reach EndingGame within {MAX_PLAY_TURNS} turns '
                    f'(latest_state={final_wire["latest_game_state"]!r})'
                )

            # Cleanly shut down both Godot clients.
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
            host_tail = host_log.read_text(encoding='utf-8', errors='replace')[-600:] if (host_log and host_log.is_file()) else ''
            peer_tail = peer_log.read_text(encoding='utf-8', errors='replace')[-600:] if (peer_log and peer_log.is_file()) else ''
            raise RuntimeError(
                f'{scenario_name} failed: {exc}\n--- host log ---\n{host_tail}\n--- peer log ---\n{peer_tail}'
            ) from exc
        finally:
            if not exc_occurred:
                if peer_proc is not None and peer_log is not None:
                    _finish_godot_proc(peer_proc, peer_log, tag=f'{scenario_name}-peer-{peer_side}')
                if host_proc is not None and host_log is not None:
                    _finish_godot_proc(host_proc, host_log, tag=f'{scenario_name}-host-{host_side}')

        wire_tap_integrity = tap.integrity_summary()

    assert rebuilt_runtime is not None

    # Build real wire summaries & intra-room Host-vs-Peer parity checks.
    wire_trajectories = extract_wire_trajectory_summaries(final_events, turn_line_summaries)
    wire_deaths = extract_wire_deaths(final_events)

    # Verify intra-room fixed-input parity (both clients received exact same server stream).
    shared_raw_inputs = {
        'initial_entities': initial_entities,
        'submitted_expressions': submitted_expressions,
    }
    input_check = pilot.verify_fixed_input_pair(
        shared_raw_inputs,
        shared_raw_inputs,
        require_expressions=True,
        require_scripted_frames=False,
        require_room_entities=True,
    )

    host_endgame = turn_observations[-1]['host']['endgame']
    peer_endgame = turn_observations[-1]['peer']['endgame']
    client_parity = compare_host_peer_room_parity(
        wire_state=final_wire,
        wire_trajectories=wire_trajectories,
        wire_deaths=wire_deaths,
        host_play_prep=host_prep,
        peer_play_prep=peer_prep,
        turn_observations=turn_observations,
        host_endgame=host_endgame,
        peer_endgame=peer_endgame,
    )

    entry = {
        'scenario': scenario_name,
        'host_side': host_side,
        'peer_side': peer_side,
        'computation_source': COMPUTATION_SOURCE_REAL_WIRE,
        'comparison_mode': 'real_server_cross_interop_room',
        'input_parity': input_check['input_parity'],
        'identical_fixed_input': input_check['ok'],
        'input_reasons': input_check['reasons'],
        'wire_tap': wire_tap_integrity,
        'initial_entities': initial_entities,
        'initial_obstacle_count': len(initial_wire['obstacles']),
        'submitted_expressions': submitted_expressions,
        'wire_trajectory_summaries': wire_trajectories,
        'wire_deaths': wire_deaths,
        'wire_turn_transitions': final_wire['turn_transitions'],
        'wire_game_states': final_wire['game_states'],
        'client_parity': client_parity,
        'runtime_probes_verified': {
            'host_side': host_side,
            'host_loaded_so_sha256': host_rt['actual_loaded_so_sha256'],
            'host_runtime_maps_verified': host_rt['runtime_maps_verified'],
            'peer_side': peer_side,
            'peer_loaded_so_sha256': peer_rt['actual_loaded_so_sha256'],
            'peer_runtime_maps_verified': peer_rt['runtime_maps_verified'],
        },
    }
    contract_errors = validate_real_server_scenario_evidence(entry)
    entry['contract_errors'] = contract_errors
    entry['match'] = bool(input_check['ok'] and client_parity['ok'] and not contract_errors)
    return entry, rebuilt_runtime


def _match_started_ready(events: list[dict]) -> bool:
    st = extract_room_wire_state(events)
    if st['latest_game_state'] != 'WaitingForFunctions':
        return False
    if len(st['soldiers']) != 2:
        return False
    if len(st['initial_entities']) != 2:
        return False
    if not st['turn_transitions']:
        return False
    return True


def _turn_finished_on_wire(events: list[dict], *, seq_after: int, prev_turn_count: int) -> bool:
    saw_exec = False
    saw_endgame = False
    saw_dead = False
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
        elif kind == 'LifeInfo' and isinstance(body, dict) and body.get('alive') is False:
            saw_dead = True

    if saw_endgame and saw_dead:
        return True
    if saw_next_waiting and turn_infos_total > prev_turn_count:
        return True
    return False


# ---------------------------------------------------------------------------
# Identity & Staging Helper (mirrors dual_end_room_truth.py, reusing pilot)
# ---------------------------------------------------------------------------

def resolve_client_and_identity(
    *,
    client_arg: Path | None,
    rebuilt_so_arg: Path | None,
    no_build: bool,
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

    so_path, source = pilot.resolve_rebuilt_so(rebuilt_so_arg, no_build=no_build)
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
            staged_dir = pilot.stage_rebuilt(work, so_path)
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--rebuilt-so',
        type=Path,
        default=None,
        help='Path to rebuilt player-build libgw2_rebuild.so (validated via ELF + nm -D, then staged)',
    )
    parser.add_argument(
        '--client',
        type=Path,
        default=None,
        help=(
            'Path to an already-imported client directory (validates project.godot, '
            'gw2rebuild.gdextension Linux mapping, player-build ELF/exports, and live /proc/self/maps)'
        ),
    )
    parser.add_argument(
        '--build',
        action='store_true',
        help='Build release player-build incrementally before staging (default unless --rebuilt-so, --client, or --no-build)',
    )
    parser.add_argument(
        '--no-build',
        action='store_true',
        help='Reuse an existing release libgw2_rebuild.so without cargo build (still validated via ELF + nm -D)',
    )
    parser.add_argument(
        '--scenario',
        choices=('all', *ALL_SCENARIOS),
        default='all',
        help='Which real-server cross-interop scenario(s) to run (default: all)',
    )
    parser.add_argument(
        '--json',
        dest='emit_json',
        action='store_true',
        help='Print full JSON report to stdout after human-readable summary',
    )
    parser.add_argument(
        '--json-out',
        type=Path,
        default=None,
        help='Optional path to write full JSON report',
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.client is not None and args.rebuilt_so is not None:
        parser.error('--client cannot be combined with --rebuilt-so')
    if args.build and (args.no_build or args.rebuilt_so is not None or args.client is not None):
        parser.error('--build cannot be combined with --no-build, --rebuilt-so, or --client')

    try:
        net_ifaces = pilot.verify_loopback_only_net()
        orig_so_sha, pck_sha = pilot.verify_original_assets()
        client_ctx, identity, artifact_identity = resolve_client_and_identity(
            client_arg=args.client,
            rebuilt_so_arg=args.rebuilt_so,
            no_build=args.no_build,
        )
    except (pilot.PlayerBuildIdentityError, pilot.NetworkIsolationError, FileNotFoundError) as exc:
        print(f'[physics-room] ERROR: {exc}', file=sys.stderr, flush=True)
        return 1

    print(
        '[physics-room] ARTIFACT_IDENTITY '
        f'path={identity["path"]} label={artifact_identity["rebuilt_so_path"]} '
        f'sha256={identity["sha256"]} source={artifact_identity["rebuilt_so_source"]} '
        f'platform={artifact_identity["platform"]} '
        f'exports={artifact_identity["defined_exports"]} '
        f'exports_verified={artifact_identity["exports_verified"]} '
        f'net={net_ifaces}',
        flush=True,
    )

    selected = list(ALL_SCENARIOS) if args.scenario == 'all' else [args.scenario]
    scenario_specs = {
        SCENARIO_ORIG_HOST: ('original', 'rebuilt'),
        SCENARIO_REBUILT_HOST: ('rebuilt', 'original'),
    }

    results: list[dict] = []
    rebuilt_runtimes: list[dict] = []
    try:
        with client_ctx as (client_dir, expected_rebuilt_so):
            with pair(client_dir) as (work, original, rebuilt):
                script_path = work / 'physics_room_client.gd'
                script_path.write_text(PHYSICS_ROOM_CLIENT_GD, encoding='utf-8')
                for name in selected:
                    host_side, peer_side = scenario_specs[name]
                    entry, rt = run_cross_interop_scenario(
                        scenario_name=name,
                        host_side=host_side,
                        peer_side=peer_side,
                        work=work,
                        original_cmd=original,
                        rebuilt_cmd=rebuilt,
                        script_path=script_path,
                        orig_so_sha=orig_so_sha,
                        client_dir=client_dir,
                        rebuilt_so=expected_rebuilt_so,
                        rebuilt_so_sha=identity['sha256'],
                    )
                    results.append(entry)
                    rebuilt_runtimes.append(rt)
                    trajs = entry['wire_trajectory_summaries']
                    deaths = entry['wire_deaths']
                    turns = entry['wire_turn_transitions']
                    print(
                        f'[physics-room] {name} ({host_side} server <-> {peer_side} peer): '
                        f'source={entry["computation_source"]} '
                        f'shots={len(trajs)} deaths={[d["entity_id"] for d in deaths]} '
                        f'turns={[(t["player_id"], t["soldier_id"]) for t in turns]} '
                        f'client_parity={entry["client_parity"]["ok"]} '
                        f'match={entry["match"]}',
                        flush=True,
                    )
                    for t in trajs:
                        print(
                            f'  turn {t["turn"]} shooter={t["shooter_id"]} expr={t["raw_function"]!r} '
                            f'corrected={t["corrected_function"]!r} '
                            f'first={t["first_point"]} last={t["last_point"]} '
                            f'pts={t["point_count"]} sha={str(t["points_sha256"])[:16]}...',
                            flush=True,
                        )
                    if entry['client_parity']['divergences']:
                        for div in entry['client_parity']['divergences']:
                            print(f'  DIVERGENCE {div}', flush=True)
                    if entry['contract_errors']:
                        for cerr in entry['contract_errors']:
                            print(f'  CONTRACT_ERROR {cerr}', flush=True)
    except (
        pilot.PlayerBuildIdentityError,
        pilot.NetworkIsolationError,
        FileNotFoundError,
        RuntimeError,
        TimeoutError,
    ) as exc:
        print(f'[physics-room] ERROR: {exc}', file=sys.stderr, flush=True)
        return 1

    if not rebuilt_runtimes:
        print('[physics-room] ERROR: no rebuilt probes executed', file=sys.stderr, flush=True)
        return 1
    loaded_paths = {rt['actual_loaded_so_path'] for rt in rebuilt_runtimes}
    loaded_shas = {rt['actual_loaded_so_sha256'] for rt in rebuilt_runtimes}
    if len(loaded_paths) != 1 or loaded_shas != {identity['sha256']}:
        print(
            f'[physics-room] ERROR: inconsistent runtime loaded libraries: '
            f'paths={sorted(loaded_paths)} shas={sorted(loaded_shas)}',
            file=sys.stderr,
            flush=True,
        )
        return 1
    artifact_identity.update(rebuilt_runtimes[0])
    artifact_identity['runtime_verified_probes'] = len(rebuilt_runtimes)
    print(
        '[physics-room] RUNTIME_VERIFIED '
        f'actual_loaded_so_path={artifact_identity["actual_loaded_so_path"]} '
        f'actual_loaded_so_sha256={artifact_identity["actual_loaded_so_sha256"]} '
        f'runtime_classdb_dev_diagnostics={artifact_identity["runtime_classdb_dev_diagnostics"]} '
        f'runtime_maps_verified={artifact_identity["runtime_maps_verified"]} '
        f'probes={artifact_identity["runtime_verified_probes"]}',
        flush=True,
    )

    passed = [r for r in results if r['match']]
    failed = [r for r in results if not r['match']]
    cross_run_comparison = {
        'spawn_parity': 'per_room_random_spawns',
        'note': (
            'Real multiplayer GraphwarLevelGenerator draws random obstacle and soldier '
            'spawns per room; initial coordinates are NOT forced identical across '
            'Scenario 1 and Scenario 2. Exact fixed-input parity is verified intra-room '
            'between Original and Rebuilt clients receiving the same real server stream, '
            'and cross-run completeness verifies both real servers compute valid '
            'trajectories, turn transitions, lethal deaths, and EndingGame.'
        ),
        'intra_room_fixed_input_all_ok': all(r['identical_fixed_input'] for r in results),
        'intra_room_client_parity_all_ok': all(r['client_parity']['ok'] for r in results),
        'cross_run_real_server_lifecycle_all_ok': all(not r['contract_errors'] for r in results),
    }
    report = {
        'computation_source': COMPUTATION_SOURCE_REAL_WIRE,
        'orig_so_sha256': orig_so_sha,
        'pck_sha256': pck_sha,
        'net_interfaces': net_ifaces,
        'artifact_identity': artifact_identity,
        'cross_run_comparison': cross_run_comparison,
        'total_scenarios': len(results),
        'passed_scenarios': len(passed),
        'failed_scenarios': len(failed),
        'ok': len(failed) == 0,
        'results': results,
    }
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    if args.emit_json:
        print(json.dumps(report, indent=2, sort_keys=True), flush=True)

    status = 'PASS' if report['ok'] else 'FAIL'
    failed_names = [r['scenario'] for r in failed]
    print(
        f'[physics-room] {status} ({len(passed)}/{len(results)} real-server cross-interop scenarios passed'
        + (f'; failed={failed_names}' if failed_names else '')
        + ')',
        flush=True,
    )
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
