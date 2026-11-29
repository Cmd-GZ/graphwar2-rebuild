extends SceneTree
## Opt-in real official workflow. Never joins an occupied or running room.
## godot --headless --path client --script res://tools/official_flow_check.gd -- --live

var app: Node
var checks := 0
var failures := 0
var incoming: Array[String] = []
var states: Array[String] = []
var ode_mode := false
var simultaneous_mode := false

func _initialize() -> void:
	call_deferred("_run")

func expect(ok: bool, text: String) -> bool:
	checks += 1
	if not ok:
		failures += 1
	print("%s %s" % ["PASS" if ok else "FAIL", text])
	return ok

func until(condition: Callable, seconds := 10.0) -> bool:
	var deadline := Time.get_ticks_msec() + int(seconds * 1000.0)
	while Time.get_ticks_msec() < deadline:
		if condition.call():
			return true
		await create_timer(0.01).timeout
	return bool(condition.call())

func _run() -> void:
	if not OS.get_cmdline_user_args().has("--live"):
		print("Use -- --live to run the real official multiplayer workflow")
		quit(2)
		return
	ode_mode = OS.get_cmdline_user_args().has("--ode")
	simultaneous_mode = OS.get_cmdline_user_args().has("--simultaneous")
	var scene: PackedScene = load("res://scenes/main.tscn")
	root.add_child(scene.instantiate())
	await process_frame
	app = root.get_node("App")
	app.command("multiplayer")
	app.command("show_global")
	if not expect(await until(func(): return app.net.global_rooms().size() > 0), "official HTTPS discovery and broker room list"):
		finish()
		return
	var address := ""
	for room in app.net.global_rooms():
		if int(room.get("current_player_count", -1)) == 0 and String(room.get("game_state", "")) == "Setup":
			address = String(room.get("address", ""))
			break
	if not expect(not address.is_empty(), "an empty official room is available"):
		finish()
		return
	print("OFFICIAL_ROOM ", address)
	app.connect_to(address)
	var session: GwNetSession = app.net.session
	session.link.frame_received.connect(func(text: String) -> void: incoming.append(text))
	session.message_received.connect(func(kind: String, body: Dictionary) -> void:
		if kind == "GameStateInfo":
			states.append(String(body.get("game_state", ""))))
	if not expect(await until(func(): return app.online and session.my_player_id >= 0), "version handshake and player identity"):
		finish()
		return
	await until(func(): return session.room.names.get(session.my_player_id, "") == app.store.profile.name)
	expect(app.current_screen == "GameSetup", "joining Setup opens the actual setup screen")
	expect(session.room.names.get(session.my_player_id, "") == app.store.profile.name, "official server echoed the configured player name")
	var requested_function_mode := "DiffEqFunction" if ode_mode else "NormalFunction"
	if String(session.room.function_mode) != requested_function_mode:
		session.send_request("FunctionModeChangeRequest", {})
	if not expect(await until(func(): return String(session.room.function_mode) == requested_function_mode), "official function mode is " + requested_function_mode):
		finish()
		return
	var requested_turn_mode := "SimultaneousTurns" if simultaneous_mode else "SequentialTurns"
	if String(session.room.turn_mode) != requested_turn_mode:
		session.send_request("TurnModeChangeRequest", {})
	if not expect(await until(func(): return String(session.room.turn_mode) == requested_turn_mode), "official turn mode is " + requested_turn_mode):
		finish()
		return
	var identity := session.my_player_id
	expect(session.add_bot(0), "send original bot_0 request")
	if not expect(await until(func(): return session.room.bots.size() == 1), "official server created the requested bot"):
		finish()
		return
	expect(session.my_player_id == identity, "bot does not replace the human identity")
	# Keep this interoperability check short: one soldier per player, using real setup requests.
	for pid in session.room.players.keys():
		var count := (session.room.players[pid].soldiers as Array).size()
		for _i in maxi(count - 1, 0):
			session.send_request("RemoveSoldierRequest", {"player_id": int(pid)})
	await create_timer(0.2).timeout
	app.command("start_game")
	if not expect(await until(func(): return app.current_screen == "PlayScreen" and session.phase == "started"), "user Start produces official game data and PlayScreen"):
		finish()
		return
	var helper = load("res://tools/selftest.gd").new()
	root.add_child(helper)
	var play: Control = app.screens["PlayScreen"]
	var last_turn := -1
	var shots := 0
	var deadline := Time.get_ticks_msec() + 180000
	while Time.get_ticks_msec() < deadline and not bool(session.room.ending):
		var snapshot: Dictionary = play.call("online_state")
		if String(session.room.game_state) == "WaitingForFunctions" and bool(snapshot.can_fire) and int(snapshot.turn_player) == identity:
			var sid := int(snapshot.turn_soldier)
			var tick := int(session.room.end_of_turn_tick)
			var turn_key := tick * 100000 + sid
			if turn_key != last_turn:
				await create_timer(0.05).timeout
				snapshot = play.call("online_state")
				var expression := ""
				if ode_mode:
					expression = _pick_ode_shot(snapshot, helper)
				else:
					expression = await _pick_normal_shot(snapshot, helper)
				if expression.is_empty():
					expression = "0"
				expect(session.submit_function(identity, expression) and session.fire(identity), "submit and fire over the official session")
				last_turn = turn_key
				shots += 1
		await create_timer(0.025).timeout
	expect(shots > 0, "at least one human shot reached the official workflow")
	expect(session.count_of("FunctionPoints") > 0, "official server returned trajectory boundaries")
	expect(bool(session.room.ending), "official game reached EndingGame")
	expect(app.open_popups.has("EndGamePopUp"), "real official result opened the result screen")
	var recorded_path := ""
	if session.recording != null:
		recorded_path = String(session.recording.get("last_saved_path"))
	expect(not recorded_path.is_empty() and FileAccess.file_exists(recorded_path), "actual official game was automatically saved as a replay")
	if not recorded_path.is_empty():
		print("LIVE_REPLAY_PATH ", ProjectSettings.globalize_path(recorded_path))
	print("OFFICIAL_STATES ", states)
	helper.queue_free()
	finish()

