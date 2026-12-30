extends SceneTree
## Run unchanged against the supplied game pack and the rebuilt client.
## Keep the root out of _process so only the button signal and deferred
## LineEdit methods can change the state under test.

func _initialize():
	start.call_deferred()

func state(field):
	return [field.text, field.caret_column]

## Keep all controllers except the real FireButton paused. Use insertable commands
## in its exported text fields so the expression records the delivered order.
func holds(scene, play, field):
	var btn = play.find_child("FireButton", true, false)
	var saved = [btn.input_text, btn.long_press_input_text, btn.process_mode]
	var connected = []
	for key in ["pressed", "button_up", "button_down"]:
		for c in btn.get_signal_connection_list(key):
			if c.callable.get_object() == btn:
				connected.append(c.callable.get_method())
	var rects = btn.get_parent().find_children("AnimationRect", "ColorRect", true, false)
	var animations = scene.find_children("*", "GraphwarLongPressAnimation", true, false)
	print("FIRE ", JSON.stringify([saved[0], saved[1], connected, rects.size(), animations.size()]))
	btn.process_mode = Node.PROCESS_MODE_ALWAYS
	field.editable = true
	field.text = ""
	field.caret_column = 0
	btn.input_text = "β"
	btn.long_press_input_text = "x"
	for step in ["button_down button_up", "button_down", "wait", "pressed", "button_up",
			"clear button_down", "set", "replace", "button_up", "button_down pressed",
			"button_up", "button_down button_down", "button_up", "clear button_down button_up", "set"]:
		for op in step.split(" "):
			match op:
				"clear": btn.long_press_input_text = ""
				"set": btn.long_press_input_text = "π"
				"replace": btn.long_press_input_text = "y"
				"wait": pass
				_: btn.emit_signal(op)
		var before = state(field)
		await process_frame
		var after = state(field)
		await process_frame
		print("HOLD ", JSON.stringify([step, before, after, state(field)]))
	btn.input_text = saved[0]
	btn.long_press_input_text = saved[1]
	btn.process_mode = saved[2]

func edit_state(field):
	return [field.text, field.caret_column, field.has_focus()]

func forward_delete(field, keys):
	# Use the real keys and the focused LineEdit. Include a key in the
	# middle to distinguish delivery from a silent event at the end.
	for mode in ["keyboard", "button", "burst", "middle"]:
		for input in [["1", "+", "x"], ["π", "+", "x"], ["1", "+", "π"], ["π", "sin("]]:
			if mode == "middle" and input[0] != "1":
				continue
			field.editable = true
			field.text = ""
			field.caret_column = 0
			field.grab_focus()
			for symbol in input:
				keys[symbol].emit_signal("pressed")
				await process_frame
			if mode == "middle":
				field.caret_column = 1
			var edits = [edit_state(field)]
			for _step in (1 if mode == "burst" else 4):
				if mode in ["keyboard", "middle"]:
					var event = InputEventKey.new()
					event.keycode = KEY_DELETE
					event.key_label = KEY_DELETE
					event.physical_keycode = KEY_DELETE
					event.pressed = true
					root.push_input(event, true)
					event.pressed = false
					root.push_input(event, true)
				else:
					for _j in (4 if mode == "burst" else 1):
						keys["⌦"].emit_signal("pressed")
				edits.append(edit_state(field))
				await process_frame
				edits.append(edit_state(field))
				await process_frame
				edits.append(edit_state(field))
			print("EDGE ", JSON.stringify([mode, "".join(input), edits]))

