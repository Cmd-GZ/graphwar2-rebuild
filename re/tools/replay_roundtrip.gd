extends SceneTree
## Run via tools/live_replay_check.py with a new disposable Godot user directory.

const REPLAYS := "user://replays/"

func _initialize():
	run.call_deferred()

func wait_for(scene: Node, state: String) -> bool:
	var deadline := Time.get_ticks_msec() + 20000
	while Time.get_ticks_msec() < deadline:
		await process_frame
		var snapshot: Dictionary = scene.live_state_snapshot()
		if snapshot.get("game_state") == state and (state != "WaitingForFunctions" or snapshot.get("can_fire", false)):
			return true
	return false

func names() -> PackedStringArray:
	if not DirAccess.dir_exists_absolute(REPLAYS):
		return PackedStringArray()
	return DirAccess.get_files_at(REPLAYS)

# The headless client reads the untouched frozen directory, including its two
# manifest files. The expected row strings come from the original controller.
func list_rows(scene: Node, directory: String) -> Array:
	var names_on_disk := DirAccess.get_files_at(directory)
	names_on_disk.reverse()
	scene.replay_set_scan_dir(directory)
	for pending in range(names_on_disk.size(), 0, -1):
		if scene.replay_pending_count() != pending:
			push_error("unexpected replay queue size, expected %s" % pending)
			return []
		await process_frame
	await process_frame
	var box := scene.find_child("ReplaysContainer", true, false)
	if scene.replay_pending_count() != 0 or not box or box.get_child_count() != scene.replay_entry_count():
		return []
	var rows := box.get_children()
	var index := 0
	for row in rows:
		var file: String = row.get_meta("replay_file")
		while index < names_on_disk.size() and names_on_disk[index] != file:
			index += 1
		if index == names_on_disk.size():
			return []
		index += 1
	return rows

func check_rows(scene: Node, home: String) -> bool:
	var snapshot := OS.get_environment("GW2_SCREEN_SNAPSHOT")
	if not snapshot.is_empty():
		var truth: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(home + "/rows.json"))
		var rows: Array = await list_rows(scene, snapshot)
		if rows.size() != truth.size():
			return false
		for row in rows:
			var name: String = row.get_meta("replay_file")
			var time_button: Button = row.find_child("TimeModeButton", true, false)
			if not truth.has(name) or time_button == null:
				return false
			var fields: Array = truth[name]
			if row.find_child("ReplayName", true, false).text != fields[0] or row.find_child("GameName", true, false).text != fields[1]:
				return false
			if fields[2] == null:
				if not time_button.text.is_empty() or time_button.icon == null:
					return false
			elif time_button.text != fields[2] or time_button.icon != null:
				return false
			for key in ["AxisModeButton", "FunctionModeButton", "TurnModeButton"]:
				if row.find_child(key, true, false).icon == null:
					return false
			truth.erase(name)
		if not truth.is_empty():
			return false
		print("REPLAY_ROWS ", rows.size())

	# Only these two throwaway files can be replaced or moved. Retain the
	# existing row buttons, then change their files before the clicks.
	var dir := home + "/menu"
	var small: Array = await list_rows(scene, dir)
	if small.size() != 2:
		return false
	var buttons := {}
	for row in small:
		var file: String = row.get_meta("replay_file")
		var limit: Button = row.find_child("TimeModeButton", true, false)
		if limit.icon != null or limit.text != ("0" if file == "zero" else "4294967295"):
			return false
		buttons[file] = row.find_child("PlayReplayButton", true, false)
	if DirAccess.rename_absolute(dir + "/zero", home + "/old") != OK:
		return false
	if DirAccess.rename_absolute(home + "/replace", dir + "/zero") != OK:
		return false
	buttons.zero.emit_signal("pressed")
	await process_frame
	if scene.live_state_snapshot().get("replay_event_count", -1) != 1:
		return false
	scene.live_disconnect()
	if DirAccess.rename_absolute(dir + "/limit", home + "/moved") != OK:
		return false
	buttons.zero.emit_signal("pressed")
	buttons.limit.emit_signal("pressed")
	# Both responses must be consumed before the next backend frame.
	await process_frame
	var snap: Dictionary = scene.live_state_snapshot()
	if not snap.get("is_replay", false) or snap.get("replay_event_count", -1) != 0:
		return false
	if scene.replay_selected_path() != dir + "/limit":
		return false
	scene.live_disconnect()
	scene.replay_set_scan_dir("")
	await process_frame
	print("REPLAY_CALLBACKS_READY")
	return true

