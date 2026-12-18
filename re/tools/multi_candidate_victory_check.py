#!/usr/bin/env python3
"""Standalone multi-candidate endgame victory verification (Linux 2.0.60 vs rebuilt player-build).

Runs two fixed-input loopback TCP room scenarios inside a private loopback-only
network namespace (`godot_pair.pair` + `dual_end_pilot.verify_loopback_only_net`
+ `dual_end_pilot.verify_player_build_so`):

  1. `multi_winner`: 4 Team 1 winning players (70 blue, 78 red, 76 yellow, 84 green)
     plus Team 2 player 73 (pink) and soldiers with conflicting cosmetics.
     Asserts exact member set {blue, red, yellow, green} (no duplicates/missing),
     exact 4 contiguous visible slots (slots 1..4 visible, slots 5..10 hidden),
     exact own-ID cosmetics per winner, and exact banner (`Team 1 Victory!`, `YOU WON`).
  2. `target_fallback`: 0 Team 2 players, lower-ID Team 1 soldier 71 (yellow), and
     3 Team 2 positioned target entities (74 blue, 80 green, 87 red).
     Asserts exact 1-slot fallback chosen from {blue, red, green} (slots 2..10 hidden),
     null face/hat textures, and exact banner (`Team 2 Victory!`, `YOU lOST`).

Cross-process assertions enforce only deterministic structural and evidence invariants
(identical fixed inputs, valid member/slot sets, own-ID cosmetics) without flaky
randomness or cross-process HashMap order thresholds, while transparently printing
raw per-round observed orders and `raw_inputs_sha256`.
"""
from __future__ import annotations

import argparse
import collections
import configparser
from contextlib import nullcontext
import hashlib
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

WORK_BASE = REPO_ROOT / '.agent-work/multi-candidate-victory'

MULTI_WINNER_IDS = {
    'blue': 70,
    'red': 78,
    'yellow': 76,
    'green': 84,
}

TARGET_FALLBACK_IDS = {
    'blue': 74,
    'green': 80,
    'red': 87,
}

