extends SceneTree
## Real renderer integration test. Requires the built native extension and a
## real replay; never substitutes dummy viewport pixels in headless mode.
## godot --path client --script ../tests/video_export_driver.gd -- --replay=FILE --out=DIR

var failures := 0


func _initialize() -> void:
	call_deferred("_run")


func expect(condition: bool, message: String) -> void:
	print("%s %s" % ["PASS" if condition else "FAIL", message])
	if not condition:
		failures += 1


func _run() -> void:
	var replay_path := ""
	var output_dir := ""
	for argument in OS.get_cmdline_user_args():
		if argument.begins_with("--replay="):
			replay_path = argument.trim_prefix("--replay=")
		elif argument.begins_with("--out="):
			output_dir = argument.trim_prefix("--out=")
	if replay_path == "" or output_dir == "" or DisplayServer.get_name() == "headless":
		print("Use a real renderer and -- --replay=FILE --out=DIR")
		quit(2)
		return
	var scene: PackedScene = load("res://scenes/main.tscn")
	root.add_child(scene.instantiate())
	await process_frame
	var app := root.get_node("App")
	app.state.reset_replay(replay_path)
	app.call("_begin_match")
	await process_frame
	await RenderingServer.frame_post_draw
	var play: Control = app.screens["PlayScreen"]
	var controller := GwMediaExportController.new()
	# The App command route owns this guard; this direct controller test mirrors
	# it so temporary recording silence cannot become a persisted preference.
	app.set("_media_exporting", true)
	var muted_before := bool(app.store.muted)
	var results := {}
	DirAccess.make_dir_recursive_absolute(output_dir)
	var default_path := String(GwMediaExport.media_path("png")).replace("\\", "/")
	expect(default_path.contains("/Graphwar/graphwar_") and default_path.ends_with(".png"),
		"original Pictures/Graphwar/graphwar_epoch.png naming")
	var screenshot: Dictionary = await controller.execute(play, "save_screenshot", output_dir.path_join("screenshot.png"))
	results["screenshot"] = screenshot
	expect(bool(screenshot.get("ok", false)), "screenshot controller wrote a real PNG")
	if bool(screenshot.get("ok", false)):
		var decoded := Image.load_from_file(String(screenshot.path))
		expect(decoded != null and not decoded.is_empty(), "PNG reopens in the image decoder")
		expect(decoded.get_width() == int(screenshot.width) and decoded.get_height() == int(screenshot.height),
			"PNG dimensions match the actual viewport")
		# Exact PNG pixels, independently reloaded from a real captured image.
		var source: Image = play.get_viewport().get_texture().get_image()
		var codec := GwMediaExport.new()
		var png: Dictionary = codec.save_screenshot(source, output_dir.path_join("roundtrip.png"))
		var roundtrip := Image.load_from_file(String(png.path))
		expect(source.get_data() == roundtrip.get_data(), "PNG preserves every captured pixel byte")
	var before_clip: Dictionary = play.call("replay_state")
	var clip: Dictionary = await controller.execute(play, "save_clip", output_dir.path_join("clip.mp4"))
	results["clip"] = clip
	results["clip_start_tick"] = int(before_clip.tick)
	results["clip_end_tick"] = int(play.call("replay_state").tick)
	expect(bool(clip.get("ok", false)), "clip controller wrote the current-to-next-boundary MP4")
	if bool(clip.get("ok", false)):
		expect(FileAccess.get_file_as_bytes(String(clip.path)).size() > 100, "clip has real MP4 data")
		expect(int(clip.frames) > 0 and int(clip.fps) == 60, "clip encoded frames at 60fps")
		expect(int(clip.encoding_attempts) == int(results.clip_end_tick) - int(results.clip_start_tick) + 1,
			"clip includes each tick from the current position through the next boundary")
		var expected_end := -1
		for tick in before_clip.get("clip_checkpoints", []):
			if int(tick) > int(before_clip.tick):
				expected_end = int(tick)
				break
		expect(int(results.clip_end_tick) == expected_end, "clip selects the strictly greater next clip checkpoint")
	app.state.reset_replay(replay_path)
	app.call("_begin_match")
	await process_frame
	var master_bus := AudioServer.get_bus_index("Master")
	var bus_mute_before := AudioServer.is_bus_mute(master_bus)
	controller.call_deferred("cancel")
	var cancelled: Dictionary = await controller.execute(play, "save_clip", output_dir.path_join("cancelled.mp4"))
	expect(bool(cancelled.get("cancelled", false)), "recording can be cancelled while waiting for a rendered frame")
	expect(not FileAccess.file_exists(output_dir.path_join("cancelled.mp4")), "cancellation does not create a partial MP4")
	expect(AudioServer.is_bus_mute(master_bus) == bus_mute_before, "cancellation restores the previous audio mute")
	var before_summary: Dictionary = play.call("replay_state")
	var summary: Dictionary = await controller.execute(play, "save_summary", output_dir.path_join("summary.mp4"))
	results["summary"] = summary
	results["summary_end_tick"] = int(play.call("replay_state").tick)
	expect(bool(summary.get("ok", false)), "summary controller wrote a real MP4")
	if bool(summary.get("ok", false)):
		expect(int(summary.frames) > 0 and int(summary.encoding_attempts) % 30 == 0, "summary attempts thirty encodes per checkpoint")
		var clip_checkpoints: PackedInt64Array = before_summary.get("clip_checkpoints", PackedInt64Array())
		var end_tick := int(clip_checkpoints[clip_checkpoints.size() - 1]) if not clip_checkpoints.is_empty() else -1
		var snapshots := 0
		var final_checkpoint := -1
		for tick in before_summary.get("checkpoints", []):
			snapshots += 1
			final_checkpoint = int(tick)
			if int(tick) >= end_tick:
				break
		expect(int(results.summary_end_tick) == final_checkpoint,
			"summary captures through the first navigation checkpoint at or beyond the final clip boundary")
		expect(int(summary.encoding_attempts) == snapshots * 30, "summary samples the native navigation checkpoints")
	expect(bool(app.store.muted) == muted_before, "export silence leaves the stored mute preference unchanged")
	app.set("_media_exporting", false)
	results["failures"] = failures
	var report := FileAccess.open(output_dir.path_join("report.json"), FileAccess.WRITE)
	report.store_string(JSON.stringify(results, "\t"))
	report.close()
	print("MEDIA_EXPORT_RESULT ", JSON.stringify(results))
	quit(1 if failures else 0)
