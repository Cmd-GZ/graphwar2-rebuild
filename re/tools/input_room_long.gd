extends SceneTree
## Observe the real host from a second local participant in a simultaneous turn.

var scene
var play
var edit
var view
var offset
var peer := StreamPeerTCP.new()
var pending := PackedByteArray()
var packets: Array = []
var connection_id := -1
var remote_player := -1
var remote_sid := -1
var local_sid := -1
var state := ""

func _initialize():
	start.call_deferred()

func stop_test(msg):
	print("FAIL ", msg)
	quit(1)

func button(cmd):
	for node in scene.find_children("*", "GraphwarButton", true, false):
		if node.input_text == cmd:
			return node
	stop_test("missing " + cmd)

func pause_for(ms: int):
	var target := Time.get_ticks_msec() + ms
	while Time.get_ticks_msec() < target:
		await process_frame
		if peer.get_status() != StreamPeerTCP.STATUS_NONE:
			read_all()

func send(frame):
	var data := PackedByteArray()
	var body := JSON.stringify(frame).to_utf8_buffer()
	if body.size() > 4096:
		return stop_test("unexpected fixture size")
	data.append(body.size() >> 8)
	data.append(body.size() & 255)
	data.append_array(body)
	if peer.put_data(data) != OK:
		stop_test("write failed")

func read_all():
	peer.poll()
	if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		return stop_test("room disconnected")
	var n := peer.get_available_bytes()
	if n > 0:
		var pair := peer.get_data(n)
		if pair[0] != OK:
			return stop_test("read failed")
		pending.append_array(pair[1])
	while pending.size() >= 2:
		var size := int(pending[0]) * 256 + int(pending[1])
		if pending.size() < size + 2:
			return
		var raw := pending.slice(2, 2 + size).get_string_from_utf8()
		pending = pending.slice(2 + size)
		var msg: Dictionary = JSON.parse_string(raw)
		var kind = msg.keys()[0]
		var evt = msg[kind]
		match kind:
			"NewConnection":
				connection_id = int(evt.connection_id)
				send({"NewPlayerRequest":{"connection_id":connection_id}})
				send({"TickRequest":{}})
			"PlayerInfo":
				if int(evt.connection_id) == connection_id and remote_player < 0:
					remote_player = int(evt.player_id)
					send({"NameRequest":{"entity_id":remote_player, "name":"Bravo"}})
					send({"SkinGraphicsRequest":{"entity_id":remote_player, "graphics_str":"yellow"}})
					send({"FaceGraphicsRequest":{"entity_id":remote_player, "graphics_str":"regular_eyes"}})
					send({"HatGraphicsRequest":{"entity_id":remote_player, "graphics_str":"soldier_helmet"}})
					send({"RankRequest":{"entity_id":remote_player, "rank":0}})
			"TurnInfo":
				if int(evt.player_id) == remote_player:
					remote_sid = int(evt.soldier_id)
				else:
					local_sid = int(evt.soldier_id)
			"GameStateInfo":
				state = str(evt.game_state)
			"FunctionInfo", "FunctionFire":
				packets.append(raw)

func snap(label):
	await pause_for(160)
	print("OBS ", JSON.stringify([label, edit.max_length, edit.text, edit.caret_column,
		edit.get_theme_font_size("font_size"), offset.text, packets, state, view.get_parsed_text()]))
	packets.clear()

func fits(text, corrected):
	var info := {"FunctionInfo":{"owner_id":local_sid, "function":text, "corrected_function":corrected}}
	return JSON.stringify(info).to_utf8_buffer().size() <= 4096

func start():
	var pointer := OS.get_environment("GW2_INPUT_PROBE") == "pointer"
	if pointer:
		root.size = Vector2i(1920, 1080)
		root.content_scale_size = root.size
	scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
	root.add_child(scene)
	current_scene = scene
	play = scene.find_child("PlayScreen", true, false)
	edit = play.find_child("GraphwarFunctionInput", true, false)
	view = play.find_child("ViewFunctionsLabel", true, false)
	offset = play.find_child("OffsetLabel", true, false)
	await pause_for(200)
	button("multiplayer").emit_signal("pressed")
	await pause_for(180)
	button("create_game").emit_signal("pressed")
	await pause_for(650)
	var setup = scene.find_child("GameSetup", true, false)
	if not setup.is_visible_in_tree():
		return stop_test("missing setup")
	setup.find_child("TurnModeButton", true, false).emit_signal("pressed")
	await pause_for(250)
	var port := int(OS.get_environment("GW2_LONG_PORT"))
	if peer.connect_to_host("::1", port) != OK:
		return stop_test("no loopback connection")
	var deadline := Time.get_ticks_msec() + 2000
	while peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		peer.poll()
		await process_frame
		if Time.get_ticks_msec() > deadline:
			return stop_test("no host")
	peer.set_no_delay(true)
	send({"NewConnectionRequest":{"major_version":"2.0", "minor_version":"60"}})
	await pause_for(700)
	if remote_player < 0:
		return stop_test("missing second player")
	button("start_game").emit_signal("pressed")
	await pause_for(800)
	if state != "WaitingForFunctions" or remote_sid < 0 or local_sid < 0 or not edit.editable:
		return stop_test("missing turn " + state)
	# The two full-size samples use a three-digit owner. Never send them for a wider ID.
	if not pointer and str(local_sid).length() != 3:
		return stop_test("expected a three-digit soldier ID")
	button("toggle_view_functions").emit_signal("pressed")
	await snap("initial")
	if pointer:
		await load(get_script().resource_path.get_base_dir().path_join("input_pointer.gd")).new().run(self)
	else:
		for entry in JSON.parse_string(OS.get_environment("GW2_LONG_CASES")):
			var text: String = entry[1]
			if state != "WaitingForFunctions" or not fits(text, null):
				return stop_test("unexpected turn or fixture size")
			if entry[0] == "submitted":
				if edit.text != text or not fits(text, text + offset.text.trim_suffix(" ")):
					return stop_test("unexpected submission")
				edit.emit_signal("text_submitted", edit.text)
			else:
				edit.text = ""
				edit.insert_text_at_caret(text)
				if edit.text != text:
					return stop_test("unexpected editor text")
				edit.emit_signal("text_changed", edit.text)
			await snap(entry[0])

	# The second participant releases the turn only after the post-submit edit.
	if not fits(edit.text, edit.text + offset.text.trim_suffix(" ")):
		return stop_test("unexpected correction size")
	send({"FunctionUpdateRequest":{"player_id":remote_player, "function":"x-x"}})
	send({"FunctionFireRequest":{"player_id":remote_player}})
	await snap("calculated")
	print("DONE ", JSON.stringify([local_sid, remote_sid]))
	peer.disconnect_from_host()
	quit(0)
