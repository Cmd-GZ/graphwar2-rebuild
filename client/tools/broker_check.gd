extends SceneTree
## Regression checks, not binary equivalence evidence.
## godot --headless --path client --script res://tools/broker_check.gd
## Add -- --live to observe official HTTPS discovery and the current public room list.

var _failures := 0
var _checks := 0
var _net: GwNet
var _lobby: Control


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	_net = root.get_node("App").net
	_net.stop_broker()
	_net.broker_address = ""
	# AdContainer.gd uses this absolute path; use the same fixture as scenes/main.tscn.
	var fixture_root := Node.new()
	fixture_root.name = "GraphwarRootNode"
	var ad_holder: Node = ClassDB.instantiate("GraphwarAdSwitch")
	ad_holder.name = "Ad_holder"
	ad_holder.set_script(load("res://tools/recovered_ad_holder_stub.gd"))
	fixture_root.add_child(ad_holder)
	root.add_child(fixture_root)
	var scene: PackedScene = load("res://scenes/screens/lan_lobby.tscn")
	_lobby = scene.instantiate()
	_lobby.set_script(load("res://src/screens/lan_lobby.gd"))
	root.add_child(_lobby)
	var app_node := root.get_node("App")
	app_node.register_screen("LanLobby", _lobby)
	app_node.current_screen = "LanLobby"
	app_node.room_list_mode = "global"
	_lobby.visible = true
	_check_address_parser()
	_check_discovery_failures()
	await _check_loopback()
	if OS.get_cmdline_user_args().has("--live"):
		await _check_live()
	_net.stop_broker()
	app_node.current_screen = "MainMenu"
	app_node.screens.erase("LanLobby")
	_lobby.queue_free()
	fixture_root.queue_free()
	await process_frame
	print("BROKER_CHECK %d checks, %d failures" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)


func _expect(ok: bool, label: String) -> void:
	_checks += 1
	if not ok:
		_failures += 1
	print("%s %s" % ["PASS" if ok else "FAIL", label])


func _check_address_parser() -> void:
	# Observed GET response on 2026-11-29; IPv6 syntax also appears in the wire fixtures.
	_expect(GwNet.parse_broker_address("69.164.213.144:42970") ==
		{"host": "69.164.213.144", "port": 42970}, "official address text parses")
	_expect(GwNet.parse_broker_address(" \n[::1]:35245\r\n") ==
		{"host": "::1", "port": 35245}, "bracketed IPv6 and surrounding whitespace parse")
	for invalid in ["", "graphwar.com:42970", "https://69.164.213.144:42970",
			"::1:42970", "[127.0.0.1]:42970", "127.0.0.1:0", "127.0.0.1:65536",
			"127.0.0.1:+42970", "127.0.0.1:42970\n127.0.0.2:42970", "<html>error</html>"]:
		_expect(GwNet.parse_broker_address(invalid).is_empty(), "reject discovery body %s" % invalid.c_escape())
	_expect(GwNet.split_host_port("localhost:42970") == {"host": "localhost", "port": 42970},
		"explicit override retains DNS host support")


func _new_lookup() -> HTTPRequest:
	var request := HTTPRequest.new()
	_net.add_child(request)
	_net._broker_lookup = request
	return request


func _complete_lookup(code: int, body: String, result: int = HTTPRequest.RESULT_SUCCESS) -> void:
	_net._on_broker_discovered(result, code, PackedStringArray(), body.to_utf8_buffer(), _new_lookup())


func _check_discovery_failures() -> void:
	for response in [[503, "upstream unavailable", "HTTP 503"],
			[200, "not-an-address", "valid IP:port"]]:
		_complete_lookup(int(response[0]), String(response[1]))
		_expect(not _net.broker_browsing() and _net.global_status().contains(String(response[2])),
			"discovery failure is visible: %s" % response[2])
		_expect(_lobby.call("_wanted_rows", "global").is_empty(), "failure never generates fake rooms")
	_complete_lookup(0, "", HTTPRequest.RESULT_TIMEOUT)
	_expect(_net.global_status().contains("timed out"), "HTTPS timeout has an actionable error")
	var pending := _new_lookup()
	_expect(_net.browse_global() and _net._broker_lookup == pending,
		"repeated Global selection preserves an in-flight lookup")
	_net.stop_broker()
	_net._on_broker_discovered(HTTPRequest.RESULT_SUCCESS, 200, PackedStringArray(),
		"69.164.213.144:42970".to_utf8_buffer(), pending)
	_expect(not _net.broker_browsing() and _net.broker == null,
		"late completion after cancel cannot connect a broker")


func _wait_until(condition: Callable, timeout_ms: int = 2000) -> bool:
	var deadline := Time.get_ticks_msec() + timeout_ms
	while Time.get_ticks_msec() < deadline:
		if condition.call():
			return true
		await create_timer(0.005).timeout
	return bool(condition.call())


