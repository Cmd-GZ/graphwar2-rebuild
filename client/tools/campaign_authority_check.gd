extends SceneTree
## Real local campaign authority acceptance. No injected game events or layouts.
## Run in a copied project whose custom user directory contains campaign-authority:
## godot --headless --path COPIED_CLIENT --script res://tools/campaign_authority_check.gd -- --campaign-authority
## Optional --keep-campaign-replays retains the genuinely played acceptance files.

var app_node: Node
var play: Control
var checks := 0
var failures := 0
var frames: Array[String] = []
var saved_paths: Array[String] = []
var bot_points := false
var observations: Array[Dictionary] = []
var clock: RefCounted
var artifact_dir := ""
var screenshot_dir := ""
var targets_only := false

func _initialize() -> void:
	call_deferred("_run")

func expect(ok: bool, description: String) -> bool:
	checks += 1
	if not ok:
		failures += 1
	print("%s %s" % ["PASS" if ok else "FAIL", description])
	return ok

func until(condition: Callable, seconds := 15.0) -> bool:
	var deadline := Time.get_ticks_msec() + int(seconds * 1000.0)
	while Time.get_ticks_msec() < deadline:
		if condition.call():
			return true
		await create_timer(0.01).timeout
	return bool(condition.call())

func _run() -> void:
	if not OS.get_cmdline_user_args().has("--campaign-authority"):
		print("SKIP campaign authority: run explicitly in isolated campaign-authority user storage")
		quit(0)
		return
	if not expect(OS.get_user_data_dir().contains("campaign-authority"), "acceptance uses isolated campaign-authority user storage"):
		quit(1)
		return
	var native_host = ClassDB.instantiate("GwHostServer") if ClassDB.class_exists("GwHostServer") else null
	if not expect(native_host != null and native_host.has_method("start_campaign"), "source-built native campaign authority is available"):
		quit(1)
		return
	artifact_dir = OS.get_user_data_dir().path_join("campaign-authority-traces")
	for argument in OS.get_cmdline_user_args():
		if argument.begins_with("--campaign-artifacts="):
			artifact_dir = argument.trim_prefix("--campaign-artifacts=")
		elif argument.begins_with("--campaign-screenshots="):
			screenshot_dir = argument.trim_prefix("--campaign-screenshots=")
		elif argument == "--targets-only":
			targets_only = true
	if not screenshot_dir.is_empty() and not expect(DisplayServer.get_name() != "headless", "campaign screenshots use a real display window"):
		quit(1)
		return
	native_host = null
	clock = ClassDB.instantiate("KernelProcessHost") as RefCounted
	root.add_child(load("res://scenes/main.tscn").instantiate())
	await process_frame
	app_node = root.get_node("App")
	play = app_node.screens["PlayScreen"]
	app_node.store.campaign_path = "user://campaign-authority-check.save"
	app_node.store.campaign_progress = -1
	await _target_win(0)
	# Existing-progress precondition is local test state only. No gameplay events,
	# historical replay or claim of having played preceding levels is fabricated.
	app_node.store.campaign_progress = 6
	await _limited_loss(7)
	app_node.store.campaign_progress = 15
	await _target_win(16)
	if not targets_only:
		app_node.store.campaign_progress = 4
		await _bot_turn(5)
		app_node.store.campaign_progress = 17
		await _bot_turn(18)
		app_node.store.campaign_progress = 10
		await _bot_turn(11)
	app_node.command("exit_play")
	expect(not app_node.net.is_hosting() and app_node.net.session == null,
		"leaving campaign stops real loopback session and native workers")
	if not OS.get_cmdline_user_args().has("--keep-campaign-replays"):
		for path in saved_paths:
			var error := DirAccess.remove_absolute(path)
			expect(error == OK and not FileAccess.file_exists(path), "acceptance replay removed after real IO verification")
	DirAccess.remove_absolute(app_node.store.campaign_path)
	print("CAMPAIGN_AUTHORITY_CASES ", "0,7,16" if targets_only else "0,7,16,5,18,11")
	print("CAMPAIGN_AUTHORITY_CHECK %d checks, %d failures" % [checks, failures])
	quit(0 if failures == 0 else 1)

