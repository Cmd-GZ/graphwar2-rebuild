extends SceneTree
## Real native listener and two production TCP sessions. No official broker is contacted.
## godot --headless --path client --script res://tools/host_flow_check.gd

var app_node: Node
var main_node: Node
var peer: GwNetSession
var checks := 0
var failures := 0
var frames: Array[String] = []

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
		if peer != null:
			peer.poll(0.01)
		if condition.call():
			return true
		await create_timer(0.01).timeout
	return bool(condition.call())

func _run() -> void:
	var supplied_teams := {}
	for argument in OS.get_cmdline_user_args():
		if argument.begins_with("--solver-team="):
			var fields := argument.trim_prefix("--solver-team=").split(":")
			if fields.size() == 2 and String(fields[0]).is_valid_int() and String(fields[1]) in ["Team1", "Team2"]:
				supplied_teams[int(fields[0])] = 1 if String(fields[1]) == "Team2" else 0
	for argument in OS.get_cmdline_user_args():
		if argument.begins_with("--solver-frames="):
			await _check_saved_geometry(argument.trim_prefix("--solver-frames="), supplied_teams)
			return
	# Discovery stays local; the provider endpoint is deliberately absent here.
	if not expect(OS.get_environment("GW2_PROVIDER_ADDR").is_empty(), "no provider publication configured for the local test"):
		finish()
		return
	main_node = load("res://scenes/main.tscn").instantiate()
	root.add_child(main_node)
	await process_frame
	app_node = root.get_node("App")
	app_node.command("multiplayer")
	app_node.command("create_game")
	if not expect(app_node.net.is_hosting(), "Create Game bound an actual native listener"):
		finish()
		return
	# start() has created the production session but this coroutine has not yielded
	# to its first poll. Record the handshake/local roster as well as later peers.
	var session: GwNetSession = app_node.net.session
	if session != null:
		session.link.frame_received.connect(func(text: String): frames.append(text))
	var info: Dictionary = app_node.net.host_room_info()
	var parsed := GwNet.split_host_port(String(info.address))
	if not expect(await until(func(): return app_node.online and app_node.net.session.my_player_id >= 0), "host joins its own listener through the production IPv6 TCP session"):
		finish()
		return
	expect(app_node.current_screen == "GameSetup" and app_node.state.players.size() == 1, "authoritative host setup contains exactly the connected human")
	peer = GwNetSession.new()
	peer.configure_profile({"name": "Host interoperability peer", "skin": "yellow", "face": "regular_eyes", "hat": "soldier_helmet", "level": 0})
	peer.start("127.0.0.1", int(parsed.port))
	if not expect(await until(func(): return peer.my_player_id >= 0 and peer.is_joined() and session.room.names.get(peer.my_player_id, "") == "Host interoperability peer"), "second IPv4 TCP session joins the same dual-stack port with real identity/profile echo"):
		finish()
		return
	expect(await until(func(): return int(app_node.net.host_room_info().get("current_player_count", 0)) == 2 and app_node.state.players.size() == 2), "live room metadata and setup UI both count two real peers")
	for pid in [session.my_player_id, peer.my_player_id]:
		var soldiers: Array = session.room.players[pid].soldiers
		for _i in maxi(soldiers.size() - 1, 0):
			session.send_request("RemoveSoldierRequest", {"player_id": pid})
	session.send_request("FunctionModeChangeRequest", {})
	expect(await until(func(): return session.room.function_mode == "DiffEqFunction" and peer.room.function_mode == "DiffEqFunction"), "both peers receive the authoritative ODE setting change")
	session.send_request("FunctionModeChangeRequest", {})
	if not expect(await until(func(): return session.room.function_mode == "NormalFunction" and peer.room.function_mode == "NormalFunction"), "both peers receive the restored normal-function setting"):
		finish()
		return
	app_node.command("start_game")
	if not expect(await until(func(): return app_node.current_screen == "PlayScreen" and peer.phase == "started", 30.0), "Start creates actual geometry and starts both connected clients"):
		finish()
		return
	var play: Control = app_node.screens["PlayScreen"]
	var snapshot: Dictionary = play.call("online_state")
	expect((snapshot.soldiers as Array).size() == 2, "rendered battlefield has exactly the two positioned soldiers")
	var previous_turn := ""
	var shots := 0
	var deadline := Time.get_ticks_msec() + 150000
	while Time.get_ticks_msec() < deadline and not bool(session.room.ending):
		peer.poll(0.01)
		if String(session.room.game_state) == "WaitingForFunctions":
			var turn: Dictionary = session.room.turn
			var pid := int(turn.player_id)
			var sid := int(turn.soldier_id)
			var key := "%d:%d" % [sid, int(session.room.end_of_turn_tick)]
			if key != previous_turn:
				snapshot = play.call("online_state")
				snapshot["my_player_id"] = pid
				for soldier in snapshot.soldiers:
					if int(soldier.entity_id) == sid:
						snapshot["shooter"] = soldier
						break
				var expression := await _pick_host_shot(snapshot)
				if expression.is_empty():
					printerr("HOST_SOLVER could not verify a lethal expression; retaining the real EndingGame failure")
					break
				var sender := session if pid == session.my_player_id else peer
				if not expect(sender.submit_function(pid, expression) and sender.fire(pid), "actual peer submitted and fired its announced turn"):
					break
				shots += 1
				previous_turn = key
		await create_timer(0.01).timeout
	expect(shots > 0 and session.count_of("FunctionPoints") > 0 and peer.count_of("FunctionPoints") > 0, "real solver returned trajectory boundaries to both peers")
	expect(await until(func(): return bool(session.room.ending) and bool(peer.room.ending), 1.0), "generated multiplayer game reached actual EndingGame on both clients")
	expect(app_node.open_popups.has("EndGamePopUp"), "host result screen follows the real server ending")
	expect(await until(func(): return session.room.game_state == "Setup" and peer.room.game_state == "Setup", 8.0), "same TCP connections return to setup for a rematch")
	peer.abort()
	peer = null
	expect(await until(func(): return int(app_node.net.host_room_info().get("current_player_count", 0)) == 1), "remote disconnect removes its actual room roster")
	app_node.command("exit_game_setup")
	expect(not app_node.net.is_hosting() and app_node.net.session == null and app_node.local_room_row().is_empty(), "leaving closes owned listener, session and advertisement lifecycle")
	finish()