MULTI_VICTORY_GD = r'''extends SceneTree
## Fixed-input loopback TCP probe for multi-winner and multi-target fallback endgame popups.

var scene
var play
var net := TCPServer.new()
var peer: StreamPeerTCP
var pending := PackedByteArray()
var rx_kinds: Array = []
var scripted_frames: Array = []

func _initialize():
	start.call_deferred()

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

func connect_loopback_room() -> bool:
	scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
	root.add_child(scene)
	current_scene = scene
	play = scene.find_child("PlayScreen", true, false)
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

func collect_slots(popup) -> Array:
	var slots := []
	for n in range(1, 11):
		var row = popup.find_child("VictoryPlayerContainer%d" % n, true, false)
		var items := []
		for key in ["SkinIcon", "FaceIcon", "HatIcon"]:
			var icon = row.find_child(key, true, false) if row else null
			items.append(icon.texture.resource_path.get_file().get_basename() if (icon and icon.texture) else null)
		slots.append({
			"slot": n,
			"visible": row.is_visible_in_tree() if row else false,
			"skin": items[0],
			"face": items[1],
			"hat": items[2],
		})
	return slots

func finish() -> void:
	if peer != null:
		peer.disconnect_from_host()
	net.stop()
	if scene != null:
		scene.queue_free()
	await create_timer(0.15).timeout
	print("DONE")
	quit(0)

func run_multi_winner() -> void:
	var extra := [[78, "red"], [76, "yellow"], [84, "green"]]
	var setup := [
		{"NewConnection": {"connection_id": 11}},
		{"TurnModeInfo": {"turn_mode": "SimultaneousTurns"}},
		{"GameNameInfo": {"game_name": "Multi winner truth"}},
		{"AxisModeInfo": {"axis_mode": "EveryUnit"}},
		{"FunctionModeInfo": {"function_mode": "NormalFunction"}},
		{"TimeModeInfo": {"time_mode": "Timer1m"}},
		{"GameStateInfo": {"game_state": "Setup"}},
		{"PlayerInfo": {"player_id": 70, "connection_id": 11}},
		{"PlayerInfo": {"player_id": 73, "connection_id": 12}},
		{"TeamInfo": {"entity_id": 70, "team": "Team1"}},
		{"TeamInfo": {"entity_id": 73, "team": "Team2"}},
	]
	for e in extra:
		setup.append({"PlayerInfo": {"player_id": e[0], "connection_id": e[0] + 20}})
		setup.append({"TeamInfo": {"entity_id": e[0], "team": "Team1"}})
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
		{"SkinGraphicsInfo": {"entity_id": 71, "graphics_str": "purple"}},
		{"FaceGraphicsInfo": {"entity_id": 71, "graphics_str": "cat_eyes"}},
		{"HatGraphicsInfo": {"entity_id": 71, "graphics_str": "crown"}},
		{"SkinGraphicsInfo": {"entity_id": 70, "graphics_str": "blue"}},
		{"FaceGraphicsInfo": {"entity_id": 70, "graphics_str": "regular_eyes"}},
		{"HatGraphicsInfo": {"entity_id": 70, "graphics_str": "soldier_helmet"}},
		{"SkinGraphicsInfo": {"entity_id": 73, "graphics_str": "pink"}},
		{"SkinGraphicsInfo": {"entity_id": 74, "graphics_str": "pink"}},
	]
	for idx in extra.size():
		var e = extra[idx]
		var sid = e[0] + 1
		var pos := {"entity_id": sid, "pos_x": -5.0 - idx, "pos_y": 2.0 + idx, "radius": 0.4}
		initial_entities.append(pos)
		turn.append({"SoldierInfo": {"soldier_id": sid, "player_id": e[0]}})
		turn.append({"TeamInfo": {"entity_id": sid, "team": "Team1"}})
		turn.append({"PosInfo": pos})
		turn.append({"LifeInfo": {"entity_id": sid, "alive": true}})
		turn.append({"SkinGraphicsInfo": {"entity_id": e[0], "graphics_str": e[1]}})
		turn.append({"SkinGraphicsInfo": {"entity_id": sid, "graphics_str": "purple"}})
		turn.append({"FaceGraphicsInfo": {"entity_id": sid, "graphics_str": "cat_eyes"}})
		turn.append({"HatGraphicsInfo": {"entity_id": sid, "graphics_str": "crown"}})
	send_frames(turn)
	await pause_for(300)
	var start_visible: bool = play.is_visible_in_tree()

	send_frames([
		{"LifeInfo": {"entity_id": 74, "alive": false}},
		{"GameStateInfo": {"game_state": "EndingGame"}},
	])
	await pause_for(400)

	var popup = scene.find_child("EndGamePopUp", true, false)
	var team_label = popup.find_child("TeamVictoryLabel", true, false)
	var self_label = popup.find_child("SelfVictoryLabel", true, false)
	var report := {
		"suite": "multi_winner",
		"handshake_kinds": rx_kinds,
		"raw_inputs": {
			"initial_entities": initial_entities,
			"submitted_expressions": [],
			"scripted_frames": scripted_frames,
		},
		"start_visible": start_visible,
		"popup_visible": popup.is_visible_in_tree(),
		"team_label": team_label.text if team_label else null,
		"self_label": self_label.text if self_label else null,
		"slots": collect_slots(popup),
	}
	print("MCV_REPORT ", JSON.stringify(report))

func run_target_fallback() -> void:
	var setup := [
		{"NewConnection": {"connection_id": 11}},
		{"TurnModeInfo": {"turn_mode": "SimultaneousTurns"}},
		{"GameNameInfo": {"game_name": "Target fallback truth"}},
		{"AxisModeInfo": {"axis_mode": "EveryUnit"}},
		{"FunctionModeInfo": {"function_mode": "NormalFunction"}},
		{"TimeModeInfo": {"time_mode": "Timer1m"}},
		{"GameStateInfo": {"game_state": "Setup"}},
		{"PlayerInfo": {"player_id": 70, "connection_id": 11}},
		{"TeamInfo": {"entity_id": 70, "team": "Team1"}},
	]
	send_frames(setup)
	await pause_for(160)

	var initial_entities := [
		{"entity_id": 71, "pos_x": -4.0, "pos_y": 0.0, "radius": 0.4},
		{"entity_id": 74, "pos_x": 4.0, "pos_y": 0.0, "radius": 0.4},
	]
	var turn := [
		{"SoldierInfo": {"soldier_id": 71, "player_id": 70}},
		{"TargetInfo": {"target_id": 74}},
		{"TeamInfo": {"entity_id": 71, "team": "Team1"}},
		{"TeamInfo": {"entity_id": 74, "team": "Team2"}},
		{"PosInfo": initial_entities[0]},
		{"PosInfo": initial_entities[1]},
		{"LifeInfo": {"entity_id": 71, "alive": true}},
		{"LifeInfo": {"entity_id": 74, "alive": true}},
		{"TurnInfo": {"player_id": 70, "soldier_id": 71}},
		{"FunctionInfo": {"owner_id": 71, "function": "6", "corrected_function": null}},
		{"GameStateInfo": {"game_state": "WaitingForFunctions"}},
		{"SkinGraphicsInfo": {"entity_id": 70, "graphics_str": "yellow"}},
		{"SkinGraphicsInfo": {"entity_id": 71, "graphics_str": "yellow"}},
		{"FaceGraphicsInfo": {"entity_id": 71, "graphics_str": "regular_eyes"}},
		{"HatGraphicsInfo": {"entity_id": 71, "graphics_str": "soldier_helmet"}},
		{"SkinGraphicsInfo": {"entity_id": 74, "graphics_str": "blue"}},
	]
	for e in [[87, "red", 1.0], [80, "green", 3.0]]:
		var pos := {"entity_id": e[0], "pos_x": 6.0, "pos_y": e[2], "radius": 0.4}
		initial_entities.append(pos)
		turn.append({"TargetInfo": {"target_id": e[0]}})
		turn.append({"TeamInfo": {"entity_id": e[0], "team": "Team2"}})
		turn.append({"PosInfo": pos})
		turn.append({"LifeInfo": {"entity_id": e[0], "alive": true}})
		turn.append({"SkinGraphicsInfo": {"entity_id": e[0], "graphics_str": e[1]}})
	send_frames(turn)
	await pause_for(300)
	var start_visible: bool = play.is_visible_in_tree()

	send_frames([
		{"LifeInfo": {"entity_id": 71, "alive": false}},
		{"GameStateInfo": {"game_state": "EndingGame"}},
	])
	await pause_for(400)

	var popup = scene.find_child("EndGamePopUp", true, false)
	var team_label = popup.find_child("TeamVictoryLabel", true, false)
	var self_label = popup.find_child("SelfVictoryLabel", true, false)
	var report := {
		"suite": "target_fallback",
		"handshake_kinds": rx_kinds,
		"raw_inputs": {
			"initial_entities": initial_entities,
			"submitted_expressions": [],
			"scripted_frames": scripted_frames,
		},
		"start_visible": start_visible,
		"popup_visible": popup.is_visible_in_tree(),
		"team_label": team_label.text if team_label else null,
		"self_label": self_label.text if self_label else null,
		"slots": collect_slots(popup),
	}
	print("MCV_REPORT ", JSON.stringify(report))

func start():
	var mode := OS.get_environment("MCV_MODE")
	if not await connect_loopback_room():
		return
	if mode == "multi_winner":
		await run_multi_winner()
	elif mode == "target_fallback":
		await run_target_fallback()
	else:
		stop_test("unknown MCV_MODE: " + mode)
		return
	await finish()
'''


