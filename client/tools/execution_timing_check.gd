extends SceneTree
## Real private HostServer -> TCP -> production session/view timing acceptance.
## Default skips; run --execution-timing in isolated campaign-authority or
## execution-timing user storage. Optional --timing-artifacts=ABS_DIR.
## The small first test is explicitly a native adapter unit test, with no replay.
## Live cases use actual host current_tick and wire A/D/E; no injected deadlines,
## sorted/clamped recordings, wall-clock gameplay scheduler or synthetic events.
## --controlled-clock supplements the natural mode with the existing raw-time
## input seam. Real native producers still advance every counter and publish all
## wire events. Controlled results are never described as natural frame timing.

var app_node: Node
var play: Control
var clock: RefCounted
var checks := 0
var failures := 0
var artifacts := ""
var frames: Array[String] = []
var counter_observations: Array[Dictionary] = []
var measurements: Array[Dictionary] = []
var active := -1
var death := -1
var effects := {}
var births: Array[Dictionary] = []
var wire_death: Array[Dictionary] = []
var boundary_flags := {}
var received_early := true
var victim := -1
var collecting_effects := false
var native_host: RefCounted
var controlled_clock := false
var producer_steps: Array[Dictionary] = []
var waiting_alignment := {}
const NANOS_PER_TICK := 16666666

func _initialize() -> void:
	call_deferred("_run")

func expect(ok: bool, message: String) -> bool:
	checks += 1
	if not ok:
		failures += 1
	print("%s %s" % ["PASS" if ok else "FAIL", message])
	return ok

func until(condition: Callable, seconds := 15.0) -> bool:
	var end := Time.get_ticks_msec() + int(seconds * 1000.0)
	while Time.get_ticks_msec() < end:
		if condition.call():
			return true
		await create_timer(0.001).timeout
	return bool(condition.call())

func _run() -> void:
	if not OS.get_cmdline_user_args().has("--execution-timing"):
		print("SKIP execution timing: opt in with isolated user storage")
		quit(0)
		return
	if not expect(OS.get_user_data_dir().contains("campaign-authority") or OS.get_user_data_dir().contains("execution-timing"), "timing acceptance uses isolated user storage"):
		quit(1)
		return
	artifacts = OS.get_user_data_dir().path_join("execution-timing-traces")
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--timing-artifacts="):
			artifacts = arg.trim_prefix("--timing-artifacts=")
	controlled_clock = OS.get_cmdline_user_args().has("--controlled-clock")
	Engine.max_fps = 240
	if not controlled_clock:
		_adapter_unit()
	else:
		print("CONTROLLED_CLOCK: real authority/TCP/view/recording with a controlled raw-time input; no natural-speed or original synchronization claim")
	root.add_child(load("res://scenes/main.tscn").instantiate())
	await process_frame
	app_node = root.get_node("App")
	play = app_node.screens["PlayScreen"]
	clock = ClassDB.instantiate("KernelProcessHost") as RefCounted
	if controlled_clock and not expect(clock.has_method("schedule_elapsed_nanos"), "controlled mode can read the actual consumed native schedule"):
		app_node.audio.stop_all()
		quit(1)
		return
	app_node.store.campaign_path = "user://execution-timing-check.save"
	await _live_case(0)
	await _live_case(16)
	app_node.command("exit_play")
	# This driver deliberately exits immediately after the real victory sound.
	# Release active AudioStreamPlaybackMP3 references before engine shutdown,
	# as the existing live official-flow driver does; errors remain fatal.
	app_node.audio.stop_all()
	await create_timer(0.1).timeout
	DirAccess.remove_absolute(app_node.store.campaign_path)
	print("EXECUTION_TIMING_CHECK %d checks, %d failures" % [checks, failures])
	quit(0 if failures == 0 else 1)

