extends SceneTree
## True socket regression checks; static original evidence is cited in adapters.
## godot --headless --path client --script res://tools/lan_host_check.gd
## Optional -- --provider=127.0.0.1:PORT sends the same lifecycle to an explicitly
## supplied local original-binary provider fixture. It never publishes officially.
const Advertisement = preload("res://src/net/host_advertisement.gd")
var _checks := 0
var _failures := 0


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	if not OS.get_cmdline_user_args().has("--provider-only"):
		await _source_host()
		await _multicast()
	await _provider_wire()
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("--provider="):
			await _original_provider(arg.trim_prefix("--provider="))
	print("LAN_HOST_CHECK %d checks, %d failures" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)


func _expect(ok: bool, message: String) -> void:
	_checks += 1
	if not ok:
		_failures += 1
	print("%s %s" % ["PASS" if ok else "FAIL", message])


func _wait(condition: Callable, poll: Callable, limit_ms: int = 2000) -> bool:
	var deadline := Time.get_ticks_msec() + limit_ms
	while Time.get_ticks_msec() < deadline:
		poll.call()
		if condition.call():
			return true
		await create_timer(0.005).timeout
	return bool(condition.call())


func _info(port: int, title := "LAN socket fixture") -> Dictionary:
	var info := GwLanDiscovery.parse_broadcast(GwWireSamples.BROADCAST_1)
	info.room_name = title
	info.address = "[::1]:%d" % port
	return info


func _source_host() -> void:
	var lan := GwLanDiscovery.new()
	if lan.listen(0) != OK:
		_expect(false, "native UDP listener binds: %s" % lan.last_error)
		return
	_expect(lan._native, "source test uses the native dual-stack UDP socket")
	var tcp := TCPServer.new()
	var sender := PacketPeerUDP.new()
	if tcp.listen(0, "127.0.0.2") != OK or sender.bind(0, "127.0.0.2") != OK:
		_expect(false, "source-host sockets bind 127.0.0.2")
		lan.stop()
		return
	var info := _info(tcp.get_local_port())
	sender.set_dest_address("127.0.0.1", lan.port)
	sender.put_packet(JSON.stringify(info).to_utf8_buffer())
	_expect(await _wait(func(): return lan.room_count() == 1, func(): lan.poll()),
		"real UDP datagram is discovered")
	if lan.room_count() == 0:
		sender.close()
		tcp.stop()
		lan.stop()
		return
	var address := "127.0.0.2:%d" % tcp.get_local_port()
	_expect(lan.rooms()[0].address == address, "Join uses actual sender host and advertised TCP port")
	_expect(lan.rooms()[0].from == "127.0.0.2:%d" % sender.get_local_port(),
		"dedup key retains actual source UDP endpoint")
	info.current_player_count = 3
	sender.put_packet(JSON.stringify(info).to_utf8_buffer())
	_expect(await _wait(func(): return int(lan.rooms()[0].current_player_count) == 3, func(): lan.poll()),
		"same sender updates one real room")
	var other := PacketPeerUDP.new()
	other.bind(0, "127.0.0.3")
	other.set_dest_address("127.0.0.1", lan.port)
	other.put_packet(JSON.stringify(info).to_utf8_buffer())
	_expect(await _wait(func(): return lan.room_count() == 2, func(): lan.poll()),
		"different source host with identical payload remains a distinct room")
	var join := StreamPeerTCP.new()
	join.connect_to_host("127.0.0.2", tcp.get_local_port())
	_expect(await _wait(func(): return (tcp.is_connection_available() and
		join.get_status() == StreamPeerTCP.STATUS_CONNECTED), func(): join.poll()),
		"discovered endpoint accepts actual TCP Join on the source host")
	if tcp.is_connection_available():
		tcp.take_connection().disconnect_from_host()
	join.disconnect_from_host()
	lan.poll(9999)
	_expect(lan.room_count() == 2, "real received rooms survive age 9999 ms")
	lan.poll(1)
	_expect(lan.room_count() == 0, "real received rooms expire at exactly 10000 ms")
	sender.close()
	other.close()
	tcp.stop()
	lan.stop()