def _canonical_sha256(obj: object) -> str:
    encoded = json.dumps(obj, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def _verify_client_gdextension_binding(client_dir: Path) -> None:
    ext_files = sorted(client_dir.glob('*.gdextension'))
    if not ext_files:
        raise pilot.PlayerBuildIdentityError(
            f'client directory has no .gdextension manifest: {client_dir}'
        )
    expected_target = 'res://libgw2_rebuild.so'
    for ext_file in ext_files:
        parser = configparser.ConfigParser()
        parser.read(ext_file, encoding='utf-8')
        if not parser.has_section('libraries'):
            raise pilot.PlayerBuildIdentityError(
                f'{ext_file} missing [libraries] section'
            )
        for key in ('linux.debug.x86_64', 'linux.release.x86_64'):
            raw = parser.get('libraries', key, fallback='').strip().strip('"').strip("'")
            if raw != expected_target:
                raise pilot.PlayerBuildIdentityError(
                    f'{ext_file}: [libraries] {key}={raw!r} does not bind to {expected_target!r}'
                )
    ext_list = client_dir / '.godot/extension_list.cfg'
    if ext_list.is_file():
        entries = [
            line.strip()
            for line in ext_list.read_text(encoding='utf-8').splitlines()
            if line.strip()
        ]
        allowed = {f'res://{ext_file.name}' for ext_file in ext_files}
        extra = [e for e in entries if e not in allowed]
        if extra:
            raise pilot.PlayerBuildIdentityError(
                f'{ext_list} lists unexpected GDExtension entries: {extra}'
            )


def _resolve_client_and_identity(
    *,
    client_arg: Path | None,
    rebuilt_so_arg: Path | None,
    no_build: bool,
    orig_so_sha: str,
):
    if client_arg is not None:
        client_dir = client_arg.resolve()
        _verify_client_gdextension_binding(client_dir)
        so_path = client_dir / 'libgw2_rebuild.so'
        identity = pilot.verify_player_build_so(so_path)
        if identity['sha256'] == orig_so_sha:
            raise pilot.PlayerBuildIdentityError(
                f'rebuilt .so matches original Linux 2.0.60 sha256 ({orig_so_sha})'
            )
        artifact_identity = pilot.build_artifact_identity(
            identity, source='explicit_client_dir', strict_rebuilt_sha=False,
        )
        return nullcontext(client_dir), identity, artifact_identity

    so_path, source = pilot.resolve_rebuilt_so(rebuilt_so_arg, no_build=no_build)
    identity = pilot.verify_player_build_so(so_path)
    if identity['sha256'] == orig_so_sha:
        raise pilot.PlayerBuildIdentityError(
            f'rebuilt .so matches original Linux 2.0.60 sha256 ({orig_so_sha})'
        )
    artifact_identity = pilot.build_artifact_identity(
        identity, source=source, strict_rebuilt_sha=False,
    )

    class _StagedClient:
        def __enter__(self):
            WORK_BASE.mkdir(parents=True, exist_ok=True)
            self._tmp = tempfile.TemporaryDirectory(dir=WORK_BASE, prefix='stage-')
            work = Path(self._tmp.name).resolve()
            return pilot.stage_rebuilt(work, so_path)

        def __exit__(self, exc_type, exc, tb):
            self._tmp.cleanup()
            return False

    return _StagedClient(), identity, artifact_identity


def _run_probe(
    work: Path,
    program: list,
    script_path: Path,
    *,
    tag: str,
    mode: str,
) -> dict:
    home = work / f'home-{tag}'
    env = dict(isolated_home(home), MCV_MODE=mode)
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
        json.loads(line[len('MCV_REPORT '):])
        for line in lines
        if line.startswith('MCV_REPORT ')
    ]
    bad = [
        line for line in lines
        if any(tok in line for tok in ('ERROR:', 'panicked at', 'FAIL '))
    ]
    if proc.returncode != 0 or 'DONE' not in lines or len(reports) != 1 or bad:
        raise RuntimeError(
            f'probe failed for {tag} (rc={proc.returncode}):\n' + proc.stdout[-2000:]
        )
    rep = reports[0]
    handshake = set(rep.get('handshake_kinds') or [])
    required = {'NewConnectionRequest', 'NewPlayerRequest', 'TickRequest'}
    if not (required <= handshake):
        raise RuntimeError(f'incomplete handshake in {tag}: {sorted(handshake)}')
    return rep


