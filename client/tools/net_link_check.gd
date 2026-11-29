extends SceneTree
## After importing the project with its Rust extension installed:
## godot --headless --path client --script res://tools/net_link_check.gd

const LOOPBACK := "127.0.0.1"


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var ordered := await _check_delivery(false)
	var switched := await _check_delivery(true)
	quit(0 if ordered and switched else 1)


func _check_delivery(switch_link: bool) -> bool:
	var server := TCPServer.new()
	if server.listen(0, LOOPBACK) != OK:
		printerr("Could not listen on loopback")
		return false
	var port := server.get_local_port()
	var link := GwNetLink.new()
	var link_ref: WeakRef = weakref(link)
	var events: Array[String] = []
	link.frame_received.connect(func(text: String) -> void:
		events.append(text)
		if switch_link and text == "first":
			(link_ref.get_ref() as GwNetLink).start(LOOPBACK, port))
	link.link_closed.connect(func(_reason: String) -> void: events.append("closed"))
	link.start(LOOPBACK, port)
	if not await _poll_until(link, func() -> bool:
			return link.is_open() and server.is_connection_available()):
		printerr("Initial connection did not open")
		return false
	var first_peer := server.take_connection()
	first_peer.set_no_delay(true)
	var first_bytes := GwNetFrame.encode("first")
	if switch_link:
		first_bytes.append_array(GwNetFrame.encode("stale"))
	else:
		first_bytes.append_array(PackedByteArray([0, 1, 255]))  # One invalid UTF-8 byte.
	if first_peer.put_data(first_bytes) != OK:
		printerr("Initial send failed")
		return false

	if switch_link:
		if not await _poll_until(link, func() -> bool:
				return events.has("first") and link.is_open() and server.is_connection_available()):
			printerr("Replacement connection did not open")
			return false
		var next_peer := server.take_connection()
		if next_peer.put_data(GwNetFrame.encode("replacement")) != OK:
			printerr("Replacement send failed")
			return false
		await _poll_until(link, func() -> bool: return events.has("replacement"))
	else:
		await _poll_until(link, func() -> bool: return events.has("closed"))

	var expected: Array[String] = ["first", "replacement" if switch_link else "closed"]
	var ok := events == expected
	print("%s expected %s, received %s" % ["PASS" if ok else "FAIL", expected, events])
	link.shutdown()
	return ok


func _poll_until(link: GwNetLink, condition: Callable) -> bool:
	var deadline := Time.get_ticks_msec() + 2000
	while Time.get_ticks_msec() < deadline:
		link.poll(0.0)
		if condition.call():
			return true
		await create_timer(0.005).timeout
	return false
