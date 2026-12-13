extends SceneTree
## Replay an existing recording on the live Rust path, then read back the viewport.

func _initialize() -> void:
	run.call_deferred()


func run() -> void:
	var args := OS.get_cmdline_user_args()
	if args.size() < 4 or args.size() % 2 != 0:
		push_error("Expected recording, output directory and fractional tick / point count pairs")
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
		# Visit the interval between the two shots just as in continuous playback.
		if i > 2 and float(args[i - 2]) < 1440 and tick > 1440:
			main.call("live_replay_seek", 1440)
			await RenderingServer.frame_post_draw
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