def _validate_multi_winner_report(side: str, round_idx: int, rep: dict) -> tuple[int, ...]:
    prefix = f'multi_winner round={round_idx} side={side}'
    if rep.get('start_visible') is not True:
        raise AssertionError(f'{prefix}: PlayScreen was not visible before ending')
    if rep.get('popup_visible') is not True:
        raise AssertionError(f'{prefix}: EndGamePopUp was not visible')
    if rep.get('team_label') != 'Team 1 Victory!':
        raise AssertionError(f'{prefix}: team_label={rep.get("team_label")!r}')
    if rep.get('self_label') != 'YOU WON':
        raise AssertionError(f'{prefix}: self_label={rep.get("self_label")!r}')

    slots = rep.get('slots') or []
    if len(slots) != 10:
        raise AssertionError(f'{prefix}: expected 10 slots, got {len(slots)}')

    visible_slots = [s for s in slots if s['visible']]
    hidden_slots = [s for s in slots if not s['visible']]
    if [s['slot'] for s in visible_slots] != [1, 2, 3, 4]:
        raise AssertionError(
            f'{prefix}: expected contiguous visible slots [1, 2, 3, 4], got {[s["slot"] for s in visible_slots]}'
        )
    if [s['slot'] for s in hidden_slots] != [5, 6, 7, 8, 9, 10]:
        raise AssertionError(
            f'{prefix}: expected hidden slots [5..10], got {[s["slot"] for s in hidden_slots]}'
        )
    for s in hidden_slots:
        if (s['skin'], s['face'], s['hat']) != (None, None, None):
            raise AssertionError(f'{prefix}: hidden slot {s["slot"]} retained textures: {s}')

    skins = [s['skin'] for s in visible_slots]
    if sorted(str(x) for x in skins) != sorted(MULTI_WINNER_IDS.keys()) or len(set(skins)) != 4:
        raise AssertionError(
            f'{prefix}: expected exact member set {sorted(MULTI_WINNER_IDS.keys())}, got {skins!r}'
        )

    for s in visible_slots:
        if s['skin'] == 'blue':
            if (s['face'], s['hat']) != ('regular_eyes', 'soldier_helmet'):
                raise AssertionError(
                    f'{prefix}: blue winner (70) cosmetics mismatch in slot {s["slot"]}: {s}'
                )
        else:
            if (s['face'], s['hat']) != (None, None):
                raise AssertionError(
                    f'{prefix}: winner {s["skin"]} leaked soldier face/hat in slot {s["slot"]}: {s}'
                )

    return tuple(MULTI_WINNER_IDS[s['skin']] for s in visible_slots)


