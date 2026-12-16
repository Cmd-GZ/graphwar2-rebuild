extends SceneTree
## Enter the lobby via its real buttons. Offline by default. --public is an
## explicit read-only desktop smoke check, independent of the CI assertions.

var main: Node
var failures := 0
var checks := 0
var directory := TCPServer.new()
var broker := TCPServer.new()


func _initialize() -> void:
	run.call_deferred()


func check(ok: bool, label: String) -> void:
	checks += 1
	if not ok:
		failures += 1
		push_error(label)


func until(predicate: Callable, millis := 4000) -> bool:
	var deadline := Time.get_ticks_msec() + millis
	while not predicate.call():
		if Time.get_ticks_msec() >= deadline:
			return false
		await process_frame
	return true


func button(node_name: String) -> void:
	var control := main.find_child(node_name, true, false) as BaseButton
	check(control != null and control.is_visible_in_tree(), node_name + " visible")
	if control:
		control.emit_signal("pressed")
	await process_frame
	await process_frame


func leave() -> void:
	main.call("dispatch_button_command", "exit_lan_lobby")
	await process_frame
	await process_frame
	check(not main.call("broker_browsing") and not main.call("broker_connected"), "stop on exit")
	check(main.call("global_rooms").is_empty(), "empty table on exit")


func receive(peer: StreamPeerTCP, end: String) -> PackedByteArray:
	var bytes := PackedByteArray()
	var deadline := Time.get_ticks_msec() + 4000
	while Time.get_ticks_msec() < deadline:
		peer.poll()
		if peer.get_available_bytes() > 0:
			var part := peer.get_partial_data(peer.get_available_bytes())
			if part[0] != OK:
				break
			bytes.append_array(part[1])
			if bytes.size() >= end.length() and bytes.slice(bytes.size() - end.length()) == end.to_ascii_buffer():
				break
		await process_frame
	return bytes


func frame(text: String) -> PackedByteArray:
	var bytes := text.to_utf8_buffer()
	var out := PackedByteArray([bytes.size() >> 8, bytes.size() & 255])
	out.append_array(bytes)
	return out



func version_frame() -> PackedByteArray:
	var platform := OS.get_name().to_lower()
	return frame('{"VersionInfo":{"version":"2.0.60","system":"%s"}}' % platform)


func request() -> StreamPeerTCP:
	var got := await until(directory.is_connection_available)
	check(got, "asynchronous address request")
	if not got:
		return null
	var http := directory.take_connection()
	var bytes := await receive(http, "\r\n\r\n")
	check(bytes.get_string_from_ascii().begins_with("GET /graphwar_II_ip.txt HTTP/"), "address GET")
	return http


func respond(http: StreamPeerTCP, text: String) -> void:
	var bytes := text.to_utf8_buffer()
	var reply := "HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
	reply += "Content-Length: %d\r\nConnection: close\r\n\r\n" % bytes.size()
	var packet := reply.to_ascii_buffer()
	packet.append_array(bytes)
	check(http.put_data(packet) == OK, "directory response")


func rows() -> Array:
	var result := []
	var list := main.find_child("GraphwarLanVBox", true, false)
	if list:
		for child in list.get_children():
			if child is HBoxContainer and child.is_visible_in_tree() and not child.is_queued_for_deletion():
				var label := child.find_child("RoomName", true, false) as Label
				if label:
					result.append(label.text)
	return result


func local_global_lifetime() -> void:
	var list := main.find_child("GraphwarLanVBox", true, false)
	if not list or rows() != ["Local test"]:
		check(false, "Global room available for lifetime probe")
		return
	var row: Node = null
	for child in list.get_children():
		if child is HBoxContainer and not child.is_queued_for_deletion():
			row = child
	check(row != null and main.call("lobby_show_global") and list.get("show_global"),
		"Global selection shared with actual lobby")
	await button("ShowGlobalButton")
	check(is_instance_valid(row) and not row.is_queued_for_deletion() and rows() == ["Local test"],
		"repeat selection keeps original row")
	# The property is test-only. The controller must observe changes made outside its own callbacks.
	list.set("show_global", false)
	check(not main.call("lobby_show_global") and list.call("source_name") == "Lan"
		and is_instance_valid(row) and row.is_queued_for_deletion(), "source change queues old row now")
	await process_frame
	await button("ShowGlobalButton")
	check(await until(func(): return rows() == ["Local test"]), "Global row returns after source change")
	check(not is_instance_valid(row) and main.call("lobby_show_global"), "old row retired")