func check(scene: Node) -> bool:
	print("FIRST_SCAN_BEGIN")
	scene.replay_update()
	print("FIRST_SCAN_END")
	if not scene.replay_control_mounted() or scene.replay_pending_count() != 0:
		return false
	if DirAccess.dir_exists_absolute(REPLAYS) or scene.replay_entry_count() != 0:
		return false
	if not scene.live_start_campaign(7) or not await wait_for(scene, "WaitingForFunctions"):
		return false
	if not names().is_empty():
		return false
	# Level 7 has a one-turn limit. A win or a loss ends the game.
	if not scene.live_fire_expression("20*x") or not await wait_for(scene, "EndingGame"):
		return false
	var files := names()
	if files.size() != 1:
		return false
	var path := REPLAYS + files[0]
	print("AUTO ", files[0])
	scene.live_disconnect()
	if not scene.live_start_replay_path(path):
		return false
	# Replay has no recorder, so exiting it must leave the file untouched.
	await process_frame
	scene.dispatch_button_command("exit_play")
	await process_frame
	if scene.live_client_active() or names() != files:
		return false
	# Real filenames use whole seconds. Keep the two saves distinct.
	while int(Time.get_unix_time_from_system()) <= files[0].to_int():
		await process_frame
	if not scene.live_start_campaign(0) or not await wait_for(scene, "WaitingForFunctions"):
		return false
	scene.dispatch_button_command("exit_play")
	await process_frame
	var latest := names()
	if scene.live_client_active() or latest.size() != 2 or not latest.has(files[0]):
		return false
	for file in latest:
		if file != files[0]:
			print("EXIT ", file)
			if not scene.live_start_replay_path(REPLAYS + file):
				return false
			scene.live_disconnect()
	return true

# Exercise the actual Control below the plane. The last event sets checkpoint 1,
# so opening dispatches tick 0 and freezes before either group is due.
func check_effects(scene: Node) -> bool:
	var plane := scene.find_child("GraphwarPlane", true, false)
	if plane == null:
		return false
	var fx := plane.call("effect_drawer") as Control
	if not fx:
		return false
	var text := '{"tick":0,"event":{"EffectInfo":{"effect_id":7301,"effect_type":"DeathEffect","pos_x":-2.5,"pos_y":4.0,"start_tick":3}}}\n'
	text += '{"tick":1,"event":{"EffectInfo":{"effect_id":7302,"effect_type":"SparkEffect","pos_x":1.0,"pos_y":-2.0,"start_tick":12}}}\n'
	if not scene.live_start_replay_text(text):
		return false
	await process_frame
	await process_frame
	if fx.now_tick() != 1 or not fx.group_ids().is_empty() or fx.scheduled_count() < 1:
		push_error("waiting at tick 1: %s %s %s" % [fx.now_tick(), fx.group_ids(), fx.scheduled_count()])
		return false
	var steps: int = fx.actual_particle_tick_steps()
	if scene.live_replay_step_ticks(2) != 2 or fx.actual_particle_tick_steps() != steps + 2:
		return false
	# Construction is deferred until _process, even when both ticks arrived in one frame.
	if not fx.group_ids().is_empty() or fx.scheduled_count() != 2:
		return false
	await process_frame
	if fx.group_ids() != PackedInt64Array([7301]) or fx.group_kind(7301) != 1 or fx.group_particle_count(7301) != 64:
		push_error("no Death group at tick 3: %s %s %s" % [fx.now_tick(), fx.group_ids(), fx.scheduled_count()])
		return false
	var p: PackedFloat64Array = fx.group_particle_state(7301, 0)
	if p.size() != 7 or p[0] != -2.5 or p[1] != 4.0 or p[4] != 11 or p[5] != 60 or p[6] != 2:
		return false
	await process_frame
	await process_frame
	if fx.group_particle_state(7301, 0) != p or fx.actual_particle_tick_steps() != steps + 2:
		return false
	if scene.live_replay_step_ticks(8) != 8:
		return false
	var q: PackedFloat64Array = fx.group_particle_state(7301, 0)
	if q[4] != 611 or q[6] != 3 or q == p:
		return false
	if scene.live_replay_step_ticks(1) != 1:
		return false
	await process_frame
	if fx.group_particle_count(7302) != 96 or fx.group_kind(7302) != 2 or fx.actual_particle_tick_steps() != steps + 11:
		return false
	if not scene.live_start_replay_text(text):
		return false
	await process_frame
	if not fx.group_ids().is_empty() or fx.now_tick() != 1:
		return false
	# Original plane.clear_state keeps the pending IDs. The next frame without
	# a client drops active groups only (effect_drawer_truth.jsonl, session 1).
	var pending: int = fx.scheduled_count()
	if pending != 1:
		push_error("expected one pending effect before disconnect, got %d" % pending)
		return false
	scene.live_disconnect()
	await process_frame
	if not fx.group_ids().is_empty() or fx.scheduled_count() != pending:
		push_error("disconnect: groups %s, pending %d" % [fx.group_ids(), fx.scheduled_count()])
		return false
	# The new manager supplies the data for both copies of the same ID.
	if not scene.live_start_replay_text(text):
		return false
	await process_frame
	if fx.scheduled_count() != pending + 1:
		push_error("reopen: pending %d" % fx.scheduled_count())
		return false
	if scene.live_replay_step_ticks(11) != 11:
		return false
	await process_frame
	if fx.scheduled_count() != 0 or fx.group_particle_count(7301) != 64 or fx.group_particle_count(7302) != 96:
		push_error("replay: groups %s, pending %d" % [fx.group_ids(), fx.scheduled_count()])
		return false
	scene.live_disconnect()
	await process_frame
	if not fx.group_ids().is_empty() or fx.scheduled_count() != 0:
		push_error("stale effects after the final disconnect")
		return false
	print("REPLAY_EFFECTS_READY")
	return true