def _validate_target_fallback_report(side: str, round_idx: int, rep: dict) -> int:
    prefix = f'target_fallback round={round_idx} side={side}'
    if rep.get('start_visible') is not True:
        raise AssertionError(f'{prefix}: PlayScreen was not visible before ending')
    if rep.get('popup_visible') is not True:
        raise AssertionError(f'{prefix}: EndGamePopUp was not visible')
    if rep.get('team_label') != 'Team 2 Victory!':
        raise AssertionError(f'{prefix}: team_label={rep.get("team_label")!r}')
    if rep.get('self_label') != 'YOU lOST':
        raise AssertionError(f'{prefix}: self_label={rep.get("self_label")!r}')

    slots = rep.get('slots') or []
    if len(slots) != 10:
        raise AssertionError(f'{prefix}: expected 10 slots, got {len(slots)}')

    visible_slots = [s for s in slots if s['visible']]
    hidden_slots = [s for s in slots if not s['visible']]
    if [s['slot'] for s in visible_slots] != [1]:
        raise AssertionError(
            f'{prefix}: expected single visible slot [1], got {[s["slot"] for s in visible_slots]}'
        )
    if [s['slot'] for s in hidden_slots] != list(range(2, 11)):
        raise AssertionError(
            f'{prefix}: expected hidden slots [2..10], got {[s["slot"] for s in hidden_slots]}'
        )
    for s in hidden_slots:
        if (s['skin'], s['face'], s['hat']) != (None, None, None):
            raise AssertionError(f'{prefix}: hidden slot {s["slot"]} retained textures: {s}')

    slot1 = visible_slots[0]
    skin = slot1['skin']
    if skin not in TARGET_FALLBACK_IDS:
        raise AssertionError(
            f'{prefix}: slot 1 skin={skin!r} not in allowed fallback set {sorted(TARGET_FALLBACK_IDS)}'
        )
    if (slot1['face'], slot1['hat']) != (None, None):
        raise AssertionError(f'{prefix}: slot 1 target leaked face/hat: {slot1}')
    return TARGET_FALLBACK_IDS[skin]


