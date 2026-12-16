extends SceneTree
## Feed the sender/leader trace into a real loopback room on both Linux clients.
## The first 21 frames use the observations from setup_messages_oracle.py.

var server := TCPServer.new()
var peer: StreamPeerTCP
var main: Node
var failures := 0
var checks := 0
var step := 0
var live := false


func _initialize() -> void:
	run.call_deferred()


func check(ok: bool, label: String) -> bool:
	checks += 1
	if not ok:
		failures += 1
		push_error("step %d  %s" % [step, label])
	return ok


func until(condition: Callable) -> bool:
	var deadline := Time.get_ticks_msec() + 5000
	while not condition.call():
		if Time.get_ticks_msec() >= deadline:
			return false
		await process_frame
	return true


func delay(ms: int) -> void:
	var deadline := Time.get_ticks_msec() + ms
	while Time.get_ticks_msec() < deadline:
		await process_frame


func send(events: Array) -> bool:
	var data := PackedByteArray()
	for event in events:
		var fields: Dictionary = event.values()[0]
		for key in fields:
			if fields[key] is float:
				fields[key] = int(fields[key])
		if event.has("ColorInfo"):
			for key in fields.color:
				fields.color[key] = int(fields.color[key])
		var bytes := JSON.stringify(event).to_utf8_buffer()
		data.append(bytes.size() >> 8)
		data.append(bytes.size() & 255)
		data.append_array(bytes)
	var total := events.size()
	if live:
		total += int(main.call("live_state_snapshot").frames_received)
	if not check(peer.put_data(data) == OK, "send frames"):
		return false
	if live:
		if not check(await until(func():
			return int(main.call("live_state_snapshot").frames_received) >= total), "receive frames"):
			return false
		await process_frame
		await process_frame
	else:
		await delay(130)
	peer.poll()
	return check(peer.get_status() == StreamPeerTCP.STATUS_CONNECTED, "room disconnected")


func press(cmd: String) -> bool:
	for node in main.find_children("*", "GraphwarButton", true, false):
		if node.input_text == cmd:
			node.emit_signal("pressed")
			return true
	return check(false, "missing " + cmd)


func check_popup(expected: bool) -> void:
	var popup := main.find_child("AddBotPopUp", true, false)
	if not press("add_bot"):
		return
	await delay(80)
	check(popup.is_visible_in_tree() == expected, "add_bot permission")
	if popup.is_visible_in_tree():
		press("cancel_add_bot")
		await delay(80)
		check(not popup.is_visible_in_tree(), "cancel_add_bot")