func start():
	var scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
	scene.process_mode = Node.PROCESS_MODE_DISABLED
	root.add_child(scene)
	# Measure the registered class independently. The stock FireButton tree
	# below contains a ColorRect, not an instance of this animation.
	var animation = ClassDB.instantiate("GraphwarLongPressAnimation")
	animation.z_index = -4
	root.add_child(animation)
	var observed = [animation.z_index, animation.is_processing()]
	animation.z_index = 19
	await process_frame
	await process_frame
	observed.append(animation.z_index)
	print("ANIM ", JSON.stringify(observed))
	animation.free()
	var play = scene.find_child("PlayScreen", true, false)
	var field = play.find_child("GraphwarFunctionInput", true, false)
	var buttons = play.find_children("*", "GraphwarButton", true, false)
	var keys = {}
	for button in buttons:
		if button.input_text:
			keys[button.input_text] = button
	print("NODES ", JSON.stringify([buttons.size(), keys.size()]))
	var cases = []
	for key in keys:
		cases.append([key, "πsqrt(sin(x)", 6, true])
	for key in ["⌫", "⌦", "←", "→", "⇤", "⇥", "C", "sin("]:
		for pos in [["", 0], ["1", 1], ["π", 1], ["πsin", 1], ["πsin", 4],
					["𝑥sqrt(", 3], ["y'cos(x)", 4], ["sqrt(tan(", 5]]:
			cases.append([key, pos[0], pos[1], true])
		cases.append([key, "xabs(sin(", 5, false])
	# Change the exported property, exercising the same subscribers as a real key.
	# Includes the long-press command, without waiting on the wall clock.
	for key in ["fire", "exit_play", "⏮", "⏭︎", "sin", "β+x", ""]:
		cases.append([key, "1", 1, true])
	# Replay each caret position generated by the ELF probe in a real LineEdit.
	var extra = FileAccess.get_file_as_string(OS.get_cmdline_user_args()[0])
	var probes = JSON.parse_string(extra)
	for row in probes.buttons:
		var test = [row[0], row[1], int(row[2]), true]
		if not cases.has(test):
			cases.append(test)
	for burst in ["⌫|→", "C|sin(", "⌦|⌫", "⌫|⌫", "⇥|⌫|x", "←|⌦|→"]:
		cases.append([burst, "πsqrt(sin(x)", 6, true])
	for test in cases:
		field.editable = test[3]
		field.text = test[1]
		field.caret_column = test[2]
		for key in test[0].split("|"):
			var button = keys.get(key, keys["x"])
			var previous = button.input_text
			button.input_text = key
			button.emit_signal("pressed")
			button.input_text = previous
		var now = state(field)
		await process_frame
		var idle = state(field)
		await process_frame
		print("KEY ", JSON.stringify([test, now, idle, state(field)]))
	await holds(scene, play, field)
	# Enter should recover keyboard focus even when the submitted signal and
	# the current LineEdit value differ. Keep the process loop disabled.
	var parent = field
	while parent:
		if parent is CanvasItem:
			parent.visible = true
		parent = parent.get_parent()
	field.editable = true
	field.focus_mode = Control.FOCUS_ALL
	field.release_focus()
	field.text = " x + π "
	field.emit_signal("text_changed", field.text)
	var focus_before = field.has_focus()
	field.emit_signal("text_submitted", "different")
	print("SUBMIT ", JSON.stringify([focus_before, field.has_focus(), field.text]))
	# Physical keys must reach the focused control, even when editable is off.
	field.process_mode = Node.PROCESS_MODE_ALWAYS
	field.set_process(false)
	await forward_delete(field, keys)
	for test in probes.physical:
		var event = InputEventKey.new()
		event.keycode = int(test[0])
		event.key_label = int(test[1])
		event.unicode = int(test[2])
		event.pressed = test[3]
		event.echo = test[4]
		field.editable = test[5]
		field.text = "123"
		field.caret_column = 2
		field.grab_focus()
		root.push_input(event, true)
		var now = state(field)
		await process_frame
		print("EVENT ", JSON.stringify([test, now, state(field), field.has_focus()]))

	# Enable the root's input handlers but keep all game ticks paused. A
	# screen-level shortcut must not feed an unfocused LineEdit.
	scene.process_mode = Node.PROCESS_MODE_ALWAYS
	scene.set_process(false)
	for child in scene.get_children():
		child.process_mode = Node.PROCESS_MODE_DISABLED
	var flags = [scene.is_processing_input(), scene.is_processing_unhandled_input(),
		scene.is_processing_unhandled_key_input()]
	print("ROOT_INPUT ", JSON.stringify(flags))
	for focused in [false, true]:
		for sample in [[KEY_S, 83], [KEY_S, 83, true], [KEY_9, 40], [KEY_A, 226], [KEY_P, 960],
				[KEY_SPACE, 32], [KEY_UNKNOWN, 0x221a], [KEY_UP, 0], [KEY_DOWN, 0],
				[KEY_HOME, 0], [KEY_END, 0], [KEY_BACKSPACE, 0], [KEY_DELETE, 0],
				[KEY_LEFT, 0], [KEY_RIGHT, 0], [KEY_ENTER, 0]]:
			field.editable = true
			field.text = "sin(x)"
			field.caret_column = 4
			if focused:
				field.grab_focus()
			else:
				field.release_focus()
			var key = InputEventKey.new()
			key.keycode = sample[0]
			key.physical_keycode = sample[0]
			key.ctrl_pressed = sample.size() == 3
			key.key_label = sample[0]
			key.unicode = sample[1]
			key.pressed = true
			root.push_input(key, true)
			var now = state(field)
			await process_frame
			print("ROUTE ", JSON.stringify([[focused, sample[0], sample[1], key.ctrl_pressed], now, state(field)]))

	# A zero override falls back to the theme. Read the stored value directly.
	for value in ["x".repeat(4096), "π".repeat(8192), ""]:
		field.add_theme_font_size_override("font_size", 91)
		field.text = value
		field.call("on_size_changed")
		print("FONT ", JSON.stringify([field.text.to_utf8_buffer().size(),
			field.get_viewport_rect().size.x, field.get("theme_override_font_sizes/font_size"),
			field.get_theme_font_size("font_size")]))

	print("DONE ", cases.size())
	scene.queue_free()
	await process_frame
	quit()
