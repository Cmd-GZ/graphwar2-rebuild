extends SceneTree
## Use an isolated HOME and XDG picture directory for the rendered test.
## Headless checks the same button and cleanup but has no image to save.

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
	print("MEDIA_CAPTURE checks=%d failures=%d" % [checks, failures])
	quit(1 if failures else 0)


func run() -> void:
	var rendered := DisplayServer.get_name() != "headless"
	var pictures := OS.get_system_dir(OS.SYSTEM_DIR_PICTURES, false)
	if rendered:
		var expected := OS.get_environment("GW2_CAPTURE_TEST_DIR")
		if not check(not expected.is_empty() and pictures == expected,
				"Use a dedicated GW2_CAPTURE_TEST_DIR equal to the test OS pictures directory"):
			finish()
			return
		if not check(not DirAccess.dir_exists_absolute(pictures + "/Graphwar"),
				"Use a clean directory so this test cannot replace an existing capture"):
			finish()
			return
	var main: Node = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await process_frame
	await process_frame
	var rows := PackedStringArray()
	var event := func(tick: int, state: String):
		rows.append(JSON.stringify({"tick": tick, "event": {"GameStateInfo": {"game_state": state}}}))
	event.call(1, "Connecting")
	event.call(2, "Setup")
	event.call(8, "WaitingForFunctions")
	event.call(300, "EndingGame")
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
	var button := grid.get_node("GraphwarButton") as Button
	check(button.get("input_text") == "save_screenshot", "screenshot command")
	main.call("log_take")
	on_request_permissions_result.emit("WRITE", false)
	var logs: PackedStringArray = main.call("log_take")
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
		var prefix := pictures + "/Graphwar/graphwar_"
		if check(path.begins_with(prefix) and path.ends_with(".png") and FileAccess.file_exists(path),
				"feedback should name the saved file, got %s" % path):
			check(path.trim_prefix(prefix).trim_suffix(".png").is_valid_int(), "Unix timestamp")
			var image := Image.load_from_file(path)
			check(image != null and image.get_size() == Vector2i(root.get_texture().get_size()),
					"PNG has viewport dimensions")
			if image != null:
				print("MEDIA_PNG path=%s size=%s" % [path, image.get_size()])
			logs = main.call("log_take")
			check(logs.size() == 2 and logs[0].ends_with("save_path = %s." % pictures)
					and logs[1].ends_with("saving %s = OK." % path), "capture log lines")
			await create_timer(3.1).timeout
			await process_frame
			check(label.get_parsed_text().is_empty(), "expire save feedback")
	else:
		check(label.get_parsed_text().is_empty(), "no image in a headless viewport")
	main.queue_free()
	await process_frame
	finish()