func _begin(level: int) -> bool:
	# Campaign.on_enter reads the original-format save again. Seed this isolated
	# test precondition on disk so the real menu observes the same unlock state.
	var progress := int(app_node.store.campaign_progress)
	if progress >= 0:
		var progress_file := FileAccess.open(app_node.store.campaign_path, FileAccess.WRITE)
		if not expect(progress_file != null, "isolated existing-progress precondition is writable"):
			return false
		progress_file.store_string("level_%d" % progress)
		progress_file.close()
	else:
		if FileAccess.file_exists(app_node.store.campaign_path):
			DirAccess.remove_absolute(app_node.store.campaign_path)
	app_node.command("exit_play")
	app_node.command("campaign")
	app_node.campaign_selected_level = level
	app_node.command("start_level")
	var session: GwNetSession = app_node.net.session
	if not expect(session != null, "Level %d creates a production TCP session" % level):
		return false
	expect(bool(app_node.net.call("is_campaign_host")) and app_node.net.host_room_info().is_empty()
		and app_node.local_room_row().is_empty() and app_node.net.get("_host_advertisement") == null,
		"private campaign publishes no LAN/provider room or fabricated @self row")
	frames.clear()
	observations.clear()
	bot_points = false
	session.link.frame_received.connect(func(frame: String) -> void:
		frames.append(frame)
		observations.append({"frame": frame, "tick": int(clock.call("tick_handler_tick"))}))
	var weak_session: WeakRef = weakref(session)
	session.message_received.connect(func(kind: String, body: Dictionary) -> void:
		var current: GwNetSession = weak_session.get_ref() as GwNetSession
		if kind == "FunctionPoints" and current != null:
			var entity: Dictionary = current.room.entities.get(int(body.get("owner_id", -1)), {})
			if current.room.bots.has(int(entity.get("player_id", -1))):
				bot_points = true)
	if not expect(await until(func(): return app_node.current_screen == "PlayScreen" and session.phase == "started"),
		"Level %d starts through real player/profile echo and GameStartRequest" % level):
		printerr("CAMPAIGN_START_ERROR ", app_node.net_error, " ", app_node.net.host_error)
		return false
	expect(app_node.state.kind == GwGameState.Kind.CAMPAIGN and int(app_node.state.level_index) == level
		and int(app_node.call("campaign_session_level")) == level, "room sync retains campaign identity and level")
	var parameters := GwCampaign.level(level)
	expect(int(app_node.state.function_mode) == int(parameters.function)
		and int(app_node.state.turn_mode) == int(parameters.turn)
		and int(app_node.state.time_mode) == int(parameters.time), "authoritative campaign modes match recovered level parameters")
	var right_keys: Control = play.get("_right_grid")
	var y_key := right_keys.get_node("YButton") as Button
	expect(y_key.disabled == (int(parameters.function) != GwModes.Function.DIFFEQ),
		"real Y-button disabled state follows recovered Normal/ODE mode")
	expect((session.room.targets as Array).size() == int(parameters.targets), "actual authority publishes recovered target count")
	var human: Dictionary = session.room.players[session.my_player_id]
	expect((human.soldiers as Array).size() == int(parameters.soldiers), "actual authority publishes recovered human soldier count")
	var snapshot: Dictionary = play.call("online_state")
	expect(bool(snapshot.mode) and int(snapshot.campaign_level) == level, "PlayScreen renders the authoritative campaign session")
	expect(int(snapshot.targets.total) == int(parameters.targets), "rendered target set contains actual positioned targets")
	var aligned := true
	for index in (snapshot.target_entity_ids as Array).size():
		var eid := int(snapshot.target_entity_ids[index])
		var entity: Dictionary = session.room.entities[eid]
		var actual: Vector2 = snapshot.targets.positions[index]
		aligned = aligned and actual.is_equal_approx(Vector2(float(entity.x), float(entity.y)))
	expect(aligned, "rendered target coordinates are the actual PosInfo coordinates")
	var status: Dictionary = app_node.net.call("campaign_status")
	expect(int(status.get("level", -1)) == level and not bool(status.get("ended", true)), "native authority reports the active campaign")
	return true

func _target_win(level: int) -> void:
	if not await _begin(level):
		return
	var session: GwNetSession = app_node.net.session
	if not expect(await until(func(): return bool(play.call("online_state").can_fire)), "human can fire the announced campaign turn"):
		return
	if int(app_node.state.function_mode) == GwModes.Function.DIFFEQ:
		var input_control: Control = play.get("_input")
		var previous := String(input_control.get("text"))
		var right_keys: Control = play.get("_right_grid")
		var y_key := right_keys.get_node("YButton") as Button
		y_key.emit_signal("pressed")
		expect(String(input_control.get("text")).contains("y"), "enabled ODE Y-button dispatches through actual input rules")
		input_control.set("text", previous)
	await _capture_campaign_frame(level, "before")
	var snapshot: Dictionary = play.call("online_state")
	var shooter: Dictionary = snapshot.shooter
	var target_id := int(session.room.targets[0])
	var target: Dictionary = session.room.entities[target_id]
	var slope := (float(target.y) - float(shooter.y)) / (float(target.x) - float(shooter.x))
	var expression := str(slope) if int(app_node.state.function_mode) == GwModes.Function.DIFFEQ else str(slope) + "*x"
	# Both levels have no obstacles; submit a real line through the actual target.
	var input: Control = play.get("_input")
	input.set("text", expression)
	expect(bool(play.call("fire")), "production fire input sends the actual campaign function")
	if not expect(await until(func(): return bool(session.room.ending), 25.0), "Level %d reaches genuine EndingGame" % level):
		return
	var status: Dictionary = app_node.net.call("campaign_status")
	expect(bool(status.get("ended", false)) and bool(status.get("completed", false)), "native authority confirms the actual target victory")
	expect(bool(app_node.last_result.get("human_won", false)) and app_node.open_popups.has("EndGamePopUp"), "campaign victory reaches the actual result screen")
	expect(app_node.state.kind == GwGameState.Kind.CAMPAIGN and int(app_node.state.level_index) == level, "ending retains campaign result identity")
	expect(FileAccess.get_file_as_string(app_node.store.campaign_path) == "level_%d" % level,
		"actual victory persists original campaign.save format")
	var visible_state: Dictionary = play.call("online_state")
	expect(int(visible_state.targets.alive) == 0, "real LifeInfo hides the destroyed target in the view")
	_validate_replay(session, level)
	await _capture_campaign_frame(level, "ending")