func _adapter_unit() -> void:
	var drawer := ClassDB.instantiate("EffectDrawer") as Control
	drawer.set_process(false)
	drawer.call("set_now_tick", 100)
	expect(int(drawer.call("receive_at", 70001, 1.0, 2.0, 2, 33, 160)) == 1, "UNIT native adapter retains a future source descriptor")
	drawer.call("set_now_tick", 159)
	expect(int(drawer.call("effect_count")) == 0 and (drawer.call("visible_effect_ids") as PackedInt64Array).is_empty(), "UNIT future E-1 has no visible effect")
	drawer.call("set_now_tick", 160)
	expect((drawer.call("visible_effect_ids") as PackedInt64Array).has(70001), "UNIT exact source E is visible")
	drawer.call("set_now_tick", 171)
	expect(absf(float(drawer.call("effect_alpha", 0)) - 0.6) < 0.00001, "UNIT age comes from source E, not receipt time or legacy phase-mutated start")
	drawer.call("set_now_tick", 193)
	expect(int(drawer.call("effect_count")) == 1, "UNIT source E+duration endpoint is inclusive")
	drawer.call("set_now_tick", 194)
	expect(int(drawer.call("effect_count")) == 0, "UNIT past source E+duration is invisible")
	drawer.free()
	var host := ClassDB.instantiate("KernelProcessHost") as RefCounted
	host.call("reset")
	host.call("set_elapsed_nanos", 41666665)
	var plane := ClassDB.instantiate("GraphwarPlane") as Control
	plane.call("use_shared_clock", true)
	expect(int(plane.call("integer_tick_now")) == 0 and float(plane.call("fractional_tick")) > 2.0,
		"UNIT Plane keeps actual integer counter separate from uncaught-up fractional time")
	plane.call("set_fractional_tick", 999.0)
	plane.call("drive_frame", 1.0)
	expect(int(plane.call("integer_tick_now")) == int(host.call("tick_handler_tick"))
		and int(host.call("tick_handler_tick")) == 0, "UNIT live Plane setters cannot advance or replace the shared counter")
	plane.call("use_shared_clock", false)
	plane.call("set_fractional_tick", 9.5)
	expect(int(plane.call("integer_tick_now")) == 9 and absf(float(plane.call("fractional_tick")) - 9.5) < 0.000001,
		"UNIT offline Plane explicit clock API keeps its previous behavior")
	plane.free()

