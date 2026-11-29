extends SceneTree
## Real IPv6 TCP, with the updated GDExtension installed by the build owner:
## godot --headless --path client --script res://tools/scoped_tcp_check.gd
## Optional second real interface case: GW_SCOPED_TCP_TEST_HOST=fe80::...%15
## Rust scoped_tcp tests separately force OS backpressure and exercise the deadline.

var failures := 0
var checks := 0


func _initialize() -> void:
	call_deferred("_run")


func _check(condition: bool, label: String) -> bool:
	checks += 1
	if not condition:
		failures += 1
		printerr("FAIL ", label)
	return condition


func _run() -> void:
	if not _check(ClassDB.class_exists("GwScopedTcp"), "updated DLL registers GwScopedTcp"):
		quit(1)
		return
	_check_invalid_scope()
	var hosts: Array[String] = ["::1%0"]
	var interface_host := OS.get_environment("GW_SCOPED_TCP_TEST_HOST")
	if interface_host != "":
		hosts.append(interface_host)
	for host in hosts:
		await _check_round_trip(host)
		await _check_delivery(host, "bad_utf8")
		await _check_delivery(host, "replace")
		await _check_delivery(host, "eof")
		await _check_refused(host)
	print("scoped_tcp_check: %d checks, %d failures" % [checks, failures])
	quit(0 if failures == 0 else 1)


func _check_invalid_scope() -> void:
	var native: Object = ClassDB.instantiate("GwScopedTcp")
	for host in ["fe80::1%WLAN", "fe80::1%0", "::1%-1", "::1%4294967296"]:
		_check(not native.connect_to_host(host, 12345, 1.0), "reject invalid scope " + host)
		_check(int(native.get_status()) == StreamPeerTCP.STATUS_ERROR, "invalid input is ERROR")
		_check(String(native.get_last_error()) != "", "invalid input has error details")
	native.disconnect_from_host()
	_check(int(native.get_status()) == StreamPeerTCP.STATUS_NONE, "native disconnect cleans up")
	var link := GwNetLink.new()
	link.start("fe80::1%WLAN", 12345)
	_check(link.state == GwNetLink.ST_FAILED, "invalid scoped link fails")
	_check(link._peer == null and link._scoped_peer == null, "invalid scope never falls back to Godot TCP")
	link.shutdown()


func _listener() -> TCPServer:
	var server := TCPServer.new()
	if not _check(server.listen(0, "::") == OK, "real IPv6 listener opens"):
		return null
	return server


func _check_round_trip(host: String) -> void:
	var server := _listener()
	if server == null:
		return
	var port := server.get_local_port()
	var link := GwNetLink.new()
	var frames: Array[String] = []
	link.frame_received.connect(func(text: String) -> void: frames.append(text))
	link.start(host, port)
	if not _check(await _poll_until(link, func() -> bool:
			return link.is_open() and server.is_connection_available()), "scoped connect " + host + " " + link.last_error):
		link.shutdown()
		return
	var peer := server.take_connection()
	_check(link._peer == null, "scoped connection uses native socket")
	var native: Object = link._scoped_peer
	var target := String(native.target_address())
	var actual_peer := String(native.peer_address())
	var actual_local := String(native.local_address())
	_check(actual_peer != "" and actual_local != "", "kernel peer/local addresses available")
	if not host.ends_with("%0"):
		var scope := host.get_slice("%", 1).trim_suffix("]")
		_check(actual_peer.contains("%" + scope + "]:"), "kernel peer retains interface scope")
	print("scoped socket target=%s peer=%s local=%s" % [target, actual_peer, actual_local])
	_check(link.send_text("client first") and link.send_text("client second"), "native outbound framed queue")
	var received := {"bytes": PackedByteArray(), "frames": []}
	_check(await _poll_until(link, func() -> bool:
		peer.poll()
		while peer.get_available_bytes() > 0:
			var result: Array = peer.get_partial_data(3)
			if int(result[0]) != OK:
				return false
			var chunk: PackedByteArray = result[1]
			received["bytes"].append_array(chunk)
		var decoded := GwNetFrame.decode_buffer(received["bytes"])
		received["bytes"] = decoded["rest"]
		for text in decoded["frames"]:
			received["frames"].append(String(text))
		return received["frames"].size() == 2), "server receives queued frames")
	_check(received["frames"] == ["client first", "client second"], "outbound frames keep order")
	var bytes := GwNetFrame.encode("split reply")
	_check(peer.put_data(bytes.slice(0, 1)) == OK, "send first length-prefix byte")
	await create_timer(0.01).timeout
	link.poll(0.0)
	_check(frames.is_empty(), "partial prefix does not emit a frame")
	_check(peer.put_data(bytes.slice(1)) == OK, "send remaining prefix and payload")
	_check(await _poll_until(link, func() -> bool: return frames.size() == 1), "receive completed frame")
	_check(frames == ["split reply"], "inbound frame text preserved")
	link.shutdown()
	_check(int(native.get_status()) == StreamPeerTCP.STATUS_NONE and int(native.queued_bytes()) == 0, "shutdown releases native socket and queue")
	server.stop()


