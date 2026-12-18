#!/usr/bin/env python3
"""Permanent fixed-input paired room truth verification (Linux 2.0.60 vs rebuilt player-build).

Runs strictly identical fixed-input, fixed-initial-state mock loopback TCP rooms on BOTH:
  1. Unmodified original Linux 2.0.60 (`libgraphwarrust.so` + `Graphwar.pck`)
  2. Verified release `player-build` (`libgw2_rebuild.so` with exact 2 original exports
     `__cxa_thread_atexit_impl` and `gdext_rust_init`, 0 `gw2_*` exports)

inside a private loopback-only network namespace (`godot_pair.pair` +
`dual_end_pilot.verify_loopback_only_net`).

Suites:
  - Suite A (`victory`): Victory Slot Cosmetics (`player`, `partial`, `soldier`) with fixed
    player 70 (Team 1), soldier 71 (`green`/`regular_eyes`/`soldier_helmet`), opponent 74.
    Verifies identical fixed initial entities + scripted wire frames first, then compares
    `[start_visible, popup_visible, team_label, slot_visible, [skin_base, face_base, hat_base]]`.
  - Suite B (`play`): Fixed-Input Formula Submission & Play-State Parity with fixed `PosInfo`
    coordinates for soldiers 71 and 74, submitting the exact same formula `"0.5*x"` on both
    ends, verifying `dual_end_pilot.verify_fixed_input_pair(...)` (`identical_fixed_input`),
    and comparing `FunctionInput`, outbound `FunctionUpdateRequest`/`FunctionFireRequest`,
    `FunctionFire`, `OffsetLabel`, `TimerLabel`, `ViewFunctionsLabel`, and `EndGamePopUp`.
"""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import dual_end_pilot as pilot  # noqa: E402
from godot_pair import isolated_home, pair  # noqa: E402

WORK_BASE = REPO_ROOT / '.agent-work/dual-end-room-truth'
VICTORY_CASES = ('player', 'partial', 'soldier')
SUITE_B_FORMULA = '0.5*x'

