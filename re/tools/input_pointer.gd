extends RefCounted
## Drive identical mouse gestures in a fixed room and in a live two-player game.

var tree: SceneTree

func mouse_move(point: Vector2, held: bool):
	var ev := InputEventMouseMotion.new()
	ev.position = point
	ev.global_position = point
	ev.button_mask = MOUSE_BUTTON_MASK_LEFT if held else 0
	tree.root.push_input(ev, true)

func mouse_button(point: Vector2, down: bool):
	var ev := InputEventMouseButton.new()
	ev.position = point
	ev.global_position = point
	ev.button_index = MOUSE_BUTTON_LEFT
	ev.pressed = down
	ev.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
	tree.root.push_input(ev, true)

func run(room):
	tree = room
	var edit = room.edit
	for down in [true, false]:
		var key := InputEventKey.new()
		key.physical_keycode = KEY_X
		key.keycode = KEY_X
		key.key_label = KEY_X
		key.unicode = 120
		key.pressed = down
		tree.root.push_input(key, true)
	await room.pause_for(160)
	print("TYPED ", JSON.stringify([edit.text, edit.has_focus(), edit.is_editing(), room.packets]))
	room.packets.clear()
	var fb := room.play.find_child("FireButton", true, false) as Button
	if not is_instance_valid(fb):
		return room.stop_test("missing FireButton")
	var signals := []
	for kind in ["button_down", "pressed", "button_up"]:
		fb.connect(kind, func(): signals.append([kind, Engine.get_process_frames()]))
	print("READY ", JSON.stringify([fb.is_visible_in_tree(), fb.disabled, fb.input_text,
		fb.long_press_input_text, fb.action_mode]))
	if not fb.get_global_rect().has_area() or not tree.root.get_visible_rect().encloses(fb.get_global_rect()):
		return room.stop_test("FireButton outside the viewport")
	for spec in [["tap", 0, false], ["quick_out", 0, true], ["hold_out", 1, true],
			["hold", 1, false], ["two", 2, false], ["two_out", 2, true], ["third", 3, false],
			["long", 8, false], ["long_out", 8, true], ["tap_again", 0, false],
			["change", 2, true], ["follow_up", 2, false]]:
		var point := fb.get_global_rect().get_center()
		var finish := point
		if spec[2]:
			finish.x = fb.get_global_rect().position.x - 4
		var outside = not fb.get_global_rect().has_point(finish)
		if not tree.root.get_visible_rect().has_point(finish) or outside != spec[2]:
			return room.stop_test("wrong mouse release position")
		mouse_move(point, false)
		var begin := Engine.get_process_frames()
		mouse_button(point, true)
		if spec[2]:
			mouse_move(finish, true)
		for j in spec[1]:
			await tree.process_frame
			room.read_all()
			if j == 0 and spec[0] == "change":
				# Change the text between the button callback and the root's next command pump.
				edit.text = "x+1"
				edit.emit_signal("text_changed", edit.text)
		mouse_button(finish, false)
		await room.pause_for(180)
		for signal_event in signals:
			signal_event[1] -= begin
		print("POINTER ", JSON.stringify([spec[0], signals, fb.button_pressed,
			edit.text, edit.has_focus(), edit.is_editing(), room.packets]))
		room.packets.clear()
		signals.clear()