func _check_delivery(host: String, mode: String) -> void:
	var server := _listener()
	if server == null:
		return
	var port := server.get_local_port()
	var link := GwNetLink.new()
	var link_ref: WeakRef = weakref(link)
	var events: Array[String] = []
	link.frame_received.connect(func(text: String) -> void:
		events.append(text)
		if mode == "replace" and text == "first":
			(link_ref.get_ref() as GwNetLink).start(host, port))
	link.link_closed.connect(func(_reason: String) -> void: events.append("closed"))
	link.start(host, port)
	if not _check(await _poll_until(link, func() -> bool:
			return link.is_open() and server.is_connection_available()), "delivery connection " + mode):
		link.shutdown()
		return
	var peer := server.take_connection()
	var bytes := GwNetFrame.encode("first")
	if mode == "replace":
		bytes.append_array(GwNetFrame.encode("stale"))
	elif mode == "bad_utf8":
		bytes.append_array(PackedByteArray([0, 1, 255]))
	_check(peer.put_data(bytes) == OK, "server sends delivery sample")
	if mode == "eof":
		peer.disconnect_from_host()
	if mode == "replace":
		if _check(await _poll_until(link, func() -> bool:
				return events.has("first") and link.is_open() and server.is_connection_available()), "callback establishes replacement"):
			var next_peer := server.take_connection()
			_check(next_peer.put_data(GwNetFrame.encode("replacement")) == OK, "send replacement frame")
			_check(await _poll_until(link, func() -> bool: return events.has("replacement")), "replacement frame delivered")
	else:
		_check(await _poll_until(link, func() -> bool: return events.has("closed")), "scoped link reports close")
	var expected: Array[String] = ["first", "replacement" if mode == "replace" else "closed"]
	_check(events == expected, "%s delivers complete frames in order: %s" % [mode, events])
	link.shutdown()
	server.stop()


func _check_refused(host: String) -> void:
	var server := _listener()
	if server == null:
		return
	var closed_port := server.get_local_port()
	server.stop()
	var link := GwNetLink.new()
	link.connect_timeout = 4.0
	var events: Array[String] = []
	link.connected.connect(func() -> void: events.append("connected"))
	link.link_failed.connect(func(_reason: String) -> void: events.append("failed"))
	link.start(host, closed_port)
	_check(await _poll_until(link, func() -> bool: return events.has("failed")), "closed port reports failure")
	_check(events == ["failed"], "closed port never reports connected")
	_check(link.last_error != "", "connection failure exposes native error")
	_check(link._peer == null and link._scoped_peer == null, "failed attempt releases socket")
	link.shutdown()


func _poll_until(link: GwNetLink, condition: Callable) -> bool:
	var deadline := Time.get_ticks_msec() + 5000
	while Time.get_ticks_msec() < deadline:
		link.poll(0.0)
		if condition.call():
			return true
		if link.state == GwNetLink.ST_FAILED and not link.is_busy():
			return false
		await create_timer(0.002).timeout
	return false