ROOM_TRUTH_GD = r'''extends SceneTree
## Fixed-input loopback TCP room probe for paired Linux 2.0.60 vs rebuilt player-build verification.

var scene
var play
var edit
var net := TCPServer.new()
var peer: StreamPeerTCP
var pending := PackedByteArray()
var rx_kinds: Array = []
var fn_packets: Array = []
var scripted_frames: Array = []
var runtime_probe: Dictionary = {}

func _initialize():
	start.call_deferred()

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

func stop_test(msg):
	print("FAIL ", msg)
	quit(1)

func button(cmd):
	for node in scene.find_children("*", "GraphwarButton", true, false):
		if node.input_text == cmd:
			return node
	stop_test("missing button " + cmd)
	return null

func pause_for(ms: int) -> void:
	var target := Time.get_ticks_msec() + ms
	while Time.get_ticks_msec() < target:
		await process_frame
		read_all()

func send_frames(frames: Array) -> void:
	var data := PackedByteArray()
	for frame in frames:
		scripted_frames.append(frame)
		var body := JSON.stringify(frame).to_utf8_buffer()
		data.append(body.size() >> 8)
		data.append(body.size() & 255)
		data.append_array(body)
	if peer.put_data(data) != OK:
		stop_test("write failed")

func read_all() -> void:
	if peer == null:
		return
	peer.poll()
	if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		stop_test("room disconnected")
		return
	var n := peer.get_available_bytes()
	if n > 0:
		var got := peer.get_data(n)
		if got[0] != OK:
			stop_test("read failed")
			return
		pending.append_array(got[1])
	while pending.size() >= 2:
		var size := int(pending[0]) * 256 + int(pending[1])
		if pending.size() < size + 2:
			return
		var raw := pending.slice(2, 2 + size).get_string_from_utf8()
		var msg: Dictionary = JSON.parse_string(raw)
		pending = pending.slice(2 + size)
		var kind = msg.keys()[0]
		rx_kinds.append(kind)
		if kind in ["FunctionUpdateRequest", "FunctionFireRequest"]:
			fn_packets.append(msg)

func tex_basename(node) -> Variant:
	if node == null:
		return null
	if node.has_method("get_texture"):
		var t = node.get_texture()
		return t.resource_path.get_file().get_basename() if t != null else null
	if "icon" in node and node.icon != null:
		return node.icon.resource_path.get_file().get_basename()
	return null

func connect_loopback_room() -> bool:
	scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
	root.add_child(scene)
	current_scene = scene
	runtime_probe = inspect_runtime_library()
	play = scene.find_child("PlayScreen", true, false)
	edit = play.find_child("GraphwarFunctionInput", true, false)
	if net.listen(0, "127.0.0.1") != OK:
		stop_test("cannot bind loopback")
		return false
	await pause_for(100)
	button("multiplayer").emit_signal("pressed")
	await pause_for(100)
	button("join_ip").emit_signal("pressed")
	await pause_for(100)
	var address = scene.find_child("JoinIpIpLineEdit", true, false)
	address.text = "127.0.0.1:%d" % net.get_local_port()
	button("join_join_ip").emit_signal("pressed")
	var deadline := Time.get_ticks_msec() + 4000
	while not net.is_connection_available():
		await process_frame
		if Time.get_ticks_msec() > deadline:
			stop_test("no connection")
			return false
	peer = net.take_connection()
	peer.set_no_delay(true)
	await pause_for(100)
	return true

func finish() -> void:
	if peer != null:
		peer.disconnect_from_host()
	net.stop()
	if scene != null:
		scene.queue_free()
	await create_timer(0.15).timeout
	print("DONE")
	quit(0)

func run_victory_case(kind: String) -> void:
	var setup := [
		{"NewConnection": {"connection_id": 11}},
		{"TurnModeInfo": {"turn_mode": "SimultaneousTurns"}},
		{"GameNameInfo": {"game_name": "Victory slot truth"}},
		{"AxisModeInfo": {"axis_mode": "EveryUnit"}},
		{"FunctionModeInfo": {"function_mode": "NormalFunction"}},
		{"TimeModeInfo": {"time_mode": "Timer1m"}},
		{"GameStateInfo": {"game_state": "Setup"}},
		{"PlayerInfo": {"player_id": 70, "connection_id": 11}},
		{"PlayerInfo": {"player_id": 73, "connection_id": 12}},
		{"TeamInfo": {"entity_id": 70, "team": "Team1"}},
		{"TeamInfo": {"entity_id": 73, "team": "Team2"}},
	]
	send_frames(setup)
	await pause_for(160)

	var initial_entities := [
		{"entity_id": 71, "pos_x": -4.0, "pos_y": 0.0, "radius": 0.4},
		{"entity_id": 74, "pos_x": 4.0, "pos_y": 0.0, "radius": 0.4},
	]
	var turn := [
		{"SoldierInfo": {"soldier_id": 71, "player_id": 70}},
		{"SoldierInfo": {"soldier_id": 74, "player_id": 73}},
		{"TeamInfo": {"entity_id": 71, "team": "Team1"}},
		{"TeamInfo": {"entity_id": 74, "team": "Team2"}},
		{"PosInfo": initial_entities[0]},
		{"PosInfo": initial_entities[1]},
		{"LifeInfo": {"entity_id": 71, "alive": true}},
		{"LifeInfo": {"entity_id": 74, "alive": true}},
		{"TurnInfo": {"player_id": 70, "soldier_id": 71}},
		{"FunctionInfo": {"owner_id": 71, "function": "6", "corrected_function": null}},
		{"GameStateInfo": {"game_state": "WaitingForFunctions"}},
		{"SkinGraphicsInfo": {"entity_id": 71, "graphics_str": "green"}},
		{"FaceGraphicsInfo": {"entity_id": 71, "graphics_str": "regular_eyes"}},
		{"HatGraphicsInfo": {"entity_id": 71, "graphics_str": "soldier_helmet"}},
	]
	if kind == "player" or kind == "partial":
		turn.append({"SkinGraphicsInfo": {"entity_id": 70, "graphics_str": "blue"}})
	if kind == "player":
		turn.append({"FaceGraphicsInfo": {"entity_id": 70, "graphics_str": "regular_eyes"}})
		turn.append({"HatGraphicsInfo": {"entity_id": 70, "graphics_str": "soldier_helmet"}})
	send_frames(turn)
	await pause_for(300)
	var start_visible: bool = play.is_visible_in_tree()

	send_frames([
		{"LifeInfo": {"entity_id": 74, "alive": false}},
		{"GameStateInfo": {"game_state": "EndingGame"}},
	])
	await pause_for(400)

	var popup = scene.find_child("EndGamePopUp", true, false)
	var slot = popup.find_child("VictoryPlayerContainer1", true, false)
	var items := []
	for key in ["SkinIcon", "FaceIcon", "HatIcon"]:
		var icon = slot.find_child(key, true, false)
		items.append(icon.texture.resource_path.get_file().get_basename() if (icon and icon.texture) else null)
	var team_label = popup.find_child("TeamVictoryLabel", true, false)
	var self_label = popup.find_child("SelfVictoryLabel", true, false)

	var report := {
		"suite": "victory",
		"case": kind,
		"handshake_kinds": rx_kinds,
		"raw_inputs": {
			"initial_entities": initial_entities,
			"submitted_expressions": [],
			"scripted_frames": scripted_frames,
		},
		"tuple": [
			start_visible,
			popup.is_visible_in_tree(),
			team_label.text if team_label else null,
			slot.is_visible_in_tree(),
			items,
		],
		"self_label": self_label.text if self_label else null,
		"runtime_probe": runtime_probe,
	}
	print("ROOM_REPORT ", JSON.stringify(report))

func run_play_fixed_formula(formula: String) -> void:
	var setup := [
		{"NewConnection": {"connection_id": 11}},
		{"TurnModeInfo": {"turn_mode": "SimultaneousTurns"}},
		{"GameNameInfo": {"game_name": "Fixed formula truth"}},
		{"AxisModeInfo": {"axis_mode": "EveryUnit"}},
		{"FunctionModeInfo": {"function_mode": "NormalFunction"}},
		{"TimeModeInfo": {"time_mode": "TimerInf"}},
		{"TurnLimitInfo": {"turn_limit": 3}},
		{"TurnCountInfo": {"turn_count": 0}},
		{"GameStateInfo": {"game_state": "Setup"}},
		{"PlayerInfo": {"player_id": 70, "connection_id": 11}},
		{"PlayerInfo": {"player_id": 73, "connection_id": 12}},
		{"NameInfo": {"entity_id": 70, "name": "Alpha"}},
		{"NameInfo": {"entity_id": 73, "name": "Bravo"}},
		{"ColorInfo": {"entity_id": 70, "color": {"r": 0, "g": 200, "b": 0}}},
		{"ColorInfo": {"entity_id": 73, "color": {"r": 220, "g": 40, "b": 40}}},
		{"TeamInfo": {"entity_id": 70, "team": "Team1"}},
		{"TeamInfo": {"entity_id": 73, "team": "Team2"}},
		{"SkinGraphicsInfo": {"entity_id": 70, "graphics_str": "blue"}},
		{"FaceGraphicsInfo": {"entity_id": 70, "graphics_str": "regular_eyes"}},
		{"HatGraphicsInfo": {"entity_id": 70, "graphics_str": "soldier_helmet"}},
	]
	send_frames(setup)
	await pause_for(160)

	var initial_entities := [
		{"entity_id": 71, "pos_x": -4.0, "pos_y": 2.0, "radius": 0.4},
		{"entity_id": 74, "pos_x": 4.0, "pos_y": -1.0, "radius": 0.4},
	]
	var turn := [
		{"SoldierInfo": {"soldier_id": 71, "player_id": 70}},
		{"SoldierInfo": {"soldier_id": 74, "player_id": 73}},
		{"TeamInfo": {"entity_id": 71, "team": "Team1"}},
		{"TeamInfo": {"entity_id": 74, "team": "Team2"}},
		{"PosInfo": initial_entities[0]},
		{"PosInfo": initial_entities[1]},
		{"LifeInfo": {"entity_id": 71, "alive": true}},
		{"LifeInfo": {"entity_id": 74, "alive": true}},
		{"TurnInfo": {"player_id": 70, "soldier_id": 71}},
		{"TurnInfo": {"player_id": 73, "soldier_id": 74}},
		{"GameStateInfo": {"game_state": "WaitingForFunctions"}},
	]
	send_frames(turn)
	await pause_for(250)

	var timer_lbl = play.find_child("TimerLabel", true, false)
	var offset_lbl = play.find_child("OffsetLabel", true, false)
	var view_lbl = play.find_child("ViewFunctionsLabel", true, false)
	var view_btn = play.find_child("ViewFunctionButton", true, false)
	var popup = scene.find_child("EndGamePopUp", true, false)

	var initial_state := {
		"play_visible": play.is_visible_in_tree(),
		"popup_visible": popup.is_visible_in_tree(),
		"input_text": edit.text,
		"input_editable": edit.editable,
		"input_is_editing": edit.is_editing(),
		"input_has_focus": edit.has_focus(),
		"timer_label": timer_lbl.text if timer_lbl else null,
		"offset_label": offset_lbl.text if offset_lbl else null,
		"view_functions_text": view_lbl.get_parsed_text() if view_lbl else null,
	}

	fn_packets.clear()
	var submitted_expressions := [formula]
	edit.text = formula
	edit.emit_signal("text_changed", edit.text)
	for i in 4:
		await process_frame
		read_all()
	edit.emit_signal("text_submitted", edit.text)
	await pause_for(250)

	var outbound_after_submit := fn_packets.duplicate(true)
	var after_submit := {
		"input_text": edit.text,
		"input_editable": edit.editable,
		"input_is_editing": edit.is_editing(),
		"offset_label": offset_lbl.text if offset_lbl else null,
		"timer_label": timer_lbl.text if timer_lbl else null,
		"outbound_requests": outbound_after_submit,
	}

	send_frames([
		{"FunctionInfo": {"owner_id": 71, "function": formula, "corrected_function": null}},
		{"FunctionFire": {"soldier_id": 71}},
	])
	await pause_for(250)

	var after_function_fire := {
		"input_text": edit.text,
		"input_editable": edit.editable,
		"input_is_editing": edit.is_editing(),
		"offset_label": offset_lbl.text if offset_lbl else null,
		"timer_label": timer_lbl.text if timer_lbl else null,
		"view_functions_before_toggle": view_lbl.get_parsed_text() if view_lbl else null,
		"view_btn_icon_before": tex_basename(view_btn),
	}

	button("toggle_view_functions").emit_signal("pressed")
	await pause_for(250)

	var view_functions_state := {
		"view_functions_visible": view_lbl.is_visible_in_tree() if view_lbl else null,
		"view_functions_text": view_lbl.get_parsed_text() if view_lbl else null,
		"view_btn_icon_after": tex_basename(view_btn),
	}

	send_frames([
		{"GameStateInfo": {"game_state": "ExecutingResults"}},
		{"TurnCountInfo": {"turn_count": 1}},
	])
	await pause_for(250)

	var executing_state := {
		"input_editable": edit.editable,
		"timer_label": timer_lbl.text if timer_lbl else null,
		"view_functions_text": view_lbl.get_parsed_text() if view_lbl else null,
		"popup_visible": popup.is_visible_in_tree(),
	}

	send_frames([
		{"LifeInfo": {"entity_id": 74, "alive": false}},
		{"GameStateInfo": {"game_state": "EndingGame"}},
	])
	await pause_for(400)

	var slot = popup.find_child("VictoryPlayerContainer1", true, false)
	var items := []
	for key in ["SkinIcon", "FaceIcon", "HatIcon"]:
		var icon = slot.find_child(key, true, false)
		items.append(icon.texture.resource_path.get_file().get_basename() if (icon and icon.texture) else null)
	var team_label = popup.find_child("TeamVictoryLabel", true, false)
	var self_label = popup.find_child("SelfVictoryLabel", true, false)

	var endgame_state := {
		"popup_visible": popup.is_visible_in_tree(),
		"self_label": self_label.text if self_label else null,
		"team_label": team_label.text if team_label else null,
		"slot_visible": slot.is_visible_in_tree() if slot else null,
		"slot_cosmetics": items,
		"timer_label": timer_lbl.text if timer_lbl else null,
	}

	var report := {
		"suite": "play",
		"case": "fixed_formula_0p5x",
		"handshake_kinds": rx_kinds,
		"raw_inputs": {
			"initial_entities": initial_entities,
			"submitted_expressions": submitted_expressions,
			"scripted_frames": scripted_frames,
			"outbound_requests": outbound_after_submit,
		},
		"observations": {
			"initial_waiting": initial_state,
			"after_submit": after_submit,
			"after_function_fire": after_function_fire,
			"view_functions": view_functions_state,
			"executing_turn": executing_state,
			"endgame_popup": endgame_state,
		},
		"runtime_probe": runtime_probe,
	}
	print("ROOM_REPORT ", JSON.stringify(report))

func start():
	var mode := OS.get_environment("ROOM_TRUTH_MODE")
	var param := OS.get_environment("ROOM_TRUTH_PARAM")
	if not await connect_loopback_room():
		return
	if mode == "victory":
		await run_victory_case(param)
	elif mode == "play":
		await run_play_fixed_formula(param)
	else:
		stop_test("unknown ROOM_TRUTH_MODE: " + mode)
		return
	await finish()
'''