## The old selftest helper thinned a 0.01 path by 50 and rejected any blocked
## shot, even when it killed the enemy before the wall. Use every production
## point; resolve_points already excludes hits after the first obstruction.
func _verified_hit(expression: String, start: Vector2, direction: float, enemies: Array, obstacles: Array) -> bool:
	var result := GwCore.calculate_path(expression, start, direction)
	if not bool(result.get("ok", false)) or String(result.get("source", "")) != "kernel":
		return false
	var points: PackedVector2Array = result.points
	if points.size() < 2:
		return false
	var judged := GwCore.hit_test(points, enemies, obstacles)
	return bool(judged.get("ok", false)) and not (judged.get("hits", []) as Array).is_empty()


func _search_yield() -> void:
	if peer != null:
		peer.poll(0.0)
	await process_frame


func _pick_host_shot(snapshot: Dictionary) -> String:
	var shooter: Dictionary = snapshot.get("shooter", {})
	if shooter.is_empty():
		return ""
	var start := Vector2(float(shooter.x), float(shooter.y))
	var direction := 1.0 if int(shooter.team) == 0 else -1.0
	var enemies: Array = []
	for soldier in snapshot.soldiers:
		if bool(soldier.alive) and int(soldier.team) != int(shooter.team):
			enemies.append({"pos": Vector2(float(soldier.x), float(soldier.y)), "radius": 0.5})
	var obstacles: Array = []
	var local_obstacles: Array = []
	for obstacle in snapshot.obstacles:
		var center := Vector2(float(obstacle.x), float(obstacle.y))
		var radius := float(obstacle.r)
		obstacles.append({"pos": center, "size": radius})
		local_obstacles.append({"pos": Vector2(center.x * direction, center.y), "size": radius})
	var local_start := Vector2(start.x * direction, start.y)
	for enemy in enemies:
		var target: Vector2 = enemy.pos
		var local_end := Vector2(target.x * direction, target.y)
		var dx := local_end.x - local_start.x
		if dx <= 0.000001:
			continue
		var slope := (target.y - start.y) / dx
		# Cheap families first. Keep sockets and the host pump alive between candidates.
		for frequency in [1.0, 2.0, 3.0]:
			for amplitude in [0.0, 3.0, -3.0, 6.0, -6.0, 9.0, -9.0]:
				var expression := "%.14f*x%+.14f*sin(%.14f*(x%+.14f))" % [slope, amplitude, frequency * PI / dx, -local_start.x]
				if _verified_hit(expression, start, direction, enemies, obstacles):
					print("HOST_SOLVER sine ", expression)
					return expression
				await _search_yield()
		# A monotone-x free path need not fit a parabola or three sine lobes.
		# Plan actual circle-clear segments, then encode their slope changes with
		# positive-part hinges (u+abs(u))/2. No server geometry/life is altered.
		for margin in [0.20, 0.10]:
			var route := await _waypoints(local_start, local_end, local_obstacles, margin)
			if route.size() < 2:
				continue
			var expression := _route_expression(route)
			if expression.length() > 3500:
				continue # The official incoming frame limit is 4096 bytes.
			if _verified_hit(expression, start, direction, enemies, obstacles):
				print("HOST_SOLVER waypoints=%d expression=%s" % [route.size(), expression])
				return expression
			await _search_yield()
	print("HOST_SOLVER no verified lethal path from %s to %s around %d circles" % [start, enemies, obstacles.size()])
	return ""


