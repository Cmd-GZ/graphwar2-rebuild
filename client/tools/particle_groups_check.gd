extends SceneTree
## Original constructor/lifecycle observations, not original renderer pixel parity.
## --render additionally verifies actual triangle/line/circle drawing and saves PNG.

const NANO := 16_666_666
var checks := 0
var failures := 0
var started_ids: Array = []

func expect(condition: bool, label: String) -> void:
	checks += 1
	if not condition:
		failures += 1
	print("%s %s" % ["PASS" if condition else "FAIL", label])

func _initialize() -> void:
	call_deferred("run_checks")

func run_checks() -> void:
	var host: Object = ClassDB.instantiate("KernelProcessHost")
	host.call("reset")
	var drawer := ClassDB.instantiate("EffectDrawer") as Control
	drawer.size = Vector2(1000, 600)
	drawer.set("flip_y", true)
	root.add_child(drawer)
	drawer.set_process(false)
	drawer.call("set_now_tick", 1000)
	# Counts, particle T/D and phase from original RVA0xc7400, not UI mappings.
	var expected := [[80, 1010, 15, 1], [64, 1008, 60, 2], [96, 1020, 30, 4], [64, 1008, 60, 5]]
	for kind in 4:
		var id := int(drawer.call("spawn_group", 1.25, -2.5, kind))
		expect(int(drawer.call("group_particle_count", id)) == int(expected[kind][0]), "kind%d original particle count" % kind)
		var state: PackedFloat64Array = drawer.call("group_particle_state", id, 0)
		expect(state.size() == 7 and int(state[4]) == int(expected[kind][1]) and int(state[5]) == int(expected[kind][2]) and int(state[6]) == int(expected[kind][3]), "kind%d original T D phase fields" % kind)
		if kind == 0:
			var tail: PackedFloat64Array = drawer.call("group_particle_state", id, 64)
			expect(int(tail[6]) == 0 and int(tail[5]) == 15, "Explosion has 64 polygons followed by 16 circles")
	drawer.call("step", 1.0 / 60.0)
	await process_frame
	await process_frame
	if OS.get_cmdline_user_args().has("--render"):
		await RenderingServer.frame_post_draw
		expect(int(drawer.call("drawn_polygon_total")) > 0, "real renderer received original triangle geometry")
		expect(int(drawer.call("drawn_line_total")) > 0, "real renderer received original line endpoints")
		expect(int(drawer.call("drawn_circle_total")) > 0, "real renderer received particle circles")
		expect(int(drawer.call("polygon_skipped_total")) == 0, "original groups need no placeholder polygons")
		var output := OS.get_environment("GW2_PARTICLE_SCREENSHOT")
		if not output.is_empty():
			expect(root.get_texture().get_image().save_png(output) == OK, "actual particle screenshot saved")
	drawer.call("clear_effects")
	drawer.call("use_shared_clock", true)
	drawer.set_process(true)
	drawer.connect("effect_started", func(id: int): started_ids.append(id))
	var events: Object = ClassDB.instantiate("GwNetEvents")
	events.call("reset")
	events.call("effect_info", 700, 1.234567890123, -2.5, "ExplosionEffect", 2)
	await process_frame
	expect(int(drawer.call("scheduled_count")) == 1, "typed wire event queues ID without construction")
	expect(int(drawer.call("group_particle_count", 700)) == -1, "future source tick has no group")
	expect(started_ids.is_empty(), "future source tick has no audio start notification")
	host.call("set_elapsed_nanos", 2 * NANO + 1)
	host.call("drive_frame", 0.0)
	await process_frame
	await process_frame
	expect(int(host.call("tick_handler_tick")) == 2, "actual native producer reached source tick")
	expect(int(drawer.call("group_particle_count", 700)) == 80, "native process constructs full group at source tick")
	expect(started_ids == [700], "audio source gate starts once independently of particle lifetime")
	var before: PackedFloat64Array = drawer.call("group_particle_state", 700, 0)
	expect(before.size() == 7 and before[0] == 1.234567890123, "manager center keeps f64 precision instead of view Vector2 narrowing")
	var steps := int(drawer.call("actual_particle_tick_steps"))
	await process_frame
	await process_frame
	var still: PackedFloat64Array = drawer.call("group_particle_state", 700, 0)
	expect(still == before, "process and draw do not step particles without an actual tick")
	expect(int(drawer.call("actual_particle_tick_steps")) == steps, "paused frame count does not manufacture tick callbacks")
	host.call("set_elapsed_nanos", 3 * NANO + 1)
	host.call("drive_frame", 0.0)
	await process_frame
	await process_frame
	var moved: PackedFloat64Array = drawer.call("group_particle_state", 700, 0)
	expect(int(drawer.call("actual_particle_tick_steps")) == steps + 1, "one actual native tick produces one group step")
	expect(moved.size() == 7 and (moved[0] != before[0] or moved[1] != before[1]), "real tick moves the actual native particle")
	expect(started_ids == [700], "subsequent frames do not repeat audio start")
	drawer.call("clear_effects")
	expect(int(drawer.call("effect_count")) == 0 and int(drawer.call("scheduled_count")) == 0, "clear removes active groups and pending IDs")
	drawer.queue_free()
	await process_frame
	print("PARTICLE_GROUPS_CHECK %d passed, %d failed" % [checks - failures, failures])
	quit(0 if failures == 0 else 1)
