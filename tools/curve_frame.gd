extends SceneTree
## Replay an existing recording on the live Rust path, then read back the viewport.
## Each tick takes either a curve point count or a visible:<id> / hidden:<id>
## expectation for a single-layer target with a distinct skin texture.

func _initialize() -> void:
	run.call_deferred()


func check_target(plane: Node, expected: String) -> bool:
	var fields := expected.split(":")
	if fields.size() != 2 or fields[0] not in ["visible", "hidden"] or not fields[1].is_valid_int():
		return false
	var id := int(fields[1])
	var drawer: Control = plane.call("entity_drawer")
	var skin := String(drawer.call("sprite_texture_path", id, 0))
	if skin.is_empty():
		return false
	for index in [1, 2]:
		if not String(drawer.call("sprite_texture_path", id, index)).is_empty():
			return false
	var matches := 0
	for child in drawer.get_children():
		if child is Sprite2D and child.texture != null and child.texture.resource_path == skin:
			if child.visible != (fields[0] == "visible"):
				return false
			matches += 1
	return matches == 1


func run() -> void:
	var args := OS.get_cmdline_user_args()
	if args.size() < 4 or args.size() % 2 != 0:
		push_error("Expected recording, output directory and tick / expectation pairs")
		quit(2)
		return
	var main: Node = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await process_frame
	await process_frame
	var started := bool(main.call("live_start_replay_path", args[0]))
	if not started:
		push_error("Could not load " + args[0])
		quit(1)
		return
	main.call("live_replay_set_paused", true)
	print("RENDER ", RenderingServer.get_current_rendering_method(), " ",
		RenderingServer.get_current_rendering_driver_name(), " MSAA=", root.msaa_2d,
		" size=", root.size)
	var plane := main.find_child("GraphwarPlane", true, false)
	if plane == null:
		push_error("Missing GraphwarPlane")
		quit(1)
		return
	main.set_process(false)
	for i in range(2, args.size(), 2):
		var fraction := float(args[i])
		var tick := int(fraction)
		var got := int(main.call("live_replay_seek", tick))
		if got != tick:
			push_error("Expected replay tick %d but got %d" % [tick, got])
			quit(1)
			return
		plane.call("set_fractional_tick", fraction)
		plane.call("feed_and_sync_transform")
		for frame in 6:
			await RenderingServer.frame_post_draw
		var img := root.get_texture().get_image()
		if img == null or img.is_empty() or img.save_png(args[1].path_join(str(got) + ".png")) != OK:
			push_error("Cannot read or save the viewport")
			quit(1)
			return
		if not args[i + 1].is_valid_int():
			if not check_target(plane, args[i + 1]):
				push_error("Target visibility mismatch at %d: %s" % [got, args[i + 1]])
				quit(1)
				return
			print("TARGET ", got, " ", args[i + 1])
			continue
		var pts: PackedVector2Array = main.call("live_plane_points")
		if pts.size() != int(args[i + 1]):
			push_error("Wrong point count at %d, got %d" % [got, pts.size()])
			quit(1)
			return
		print("CAPTURE ", got, " ", img.get_size(), " n=", pts.size(), " last=", pts[-1] if pts.size() else "-")
	main.call("live_disconnect")
	main.queue_free()
	await create_timer(0.75).timeout
	print("CAPTURE_DONE")
	quit(0)