func _check_loopback() -> void:
	var server := TCPServer.new()
	if server.listen(0, "127.0.0.1") != OK:
		_expect(false, "loopback broker listens")
		return
	var address := "127.0.0.1:%d" % server.get_local_port()
	# Feed an HTTP completion into the real transport; this is a local regression fixture.
	_complete_lookup(200, address + "\n")
	_expect(_net.global_status().contains("Connecting"), "HTTPS response starts the TCP connection")
	if not await _wait_until(func(): return server.is_connection_available() and _net.broker.state == "browsing"):
		_expect(false, "broker connection opens")
		_net.stop_broker()
		server.stop()
		return
	var peer := server.take_connection()
	peer.set_no_delay(true)
	var received := {"bytes": PackedByteArray()}
	var got_version := await _wait_until(func():
		peer.poll()
		var available := peer.get_available_bytes()
		if available > 0:
			received.bytes.append_array(peer.get_data(available)[1])
		return not GwNetFrame.decode_buffer(received.bytes).frames.is_empty())
	var frames: Array = GwNetFrame.decode_buffer(received.bytes).frames
	var expected_system := "windows" if OS.has_feature("windows") else OS.get_name().to_lower()
	var expected := '{"VersionInfo":{"version":"2.0.60","system":"%s"}}' % expected_system
	_expect(got_version and frames[0] == expected, "first wire frame declares 2.0.60/current platform")
	_lobby.call("_rebuild_list", "global")
	var list: Node = _lobby.get_node(_lobby.PATH_LIST)
	var status := _lobby.find_child("GlobalStatus", true, false) as Label
	_expect(list.get_child_count() == 0 and status.visible and status.text.contains("No public rooms"),
		"connected empty broker shows status and zero room rows")
	var first_broker := _net.broker
	_net.browse_global()
	_expect(_net.broker == first_broker and not server.is_connection_available(),
		"repeated browse preserves the connection")
	# These are recorded GameInfo frames, fixtures/protocol_match.jsonl:84-85.
	peer.put_data(GwNetFrame.encode_many([GwWireSamples.GAME_INFO_1, GwWireSamples.GAME_INFO_2]))
	_expect(await _wait_until(func(): return _net.global_rooms().size() == 2), "recorded broker frames create two rooms")
	_lobby.call("_sync_list", "global")
	_expect(list.get_child_count() == 2 and not status.visible, "only real broker rooms appear")
	var join := list.get_child(0).find_child("JoinButton", true, false) as Button
	var bindings := join.get_signal_connection_list("pressed")
	_expect(not join.disabled and not bindings.is_empty() and
		(bindings[0].callable as Callable).get_bound_arguments() == [join.get_meta("room_address")],
		"real room Join is clickable and bound to its own address")
	# Synthetic update of a recorded row, using mode values observed in the match fixtures.
	peer.put_data(GwNetFrame.encode(GwWireSamples.GAME_INFO_1.replace('"current_player_count":2',
		'"current_player_count":3').replace("Timer1m", "Timer3m")))
	_expect(await _wait_until(func(): return _net.global_rooms()[0].current_player_count == 3),
		"room update replaces player count")
	_lobby.call("_sync_list", "global")
	var count := list.get_child(0).find_child("PlayerCount", true, false) as Label
	var timer := list.get_child(0).find_child("TimeModeButton", true, false) as Button
	_expect(count.text == "3" and timer.icon == GwIcons.get_icon("turn_3m"),
		"existing row refreshes count and mode icon")
	peer.put_data(GwNetFrame.encode('{"GameRemoved":{"game_address":"69.164.213.144:37933"}}'))
	_expect(await _wait_until(func(): return _net.global_rooms().size() == 1), "GameRemoved deletes a room")
	peer.disconnect_from_host()
	_expect(await _wait_until(func(): return _net.broker.state == "failed"), "closed broker reports failure")
	_lobby.call("_sync_list", "global")
	_expect(_net.global_rooms().is_empty() and list.get_child_count() == 0 and status.visible and
		status.text.contains("disconnected"), "disconnect clears stale rows and displays an error")
	# Preserve GW2_BROKER_ADDR initialization, and cancel an existing lookup on explicit override.
	var original_env := OS.get_environment("GW2_BROKER_ADDR")
	OS.set_environment("GW2_BROKER_ADDR", address)
	var override_net := GwNet.new()
	root.add_child(override_net)
	_expect(override_net.broker_address == address and override_net._broker_lookup == null and
		override_net.broker_browsing(), "GW2_BROKER_ADDR bypasses HTTPS discovery")
	override_net.stop_broker()
	override_net.queue_free()
	OS.set_environment("GW2_BROKER_ADDR", original_env)
	var pending := _new_lookup()
	_net.set_broker_address(address)
	_net._on_broker_discovered(HTTPRequest.RESULT_SUCCESS, 200, PackedStringArray(),
		"192.0.2.1:42970".to_utf8_buffer(), pending)
	_expect(_net._broker_lookup == null and _net.broker.host == "127.0.0.1",
		"explicit override cancels lookup and rejects its late result")
	_net.set_broker_address("")
	_expect(not _net.broker_browsing(), "clearing override stops browsing until next Global selection")
	server.stop()


func _check_live() -> void:
	_net.broker_address = ""
	_expect(_net.browse_global(), "official HTTPS discovery starts asynchronously")
	_expect(_net._broker_lookup != null, "default path uses HTTPS, without an explicit address")
	var completed := await _wait_until(func():
		return _net._broker_lookup == null and (_net.broker == null or _net.broker.state != "connecting"), 48000)
	_expect(completed and _net.broker != null and _net.broker.state == "browsing",
		"LIVE official HTTPS to broker VersionInfo connection: %s" % _net.global_status())
	if _net.broker == null or _net.broker.state != "browsing":
		return
	# The wire protocol has no end-of-list marker. Give the current snapshot time to arrive;
	# an empty result is valid and is never replaced with invented rooms.
	await _wait_until(func(): return not _net.global_rooms().is_empty(), 3000)
	_lobby.call("_sync_list", "global")
	print("LIVE broker %s:%d, rooms=%s" % [_net.broker.host, _net.broker.port, JSON.stringify(_net.global_rooms())])
	var rows: Array = _lobby.call("_wanted_rows", "global")
	_expect(rows.size() == _net.global_rooms().size(), "LIVE lobby row count equals the actual broker list")
	for row in rows:
		_expect(not GwNet.parse_broker_address(String(row.address)).is_empty(),
			"LIVE public room carries a usable socket address")