func _segment_clear(a: Vector2, b: Vector2, obstacles: Array, margin: float) -> bool:
	var segment := b - a
	var length_squared := segment.length_squared()
	for obstacle in obstacles:
		var center: Vector2 = obstacle.pos
		var radius := float(obstacle.size) + margin
		if center.x + radius < a.x or center.x - radius > b.x:
			continue
		var fraction := clampf((center - a).dot(segment) / length_squared, 0.0, 1.0)
		if center.distance_squared_to(a + fraction * segment) <= radius * radius:
			return false
	return true


## A forward visibility grid. Circle distance only proposes a candidate; the
## final expression must pass the real rasterized sampler/collision kernel.
func _waypoints(start: Vector2, target: Vector2, obstacles: Array, margin: float) -> PackedVector2Array:
	var columns := maxi(1, int(ceil((target.x - start.x) / 0.75)))
	var layers: Array[PackedVector2Array] = [PackedVector2Array([start])]
	var parents: Array[PackedInt32Array] = [PackedInt32Array([-1])]
	var costs := PackedFloat64Array([0.0])
	for column in range(1, columns + 1):
		var x := lerpf(start.x, target.x, float(column) / float(columns))
		var points := PackedVector2Array()
		if column == columns:
			points.append(target)
		else:
			for row in range(59):
				points.append(Vector2(x, -14.5 + 0.5 * row))
			points.append(Vector2(x, start.y))
			points.append(Vector2(x, target.y))
		var next_costs := PackedFloat64Array()
		var previous := PackedInt32Array()
		next_costs.resize(points.size())
		next_costs.fill(INF)
		previous.resize(points.size())
		previous.fill(-1)
		var old: PackedVector2Array = layers.back()
		for row in points.size():
			var point := points[row]
			for before in old.size():
				if not is_finite(costs[before]) or absf(point.y - old[before].y) > 6.0:
					continue
				var distance := point.distance_to(old[before])
				var cost := costs[before] + distance
				if cost >= next_costs[row]:
					continue
				if _segment_clear(old[before], point, obstacles, margin):
					next_costs[row] = cost
					previous[row] = before
		layers.append(points)
		parents.append(previous)
		costs = next_costs
		await _search_yield()
	if not is_finite(costs[0]):
		return PackedVector2Array()
	var route := PackedVector2Array()
	var index := 0
	for column in range(columns, -1, -1):
		route.append(layers[column][index])
		index = parents[column][index]
	route.reverse()
	# Remove grid stair-steps while retaining the same obstacle clearance.
	var compact := PackedVector2Array([route[0]])
	index = 0
	while index < route.size() - 1:
		var next := route.size() - 1
		while next > index + 1 and not _segment_clear(route[index], route[next], obstacles, margin):
			next -= 1
		compact.append(route[next])
		index = next
	return compact