func exercise() -> void:
	var address := "127.0.0.1:%d" % broker.get_local_port()
	await button("LocalButton")
	check(main.call("broker_browsing"), "start browsing at Battle")
	var first := await request()
	if first == null:
		return
	await button("ShowGlobalButton")
	check(main.call("browse_global") and not directory.is_connection_available(), "shared pending lookup")
	await leave()
	await button("LocalButton")
	var second := await request()
	if second == null:
		return
	respond(first, address)
	respond(second, "bad host:80\n")
	check(await until(func(): return not String(main.call("broker_last_error")).is_empty()),
		"invalid directory result")
	check("parse global server address" in String(main.call("broker_last_error")), "parse diagnostic")
	# Linux 0x43d4f0 / Android 0x45f2e4. The detached old worker completes
	# the handshake but drops its stream with the last reference to its own Arc.
	var got_late := await until(broker.is_connection_available)
	check(got_late, "old worker reaches only its own connection")
	if not got_late:
		return
	var old := broker.take_connection()
	var late_bytes := await receive(old, "}}")
	check(late_bytes == version_frame(), "detached worker version frame")
	check(await until(func():
		old.poll()
		return old.get_status() != StreamPeerTCP.STATUS_CONNECTED
	), "old worker closes its orphaned socket")
	check(not main.call("broker_connected") and main.call("global_rooms").is_empty(),
		"old socket cannot populate a new session")
	check("parse global server address" in String(main.call("broker_last_error")),
		"old worker cannot overwrite a new diagnostic")
	await leave()
	# A failed GET and a truncated body take distinct paths inside reqwest.
	for truncated in [false, true]:
		await button("LocalButton")
		var failed := await request()
		if failed == null:
			return
		if truncated:
			var partial := "HTTP/1.1 200 OK\r\nContent-Length: 120\r\n\r\n" + address
			check(failed.put_data(partial.to_ascii_buffer()) == OK, "partial directory body")
		failed.disconnect_from_host()
		check(await until(func(): return not String(main.call("broker_last_error")).is_empty()),
			"HTTP transport error")
		check("Failed to get global server address." in String(main.call("broker_last_error")),
			"read error distinct from parse failure")
		check(not broker.is_connection_available(), "do not use a partial response")
		await leave()
	await button("LocalButton")
	var third := await request()
	if third == null:
		return
	respond(third, " \t" + address + "\r\n")
	var got := await until(broker.is_connection_available)
	check(got, "directory result reaches broker")
	if not got:
		return
	var client := broker.take_connection()
	var greeting := await receive(client, "}}")
	check(greeting == version_frame(),
		"platform-specific VersionInfo bytes")
	var room := '{"GameInfo":{"game_info":{"room_name":"Local test","game_state":"Setup",'
	room += '"current_player_count":1,"address":"127.0.0.1:36911","axis_mode":"EveryUnit",'
	room += '"function_mode":"NormalFunction","turn_mode":"SequentialTurns",'
	room += '"time_mode":"Timer1m","locked":false}}}'
	client.put_data(frame(room))
	check(await until(func(): return main.call("global_rooms").size() == 1), "receive Setup")
	await button("ShowGlobalButton")
	check(await until(func(): return rows() == ["Local test"]), "visible Global room")
	await local_global_lifetime()
	await button("ShowLocalButton")
	check(not rows().has("Local test"), "separate LAN rows")
	await button("ShowGlobalButton")
	check(await until(func(): return rows() == ["Local test"]), "switch back to Global")
	check(not directory.is_connection_available() and not broker.is_connection_available(), "no duplicate dial")
	client.put_data(frame('{"GameRemoved":{"game_address":"127.0.0.1:36911"}}'))
	check(await until(func(): return rows().is_empty()), "GameRemoved")
	await leave()
	check(main.call("set_broker_address", address), "direct address accepted")
	var direct := await until(broker.is_connection_available)
	check(direct, "explicit address bypasses directory")
	check(not directory.is_connection_available(), "direct address never GETs")
	if direct:
		await join_local_room(broker.take_connection(), room)
	check(main.call("set_broker_address", "") and not main.call("browse_global"), "explicit stop")