def run_multi_winner_suite(
    work: Path,
    original: list,
    rebuilt: list,
    script_path: Path,
    rounds: int,
) -> dict:
    seen = {'original': collections.Counter(), 'rebuilt': collections.Counter()}
    hashes: set[str] = set()
    round_rows: list[dict] = []

    print(
        f'[multi-victory] Suite multi_winner inputs={MULTI_WINNER_IDS} rounds={rounds}',
        flush=True,
    )
    for idx in range(1, rounds + 1):
        orig_rep = _run_probe(
            work, original, script_path,
            tag=f'mw-{idx}-orig', mode='multi_winner',
        )
        rebuilt_rep = _run_probe(
            work, rebuilt, script_path,
            tag=f'mw-{idx}-rebuilt', mode='multi_winner',
        )
        pilot.verify_fixed_input_pair(
            orig_rep['raw_inputs'],
            rebuilt_rep['raw_inputs'],
            require_expressions=False,
            raise_on_mismatch=True,
        )
        orig_order = _validate_multi_winner_report('original', idx, orig_rep)
        rebuilt_order = _validate_multi_winner_report('rebuilt', idx, rebuilt_rep)
        seen['original'][orig_order] += 1
        seen['rebuilt'][rebuilt_order] += 1
        hashes.add(_canonical_sha256(orig_rep['raw_inputs']))
        hashes.add(_canonical_sha256(rebuilt_rep['raw_inputs']))
        round_rows.append({
            'round': idx,
            'original_order': list(orig_order),
            'rebuilt_order': list(rebuilt_order),
        })
        print(
            f'  round {idx}: original={orig_order} rebuilt={rebuilt_order}',
            flush=True,
        )

    if len(hashes) != 1:
        raise AssertionError(f'multi_winner raw_inputs_sha256 drifted across runs: {sorted(hashes)}')
    raw_sha = next(iter(hashes))
    sorted_key = tuple(sorted(MULTI_WINNER_IDS.values()))
    summary = {
        'suite': 'multi_winner',
        'inputs': dict(MULTI_WINNER_IDS),
        'rounds': rounds,
        'raw_inputs_sha256': raw_sha,
        'per_round': round_rows,
        'original_unique_orders': len(seen['original']),
        'rebuilt_unique_orders': len(seen['rebuilt']),
        'original_sorted_count': seen['original'][sorted_key],
        'rebuilt_sorted_count': seen['rebuilt'][sorted_key],
        'ok': True,
    }
    print(
        f'[multi-victory] multi_winner PASS raw_inputs_sha256={raw_sha} '
        f'unique_orders=({summary["original_unique_orders"]},{summary["rebuilt_unique_orders"]}) '
        f'sorted_count=({summary["original_sorted_count"]},{summary["rebuilt_sorted_count"]})',
        flush=True,
    )
    return summary