func _limited_loss(level: int) -> void:
	if not await _begin(level):
		return
	var session: GwNetSession = app_node.net.session
	var saved_progress := FileAccess.get_file_as_string(app_node.store.campaign_path)
	if not await until(func(): return bool(play.call("online_state").can_fire)):
		expect(false, "limited campaign has an actual human turn")
		return
	var input: Control = play.get("_input")
	input.set("text", "1000*x")
	expect(bool(play.call("fire")), "real miss is sent to the one-turn campaign")
	if not expect(await until(func(): return bool(session.room.ending), 25.0), "native turn limit ends the actual missed campaign"):
		return
	var status: Dictionary = app_node.net.call("campaign_status")
	expect(bool(status.get("ended", false)) and not bool(status.get("completed", true))
		and int(status.get("turns", -1)) == 1, "actual authority reports one-turn failure")
	expect(not bool(app_node.last_result.get("human_won", true)), "campaign failure is not presented as a victory")
	expect(FileAccess.get_file_as_string(app_node.store.campaign_path) == saved_progress, "failure does not advance campaign.save")
	_validate_replay(session, level)

func _bot_turn(level: int) -> void:
	if not await _begin(level):
		return
	var session: GwNetSession = app_node.net.session
	expect((session.room.bots as Dictionary).size() == 1, "native campaign creates the recovered bot opponent")
	if bool(play.call("online_state").can_fire):
		var input: Control = play.get("_input")
		input.set("text", "1000" if int(app_node.state.function_mode) == GwModes.Function.DIFFEQ else "1000*x")
		expect(bool(play.call("fire")), "human sends a real opening shot before the bot turn")
	expect(await until(func(): return bot_points, 45.0), "native AI evolves and broadcasts actual FunctionPoints for its own soldier")
	_save_bot_frames(level)
	if bool(session.room.ending):
		_validate_replay(session, level)
	elif session.recording != null:
		expect(int(session.recording.get("save_count")) == 0, "unfinished campaign is not saved as a completed replay")

func _save_bot_frames(level: int) -> void:
	if not expect(DirAccess.make_dir_recursive_absolute(artifact_dir) == OK, "actual AI trace directory is writable"):
		return
	var stem := "level_%d_bot_%d" % [level, int(Time.get_unix_time_from_system())]
	var ticks := PackedStringArray()
	for observation in observations:
		ticks.append(JSON.stringify(observation))
	var suffixes := [".frames.jsonl", ".counter-observations.jsonl"]
	var contents := ["\n".join(frames) + "\n", "\n".join(ticks) + "\n"]
	for index in suffixes.size():
		var path := artifact_dir.path_join(stem + String(suffixes[index]))
		var file := FileAccess.open(path, FileAccess.WRITE)
		if not expect(file != null, "open actual AI trace " + path.get_file()):
			continue
		file.store_string(String(contents[index]))
		file.flush()
		expect(file.get_error() == OK, "write actual AI trace " + path.get_file())
		file.close()
	print("LIVE_CAMPAIGN_AI_TRACE ", artifact_dir.path_join(stem))