func join_local_room(directory_peer: StreamPeerTCP, room: String) -> void:
	check(await receive(directory_peer, "}}") == version_frame(), "directory handshake")
	var game := TCPServer.new()
	var listening := game.listen(0, "127.0.0.1") == OK
	check(listening, "separate loopback game port")
	if not listening:
		return
	await button("LocalButton")
	await button("ShowGlobalButton")
	var target := "127.0.0.1:%d" % game.get_local_port()
	check(directory_peer.put_data(frame(room.replace("127.0.0.1:36911", target))) == OK,
		"send advertised address")
	check(await until(func(): return rows() == ["Local test"]), "listed room can be joined")
	var list := main.find_child("GraphwarLanVBox", true, false)
	var join := list.find_child("JoinButton", true, false) as Button if list else null
	check(join != null and join.is_visible_in_tree() and not join.disabled, "Global Join enabled")
	if join != null:
		# The metadata is for diagnostics. The callback needs the live backend table.
		join.set_meta("room_address", "127.0.0.1:%d" % broker.get_local_port())
		# The list itself drains its channel even when the parent does not process.
		main.set_process(false)
		join.emit_signal("pressed")
		check(not main.call("live_client_active"), "press only posts the selected address")
		await process_frame
		check(main.call("live_client_active"), "list starts the client without a parent frame")
		main.set_process(true)
		var contacted := await until(game.is_connection_available)
		check(contacted and not broker.is_connection_available(), "Join uses the advertised game port")
		if contacted:
			var peer := game.take_connection()
			var greeting := await receive(peer, "}}")
			check(greeting == frame('{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}'),
				"game handshake differs from directory handshake")
			main.call("dispatch_button_command", "cancel_connecting")
			await process_frame
			peer.disconnect_from_host()
	game.stop()


func public_lobby() -> void:
	await button("LocalButton")
	await button("ShowGlobalButton")
	await until(func():
		return not main.call("global_rooms").is_empty() or not String(main.call("broker_last_error")).is_empty()
	, 35000)
	await create_timer(0.3).timeout
	var count: int = main.call("global_rooms").size()
	var visible := rows().size()
	print("GLOBAL connected=", main.call("broker_connected"), " rooms=", count, " visible=", visible)
	check(main.call("broker_connected") and count > 0 and count == visible, "nonempty public directory")
	await leave()


func run() -> void:
	var external := "--public" in OS.get_cmdline_user_args()
	if not external:
		for arg in OS.get_cmdline_user_args():
			if arg.get_slice("=", 0) in ["--broker-address", "--broker_address"]:
				push_error("Remove --broker-address before running the loopback check")
				quit(1)
				return
		if directory.listen(0, "127.0.0.1") != OK or broker.listen(0, "127.0.0.1") != OK:
			push_error("Cannot bind loopback ports")
			quit(1)
			return
		OS.unset_environment("GW2_BROKER_ADDR")
		OS.set_environment("GW2_BROKER_URL", "http://127.0.0.1:%d/graphwar_II_ip.txt" % directory.get_local_port())
		OS.set_environment("NO_PROXY", "127.0.0.1,localhost")
	preload("res://tools/selftest_runner.gd").prepare_window(root)
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await process_frame
	await process_frame
	check(not main.call("broker_browsing"), "menu idle")
	if external:
		await public_lobby()
	else:
		await exercise()
		directory.stop()
		broker.stop()
	main.call("stop_broker")
	main.queue_free()
	await create_timer(0.5).timeout
	print("GLOBAL_BROKER %d passed, %d failed" % [checks - failures, failures])
	quit(1 if failures else 0)
