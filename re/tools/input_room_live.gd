extends SceneTree
## Drive both main scenes with a loopback room, LineEdit keys and FireButton pointer events.

var scene
var outside: Label
var external_button: Button
var inside: Label
var fx: Button
var play
var edit
var net := TCPServer.new()
var peer: StreamPeerTCP
var pending := PackedByteArray()
var packets: Array = []
var rx: Array = []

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

func pause_for(ms: int) -> void:
	var target := Time.get_ticks_msec() + ms
	while Time.get_ticks_msec() < target:
		await process_frame
		read_all()

func send(frames):
	var data := PackedByteArray()
	for frame in frames:
		var body := JSON.stringify(frame).to_utf8_buffer()
		data.append(body.size() >> 8)
		data.append(body.size() & 255)
		data.append_array(body)
	if peer.put_data(data) != OK:
		stop_test("write failed")

func read_all():
	if peer == null:
		return
	peer.poll()
	if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		stop_test("room disconnected")
		return
	var n := peer.get_available_bytes()
	if n > 0:
		var pair := peer.get_data(n)
		if pair[0] != OK:
			stop_test("read failed")
			return
		pending.append_array(pair[1])
	while pending.size() >= 2:
		var size := int(pending[0]) * 256 + int(pending[1])
		if pending.size() < size + 2:
			return
		var raw := pending.slice(2, 2 + size).get_string_from_utf8()
		var msg: Dictionary = JSON.parse_string(raw)
		pending = pending.slice(2 + size)
		var kind = msg.keys()[0]
		rx.append(kind)
		if kind in ["FunctionUpdateRequest", "FunctionFireRequest"]:
			packets.append(raw)

func sample(label):
	await pause_for(160)
	print("SAMPLE ", JSON.stringify([label, play.is_visible_in_tree(), edit.editable,
		edit.is_editing(), edit.has_focus(), edit.text, play.find_child("OffsetLabel", true, false).text, packets]))
	packets.clear()

func key(k, u=0):
	for pressed in [true, false]:
		var ev := InputEventKey.new()
		ev.physical_keycode = k
		ev.keycode = k
		ev.key_label = k
		ev.unicode = u
		ev.pressed = pressed
		root.push_input(ev, true)

func start():
	if OS.get_environment("GW2_INPUT_PROBE") == "pointer":
		root.size = Vector2i(1920, 1080)
		root.content_scale_size = root.size
	scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
	var cache_test := OS.get_environment("GW2_INPUT_PROBE") in ["cache", "missing_label", "missing_fx"]
	if cache_test:
		prepare_probe()
	root.add_child(scene)
	current_scene = scene
	play = scene.find_child("PlayScreen", true, false)
	edit = play.find_child("GraphwarFunctionInput", true, false)
	if net.listen(0, "127.0.0.1") != OK:
		return stop_test("cannot bind loopback")
	await pause_for(100)
	if OS.get_environment("GW2_INPUT_PROBE") == "popup":
		button("multiplayer").emit_signal("pressed")
		await pause_for(100)
	button("join_ip").emit_signal("pressed")
	await pause_for(100)
	var address = scene.find_child("JoinIpIpLineEdit", true, false)
	address.text = "127.0.0.1:%d" % net.get_local_port()
	button("join_join_ip").emit_signal("pressed")
	var deadline := Time.get_ticks_msec() + 4000
	while not net.is_connection_available():
		await process_frame
		if Time.get_ticks_msec() > deadline:
			return stop_test("no connection")
	peer = net.take_connection()
	peer.set_no_delay(true)
	await pause_for(100)
	var probe := OS.get_environment("GW2_INPUT_PROBE")
	var player := {"PlayerInfo": {"player_id":70,"connection_id":11}}
	var setup := [
		{"NewConnection": {"connection_id":11}},
		{"TurnModeInfo": {"turn_mode":"SimultaneousTurns"}},
		{"GameNameInfo": {"game_name":"Input test"}},
		{"AxisModeInfo": {"axis_mode":"EveryUnit"}},
		{"FunctionModeInfo": {"function_mode":"NormalFunction"}},
		{"TimeModeInfo": {"time_mode":"Timer1m"}},
		{"GameStateInfo": {"game_state":"Setup"}},
		{"PlayerInfo": {"player_id":73,"connection_id":12}},
		{"TeamInfo": {"entity_id":70,"team":"Team1"}},
		{"TeamInfo": {"entity_id":73,"team":"Team2"}},
	]
	# A PlayerInfo received before NewConnection must be repeated to become local.
	setup.insert(0 if probe == "late" else 7, player)
	if probe == "long":
		setup.append({"NameInfo":{"entity_id":73,"name":"Bravo"}})
		setup.append({"NameInfo":{"entity_id":70,"name":"Alpha"}})
	send(setup)
	await pause_for(160)
	if cache_test:
		show_probe("setup")
	print("HELLO ", JSON.stringify(rx))
	var turn := [
		{"SoldierInfo": {"soldier_id":71,"player_id":70}},
		{"SoldierInfo": {"soldier_id":74,"player_id":73}},
		{"TeamInfo": {"entity_id":74,"team":"Team2"}},
		{"PosInfo": {"entity_id":71,"pos_x":-4.0,"pos_y":0.0,"radius":0.4}},
		{"PosInfo": {"entity_id":74,"pos_x":4.0,"pos_y":0.0,"radius":0.4}},
		{"LifeInfo": {"entity_id":71,"alive":true}},
		{"LifeInfo": {"entity_id":74,"alive":true}},
		{"TurnInfo": {"player_id":70,"soldier_id":71}},
	]
	if probe != "offset":
		turn.insert(2, {"TeamInfo": {"entity_id":71,"team":"Team1"}})
	if probe in ["edit", "long", "pointer"]:
		turn.append({"TurnInfo": {"player_id":73,"soldier_id":74}})
	else:
		var expr := "x" if probe == "offset" else "6"
		turn.append({"FunctionInfo": {"owner_id":71,"function":expr,"corrected_function":null}})
	turn.append({"GameStateInfo": {"game_state":"WaitingForFunctions"}})
	send(turn)
	if not cache_test:
		await sample("waiting")
	match probe:
		"cache", "missing_label", "missing_fx":
			await run_probe()
		"pointer":
			await load(get_script().resource_path.get_base_dir().path_join("input_pointer.gd")).new().run(self)
		"edit":
			await edit_after_submit()
		"long":
			await long_input()
		"popup":
			await check_exit_popup()
		"late":
			key(KEY_X, 120)
			await sample("before")
			send([player])
			await sample("released")
			key(KEY_1, 49)
			await sample("after")
		"offset":
			await change_soldier()
		_:
			return stop_test("unknown probe")
	peer.disconnect_from_host()
	net.stop()
	print("DONE ", probe)
	quit(0)