func _multicast() -> void:
	var receiver := GwLanDiscovery.new()
	var host := GwLanDiscovery.new()
	if receiver.listen(0) != OK or host.listen(receiver.port) != OK:
		_expect(false, "two native multicast sockets bind a shared discovery port")
		receiver.stop()
		host.stop()
		return
	_expect(receiver._native and host._native and host.multicast_interfaces > 0,
		"two native IPv6 sockets join ff02::1 with interface scopes")
	var tcp := TCPServer.new()
	tcp.listen(0, "::")
	# Actual host bridge path: native JSON -> Godot float-valued Dictionary.
	var info: Dictionary = JSON.parse_string(JSON.stringify(_info(tcp.get_local_port(), "IPv6 multicast fixture")))
	info.time_mode = "TimerInf"
	_expect(host.set_host_room(info), "host accepts real metadata including the recovered TimerInf enum")
	host.poll(1000)
	_expect(host.packets_sent == 0, "original strict time gate does not broadcast at exactly 1 s")
	info.current_player_count = 2
	host.set_host_room(info)
	host.poll(1)
	_expect(host.packets_sent > 0, "native host sends actual ff02::1 UDP after 1001 ms")
	_expect(await _wait(func(): return receiver.room_count() > 0, func(): receiver.poll()),
		"independent native socket receives actual ff02::1 GameInfo")
	var scoped := false
	for room in receiver.rooms():
		_expect(String(room.address).ends_with(":%d" % tcp.get_local_port()) and
			room.room_name == "IPv6 multicast fixture" and int(room.current_player_count) == 2,
			"multicast reception preserves metadata and substitutes the TCP port")
		if String(room.address).contains("%"):
			scoped = true
		print("MULTICAST ", JSON.stringify(room))
	_expect(scoped, "active LAN interface supplies a scoped non-loopback IPv6 Join address")
	var sent := host.packets_sent
	host.stop_advertisement()
	host.poll(1001)
	_expect(host.packets_sent == sent, "stopping advertisement prevents further UDP sends")
	receiver.poll(10000)
	_expect(receiver.room_count() == 0, "multicast room expires after advertising stops")
	tcp.stop()
	host.stop()
	receiver.stop()


func _capture(peer: StreamPeerTCP, data: Dictionary) -> void:
	var n := peer.get_available_bytes()
	if n > 0:
		data.bytes.append_array(peer.get_data(n)[1])
	data.frames = GwNetFrame.decode_buffer(data.bytes).frames


func _provider_wire() -> void:
	var server := TCPServer.new()
	server.listen(0, "127.0.0.1")
	var game := TCPServer.new()
	game.listen(0, "127.0.0.2")
	var ad := Advertisement.new()
	var info: Dictionary = JSON.parse_string(JSON.stringify(_info(game.get_local_port())))
	_expect(ad.start("127.0.0.2:%d" % game.get_local_port(),
		"127.0.0.1:%d" % server.get_local_port(), info), "explicit local provider connection starts")
	if not await _wait(func(): return server.is_connection_available() and ad.state == "registered", func(): ad.poll(0.0)):
		_expect(false, "provider TCP opens")
		ad.stop()
		server.stop()
		game.stop()
		return
	var peer := server.take_connection()
	var data := {"bytes": PackedByteArray(), "frames": []}
	await _wait(func(): return data.frames.size() >= 1, func(): _capture(peer, data))
	var expected := GwNetFrame.message("GameInfo", '{"game_info":%s}' % GwWireSamples.broadcast(
		"LAN socket fixture", "Setup", 1, "[::1]:%d" % game.get_local_port(),
		"EveryUnit", "NormalFunction", "SequentialTurns", "Timer1m", false))
	_expect(data.frames == [expected], "provider first wire frame is original GameInfo, with no Subscribe/VersionInfo")
	info.current_player_count = 2
	ad.update(info)
	await _wait(func(): return data.frames.size() >= 2, func(): _capture(peer, data))
	_expect(data.frames.size() == 2 and GwNetFrame.parse_message(data.frames[1]).body.game_info.current_player_count == 2,
		"metadata change is sent on the real provider TCP stream")
	ad.poll(10.0)
	_capture(peer, data)
	_expect(data.frames.size() == 2, "provider does not heartbeat at exactly 10 s")
	ad.poll(0.001)
	await _wait(func(): return data.frames.size() >= 3, func(): _capture(peer, data))
	_expect(data.frames.size() == 3 and data.frames[2] == '{"GameHeartbeat":{}}',
		"provider emits original empty heartbeat after strictly more than 10 s")
	ad.stop()
	await _wait(func(): return data.frames.size() >= 4, func(): _capture(peer, data))
	_expect(data.frames.size() == 4 and data.frames[3] ==
		'{"GameRemoved":{"game_address":"[::1]:%d"}}' % game.get_local_port(),
		"provider sends original GameRemoved before closing")
	peer.disconnect_from_host()
	server.stop()
	game.stop()


func _original_provider(address: String) -> void:
	var parsed := GwNet.split_host_port(address)
	if parsed.is_empty() or (String(parsed.host) not in ["127.0.0.1", "::1"] and
			not IP.get_local_addresses().has(String(parsed.host))):
		_expect(false, "external provider test is restricted to an explicit address on this machine")
		return
	var game := TCPServer.new()
	game.listen(0, "127.0.0.2")
	var info := _info(game.get_local_port(), "original provider fixture")
	var ad := Advertisement.new()
	ad.start("127.0.0.2:%d" % game.get_local_port(), address, info)
	_expect(await _wait(func(): return ad.state == "registered", func(): ad.poll(0.0)),
		"original fixture receives a real provider TCP connection")
	await create_timer(0.1).timeout
	info.current_player_count = 2
	ad.update(info)
	ad.poll(10.001)
	await create_timer(0.1).timeout
	ad.stop()
	await create_timer(0.1).timeout
	game.stop()