func _live_case(level: int) -> void:
	# Every case first performs the ordinary natural handshake and profile flow.
	if controlled_clock:
		app_node.set_process(true)
		app_node.net.set_process(true)
	app_node.command("exit_play")
	var progress := FileAccess.open(app_node.store.campaign_path, FileAccess.WRITE)
	progress.store_string("level_%d" % maxi(level - 1, 0))
	progress.close()
	app_node.command("campaign")
	app_node.campaign_selected_level = level
	app_node.command("start_level")
	var session: GwNetSession = app_node.net.session
	if not expect(session != null, "live level %d creates its actual loopback session" % level):
		return
	native_host = app_node.net.get("_host") as RefCounted
	if not expect(native_host != null and native_host.has_method("current_tick"), "native host exposes its actual integer counter without advancing it"):
		return
	frames.clear()
	counter_observations.clear()
	measurements.clear()
	births.clear()
	wire_death.clear()
	boundary_flags.clear()
	producer_steps.clear()
	waiting_alignment.clear()
	effects.clear()
	active = -1
	death = -1
	victim = -1
	collecting_effects = false
	received_early = true
	var weak_session: WeakRef = weakref(session)
	# Registered after the production session's _on_frame callback. This only
	# observes its real ingest counter; it neither advances nor reconstructs time.
	session.link.frame_received.connect(func(frame: String) -> void:
		frames.append(frame)
		counter_observations.append({"frame": frame, "tick": int(clock.call("tick_handler_tick"))}))
	session.message_received.connect(func(kind: String, body: Dictionary) -> void:
		var current := weak_session.get_ref() as GwNetSession
		if current == null:
			return
		var host_tick := int(native_host.call("current_tick"))
		if kind == "FunctionActive":
			active = int(body.active_tick)
			received_early = received_early and host_tick < active
		elif kind == "LifeQueuedDeath" and int(body.entity_id) == victim:
			death = int(body.tick)
			received_early = received_early and host_tick < death
		elif kind == "EffectInfo":
			var start := int(body.start_tick)
			if collecting_effects:
				effects[int(body.effect_id)] = {"start": start, "type": String(body.effect_type)}
				received_early = received_early and host_tick < start
		elif kind == "LifeInfo" and int(body.entity_id) == victim and not bool(body.alive):
			wire_death.append({"host_tick": host_tick, "shared_tick": int(clock.call("tick_handler_tick")),
				"commit_tick": int(native_host.call("life_commit_tick", victim))}))
	if not expect(await until(func(): return app_node.current_screen == "PlayScreen" and session.phase == "started" and bool(play.call("online_state").can_fire)), "actual level %d reaches its announced human turn" % level):
		return
	if controlled_clock and not await _prepare_controlled_clock(session):
		app_node.command("exit_play")
		return
	victim = int(session.room.targets[0])
	var state: Dictionary = play.call("online_state")
	var target: Dictionary = session.room.entities[victim]
	var slope := (float(target.y) - float(state.shooter.y)) / (float(target.x) - float(state.shooter.x))
	var input: Control = play.get("_input")
	input.set("text", str(slope) if level == 16 else str(slope) + "*x")
	var drawer: Control = play.get("_fx")
	var birth_observer := func(id: int) -> void:
		births.append({"id": id, "shared_tick": int(clock.call("tick_handler_tick")), "host_tick": int(native_host.call("current_tick"))})
	drawer.connect("effect_started", birth_observer)
	collecting_effects = true
	expect(bool(play.call("fire")), "production input sends a real target-hitting function")
	var saw_pre_a := false
	var saw_a := false
	var saw_post_a := false
	var saw_pre_d := false
	var saw_post_d := false
	var early_dead := false
	var early_effect := false
	var early_points := false
	var clock_mismatch := false
	var exact_births := {}
	var end := Time.get_ticks_msec() + (90000 if controlled_clock else 20000)
	while Time.get_ticks_msec() < end:
		if controlled_clock:
			if not await _controlled_step(session):
				break
		else:
			await create_timer(0.001).timeout
		var host_tick := int(native_host.call("current_tick"))
		var shared_tick := int(clock.call("tick_handler_tick"))
		var plane: Control = play.get("_plane")
		var plane_tick := int(plane.call("integer_tick_now"))
		var native_alive := int(session.net_events.call("life_alive", victim))
		var snapshot: Dictionary = play.call("online_state")
		var view_alive := int(snapshot.targets.alive)
		var points := int(snapshot.revealed_points)
		var visible: PackedInt64Array = drawer.call("visible_effect_ids")
		if active < 0:
			continue
		clock_mismatch = clock_mismatch or plane_tick != shared_tick
		if shared_tick <= active:
			early_points = early_points or points > 0
		if shared_tick == active - 1:
			saw_pre_a = true
		if shared_tick == active:
			saw_a = true
		if shared_tick == active + 1 and points > 0:
			saw_post_a = true
		# Native pending semantics use the client deadline even when a host
		# LifeInfo(false) has arrived one tick ahead. Do not exclude host >= D.
		if death >= 0 and shared_tick < death:
			early_dead = early_dead or native_alive != 1 or view_alive != 1
			if shared_tick == death - 1:
				saw_pre_d = true
		if death >= 0 and shared_tick >= death and native_alive == 0 and view_alive == 0:
			saw_post_d = true
		for id in effects:
			var start := int(effects[id].start)
			if shared_tick < start and visible.has(id):
				early_effect = true
			if shared_tick == start and visible.has(id):
				exact_births[id] = true
		measurements.append({"host_tick": host_tick, "shared_tick": shared_tick, "plane_tick": plane_tick,
			"active": active, "death": death, "native_alive": native_alive, "view_alive": view_alive,
			"points": points, "visible_effects": Array(visible)})
		if bool(session.room.ending):
			break
	drawer.disconnect("effect_started", birth_observer)
	boundary_flags = {"early_points": early_points, "saw_pre_a": saw_pre_a, "saw_a": saw_a,
		"saw_post_a": saw_post_a, "early_dead": early_dead, "saw_pre_d": saw_pre_d,
		"saw_post_d": saw_post_d, "clock_mismatch": clock_mismatch, "early_effect": early_effect,
		"exact_births": exact_births}
	if controlled_clock:
		expect(not producer_steps.is_empty() and int(producer_steps[-1].client_after) - int(waiting_alignment.after_counter) == producer_steps.size(),
			"controlled mode records one actual native producer tick per complete authority/TCP/view step")
	expect(active > 0 and death >= active and received_early, "real FunctionActive/death/effect frames arrive with future native deadlines")
	expect(not early_points and saw_pre_a and saw_a and saw_post_a, "actual A-1/A/A+1 samples preserve strict activation and reveal boundary")
	expect(not clock_mismatch, "Plane integer tick is the same native counter used by recording and Life")
	expect(not early_dead and saw_pre_d and saw_post_d, "actual future death keeps target alive before D and projects its committed death")
	expect(wire_death.size() == 1 and int(wire_death[0].commit_tick) == death, "actual HostServer emits LifeInfo at exact announced D")
	expect(wire_death.size() == 1 and int(wire_death[0].host_tick) >= death, "actual TCP receipt is observed at or after source D, separately from emission")
	var births_valid := true
	for birth in births:
		if effects.has(int(birth.id)) and int(birth.shared_tick) < int(effects[int(birth.id)].start):
			births_valid = false
	expect(not early_effect and births_valid and exact_births.size() == effects.size() and not effects.is_empty(), "native effects are invisible before source ticks and visible at actual D/E")
	expect(bool(session.room.ending), "actual target game reaches its real ending after scheduled execution")
	var replay := String(session.recording.get("last_saved_path")) if session.recording != null else ""
	expect(not replay.is_empty() and FileAccess.file_exists(replay), "real timing game automatically persists its actual replay")
	_write_case(level, replay)
	app_node.command("exit_play")
	native_host = null