func _route_expression(route: PackedVector2Array) -> String:
	var slope := (route[1].y - route[0].y) / (route[1].x - route[0].x)
	var expression := "%.14f*x" % slope
	for index in range(1, route.size() - 1):
		var next_slope := (route[index + 1].y - route[index].y) / (route[index + 1].x - route[index].x)
		var change := (next_slope - slope) * 0.5
		var inner := "(x%+.14f)" % -route[index].x
		expression += "%+.14f*(%s+abs%s)" % [change, inner, inner]
		slope = next_slope
	return expression


## Reproduce a reported random layout from actual recorded protocol frames:
## --script res://tools/host_flow_check.gd -- --solver-frames=ABSOLUTE_JSONL
## This mode only proposes and verifies formulas; it does not start a listener.
func _check_saved_geometry(path: String, supplied_teams: Dictionary) -> void:
	var entities := {}
	var obstacles: Array = []
	for line in FileAccess.get_file_as_string(path).split("\n", false):
		var message := GwNetFrame.parse_message(line)
		if message.is_empty():
			continue
		var body: Dictionary = message.body
		var kind := String(message.kind)
		# Snapshot the first round up to the calculation boundary, allowing PosInfo
		# after WaitingForFunctions. No deaths/later-round changes enter the input.
		if kind == "GameStateInfo" and String(body.game_state) == "CalculatingResults":
			break
		var id := -1
		if kind in ["SoldierInfo", "TurnInfo"]:
			id = int(body.soldier_id)
		elif kind in ["TeamInfo", "PosInfo", "LifeInfo"]:
			id = int(body.entity_id)
		if id > 0 and not entities.has(id):
			entities[id] = {"entity_id": id, "alive": true}
		match kind:
			"SoldierInfo", "TurnInfo":
				if id > 0:
					entities[id].player_id = int(body.player_id)
			"EntityRemoved":
				entities.erase(int(body.entity_id))
			"TeamInfo":
				entities[id].team = 1 if String(body.team) == "Team2" else 0
			"PosInfo":
				entities[id].x = float(body.pos_x)
				entities[id].y = float(body.pos_y)
			"LifeInfo":
				entities[id].alive = bool(body.alive)
			"ClearObstacles":
				obstacles.clear()
				for entity in entities.values():
					entity.erase("x")
					entity.erase("y")
			"AddObstacle":
				obstacles.append({"x": float(body.pos_x), "y": float(body.pos_y), "r": float(body.radius)})
	var positioned: Array = []
	for entity in entities.values():
		if entity.has("player_id") and entity.has("x") and entity.has("y"):
			if not entity.has("team") and supplied_teams.has(int(entity.entity_id)):
				entity.team = int(supplied_teams[int(entity.entity_id)])
				print("HOST_SOLVER supplied observed team for partial capture entity %d: Team%d" % [int(entity.entity_id), int(entity.team) + 1])
			positioned.append(entity)
	if expect(positioned.size() == 2, "saved real geometry contains two positioned soldiers"):
		var teams_known := positioned.all(func(entity): return entity.has("team"))
		if expect(teams_known, "saved soldier teams are recorded or explicitly supplied; no position-based inference"):
			for shooter in positioned:
				var expression := await _pick_host_shot({"shooter": shooter, "soldiers": positioned, "obstacles": obstacles})
				expect(not expression.is_empty(), "saved random geometry has a production-verified lethal expression for team %d" % int(shooter.team))
	print("HOST_SOLVER_CHECK %d checks, %d failures" % [checks, failures])
	quit(1 if failures > 0 else 0)


func finish() -> void:
	if peer != null:
		peer.abort()
		peer = null
	if app_node != null:
		app_node.net.leave()
		app_node.close_local_room()
		app_node.net.stop_broker()
		app_node.audio.stop_all()
		await create_timer(0.1).timeout
	var output := FileAccess.open("res://../.agent-work/host_flow_frames.jsonl", FileAccess.WRITE)
	if output != null:
		for frame in frames:
			output.store_line(frame)
		output.close()
	if main_node != null:
		main_node.queue_free()
	await process_frame
	print("HOST_FLOW %d checks, %d failures, %d actual incoming frames" % [checks, failures, frames.size()])
	quit(1 if failures > 0 else 0)
