extends SceneTree
## Exercise the packed controls, replacing the actual replay client twice.
## Keep the root idle. Only event delivery and the drawers themselves may
## change the pending rectangles, effect IDs and particle tick count.

var main: Node
var plane: Control
var effects: Control
var checks := 0
var failures := 0


func _initialize() -> void:
	run.call_deferred()


func check(ok: bool, label: String) -> void:
	checks += 1
	if not ok:
		failures += 1
		push_error(label)


func recording(id: int) -> String:
	var lines := PackedStringArray()
	var send := func(tick: int, event: Dictionary):
		lines.append(JSON.stringify({"tick": tick, "event": event}))
	send.call(1, {"GameStateInfo": {"game_state": "Connecting"}})
	send.call(2, {"GameStateInfo": {"game_state": "Setup"}})
	send.call(4, {"GameStateInfo": {"game_state": "WaitingForFunctions"}})
	send.call(10, {"AddObstacle": {"pos_x": 1.0, "pos_y": 2.0, "radius": 0.875}})
	send.call(12, {"DestroyObstacle": {"pos_x": -1.0, "pos_y": -2.0, "radius": 0.875}})
	send.call(14, {"ClearObstacles": {}})
	send.call(14, {"AddObstacle": {"pos_x": 4.0, "pos_y": 0.0, "radius": 1.25}})
	send.call(16, {"EffectInfo": {"effect_id": id, "pos_x": -2.5, "pos_y": 4.0,
		"effect_type": "ExplosionEffect", "start_tick": 16}})
	send.call(160, {"GameStateInfo": {"game_state": "EndingGame"}})
	return "\n".join(lines) + "\n"


func seek(tick: int, expected_rects: int) -> void:
	check(int(main.call("live_replay_seek", tick)) == tick, "seek %d" % tick)
	var got := int(plane.call("partial_update_count"))
	check(got == expected_rects, "at %d pending rectangles %d, expected %d" % [tick, got, expected_rects])


func session(id: int, process_before_rewind: bool) -> void:
	check(bool(main.call("live_start_replay_text", recording(id))), "open client %d" % id)
	# First checkpoint is ExplosionEffect.start_tick + 9, before the next Godot frame.
	check(int(main.call("live_state_snapshot").tick) == 25, "first checkpoint")
	check(int(effects.call("scheduled_count")) == 1, "one effect at the first checkpoint")
	main.call("live_replay_set_paused", true)
	if process_before_rewind:
		await process_frame
		await process_frame
		check(int(effects.call("group_particle_count", id)) == 80, "first group processed")
		check(int(effects.call("active_group_capacity")) > 0, "group table allocated")
	# clear_state clears groups, leaving pending IDs untouched (plane_state_truth.jsonl).
	var retained := 0 if process_before_rewind else 1
	seek(6, 1)
	check(int(effects.call("scheduled_count")) == retained, "pending IDs survive clear_state")
	check(int(effects.call("active_group_capacity")) == 0, "rewind replaces the group table")
	await process_frame
	await process_frame
	check(int(effects.call("scheduled_count")) == retained, "missing IDs remain pending")
	check(int(plane.call("partial_update_count")) == 0, "consumed initial full refresh")
	seek(10, 1)
	seek(12, 2)
	# A clear replaces both pending rectangles with one full upload.
	seek(14, 2)
	seek(16, 2)
	check(int(effects.call("scheduled_count")) == retained + 1, "one new delivery before process")
	await process_frame
	await process_frame
	check(int(plane.call("partial_update_count")) == 0, "consumed both uploads")
	check(int(effects.call("scheduled_count")) == 0, "process consumed the pending effect")
	check(int(effects.call("group_particle_count", id)) == 80, "one explosion group")
	var before := int(effects.call("actual_particle_tick_steps"))
	check(int(main.call("live_replay_step_ticks", 3)) == 3, "step three ticks")
	var steps := int(effects.call("actual_particle_tick_steps")) - before
	check(steps == 3, "three tick deliveries, got %d" % steps)
	seek(6, 1)
	check(int(effects.call("group_particle_count", id)) == -1, "rewind cleared the old group")
	await process_frame
	await process_frame
	seek(16, 2)
	check(int(effects.call("scheduled_count")) == 1, "one reattached effect")
	await process_frame
	await process_frame
	check(int(effects.call("group_particle_count", id)) == 80, "new manager after rewind")


func run() -> void:
	preload("res://tools/selftest_runner.gd").prepare_window(root)
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	main.set_process(false)
	plane = main.find_child("GraphwarPlane", true, false)
	effects = plane.call("effect_drawer")
	await process_frame
	await session(441, false)
	await session(442, true)
	check(int(effects.call("group_particle_count", 441)) == -1, "replacement dropped old group")
	main.call("live_disconnect")
	await process_frame
	main.queue_free()
	await create_timer(0.4).timeout
	print("DRAWER_SUBSCRIPTIONS %d passed, %d failed" % [checks - failures, failures])
	quit(int(failures != 0))
