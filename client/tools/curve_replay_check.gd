extends SceneTree
## Drive real managers through the replay path. The original frame evidence for
## two successive shots by the same soldier is in fixtures/curve_raster_truth.tsv.

var main: Node
var plane: Control
var checks := 0
var failures := 0


func _initialize() -> void:
	run.call_deferred()


func check(ok: bool, label: String) -> void:
	checks += 1
	if not ok:
		failures += 1
		push_error(label)


func recording() -> String:
	var rows := PackedStringArray()
	var event := func(tick: int, data: Dictionary):
		rows.append(JSON.stringify({"tick": tick, "event": data}))
	event.call(1, {"GameStateInfo": {"game_state": "Connecting"}})
	event.call(2, {"GameStateInfo": {"game_state": "Setup"}})
	event.call(4, {"SoldierInfo": {"soldier_id": 210, "player_id": 20}})
	event.call(4, {"SoldierInfo": {"soldier_id": 211, "player_id": 21}})
	event.call(5, {"ColorInfo": {"entity_id": 20, "color": {"r": 125, "g": 104, "b": 0}}})
	# A color on the soldier itself must not mask the player's color.
	event.call(5, {"ColorInfo": {"entity_id": 210, "color": {"r": 0, "g": 40, "b": 60}}})
	event.call(5, {"TeamInfo": {"entity_id": 210, "team": "Team1"}})
	event.call(5, {"TeamInfo": {"entity_id": 211, "team": "Team1"}})
	event.call(8, {"GameStateInfo": {"game_state": "WaitingForFunctions"}})
	var shot := func(owner: int, tick: int, start: float):
		event.call(tick - 5, {"FunctionInfo": {"owner_id": owner, "function": "x", "corrected_function": "0"}})
		event.call(tick - 5, {"FunctionPoints": {"owner_id": owner, "start_x": start,
			"start_y": 0.0, "end_x": start + 2.0}})
		event.call(tick - 5, {"FunctionActive": {"owner_id": owner, "active_tick": tick}})
	shot.call(210, 100, -1.0)
	shot.call(211, 100, 2.0)
	# Change a second function while its previous line is still visible.
	event.call(106, {"FunctionInfo": {"owner_id": 211, "function": "1", "corrected_function": null}})
	shot.call(210, 200, -4.0)
	event.call(300, {"GameStateInfo": {"game_state": "EndingGame"}})
	return "\n".join(rows) + "\n"


func seek(tick: int, count: int) -> void:
	check(main.call("live_replay_seek", tick) == tick, "seek %d" % tick)
	await process_frame
	await process_frame
	var expected: Dictionary = main.call("live_state_snapshot")
	check(expected.active_function_count == count, "manager active count at %d" % tick)
	var visible := int(plane.call("line_count"))
	var children := plane.get_children().filter(func(node): return node is Line2D)
	check(children.size() == visible, "all active lines are direct plane children at %d" % tick)
	check(visible == count, "visible lines at %d, got %d instead of %d" % [tick, visible, count])


func line(id: int) -> Line2D:
	var key := int(plane.call("line_instance_id", id))
	if key == -1:
		return null
	var result := instance_from_id(key) as Line2D
	return result if result != null and result.get_parent() == plane else null

func run() -> void:
	preload("res://tools/selftest_runner.gd").prepare_window(root)
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await process_frame
	await process_frame
	var loaded := bool(main.call("live_start_replay_text", recording()))
	check(loaded, "load replay")
	if not loaded:
		quit(1)
		return
	main.call("live_replay_set_paused", true)
	plane = main.find_child("GraphwarPlane", true, false)
	await seek(99, 0)
	await seek(101, 2)
	var first := line(210)
	var other := line(211)
	check(first != null and other != null, "both lines present")
	if first != null and other != null:
		check(first.default_color.is_equal_approx(Color8(125, 104, 0)), "read player color")
		check(other.default_color.is_equal_approx(Color.RED), "missing owner color uses red")
		check(first.get_point_count() == 30, "first 30 points")
		await seek(105, 2)
		check(first == line(210) and first.get_point_count() == 150, "append to same Line2D")
		await seek(106, 1)
		check(line(211) == null, "remove the line missing from the manager")
		check(first == line(210) and first.get_point_count() == 180, "other line stays intact")
		# Skip the interval in which there were no active functions.
		await seek(201, 1)
		var next := line(210)
		check(next != null and not is_instance_valid(first), "new shot gets a fresh Line2D")
		if next != null:
			check(next.get_point_count() == 30, "old points do not carry over")
			check(next.get_point_position(0).x < -3.95, "second shot starts at -4")
		await seek(210, 1)
		check(is_instance_valid(next) and line(210) == next and next.default_color.a < 1.0, "retain the line during fade")
		await seek(270, 0)
		check(line(210) == null, "remove after fade")
		await seek(103, 2)
		var rewound := line(210)
		check(rewound != null and rewound.get_point_count() == 90
			and rewound.get_point_position(0).x > -1.05, "rewind restores original curve")
		check(main.call("live_replay_step_ticks", 98) == 98, "advance directly to second shot")
		await process_frame
		await process_frame
		var advanced := line(210)
		check(advanced != null and not is_instance_valid(rewound) and line(211) == null,
			"multi-tick step also retires previous lines")
		check(advanced != null and advanced.get_point_count() == 30
			and advanced.get_point_position(0).x < -3.95, "no old points on the step path")
	main.call("live_disconnect")
	await process_frame
	check(line(210) == null and line(211) == null, "disconnect clears all lines")
	main.queue_free()
	await create_timer(0.4).timeout
	print("CURVE_REPLAY %d passed, %d failed" % [checks - failures, failures])
	quit(1 if failures else 0)