func _validate_replay(session: GwNetSession, level: int) -> void:
	var recorder: RefCounted = session.recording
	if not expect(recorder != null and String(recorder.get("last_error")).is_empty(), "actual campaign recorder has no IO error"):
		return
	var path := String(recorder.get("last_saved_path"))
	if not expect(int(recorder.get("save_count")) == 1 and FileAccess.file_exists(path), "genuine campaign EndingGame saved exactly one real replay"):
		return
	saved_paths.append(path)
	var bytes := FileAccess.get_file_as_bytes(path)
	expect(bytes.size() >= 18 and bytes[0] == 0x1f and bytes[1] == 0x8b, "campaign persistence uses actual gzip bytes")
	var replay := GwReplayFile.load_path(path)
	if not expect(replay.ok() and replay.gzipped and replay.skipped_lines == 0, "existing replay parser loads the actual campaign gzip"):
		return
	var ticks := _recorded_tick_stats(replay.events)
	var incoming := {}
	for observation in observations:
		var row := '{"event":' + String(observation.frame) + ',"tick":' + str(observation.tick) + '}'
		incoming[row] = int(incoming.get(row, 0)) + 1
	var absent := 0
	for raw in GwReplayFile._gunzip(bytes).get_string_from_utf8().strip_edges().split("\n"):
		if int(incoming.get(raw, 0)) <= 0:
			absent += 1
		else:
			incoming[raw] -= 1
	expect(absent == 0, "every recorded campaign row preserves exact received text and actual native counter")
	var native = ClassDB.instantiate("GwReplayDriver")
	expect(bool(native.call("load", ProjectSettings.globalize_path(path))), "native replay driver loads the campaign file")
	native.call("seek", int(native.call("last_tick")) + 1)
	var final: Dictionary = native.call("snapshot")
	expect(String(final.get("game_name", "")) == "Level %d" % level
		and String(final.get("game_state", "")) == "EndingGame", "native playback retains campaign identity and real ending")
	ticks["native_state"] = String(final.get("game_state", ""))
	ticks["native_first"] = int(native.call("first_tick"))
	ticks["native_last"] = int(native.call("last_tick"))
	_write_trace(level, path, replay.events.size(), ticks)
	print("LIVE_CAMPAIGN_TICKS level=", level, " ", JSON.stringify(ticks))
	print("LIVE_CAMPAIGN_REPLAY ", ProjectSettings.globalize_path(path))

func _recorded_tick_stats(events: Array[Dictionary]) -> Dictionary:
	var first := int(events[0].tick)
	var minimum := first
	var maximum := first
	var previous := first
	var drops: Array[Dictionary] = []
	for index in events.size():
		var tick := int(events[index].tick)
		minimum = mini(minimum, tick)
		maximum = maxi(maximum, tick)
		if tick < previous:
			drops.append({"index": index, "from": previous, "to": tick, "kind": String(events[index].kind)})
		previous = tick
	return {"first": first, "last": int(events[-1].tick), "min": minimum, "max": maximum,
		"events": events.size(), "drops": drops}

func _write_trace(level: int, replay_path: String, events: int, ticks: Dictionary) -> void:
	if not expect(DirAccess.make_dir_recursive_absolute(artifact_dir) == OK, "live trace evidence directory is writable"):
		return
	var stem := "level_%d_%s" % [level, replay_path.get_file()]
	var tick_lines := PackedStringArray()
	for observation in observations:
		tick_lines.append(JSON.stringify(observation))
	var suffixes := [".frames.jsonl", ".counter-observations.jsonl", ".status.json", ".campaign.save"]
	var contents := ["\n".join(frames) + "\n", "\n".join(tick_lines) + "\n", JSON.stringify({
		"level": level, "source": "live_campaign_loopback", "frames": frames.size(),
		"events": events, "replay": ProjectSettings.globalize_path(replay_path),
		"status": app_node.net.call("campaign_status"), "ticks": ticks}) + "\n",
		FileAccess.get_file_as_string(app_node.store.campaign_path)]
	for index in suffixes.size():
		var path := artifact_dir.path_join(stem + String(suffixes[index]))
		var file := FileAccess.open(path, FileAccess.WRITE)
		if not expect(file != null, "open actual campaign trace " + path.get_file()):
			continue
		file.store_string(String(contents[index]))
		file.flush()
		expect(file.get_error() == OK, "write actual campaign trace " + path.get_file())
		file.close()
	print("LIVE_CAMPAIGN_TRACE ", artifact_dir.path_join(stem))

func _capture_campaign_frame(level: int, stage: String) -> void:
	if screenshot_dir.is_empty():
		return
	await process_frame
	await RenderingServer.frame_post_draw
	if not expect(app_node.current_screen == "PlayScreen" and app_node.state.kind == GwGameState.Kind.CAMPAIGN
		and int(app_node.state.level_index) == level, "window screenshot follows the actual campaign play screen"):
		return
	if not expect(DirAccess.make_dir_recursive_absolute(screenshot_dir) == OK, "campaign screenshot directory is writable"):
		return
	var image := root.get_texture().get_image()
	var path := screenshot_dir.path_join("level_%d_%s.png" % [level, stage])
	expect(not image.is_empty() and image.save_png(path) == OK, "save actual rendered campaign window " + path.get_file())
	print("LIVE_CAMPAIGN_SCREENSHOT ", path)
