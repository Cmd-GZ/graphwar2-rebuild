extends SceneTree
## Test the actual lobby buttons, dual UDP/TCP ports and Rust slot lifecycle.
## All traffic stays on IPv6 loopback. Run with -- --broadcast-port=0 to let
## the OS allocate the first port, or a free nonzero port to check CLI wiring.

var main: Node
var failures := 0
var checks := 0


func _initialize() -> void:
	run.call_deferred()


func check(ok: bool, label: String) -> bool:
	checks += 1
	if not ok:
		failures += 1
		push_error(label)
	return ok


func until(predicate: Callable) -> bool:
	var deadline := Time.get_ticks_msec() + 4000
	while not predicate.call():
		if Time.get_ticks_msec() >= deadline:
			return false
		await process_frame
	return true


func button(node_name: String) -> void:
	var control := main.find_child(node_name, true, false) as BaseButton
	if check(control != null and control.is_visible_in_tree(), node_name + " visible"):
		control.emit_signal("pressed")
	await process_frame
	await process_frame


func leave() -> void:
	main.call("dispatch_button_command", "exit_lan_lobby")
	await process_frame
	await process_frame
	check(not main.call("lan_listening") and main.call("lan_port") == 0, "exit closes LAN socket")
	check(main.call("lan_rooms").is_empty(), "exit drops LAN table")
	check(main.call("lan_packets_received") == 0, "diagnostics cleared")


func advertise(sender: PacketPeerUDP, title: String, port: int) -> void:
	# A different address family is deliberate. Only the advertised port is used.
	var data := JSON.stringify({
		"room_name": title, "game_state": "Setup", "current_player_count": 2,
		"address": "192.0.2.1:%d" % port, "axis_mode": "EveryUnit",
		"function_mode": "NormalFunction", "turn_mode": "SequentialTurns",
		"time_mode": "Timer1m", "locked": false,
	})
	check(sender.put_packet(data.to_utf8_buffer()) == OK, "send " + title)


func exercise() -> void:
	check(not main.call("lan_listening"), "no LAN bind at menu mount")
	await button("LocalButton")
	var port: int = main.call("lan_port")
	var requested := 42968
	var args := OS.get_cmdline_user_args()
	for i in args.size():
		var key := args[i].replace("_", "-")
		if key.begins_with("--broadcast-port="):
			requested = int(args[i].get_slice("=", 1))
		elif key == "--broadcast-port" and i + 1 < args.size():
			requested = int(args[i + 1])
	if not check(port > 0 and (requested == 0 or requested == port), "Battle binds requested port"):
		return
	check(not main.call("broker_browsing"), "directory deliberately off")
	await leave()
	var blocker := PacketPeerUDP.new()
	if not check(blocker.bind(port, "::1") == OK, "released port can be rebound"):
		return
	# An explicit failure installs a slot. Battle cannot override it until exit.
	check(main.call("lan_listen", port) == -1, "occupied port rejected")
	blocker.close()
	await button("LocalButton")
	check(not main.call("lan_listening"), "failed slot suppresses second bind")
	await leave()
	await button("LocalButton")
	port = main.call("lan_port")
	if not check(port > 0, "Battle can bind again after stop"):
		return
	await button("ShowLocalButton")
	var sender := PacketPeerUDP.new()
	if not check(sender.bind(0, "::1") == OK, "IPv6 sender"):
		return
	check(sender.set_dest_address("::1", port) == OK, "send to LAN port")
	var game := TCPServer.new()
	if not check(game.listen(0, "::1") == OK, "standalone IPv6 game server"):
		return
	var target := "[::1]:%d" % game.get_local_port()
	advertise(sender, "First", 7)
	advertise(sender, "Updated", game.get_local_port())
	var counts := []
	var previous: int = main.call("lan_packets_received")
	var deadline := Time.get_ticks_msec() + 4000
	while previous < 2 and Time.get_ticks_msec() < deadline:
		await process_frame
		var count: int = main.call("lan_packets_received")
		if count != previous:
			counts.append(count)
			previous = count
	check(counts == [1, 2], "one receive per tick " + str(counts))
	var rooms: Array = main.call("lan_rooms")
	if not check(rooms.size() == 1, "same sender refreshes"):
		return
	check(rooms[0].sender_address == "[::1]:%d" % sender.get_local_port(), "key retains UDP port")
	check(rooms[0].address == target and rooms[0].room_name == "Updated", "TCP port updated")
	var list := main.find_child("GraphwarLanVBox", true, false)
	if not check(list != null, "mounted LAN list"):
		return
	check(await until(func():
		var label := list.find_child("RoomName", true, false) as Label
		return label and label.is_visible_in_tree() and label.text == "Updated"
	), "live row refresh")
	var join := list.find_child("JoinButton", true, false) as Button
	if check(join and join.is_visible_in_tree() and not join.disabled, "Join enabled"):
		join.set_meta("room_address", "127.0.0.1:7")
		# The list itself drains its channel even when the parent does not process.
		main.set_process(false)
		join.emit_signal("pressed")
		check(not main.call("live_client_active"), "press only posts the selected address")
		await process_frame
		check(main.call("live_client_active"), "list starts the client without a parent frame")
		main.set_process(true)
		if check(await until(game.is_connection_available), "Join uses updated backend address"):
			var peer := game.take_connection()
			var body := '{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}'.to_utf8_buffer()
			var frame := PackedByteArray([0, body.size()])
			frame.append_array(body)
			check(await until(func():
				peer.poll()
				return peer.get_available_bytes() >= frame.size()
			) and peer.get_data(frame.size())[1] == frame, "version handshake")
			main.call("dispatch_button_command", "cancel_connecting")
			await process_frame
			peer.disconnect_from_host()
	sender.close()
	game.stop()


func run() -> void:
	OS.set_environment("GW2_BROKER_ADDR", "off")
	preload("res://tools/selftest_runner.gd").prepare_window(root)
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await process_frame
	await process_frame
	await exercise()
	main.call("lan_stop")
	main.queue_free()
	await create_timer(0.2).timeout
	print("LAN_BROADCAST %d passed, %d failed" % [checks - failures, failures])
	quit(1 if failures else 0)