func check_setup(scene: Node) -> bool:
	var setup := scene.find_child("GraphwarSetupControl", true, false)
	var popup := scene.find_child("ChatPopUp", true, false) as Control
	var a := scene.find_child("ChatButtonSetup", true, false) as Button
	var b := scene.find_child("ChatButtonPlay", true, false) as Button
	if not setup or not popup or not a or not b:
		return false
	if not setup.is_connected("visibility_changed", Callable(setup, "on_visibility_change")):
		return false
	if popup.is_connected("visibility_changed", Callable(setup, "on_visibility_change")):
		return false
	var text := '{"tick":0,"event":{"ChatMessage":{"entity_id":9,"message":"first"}}}\n'
	text += '{"tick":2,"event":{"ChatMessage":{"entity_id":9,"message":"second"}}}\n'
	var before: int = scene.setup_state_snapshot()["chat_message_count"]
	for i in range(2):
		if not scene.live_start_replay_text(text):
			return false
		await process_frame
		await process_frame
		var snap: Dictionary = scene.setup_state_snapshot()
		if snap["chat_message_count"] != before + 1 or snap["chat_icon_state"] != 2:
			push_error("chat dispatch %d %d %s" % [i, before, snap])
			return false
		var unread := a.icon
		if not unread or b.icon != unread:
			return false
		a.emit_signal("pressed")
		if not popup.visible or a.icon == unread or b.icon != unread:
			push_error("setup button must change only its own icon before returning")
			return false
		var opened := a.icon
		if scene.live_replay_step_ticks(2) != 2:
			return false
		snap = scene.setup_state_snapshot()
		if snap["chat_message_count"] != before + 2 or snap["chat_icon_state"] != 1:
			push_error("chat while open %s" % snap)
			return false
		b.emit_signal("pressed")
		if popup.visible or b.icon == unread or b.icon == opened or a.icon != opened:
			push_error("play button must close popup without rewriting setup icon")
			return false
		before += 2
	scene.live_disconnect()
	await process_frame
	print("REPLAY_SETUP_READY")
	return true

func run():
	var home := OS.get_environment("GW2_TEMP_REPLAY_HOME")
	var dir := ProjectSettings.globalize_path(REPLAYS)
	if home.is_empty() or not dir.begins_with(home + "/") or not names().is_empty():
		push_error("Requires a fresh isolated user directory")
		quit(2)
		return
	print("REPLAYS ", dir)
	if DisplayServer.get_name() == "headless" and mini(root.size.x, root.size.y) < 100:
		root.size = Vector2i(1920, 1160)
	var scene = load("res://scenes/main.tscn").instantiate()
	root.add_child(scene)
	await process_frame
	var ok: bool = await check(scene)
	if ok:
		ok = await check_rows(scene, home)
	if ok:
		ok = await check_effects(scene)
	if ok:
		ok = await check_setup(scene)
	if not ok:
		print("FAILED ", scene.live_game_state(), " ", names())
	scene.audio_stop_all()
	await create_timer(0.2).timeout
	scene.live_disconnect()
	scene.lan_stop()
	scene.stop_broker()
	scene.queue_free()
	await process_frame
	await process_frame
	if ok:
		print("REPLAY_ROUNDTRIP_READY")
	quit(0 if ok else 1)