func exercise() -> void:
	var path := OS.get_environment("GW2_SETUP_TRACE")
	if path.is_empty():
		path = ProjectSettings.globalize_path("res://").path_join("../re/fixtures/setup_messages_truth.jsonl").simplify_path()
	var trace := FileAccess.open(path, FileAccess.READ)
	if not check(trace != null, "missing " + path):
		return
	if not check(server.listen(0, "127.0.0.1") == OK, "listen"):
		return
	await check_popup(false)
	var addr := "127.0.0.1:%d" % server.get_local_port()
	var paired := not OS.get_environment("GW2_SETUP_TRACE").is_empty()
	if paired:
		if not press("multiplayer") or not press("join_ip"):
			return
		await delay(100)
		main.find_child("JoinIpIpLineEdit", true, false).text = addr
		if not press("join_join_ip"):
			return
	elif not check(main.call("live_connect_remote", addr, true), "connect"):
		return
	if not check(await until(server.is_connection_available), "accept"):
		return
	peer = server.take_connection()
	peer.set_no_delay(true)
	await delay(100)
	if not await send([
		{"TurnModeInfo": {"turn_mode": "SequentialTurns"}},
		{"GameStateInfo": {"game_state": "Setup"}},
		{"GameNameInfo": {"game_name": "Graphwar Game"}},
		{"AxisModeInfo": {"axis_mode":"EveryUnit"}},
		{"FunctionModeInfo": {"function_mode":"NormalFunction"}},
		{"TimeModeInfo": {"time_mode":"Timer1m"}},
	]):
		return
	var setup := main.find_child("GameSetup", true, false)
	if not check(await until(setup.is_visible_in_tree), "setup visible"):
		return
	var controller := setup.find_child("GraphwarSetupControl", true, false) as Control
	var room := setup.find_child("RoomNameLineEdit", true, false) as LineEdit
	var chat := main.find_child("ChatBox", true, false) as RichTextLabel
	if not check(controller != null and room != null and chat != null, "setup controls"):
		return
	# No leader or pending network changes. Assigning text skips text_changed.
	check(await until(func(): return not room.editable and room.text == "Graphwar Game"), "initial title")
	check(main.is_processing() and controller.is_processing(), "separate process callbacks")
	controller.set_process(false)
	room.text = "held"
	for i in 3:
		await process_frame
	check(room.text == "held", "root alone leaves the displayed title untouched")
	main.set_process(false)
	controller.set_process(true)
	room.text = "released"
	for i in 3:
		await process_frame
	check(room.text == "Graphwar Game", "setup alone restores the authoritative title")
	main.set_process(true)
	var displayed := ""
	while trace.get_position() < trace.get_length():
		var record: Dictionary = JSON.parse_string(trace.get_line())
		step += 1
		controller.visible = record.visible
		if record.events.is_empty():
			await process_frame
		elif not await send(record.events):
			break
		check(controller.is_visible_in_tree() == record.visible, "visibility")
		if record.visible:
			# Only this frame has mixed local membership at the lowest
			# connection. The hash seed can change the first player.
			if record.name != "first-vs-min":
				check(room.editable == record.leader[0], "room editable " + record.name)
			if not room.editable:
				check(room.text == "Graphwar Game", "read-only title")
			if record.name in ["empty", "first-vs-min", "both-local", "missing-name", "focus"]:
				await check_popup(room.editable)
		if live:
			var state: Dictionary = main.call("setup_state_snapshot")
			check(int(state.chat_message_count) == record.cache.size(), "chat callback count")
			if record.visible:
				check(room.editable == state.is_leader_local, "room permission agrees with commands")
		if record.dirty:
			displayed = ""
			for op in record.ops:
				if op[0] == "append":
					displayed += op[1]
		check(chat.get_parsed_text() == displayed, "ChatBox text after " + record.name)
	check(step == 21, "complete trace")
	var titles := []
	var tests := [
		[{"PlayerInfo":{"player_id":101, "connection_id":32}}],
		[{"GameNameInfo":{"game_name":"new title"}}],
		[{"GameNameInfo":{"game_name":"server"}}],
		[{"PlayerInfo":{"player_id":102,"connection_id":2}}],
		[{"GameNameInfo":{"game_name":""}}],
		[{"GameNameInfo":{"game_name":"visitor"}}],
		[{"EntityRemoved":{"entity_id":102}}],
		[{"GameNameInfo":{"game_name":"again"}}],
	]
	for i in tests.size():
		if i == 2:
			room.text = "local edit"
			room.text_changed.emit(room.text)
		if not await send(tests[i]):
			return
		titles.append([i, room.editable, room.text])
	controller.hide()
	await delay(80)
	controller.show()
	await delay(80)
	titles.append([8, room.editable, room.text])
	if paired:
		print("TITLES ", JSON.stringify(titles))
	else:
		var file := path.get_base_dir().path_join("setup_titles.json")
		var expected: Variant = JSON.parse_string(FileAccess.get_file_as_string(file))
		if check(expected is Array and expected.size() == titles.size(), "title trace"):
			for i in titles.size():
				# JSON numbers parse as float. Compare the index as a number, not a typed array.
				check(expected[i][0] == i and expected[i][1] == titles[i][1]
					and expected[i][2] == titles[i][2], "title %d %s" % [i, titles[i]])


func run() -> void:
	OS.set_environment("GW2_BROKER_ADDR", "off")
	main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
	root.add_child(main)
	current_scene = main
	live = main.has_method("live_state_snapshot")
	await delay(100)
	await exercise()
	if live:
		main.call("live_disconnect")
	if peer:
		peer.disconnect_from_host()
	server.stop()
	main.queue_free()
	await create_timer(0.2).timeout
	print("SETUP_MESSAGES %d passed, %d failed, %d steps" % [checks - failures, failures, step])
	quit(1 if failures else 0)