func _prepare_controlled_clock(session: GwNetSession) -> bool:
	if not expect(String(session.room.game_state) == "WaitingForFunctions", "controlled takeover begins only after the real natural Waiting handshake"):
		return false
	app_node.set_process(false)
	# Godot set_process is not recursive; this child owns the real network poll.
	app_node.net.set_process(false)
	var consumed := int(clock.call("schedule_elapsed_nanos"))
	if not expect(consumed >= 0 and bool(clock.call("set_elapsed_nanos", consumed)), "controlled input freezes at the actual consumed schedule, without assigning the counter"):
		return false
	var before := int(clock.call("tick_handler_tick"))
	var host_tick := int(native_host.call("current_tick"))
	var replies := session.count_of("TickReply")
	if not expect(session.send_tick_request(), "Waiting alignment sends an actual protocol TickRequest"):
		return false
	var end := Time.get_ticks_msec() + 3000
	while Time.get_ticks_msec() < end:
		native_host.call("process", 0.0)
		session.poll(0.0)
		if session.count_of("TickReply") > replies and int(session.room.current_tick) == host_tick:
			var after := int(clock.call("tick_handler_tick"))
			waiting_alignment = {"before_counter": before, "host_counter": host_tick, "after_counter": after,
				"consumed_schedule": consumed, "state": String(session.room.game_state)}
			if not expect(after == host_tick and String(session.room.game_state) == "WaitingForFunctions", "only the real Waiting reply establishes initial counter alignment"):
				return false
			await process_frame
			await process_frame
			return true
		await create_timer(0.001).timeout
	expect(false, "actual Waiting reply arrived before controlled takeover timeout")
	return false

