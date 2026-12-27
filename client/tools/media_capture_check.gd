extends SceneTree
## Use an isolated HOME and XDG picture directory for the rendered test.
## Headless checks the same button and cleanup but has no image to save.

# Recovered holders call through to these stand-ins. No native albums are written.
class Gallery:
	var calls := []
	var grid: Control
	var label: RichTextLabel
	var feedback := []
	func delivered(platform: String, kind: String, path: String) -> void:
		calls.append([platform, kind, path])
		print("MEDIA_DELIVERED %s %s" % [platform, kind])
		feedback.append([grid.visible, label.get_parsed_text().strip_edges()])
	func publishImageToGallery(path: String) -> void:
		delivered("Android", "image", path)
	func publishVideoToGallery(path: String) -> void:
		delivered("Android", "video", path)
	func publish_image_to_album(path: String) -> void:
		delivered("iOS", "image", path)
	func publish_video_to_album(path: String) -> void:
		delivered("iOS", "video", path)


# A window-wide search reaches this sibling before the actual holder.
class Sibling extends Control:
	var calls := []
	func publish_image_to_album(path: String) -> void:
		calls.append(["image", path])
	func publish_video_to_album(path: String) -> void:
		calls.append(["video", path])


var sibling: Sibling
var album := OS.get_environment("GW2_ALBUM_TEST_OS")
var gallery := Gallery.new()
var failures := 0
var checks := 0


func _initialize() -> void:
	run.call_deferred()


func check(ok: bool, message: String) -> bool:
	checks += 1
	if not ok:
		failures += 1
		push_error(message)
	return ok


func finish() -> void:
	if is_instance_valid(sibling):
		sibling.free()
	print("MEDIA_CAPTURE checks=%d failures=%d" % [checks, failures])
	quit(1 if failures else 0)


func media_directory(pictures: String) -> String:
	if album == "iOS":
		return ProjectSettings.globalize_path("user://graphwar_media/")
	return pictures + "/Graphwar"


func check_album(logs: PackedStringArray, kind: String, path: String) -> PackedStringArray:
	if album in ["iOS", "Android"]:
		check(sibling.calls.is_empty(), "wrong album sibling %s" % [sibling.calls])
		check(gallery.calls == [[album, kind, path]], "holder delivery %s" % [gallery.calls])
		check(gallery.feedback == [[true, path]], "deferred after controls and feedback %s" % [gallery.feedback])
		check(not logs.is_empty() and logs[-1].ends_with(" UTC] publishing %s: %s" % [kind, path]),
				"holder called root.log, got %s" % [logs])
		if not logs.is_empty():
			logs.remove_at(logs.size() - 1)
	else:
		check(gallery.calls.is_empty(), "unexpected album call %s" % [gallery.calls])
	gallery.calls.clear()
	gallery.feedback.clear()
	return logs


func run() -> void:
	var rendered := DisplayServer.get_name() != "headless"
	var pictures := OS.get_system_dir(OS.SYSTEM_DIR_PICTURES, false)
	if rendered:
		var expected := OS.get_environment("GW2_CAPTURE_TEST_DIR")
		if not check(not expected.is_empty() and pictures == expected,
				"Use a dedicated GW2_CAPTURE_TEST_DIR equal to the test OS pictures directory"):
			finish()
			return
		if not check(not DirAccess.dir_exists_absolute(media_directory(pictures)),
				"Use a clean directory so this test cannot replace an existing capture"):
			finish()
			return
	preload("res://tools/selftest_runner.gd").prepare_window(root)
	var main: Node = load("res://scenes/main.tscn").instantiate()
	if not main.has_method("live_start_replay_text"):
		main.free()
		check(false, "Use a diagnostic build here. Test player builds with replay_export_scene.py.")
		finish()
		return
	if album in ["iOS", "Android"]:
		sibling = Sibling.new()
		sibling.name = "IOS_album_holder" if album == "iOS" else "Android_mediastore_holder"
		root.add_child(sibling)
	root.add_child(main)
	await process_frame
	await process_frame
	main.get_node("Android_mediastore_holder").set("android_mediastore", gallery)
	main.get_node("IOS_album_holder").set("album_ios", gallery)
	var rows := PackedStringArray()
	var event := func(tick: int, state: String):
		rows.append(JSON.stringify({"tick": tick, "event": {"GameStateInfo": {"game_state": state}}}))
	event.call(1, "Connecting")
	event.call(2, "Setup")
	event.call(8, "WaitingForFunctions")
	event.call(23, "ExecutingResults")
	event.call(26, "WaitingForFunctions")
	event.call(27, "ExecutingResults")
	event.call(30, "EndingGame")
	if not check(main.call("live_start_replay_text", "\n".join(rows) + "\n"), "load replay"):
		finish()
		return
	main.call("live_replay_set_paused", true)
	main.call("live_replay_seek", 22)
	for i in 4:
		await process_frame
	var grid := main.find_child("RightReplaysButtonsGrid", true, false) as Control
	var label := main.find_child("ViewFunctionsLabel", true, false) as RichTextLabel
	if not check(grid != null and grid.is_visible_in_tree() and label != null, "mounted replay UI"):
		finish()
		return
	gallery.grid = grid
	gallery.label = label
	var button := grid.get_node("GraphwarButton") as Button
	check(button.get("input_text") == "save_screenshot", "screenshot command")
	main.call("log_take")
	on_request_permissions_result.emit("WRITE", false)
	var logs: PackedStringArray = main.call("log_take")
	check(logs.is_empty(), "permission result must not run during signal emission")
	await process_frame
	logs = main.call("log_take")
	check(logs.size() == 1 and logs[0].ends_with("Request permissions returned. WRITE = false."),
			"MainLoop permission result signal")
	button.emit_signal("pressed")
	await process_frame
	check(not grid.visible, "button must hide replay controls")
	await process_frame
	check(not grid.visible, "keep hidden for one redraw")
	await process_frame
	check(grid.visible, "restore replay controls after capture")
	if rendered:
		var path := label.get_parsed_text().strip_edges()
		var prefix := media_directory(pictures) + "/graphwar_"
		if check(path.begins_with(prefix) and path.ends_with(".png") and FileAccess.file_exists(path),
				"feedback should name the saved file, got %s" % path):
			check(path.trim_prefix(prefix).trim_suffix(".png").is_valid_int(), "Unix timestamp")
			var image := Image.load_from_file(path)
			check(image != null and image.get_size() == Vector2i(root.get_texture().get_size()),
					"PNG has viewport dimensions")
			if image != null:
				print("MEDIA_PNG path=%s size=%s" % [path, image.get_size()])
			logs = check_album(main.call("log_take"), "image", path)
			check(logs.size() == 2 and logs[0].ends_with("save_path = %s." % pictures)
					and logs[1].ends_with("saving %s = OK." % path), "capture log lines")
			await create_timer(3.1).timeout
			await process_frame
			check(label.get_parsed_text().is_empty(), "expire save feedback")
	else:
		check(label.get_parsed_text().is_empty(), "no image in a headless viewport")
	for command in ["save_clip", "save_summary"]:
		await capture_video(main, grid, label, command, rendered, pictures)
	if rendered and OS.get_environment("GW2_TEST_NO_CODECS") != "1":
		# At the last endpoint the writer must be dropped immediately, without a second file.
		main.call("log_take")
		grid.get_node("GraphwarButton4").emit_signal("pressed")
		await process_frame
		await process_frame
		check(grid.visible and not main.call("audio_is_hidden_muted"), "no remaining clip")
		check((main.call("live_state_snapshot") as Dictionary).get("paused", false),
				"no remaining clip still pauses")
		check(DirAccess.get_files_at(media_directory(pictures)).size() == 1,
				"no extra file at the last clip endpoint")
	main.queue_free()
	await process_frame
	finish()


