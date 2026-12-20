extends SceneTree
## Feed the original setup-row trace via TCP. Observe the actual PackedScene
## nodes after each delivery, including slots whose textures are hidden.

const LAYERS := ["SkinIcon", "FaceIcon", "HatIcon"]
var main: Node
var setup: Node
var room: LineEdit
var peer: StreamPeerTCP
var server := TCPServer.new()
var failures := 0
var checks := 0
var step := 0
var handles := {}
var names := {}
var graphics := {}


func _initialize() -> void:
	run.call_deferred()


func check(ok: bool, label: String) -> bool:
	checks += 1
	if not ok:
		failures += 1
		push_error("step %d  %s" % [step, label])
	return ok


func until(predicate: Callable) -> bool:
	var deadline := Time.get_ticks_msec() + 5000
	while not predicate.call():
		if Time.get_ticks_msec() >= deadline:
			return false
		await process_frame
	return true


func press(cmd: String) -> bool:
	for node in main.find_children("*", "GraphwarButton", true, false):
		if node.input_text == cmd:
			node.emit_signal("pressed")
			return true
	return check(false, "missing " + cmd)


func send(events: Array) -> bool:
	# No leader is present. The title written after these events is a visible
	# frame boundary even on clients without the diagnostic packet counter.
	var title := "row step %d" % step
	var data := PackedByteArray()
	for event in events + [{"GameNameInfo": {"game_name": title}}]:
		# Godot parses integer JSON as float. Restore u32 field types on the wire.
		var fields: Dictionary = event.values()[0]
		for key in fields:
			if fields[key] is float:
				fields[key] = int(fields[key])
		var bytes := JSON.stringify(event).to_utf8_buffer()
		data.append(bytes.size() >> 8)
		data.append(bytes.size() & 255)
		data.append_array(bytes)
	if not check(peer.put_data(data) == OK, "send frames"):
		return false
	if not check(await until(func(): return room.text == title), "missing " + title):
		return false
	# Let queue_free complete before checking instance IDs.
	await process_frame
	peer.poll()
	return check(peer.get_status() == StreamPeerTCP.STATUS_CONNECTED, "room disconnected")


func inspect_row(row: Node, expected: Dictionary) -> void:
	var pid := int(expected.pid)
	var changed: bool = handles.get(pid) == null
	if changed:
		handles[pid] = row.get_instance_id()
		names[pid] = ""
		graphics[pid] = [null, null, null]
	check(handles[pid] == row.get_instance_id(), "kept same entry " + str(pid))
	var label := row.find_child("PlayerNameLabel", true, false) as Label
	if expected.name != null:
		names[pid] = expected.name
	check(label.text == names[pid], "label %d got %s, wanted %s" % [pid, label.text, names[pid]])
	# A missing NameInfo must make no setter call. Even a write of "" fails here.
	if step == 3:
		names[pid] = "延迟到达"
		label.text = names[pid]
	var rank := row.find_child("RankIcon", true, false) as TextureRect
	var key_rank := String(expected.rank_icon).get_file().get_basename()
	if check(rank != null and rank.texture != null, "rank texture %d" % pid):
		check(rank.texture.resource_path.get_file().get_basename() == key_rank,
			"rank %d got %s wanted %s" % [pid, rank.texture.resource_path, key_rank])
	var slots := row.find_child("SoldierIconContainer", true, false)
	if not check(slots.get_child_count() == expected.visible.size(), "soldier slot count"):
		return
	for i in LAYERS.size():
		if expected.textures[i] != null:
			graphics[pid][i] = expected.textures[i]
	for i in slots.get_child_count():
		var slot := slots.get_child(i)
		var filled: bool = expected.visible[i]
		var empty := slot.get_node("EmptyIcon") as TextureRect
		check(empty.visible != filled, "empty slot %d" % i)
		for j in LAYERS.size():
			var layer := slot.get_node(LAYERS[j]) as TextureRect
			check(layer.visible == filled, "layer visibility %d %s" % [i, LAYERS[j]])
			var key = null if layer.texture == null else layer.texture.resource_path.get_file().get_basename()
			check(key == graphics[pid][j], "%d slot %d %s got %s wanted %s" % [
				pid, i, LAYERS[j], key, graphics[pid][j]])


func inspect(trace: Dictionary) -> void:
	for change in trace.changes:
		var pid := int(change[2])
		if change[0] == "free":
			var old := int(handles.get(pid, 0))
			check(old != 0 and not is_instance_id_valid(old), "removed old row %d" % pid)
			handles.erase(pid)
		else:
			check(not handles.has(pid), "new row %d" % pid)
	for team in 2:
		var box := setup.find_child("Team%dContainer" % (team + 1), true, false)
		var rows: Array = trace.rows.filter(func(r): return int(r.team) == team)
		# GameSetup.tscn puts the team heading in a separate MarginContainer.
		var entries := box.get_children().filter(func(node): return node.name != &"MarginContainer")
		if check(entries.size() == rows.size(), "team %d got %d rows, wanted %d" % [
				team + 1, entries.size(), rows.size()]):
			for i in rows.size():
				inspect_row(entries[i], rows[i])


func exercise() -> void:
	var path := OS.get_environment("GW2_SETUP_ROWS")
	if path.is_empty():
		path = ProjectSettings.globalize_path("res://").path_join("../re/fixtures/setup_rows_truth.jsonl").simplify_path()
	var trace := FileAccess.open(path, FileAccess.READ)
	if not check(trace != null, "missing " + path):
		return
	if not check(server.listen(0, "127.0.0.1") == OK, "listen"):
		return
	var addr := "127.0.0.1:%d" % server.get_local_port()
	if not press("multiplayer") or not press("join_ip"):
		return
	var ip := main.find_child("JoinIpIpLineEdit", true, false) as LineEdit
	if not check(await until(ip.is_visible_in_tree), "IP entry visible"):
		return
	ip.text = addr
	if not press("join_join_ip"):
		return
	if not check(await until(server.is_connection_available), "accept"):
		return
	peer = server.take_connection()
	peer.set_no_delay(true)
	if not await send([
		{"TurnModeInfo": {"turn_mode": "SequentialTurns"}},
		{"GameStateInfo": {"game_state": "Setup"}},
		{"AxisModeInfo": {"axis_mode": "EveryUnit"}},
		{"FunctionModeInfo": {"function_mode": "NormalFunction"}},
		{"TimeModeInfo": {"time_mode": "Timer1m"}},
		{"NewConnection": {"connection_id": 228}},
	]):
		return
	if not check(await until(setup.is_visible_in_tree), "setup visible"):
		return
	while trace.get_position() < trace.get_length():
		var record: Dictionary = JSON.parse_string(trace.get_line())
		step += 1
		if not await send(record.events):
			break
		inspect(record)
	check(step == 60, "complete trace")


func run() -> void:
	OS.set_environment("GW2_BROKER_ADDR", "off")
	main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
	root.add_child(main)
	current_scene = main
	await process_frame
	await process_frame
	setup = main.find_child("GameSetup", true, false)
	room = setup.find_child("RoomNameLineEdit", true, false) as LineEdit
	await exercise()
	if main.has_method("live_disconnect"):
		main.call("live_disconnect")
	if peer:
		peer.disconnect_from_host()
	server.stop()
	main.queue_free()
	await create_timer(0.2).timeout
	print("SETUP_ROWS %d passed, %d failed, %d steps" % [checks - failures, failures, step])
	quit(1 if failures else 0)