def run_target_fallback_suite(
    work: Path,
    original: list,
    rebuilt: list,
    script_path: Path,
    rounds: int,
) -> dict:
    counts = {'original': collections.Counter(), 'rebuilt': collections.Counter()}
    hashes: set[str] = set()
    round_rows: list[dict] = []

    print(
        f'[multi-victory] Suite target_fallback inputs={TARGET_FALLBACK_IDS} rounds={rounds}',
        flush=True,
    )
    for idx in range(1, rounds + 1):
        orig_rep = _run_probe(
            work, original, script_path,
            tag=f'tf-{idx}-orig', mode='target_fallback',
        )
        rebuilt_rep = _run_probe(
            work, rebuilt, script_path,
            tag=f'tf-{idx}-rebuilt', mode='target_fallback',
        )
        pilot.verify_fixed_input_pair(
            orig_rep['raw_inputs'],
            rebuilt_rep['raw_inputs'],
            require_expressions=False,
            raise_on_mismatch=True,
        )
        orig_choice = _validate_target_fallback_report('original', idx, orig_rep)
        rebuilt_choice = _validate_target_fallback_report('rebuilt', idx, rebuilt_rep)
        counts['original'][orig_choice] += 1
        counts['rebuilt'][rebuilt_choice] += 1
        hashes.add(_canonical_sha256(orig_rep['raw_inputs']))
        hashes.add(_canonical_sha256(rebuilt_rep['raw_inputs']))
        round_rows.append({
            'round': idx,
            'original_choice': orig_choice,
            'rebuilt_choice': rebuilt_choice,
        })
        print(
            f'  round {idx}: original={orig_choice} rebuilt={rebuilt_choice}',
            flush=True,
        )

    if len(hashes) != 1:
        raise AssertionError(f'target_fallback raw_inputs_sha256 drifted across runs: {sorted(hashes)}')
    raw_sha = next(iter(hashes))
    summary = {
        'suite': 'target_fallback',
        'inputs': dict(TARGET_FALLBACK_IDS),
        'rounds': rounds,
        'raw_inputs_sha256': raw_sha,
        'per_round': round_rows,
        'original_counts': {str(k): v for k, v in sorted(counts['original'].items())},
        'rebuilt_counts': {str(k): v for k, v in sorted(counts['rebuilt'].items())},
        'ok': True,
    }
    print(
        f'[multi-victory] target_fallback PASS raw_inputs_sha256={raw_sha} '
        f'counts_original={dict(sorted(counts["original"].items()))} '
        f'counts_rebuilt={dict(sorted(counts["rebuilt"].items()))}',
        flush=True,
    )
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--client',
        type=Path,
        default=None,
        help='Path to an already-imported client directory (validates gdextension + libgw2_rebuild.so)',
    )
    parser.add_argument(
        '--rebuilt-so',
        type=Path,
        default=None,
        help='Path to rebuilt player-build libgw2_rebuild.so (validated via ELF + nm -D, then staged)',
    )
    parser.add_argument(
        '--no-build',
        action='store_true',
        help='Reuse an existing release libgw2_rebuild.so without cargo build',
    )
    parser.add_argument(
        '--rounds',
        type=int,
        default=4,
        help='Number of independent process rounds per suite (default: 4)',
    )
    parser.add_argument(
        '--suite',
        choices=('all', 'multi_winner', 'target_fallback'),
        default='all',
        help='Which multi-candidate suite(s) to run (default: all)',
    )
    parser.add_argument(
        '--json',
        dest='emit_json',
        action='store_true',
        help='Print full JSON report to stdout',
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
    if args.rounds < 1:
        parser.error('--rounds must be >= 1')

    try:
        net_ifaces = pilot.verify_loopback_only_net()
        orig_so_sha, pck_sha = pilot.verify_original_assets()
        client_ctx, identity, artifact_identity = _resolve_client_and_identity(
            client_arg=args.client,
            rebuilt_so_arg=args.rebuilt_so,
            no_build=args.no_build,
            orig_so_sha=orig_so_sha,
        )
    except (pilot.PlayerBuildIdentityError, pilot.NetworkIsolationError, FileNotFoundError) as exc:
        print(f'[multi-victory] ERROR: {exc}', file=sys.stderr, flush=True)
        return 1

    print(
        '[multi-victory] ARTIFACT_IDENTITY '
        f'path={identity["path"]} sha256={identity["sha256"]} '
        f'source={artifact_identity["rebuilt_so_source"]} '
        f'exports={artifact_identity["defined_exports"]} '
        f'net={net_ifaces}',
        flush=True,
    )

    suites: list[dict] = []
    with client_ctx as client_dir:
        with pair(client_dir) as (work, original, rebuilt):
            script_path = work / 'multi_candidate_victory.gd'
            script_path.write_text(MULTI_VICTORY_GD, encoding='utf-8')
            if args.suite in ('all', 'multi_winner'):
                suites.append(
                    run_multi_winner_suite(work, original, rebuilt, script_path, args.rounds)
                )
            if args.suite in ('all', 'target_fallback'):
                suites.append(
                    run_target_fallback_suite(work, original, rebuilt, script_path, args.rounds)
                )

    report = {
        'orig_so_sha256': orig_so_sha,
        'pck_sha256': pck_sha,
        'net_interfaces': net_ifaces,
        'artifact_identity': artifact_identity,
        'rounds': args.rounds,
        'suites': suites,
        'ok': all(s['ok'] for s in suites),
    }
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    if args.emit_json:
        print(json.dumps(report, indent=2, sort_keys=True), flush=True)

    print(
        f'[multi-victory] PASS ({len(suites)}/{len(suites)} suites, {args.rounds} rounds each)',
        flush=True,
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