def _run_probe(
    work: Path,
    program: list,
    script_path: Path,
    *,
    tag: str,
    mode: str,
    param: str,
) -> dict:
    """Run one headless room probe and return the parsed ROOM_REPORT dict.

    All `dual_end_room_truth.py` suites invoke `_run_verified_probe` below so
    runtime library identity is always checked against `/proc/self/maps` and
    ClassDB; keeping `_run_probe` focused on subprocess execution preserves
    compatibility for standalone probes that patch `ROOM_TRUTH_GD`.
    """
    home = work / f'home-{tag}'
    env = dict(
        isolated_home(home),
        ROOM_TRUTH_MODE=mode,
        ROOM_TRUTH_PARAM=param,
    )
    proc = subprocess.run(
        [
            *program,
            '--headless',
            '--max-fps', '120',
            '--quit-after', '3000',
            '--script', str(script_path),
            '--',
            '--broker-address=127.0.0.1:9',
            '--crash-report-address=127.0.0.1:9',
        ],
        cwd=work,
        timeout=35,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    lines = proc.stdout.splitlines()
    reports = [
        json.loads(line[len('ROOM_REPORT '):])
        for line in lines
        if line.startswith('ROOM_REPORT ')
    ]
    bad = [
        line for line in lines
        if any(tok in line for tok in ('ERROR:', 'panicked at', 'FAIL '))
    ]
    if proc.returncode != 0 or 'DONE' not in lines or len(reports) != 1 or bad:
        raise RuntimeError(
            f'room probe failed for {tag} (rc={proc.returncode}):\n' + proc.stdout[-2000:]
        )
    rep = reports[0]
    handshake = set(rep.get('handshake_kinds') or [])
    required = {'NewConnectionRequest', 'NewPlayerRequest', 'TickRequest'}
    if not (required <= handshake):
        raise RuntimeError(f'incomplete handshake in {tag}: {sorted(handshake)}')
    return rep


def _run_verified_probe(
    work: Path,
    program: list,
    script_path: Path,
    *,
    tag: str,
    mode: str,
    param: str,
    side: str,
    expected_so: Path,
    expected_sha256: str,
    project_dir: Path,
) -> tuple[dict, dict]:
    rep = _run_probe(
        work,
        program,
        script_path,
        tag=tag,
        mode=mode,
        param=param,
    )
    runtime_info = pilot.verify_runtime_library_probe(
        rep.get('runtime_probe'),
        side=side,
        expected_so=expected_so,
        expected_sha256=expected_sha256,
        project_dir=project_dir,
        godot_exe=Path(program[0]),
    )
    return rep, runtime_info


def _compare_dict_fields(orig_obs: dict, rebuilt_obs: dict) -> list[dict]:
    orig_flat = dict(pilot.flatten_fields(orig_obs))
    rebuilt_flat = dict(pilot.flatten_fields(rebuilt_obs))
    keys = list(orig_flat.keys())
    for k in rebuilt_flat:
        if k not in orig_flat:
            keys.append(k)
    diffs = []
    for k in keys:
        ov = orig_flat.get(k, '<MISSING>')
        rv = rebuilt_flat.get(k, '<MISSING>')
        if ov != rv:
            diffs.append({'field': k, 'orig_value': ov, 'rebuilt_value': rv})
    return diffs


def run_suite_a(
    work: Path,
    original: list,
    rebuilt: list,
    script_path: Path,
    *,
    orig_so_sha: str,
    client_dir: Path,
    rebuilt_so: Path,
    rebuilt_so_sha: str,
) -> tuple[list[dict], list[dict]]:
    results = []
    rebuilt_runtimes = []
    for case in VICTORY_CASES:
        orig_rep, _orig_rt = _run_verified_probe(
            work, original, script_path,
            tag=f'victory-{case}-original', mode='victory', param=case,
            side='original',
            expected_so=work / 'libgraphwarrust.so',
            expected_sha256=orig_so_sha,
            project_dir=work,
        )
        rebuilt_rep, rebuilt_rt = _run_verified_probe(
            work, rebuilt, script_path,
            tag=f'victory-{case}-rebuilt', mode='victory', param=case,
            side='rebuilt',
            expected_so=rebuilt_so,
            expected_sha256=rebuilt_so_sha,
            project_dir=client_dir,
        )
        rebuilt_runtimes.append(rebuilt_rt)
        input_check = pilot.verify_fixed_input_pair(
            orig_rep['raw_inputs'],
            rebuilt_rep['raw_inputs'],
            require_expressions=False,
            require_scripted_frames=True,
            require_room_entities=True,
        )
        orig_tuple = orig_rep['tuple']
        rebuilt_tuple = rebuilt_rep['tuple']
        # Positive sanity guard on original: play visible, popup visible, slot 1 visible.
        if not (orig_tuple[0] is True and orig_tuple[1] is True and orig_tuple[3] is True):
            raise RuntimeError(f'Suite A ({case}) original sanity check failed: {orig_tuple}')
        matched = bool(input_check['ok'] and (orig_tuple == rebuilt_tuple))
        entry = {
            'suite': 'A_victory_cosmetics',
            'case': case,
            'comparison_mode': 'fixed_input_room',
            'input_parity': input_check['input_parity'],
            'identical_fixed_input': input_check['ok'],
            'input_reasons': input_check['reasons'],
            'original': orig_tuple,
            'rebuilt': rebuilt_tuple,
            'match': matched,
        }
        results.append(entry)
        print(
            f'[room-truth] Suite A ({case}): '
            f'input_parity={entry["input_parity"]} match={matched}\n'
            f'  original: {orig_tuple}\n'
            f'  rebuilt:  {rebuilt_tuple}',
            flush=True,
        )
    return results, rebuilt_runtimes


def run_suite_b(
    work: Path,
    original: list,
    rebuilt: list,
    script_path: Path,
    *,
    orig_so_sha: str,
    client_dir: Path,
    rebuilt_so: Path,
    rebuilt_so_sha: str,
) -> tuple[list[dict], list[dict]]:
    orig_rep, _orig_rt = _run_verified_probe(
        work, original, script_path,
        tag='play-fixed-original', mode='play', param=SUITE_B_FORMULA,
        side='original',
        expected_so=work / 'libgraphwarrust.so',
        expected_sha256=orig_so_sha,
        project_dir=work,
    )
    rebuilt_rep, rebuilt_rt = _run_verified_probe(
        work, rebuilt, script_path,
        tag='play-fixed-rebuilt', mode='play', param=SUITE_B_FORMULA,
        side='rebuilt',
        expected_so=rebuilt_so,
        expected_sha256=rebuilt_so_sha,
        project_dir=client_dir,
    )
    input_check = pilot.verify_fixed_input_pair(
        orig_rep['raw_inputs'],
        rebuilt_rep['raw_inputs'],
        require_expressions=True,
        require_scripted_frames=True,
        require_room_entities=True,
        require_outbound_requests=True,
    )
    orig_obs = orig_rep['observations']
    rebuilt_obs = rebuilt_rep['observations']

    # Positive controls on original so disconnected or no-op runs cannot silently pass.
    orig_reqs = orig_obs['after_submit']['outbound_requests']
    has_update = any(
        'FunctionUpdateRequest' in r
        and r['FunctionUpdateRequest'].get('function') == SUITE_B_FORMULA
        for r in orig_reqs
    )
    has_fire = any('FunctionFireRequest' in r for r in orig_reqs)
    orig_vf = orig_obs['view_functions']['view_functions_text'] or ''
    if not (
        orig_obs['initial_waiting']['play_visible'] is True
        and has_update
        and has_fire
        and 'Alpha' in orig_vf
        and '0.5' in orig_vf
        and orig_obs['endgame_popup']['popup_visible'] is True
    ):
        raise RuntimeError(
            f'Suite B original positive-control check failed:\n'
            f'  reqs={orig_reqs!r}\n  view_functions={orig_vf!r}\n'
            f'  endgame={orig_obs["endgame_popup"]!r}'
        )

    divergences = _compare_dict_fields(orig_obs, rebuilt_obs)
    matched = bool(input_check['ok'] and not divergences)
    entry = {
        'suite': 'B_fixed_formula_play',
        'case': 'fixed_formula_0p5x',
        'formula': SUITE_B_FORMULA,
        'comparison_mode': 'fixed_input_room',
        'input_parity': input_check['input_parity'],
        'identical_fixed_input': input_check['ok'],
        'input_reasons': input_check['reasons'],
        'initial_entities': orig_rep['raw_inputs']['initial_entities'],
        'submitted_expressions': orig_rep['raw_inputs']['submitted_expressions'],
        'original': orig_obs,
        'rebuilt': rebuilt_obs,
        'divergence_count': len(divergences),
        'divergences': divergences,
        'match': matched,
    }
    print(
        f'[room-truth] Suite B (fixed_formula_0p5x, expr={SUITE_B_FORMULA!r}): '
        f'input_parity={entry["input_parity"]} identical_fixed_input={entry["identical_fixed_input"]} '
        f'divergences={len(divergences)} match={matched}',
        flush=True,
    )
    print(
        f'  orig    offset={orig_obs["after_function_fire"]["offset_label"]!r} '
        f'timer={orig_obs["after_function_fire"]["timer_label"]!r}->{orig_obs["executing_turn"]["timer_label"]!r} '
        f'view_fn={orig_obs["view_functions"]["view_functions_text"]!r} '
        f'endgame={orig_obs["endgame_popup"]["team_label"]!r}/{orig_obs["endgame_popup"]["slot_cosmetics"]}',
        flush=True,
    )
    print(
        f'  rebuilt offset={rebuilt_obs["after_function_fire"]["offset_label"]!r} '
        f'timer={rebuilt_obs["after_function_fire"]["timer_label"]!r}->{rebuilt_obs["executing_turn"]["timer_label"]!r} '
        f'view_fn={rebuilt_obs["view_functions"]["view_functions_text"]!r} '
        f'endgame={rebuilt_obs["endgame_popup"]["team_label"]!r}/{rebuilt_obs["endgame_popup"]["slot_cosmetics"]}',
        flush=True,
    )
    for d in divergences:
        print(
            f'  DIVERGENCE {d["field"]}: orig={d["orig_value"]!r} rebuilt={d["rebuilt_value"]!r}',
            flush=True,
        )
    return [entry], [rebuilt_rt]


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
        '--suite',
        choices=('all', 'victory', 'play'),
        default='all',
        help='Which fixed-input room truth suite(s) to run (default: all)',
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
        print(f'[room-truth] ERROR: {exc}', file=sys.stderr, flush=True)
        return 1

    print(
        '[room-truth] ARTIFACT_IDENTITY '
        f'path={identity["path"]} label={artifact_identity["rebuilt_so_path"]} '
        f'sha256={identity["sha256"]} source={artifact_identity["rebuilt_so_source"]} '
        f'platform={artifact_identity["platform"]} '
        f'exports={artifact_identity["defined_exports"]} '
        f'exports_verified={artifact_identity["exports_verified"]} '
        f'requested_client={artifact_identity.get("requested_client")} '
        f'requested_library={artifact_identity.get("requested_library")} '
        f'resolved_gdextension_library={artifact_identity.get("resolved_gdextension_library")} '
        f'used_controlled_stage_copy={artifact_identity.get("used_controlled_stage_copy")} '
        f'net={net_ifaces}',
        flush=True,
    )

    all_results: list[dict] = []
    rebuilt_runtimes: list[dict] = []
    try:
        with client_ctx as (client_dir, expected_rebuilt_so):
            with pair(client_dir) as (work, original, rebuilt):
                script_path = work / 'room_truth.gd'
                script_path.write_text(ROOM_TRUTH_GD, encoding='utf-8')
                if args.suite in ('all', 'victory'):
                    res_a, rt_a = run_suite_a(
                        work, original, rebuilt, script_path,
                        orig_so_sha=orig_so_sha,
                        client_dir=client_dir,
                        rebuilt_so=expected_rebuilt_so,
                        rebuilt_so_sha=identity['sha256'],
                    )
                    all_results.extend(res_a)
                    rebuilt_runtimes.extend(rt_a)
                if args.suite in ('all', 'play'):
                    res_b, rt_b = run_suite_b(
                        work, original, rebuilt, script_path,
                        orig_so_sha=orig_so_sha,
                        client_dir=client_dir,
                        rebuilt_so=expected_rebuilt_so,
                        rebuilt_so_sha=identity['sha256'],
                    )
                    all_results.extend(res_b)
                    rebuilt_runtimes.extend(rt_b)
    except (pilot.PlayerBuildIdentityError, pilot.NetworkIsolationError, FileNotFoundError) as exc:
        print(f'[room-truth] ERROR: {exc}', file=sys.stderr, flush=True)
        return 1

    if not rebuilt_runtimes:
        print('[room-truth] ERROR: no rebuilt probes executed', file=sys.stderr, flush=True)
        return 1
    loaded_paths = {rt['actual_loaded_so_path'] for rt in rebuilt_runtimes}
    loaded_shas = {rt['actual_loaded_so_sha256'] for rt in rebuilt_runtimes}
    if len(loaded_paths) != 1 or loaded_shas != {identity['sha256']}:
        print(
            f'[room-truth] ERROR: inconsistent runtime loaded libraries across probes: '
            f'paths={sorted(loaded_paths)} shas={sorted(loaded_shas)}',
            file=sys.stderr,
            flush=True,
        )
        return 1
    artifact_identity.update(rebuilt_runtimes[0])
    artifact_identity['runtime_verified_probes'] = len(rebuilt_runtimes)
    print(
        '[room-truth] RUNTIME_VERIFIED '
        f'actual_loaded_so_path={artifact_identity["actual_loaded_so_path"]} '
        f'actual_loaded_so_sha256={artifact_identity["actual_loaded_so_sha256"]} '
        f'runtime_classdb_dev_diagnostics={artifact_identity["runtime_classdb_dev_diagnostics"]} '
        f'runtime_maps_verified={artifact_identity["runtime_maps_verified"]} '
        f'probes={artifact_identity["runtime_verified_probes"]}',
        flush=True,
    )

    passed = [r for r in all_results if r['match']]
    failed = [r for r in all_results if not r['match']]
    report = {
        'orig_so_sha256': orig_so_sha,
        'pck_sha256': pck_sha,
        'net_interfaces': net_ifaces,
        'artifact_identity': artifact_identity,
        'suite': args.suite,
        'total_cases': len(all_results),
        'passed_cases': len(passed),
        'failed_cases': len(failed),
        'ok': len(failed) == 0,
        'results': all_results,
    }
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    if args.emit_json:
        print(json.dumps(report, indent=2, sort_keys=True), flush=True)

    status = 'PASS' if report['ok'] else 'FAIL'
    failed_names = [f"{r['suite']}:{r['case']}" for r in failed]
    print(
        f'[room-truth] {status} ({len(passed)}/{len(all_results)} fixed-input cases matched'
        + (f'; failed={failed_names}' if failed_names else '')
        + ')',
        flush=True,
    )
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