func capture_video(main: Node, grid: Control, label: RichTextLabel, command: String,
		rendered: bool, pictures: String) -> void:
	var summary := command == "save_summary"
	var button := grid.get_node("GraphwarButton3" if summary else "GraphwarButton4") as Button
	check(button.get("input_text") == command, "replay button %s" % command)
	main.call("log_take")
	if not summary and rendered and OS.get_environment("GW2_TEST_NO_CODECS") != "1":
		main.call("live_replay_set_paused", false)
		check(not main.call("audio_is_hidden_muted"), "start clip from playing replay")
	button.emit_signal("pressed")
	await process_frame
	if not rendered or OS.get_environment("GW2_TEST_NO_CODECS") == "1":
		check(grid.visible, "controls remain usable without video capture")
		var msg := label.get_parsed_text()
		check("video-codecs" in msg or (not rendered and "No viewport image" in msg),
				"useful export diagnostic, got %s" % msg)
		return
	if not check(not grid.visible, "%s hides controls" % command):
		return
	if not summary:
		check(main.call("audio_is_hidden_muted"), "clip sets hidden mute")
	for i in 18:
		await process_frame
		if grid.visible:
			break
	var state: Dictionary = main.call("live_state_snapshot")
	if not check(grid.visible, "%s completed, tick %s" % [command, state.get("tick")]):
		return
	var end_tick := 30 if summary else 26
	check(state.get("tick") == end_tick, "%s last tick, got %s" % [command, state.get("tick")])
	check(state.get("paused", false), "export leaves replay paused")
	if not summary:
		check(not main.call("audio_is_hidden_muted"), "clip restores user mute")
	var path := label.get_parsed_text().strip_edges()
	var prefix := media_directory(pictures) + "/graphwar_"
	if not check(path.begins_with(prefix) and path.ends_with(".mp4") and FileAccess.file_exists(path),
			"%s path, got %s" % [command, path]):
		return
	check(path.trim_prefix(prefix).trim_suffix(".mp4").is_valid_int(), "video Unix timestamp")
	var logs: PackedStringArray = main.call("log_take")
	logs = check_album(logs, "video", path)
	var line := 1022 if summary else 1096
	check(logs.size() >= 2 and logs[-1].ends_with(
			"src/graphwar_root_node.rs:%s - saving %s = Ok(())." % [line, path]),
			"%s log, got %s" % [command, logs])
	var bytes := FileAccess.get_file_as_bytes(path)
	check(bytes.size() > 156 and bytes.slice(4, 8).get_string_from_ascii() == "ftyp",
			"nonempty MP4 for %s" % command)
	# Both saves may fall within one Unix second. Keep each isolated test output.
	var checked_path := pictures + "/" + command + ".mp4"
	if check(not FileAccess.file_exists(checked_path), "fresh video test path"):
		check(DirAccess.rename_absolute(path, checked_path) == OK, "move test recording")
		print("MEDIA_MP4 command=%s path=%s bytes=%s tick=%s" % [command, checked_path,
				bytes.size(), state.get("tick")])