func long_input():
	var view = play.find_child("ViewFunctionsLabel", true, false)
	var offset = play.find_child("OffsetLabel", true, false)
	button("toggle_view_functions").emit_signal("pressed")
	await pause_for(130)
	packets.clear()
	for entry in JSON.parse_string(OS.get_environment("GW2_LONG_CASES")):
		var text: String = entry[1]
		var echo := {"FunctionInfo":{"owner_id":71, "function":text, "corrected_function":null}}
		if JSON.stringify(echo).to_utf8_buffer().size() > 4096:
			return stop_test("unexpected fixture size")
		edit.text = ""
		edit.insert_text_at_caret(text)
		if edit.text != text:
			return stop_test("unexpected editor text")
		edit.emit_signal("text_changed", edit.text)
		await pause_for(90)
		var changed := packets.duplicate()
		packets.clear()
		edit.emit_signal("text_submitted", edit.text)
		await pause_for(90)
		var submitted := packets.duplicate()
		packets.clear()
		# Echo the raw function only. This room never starts a calculation.
		send([echo])
		await pause_for(90)
		print("OBS ", JSON.stringify([entry[0], edit.max_length, edit.text, edit.caret_column,
			edit.get_theme_font_size("font_size"), offset.text, changed, submitted, view.get_parsed_text()]))
		if not packets.is_empty():
			return stop_test("unexpected request after echo")

func check_exit_popup():
	var confirm = scene.find_child("ConfirmPlayExitPopUp", true, false)
	var offset = play.find_child("OffsetLabel", true, false)
	var setup_screen = scene.find_child("GameSetup", true, false)
	button("ask_exit_play").emit_signal("pressed")
	await pause_for(120)
	print("POPUP ", JSON.stringify(["open", play.is_visible_in_tree(), confirm.is_visible_in_tree()]))
	var y := 0
	for state in ["CalculatingResults", "SynchronizingResults", "ExecutingResults", "WaitingForFunctions"]:
		y += 1
		# The following position update marks delivery of this packet group.
		send([{"GameStateInfo": {"game_state":state}},
			{"PosInfo": {"entity_id":71,"pos_x":-4.0,"pos_y":y,"radius":0.4}}])
		var deadline := Time.get_ticks_msec() + 2000
		# Local function is 6. Offset is soldier y minus f(0).
		var expected := " - %d.000 " % (6 - y)
		while offset.text != expected:
			await pause_for(25)
			edit.call("force_update_cb")
			if Time.get_ticks_msec() > deadline:
				return stop_test("marker %s got %s" % [state, offset.text])
		await pause_for(80)
		print("POPUP ", JSON.stringify([state, play.is_visible_in_tree(), confirm.is_visible_in_tree()]))
	send([{"GameStateInfo": {"game_state":"Setup"}}])
	var stop := Time.get_ticks_msec() + 2000
	while not setup_screen.is_visible_in_tree():
		await pause_for(20)
		if Time.get_ticks_msec() > stop:
			return stop_test("failed to return to GameSetup")
	print("POPUP ", JSON.stringify(["Setup", play.is_visible_in_tree(), confirm.is_visible_in_tree()]))