## Keep live sockets responsive while trying endpoint-constrained normal curves.
## Acceptance uses the production sampler and collision kernel, without a fabricated hit.
func _pick_normal_shot(snapshot: Dictionary, helper: Node) -> String:
	var shooter: Dictionary = snapshot.get("shooter", {})
	if shooter.is_empty():
		return ""
	var start := Vector2(float(shooter.x), float(shooter.y))
	var direction := 1.0 if int(shooter.team) == 0 else -1.0
	var enemies: Array = helper.call("_online_enemies_of", snapshot)
	var obstacles: Array = helper.call("_online_obstacles_of", snapshot)
	var local_start := start.x * direction
	var deadline := Time.get_ticks_msec() + 8000
	for enemy in enemies:
		var target: Vector2 = enemy.pos
		var local_end := target.x * direction
		var dx := local_end - local_start
		if absf(dx) < 0.000001:
			continue
		var slope := (target.y - start.y) / dx
		for m in [1.0, 2.0, 3.0]:
			for k in [0.0, 2.0, -2.0, 5.0, -5.0, 8.0, -8.0]:
				var expression: String = helper.call("_online_sine_expr", slope, float(k), float(m) * PI / dx, local_start)
				if _ode_hits(expression, start, direction, enemies, obstacles, "normal"):
					print("OFFICIAL_NORMAL_FUNCTION ", expression)
					return expression
				if Time.get_ticks_msec() >= deadline:
					return ""
				await process_frame
	return ""


## For dy/dx=f(x), use derivatives of curves that pass through both endpoints.
## Actual path sampling and collision judgment still use the production Rust kernel.
func _pick_ode_shot(snapshot: Dictionary, helper: Node) -> String:
	var shooter: Dictionary = snapshot.get("shooter", {})
	if shooter.is_empty():
		return ""
	var start := Vector2(float(shooter.x), float(shooter.y))
	var direction := 1.0 if int(shooter.team) == 0 else -1.0
	var enemies: Array = helper.call("_online_enemies_of", snapshot)
	var obstacles: Array = helper.call("_online_obstacles_of", snapshot)
	var local_start := start.x * direction
	for enemy in enemies:
		var target: Vector2 = enemy["pos"]
		var local_end := target.x * direction
		var dx := local_end - local_start
		if absf(dx) < 0.000001:
			continue
		var slope := (target.y - start.y) / dx
		var inner := "(x %s %.12f)" % ["-" if local_start >= 0.0 else "+", absf(local_start)]
		for m in [1.0, 2.0, 3.0]:
			var w: float = float(m) * PI / dx
			for k in [0.0, 1.0, -1.0, 2.0, -2.0, 3.0, -3.0, 5.0, -5.0, 8.0, -8.0]:
				var amplitude: float = float(k) * w
				var expression := "%.12f" % slope
				if absf(amplitude) > 0.000000001:
					expression += " %s %.12f*cos(%.12f*%s)" % [
						"+" if amplitude > 0.0 else "-", absf(amplitude), w, inner]
				if _ode_hits(expression, start, direction, enemies, obstacles):
					print("OFFICIAL_ODE_FUNCTION ", expression)
					return expression
		for fraction in [0.25, 0.5, 0.75]:
			var wx: float = local_start + dx * float(fraction)
			for wy in [-13.0, -9.0, -5.0, -1.0, 3.0, 7.0, 11.0, 13.0]:
				var b: float = (float(wy) - start.y - slope * (wx - local_start)) / ((wx - local_start) * (wx - local_end))
				var sum_x := local_start + local_end
				var expression := "%.12f %s %.12f*(2*x %s %.12f)" % [
					slope, "+" if b >= 0.0 else "-", absf(b), "-" if sum_x >= 0.0 else "+", absf(sum_x)]
				if _ode_hits(expression, start, direction, enemies, obstacles):
					print("OFFICIAL_ODE_FUNCTION ", expression)
					return expression
	return ""

func _ode_hits(expression: String, start: Vector2, direction: float, enemies: Array, obstacles: Array, mode := "ode") -> bool:
	var result := GwCore.calculate_path(expression, start, direction, mode)
	if not bool(result.get("ok", false)) or String(result.get("source", "")) != "kernel":
		return false
	var points: PackedVector2Array = result.points
	var coarse := PackedVector2Array()
	for i in range(0, points.size(), 50):
		coarse.append(points[i])
	if coarse.size() < 2:
		return false
	var judged := GwCore.hit_test(coarse, enemies, obstacles)
	return bool(judged.get("ok", false)) and not bool(judged.get("blocked", true)) and not (judged.get("hits", []) as Array).is_empty()

func finish() -> void:
	var suffix := ("_ode" if ode_mode else "") + ("_simultaneous" if simultaneous_mode else "")
	var filename := "official" + suffix + "_flow_frames.jsonl"
	var path := ProjectSettings.globalize_path("res://../.agent-work/" + filename)
	var file := FileAccess.open(path, FileAccess.WRITE)
	if file != null:
		for text in incoming:
			file.store_line(text)
		file.close()
	if app != null:
		app.net.leave()
		app.net.stop_broker()
		app.audio.stop_all()
		await create_timer(0.1).timeout
	print("OFFICIAL_FLOW %d checks, %d failures, %d incoming frames" % [checks, failures, incoming.size()])
	quit(1 if failures > 0 else 0)