func _controlled_step(session: GwNetSession) -> bool:
	var host_before := int(native_host.call("current_tick"))
	var host_target := host_before + 1
	var delta_inputs := 0
	# Small legitimate process(delta) inputs stop at the host's own next integer
	# reading. No assignment, synthetic TickReply or rewritten deadline is used.
	while int(native_host.call("current_tick")) < host_target and delta_inputs < 100:
		native_host.call("process", 0.001)
		delta_inputs += 1
	var host_after := int(native_host.call("current_tick"))
	if host_after != host_target:
		expect(false, "actual host process inputs produce exactly the next integer tick (%d -> %d)" % [host_before, host_after])
		return false
	var accumulator := int(clock.call("schedule_elapsed_nanos"))
	var client_before := int(clock.call("tick_handler_tick"))
	var raw_input := accumulator + NANOS_PER_TICK + 1
	if not bool(clock.call("set_elapsed_nanos", raw_input)):
		expect(false, "controlled raw-time input reached the existing native clock seam")
		return false
	var produced := int(clock.call("drive_frame", 0.0))
	var client_after := int(clock.call("tick_handler_tick"))
	var consumed_after := int(clock.call("schedule_elapsed_nanos"))
	var step := {"host_before": host_before, "host_after": host_after, "host_delta_inputs": delta_inputs,
		"client_before": client_before, "client_after": client_after, "schedule_before": accumulator,
		"raw_input": raw_input, "schedule_after": consumed_after, "produced_ticks": produced}
	producer_steps.append(step)
	if produced != 1 or client_after != client_before + 1 or consumed_after != accumulator + NANOS_PER_TICK:
		expect(false, "actual native clock producer step is exactly one tick: " + JSON.stringify(step))
		return false
	# Hold the effective raw time at the now-consumed schedule. session.poll may
	# pump native events and normal TickRequests but cannot consume another tick.
	if not bool(clock.call("set_elapsed_nanos", consumed_after)):
		expect(false, "controlled hold preserves the actual native consumed schedule")
		return false
	for _frame in 3:
		native_host.call("process", 0.0)
		session.poll(0.0)
		await process_frame
	var stable := int(clock.call("tick_handler_tick"))
	if stable != client_after or int(clock.call("schedule_elapsed_nanos")) != consumed_after:
		expect(false, "held raw time and real TCP processing preserve the produced counter (%d -> %d)" % [client_after, stable])
		return false
	if stable != host_after:
		expect(false, "controlled native producer counters remain aligned without execution-state synchronization")
		return false
	return true

func _write_case(level: int, replay: String) -> void:
	if not expect(DirAccess.make_dir_recursive_absolute(artifacts) == OK, "timing evidence directory is writable"):
		return
	var stem := "level_%d_%s" % [level, replay.get_file()]
	var rows := PackedStringArray()
	for row in measurements:
		rows.append(JSON.stringify(row))
	var observations := PackedStringArray()
	for observation in counter_observations:
		observations.append(JSON.stringify(observation))
	var source := "controlled_clock_native_host_loopback" if controlled_clock else "live_native_host_loopback"
	var summary := {"level": level, "source": source, "active": active, "death": death,
		"effects": effects, "births": births, "wire_death": wire_death, "boundary_flags": boundary_flags,
		"replay": ProjectSettings.globalize_path(replay)}
	if controlled_clock:
		summary["clock_input"] = "existing raw elapsed-time input seam; counter advanced only by the actual native producer"
		summary["waiting_alignment"] = waiting_alignment
		summary["producer_steps"] = producer_steps.size()
	var suffixes := [".frames.jsonl", ".counter-observations.jsonl", ".measurements.jsonl", ".summary.json"]
	var contents := ["\n".join(frames) + "\n", "\n".join(observations) + "\n", "\n".join(rows) + "\n", JSON.stringify(summary) + "\n"]
	if controlled_clock:
		var steps := PackedStringArray()
		for step in producer_steps:
			steps.append(JSON.stringify(step))
		suffixes.append(".native-producer-steps.jsonl")
		contents.append("\n".join(steps) + "\n")
	for index in suffixes.size():
		var file := FileAccess.open(artifacts.path_join(stem + String(suffixes[index])), FileAccess.WRITE)
		if not expect(file != null, "open actual timing evidence " + String(suffixes[index])):
			continue
		file.store_string(String(contents[index]))
		file.flush()
		expect(file.get_error() == OK, "write actual timing evidence " + String(suffixes[index]))
		file.close()
	print("LIVE_EXECUTION_TIMING ", artifacts.path_join(stem))