func edit_after_submit():
	key(KEY_X, 120)
	await sample("typed")
	key(KEY_ENTER)
	await sample("submitted")
	send([
		{"FunctionInfo": {"owner_id":71,"function":"x","corrected_function":null}},
		{"FunctionFire": {"soldier_id":71}},
	])
	await sample("ready")
	key(KEY_3, 51)
	await sample("while_not_editing")
	key(KEY_ENTER)
	await sample("focus")
	key(KEY_SLASH, 47)
	await sample("division")
	key(KEY_2, 50)
	await sample("changed")
	key(KEY_ENTER)
	await sample("resubmitted")
	button("+").emit_signal("pressed")
	await sample("keypad")
	button("1").emit_signal("pressed")
	await sample("keypad1")
	var fb = play.find_child("FireButton", true, false)
	fb.emit_signal("button_down")
	await pause_for(70)
	fb.emit_signal("button_up")
	await sample("held")
	send([{"GameStateInfo": {"game_state":"ExecutingResults"}}])
	await sample("flying")
	key(KEY_ENTER)
	await sample("focus_again")
	key(KEY_3, 51)
	await sample("more")
	key(KEY_ENTER)
	await sample("extra")

func change_soldier():
	for pair in [
		["assigned", {"TeamInfo": {"entity_id":71,"team":"Team2"}}],
		["swapped", {"TeamInfo": {"entity_id":71,"team":"Team1"}}],
		["move", {"PosInfo": {"entity_id":71,"pos_x":-2.0,"pos_y":3.0,"radius":0.4}}],
		["clear", {"TurnInfo": {"player_id":70,"soldier_id":0}}],
		["unknown", {"TurnInfo": {"player_id":70,"soldier_id":101}}],
		["position", {"PosInfo": {"entity_id":101,"pos_x":-6.0,"pos_y":3.0,"radius":0.4}}],
		["read_only", {"FunctionInfo": {"owner_id":101,"function":"9","corrected_function":null}}],
		["resume", {"SoldierInfo": {"soldier_id":101,"player_id":70}}],
		["late_team", {"TeamInfo": {"entity_id":101,"team":"Team2"}}],
	]:
		send([pair[1]])
		await pause_for(130)
		edit.call("force_update_cb")
		await sample(pair[0])

# Put same-name controls outside PlayScreen before the first refresh.
func prepare_probe():
	outside = Label.new()
	outside.name = "OffsetLabel"
	external_button = Button.new()
	external_button.name = "FxTextureButton"
	inside = scene.find_child("PlayScreen", true, false).find_child("OffsetLabel", true, false)
	fx = scene.find_child("PlayScreen", true, false).find_child("FxTextureButton", true, false)
	outside.text = "OUT"
	inside.text = "IN"
	fx.icon = null
	match OS.get_environment("GW2_INPUT_PROBE"):
		"missing_label":
			outside.name = "LaterLabel"
			inside.name = "OldInside"
		"missing_fx":
			external_button.name = "LaterFx"
			fx.name = "OldInside"
	root.add_child(outside)
	root.add_child(external_button)
	show_probe("before")

func icon_name(b):
	return b.icon.resource_path.get_file().get_basename() if b.icon != null else null

func show_probe(label):
	print("PROBE ", JSON.stringify([label,inside.text,outside.text,icon_name(fx),icon_name(external_button)]))

func run_probe():
	await pause_for(180)
	if not play.is_visible_in_tree() or edit.text != "6":
		return stop_test("missing turn in control lookup probe")
	show_probe("waiting")
	outside.name = "OffsetLabel"
	external_button.name = "FxTextureButton"
	edit.call("force_update_cb")
	await pause_for(100)
	show_probe("refreshed")
	outside.name = "OldLabel"
	external_button.name = "OldButton"
	outside.text = "OUT"
	inside.text = "IN"
	fx.icon = null
	external_button.icon = null
	edit.text = "x+1"
	edit.call("force_update_cb")
	await pause_for(140)
	show_probe("renamed")
	send([{"FunctionModeInfo": {"function_mode":"DiffEqFunction"}}])
	await pause_for(100)
	edit.call("force_update_cb")
	await pause_for(140)
	show_probe("diff")
	send([{"FunctionModeInfo": {"function_mode":"NormalFunction"}}])
	await pause_for(100)
	edit.call("force_update_cb")
	await pause_for(140)
	show_probe("normal")
