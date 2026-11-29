extends SceneTree
## Real local TCP tests. Version/lock responses come from the actual native host.
## A separate explicitly scripted TCP fixture covers own/other cid delivery and
## post-Ending closure; it is not an official server or a recorded game.

class VersionSession:
	extends GwNetSession
	var major := "2.0"
	var minor := "60"
	func send_new_connection_request() -> bool:
		return send_request("NewConnectionRequest", {"major_version": major, "minor_version": minor})

var host: RefCounted
var sessions: Array[GwNetSession] = []
var checks := 0
var failures := 0
var reentry_artifacts := ""

func _initialize() -> void:
	call_deferred("_run")

func expect(ok: bool, description: String) -> bool:
	checks += 1
	if not ok:
		failures += 1
	print("%s %s" % ["PASS" if ok else "FAIL", description])
	return ok

func until(condition: Callable, seconds := 5.0) -> bool:
	var deadline := Time.get_ticks_msec() + int(seconds * 1000.0)
	while Time.get_ticks_msec() < deadline:
		if host != null:
			host.call("process", 0.005)
		for session in sessions:
			session.poll(0.005)
		if condition.call():
			return true
		await create_timer(0.005).timeout
	return bool(condition.call())

func connect_session(port: int, major := "2.0", minor := "60") -> VersionSession:
	var session := VersionSession.new()
	session.major = major
	session.minor = minor
	session.start("127.0.0.1", port)
	# These protocol tests do not record partially scripted or incomplete games.
	session.recording = null
	sessions.append(session)
	return session

func _run() -> void:
	for argument in OS.get_cmdline_user_args():
		if argument.begins_with("--reentry-artifacts="):
			reentry_artifacts = argument.trim_prefix("--reentry-artifacts=")
	if not ClassDB.class_exists("GwHostServer"):
		expect(false, "source-built native host is available")
		quit(1)
		return
	host = ClassDB.instantiate("GwHostServer") as RefCounted
	if not expect(bool(host.call("start", "127.0.0.1", 0)), "native host binds a real loopback TCP listener"):
		quit(1)
		return
	var address := GwNet.split_host_port(String(host.call("address")))
	var port := int(address.port)
	var rejected := connect_session(port, "1.0", "60")
	expect(await until(func(): return rejected.phase == "failed"), "wrong major fails promptly on the actual ConnectionRemoved")
	expect(rejected.my_connection_id == -1 and rejected.last_error == "Incompatible version."
		and rejected.server_disconnect_reason == "Incompatible version.", "pre-NewConnection rejection preserves the exact native server reason")
	var accepted := connect_session(port, "2.0", "999")
	if expect(await until(func(): return accepted.is_joined() and accepted.my_player_id >= 0), "actual host accepts matching major with a different minor"):
		var other := connect_session(port)
		if expect(await until(func(): return other.is_joined() and other.my_player_id >= 0), "a second real peer joins before leaving"):
			var other_player := other.my_player_id
			other.abort()
			expect(await until(func(): return not accepted.room.players.has(other_player)), "remaining peer receives actual departed-player removal")
			expect(accepted.is_joined() and accepted.last_error.is_empty() and accepted.count_of("ConnectionRemoved") == 0,
				"native host keeps connection-specific removal away from other peers")
		accepted.send_request("LockRequest", {"lock": true})
		if expect(await until(func(): return bool(accepted.room.locked)), "real leader locks the native room"):
			var locked := connect_session(port)
			expect(await until(func(): return locked.phase == "failed"), "locked native host rejects a new actual connection")
			expect(locked.server_disconnect_reason == null and not locked.last_error.is_empty(), "nullable refusal remains null while the client supplies a local explanation")
	for session in sessions:
		session.abort()
	sessions.clear()
	host.call("stop")
	host = null
	await _fixture_removal(false)
	await _fixture_removal(true)
	await _reentry_case(false)
	await _reentry_case(true)
	print("SESSION_REJECTION_CHECK %d checks, %d failures (real local TCP)" % [checks, failures])
	quit(0 if failures == 0 else 1)

func _fixture_removal(after_ending: bool) -> void:
	var listener := TCPServer.new()
	if not expect(listener.listen(0, "127.0.0.1") == OK, "protocol fixture binds a separate real TCP listener"):
		return
	var session := connect_session(listener.get_local_port())
	var closed_reasons: Array[String] = []
	session.closed.connect(func(reason: String) -> void: closed_reasons.append(reason))
	if not expect(await until(func(): return listener.is_connection_available()), "production session connects to the protocol fixture"):
		session.abort()
		listener.stop()
		return
	var socket := listener.take_connection()
	socket.set_no_delay(true)
	var initial := PackedStringArray([
		'{"NewConnection":{"connection_id":500}}',
		'{"TurnModeInfo":{"turn_mode":"SequentialTurns"}}',
		'{"GameStateInfo":{"game_state":"Setup"}}',
		'{"GameNameInfo":{"game_name":"Local connection fixture"}}',
		'{"AxisModeInfo":{"axis_mode":"EveryUnit"}}',
		'{"FunctionModeInfo":{"function_mode":"NormalFunction"}}',
		'{"TimeModeInfo":{"time_mode":"Timer1m"}}'])
	for frame in initial:
		socket.put_data(GwNetFrame.encode(frame))
	if not expect(await until(func(): return session.is_joined()), "real framed fixture completes the production handshake"):
		session.abort()
		listener.stop()
		return
	if after_ending:
		socket.put_data(GwNetFrame.encode('{"GameStateInfo":{"game_state":"EndingGame"}}'))
		expect(await until(func(): return session.phase == "ended"), "explicit protocol fixture reaches the client's ending state without recording")
		socket.put_data(GwNetFrame.encode('{"ConnectionRemoved":{"connection_id":500,"reason":null}}'))
		await until(func(): return session.count_of("ConnectionRemoved") > 0)
		socket.disconnect_from_host()
		await create_timer(0.02).timeout
		session.poll(0.02)
		expect(session.phase == "ended" and closed_reasons.is_empty() and session.last_error.is_empty(), "normal post-Ending removal and socket close do not emit a disconnect")
	else:
		socket.put_data(GwNetFrame.encode('{"ConnectionRemoved":{"connection_id":501,"reason":"Other peer"}}'))
		await until(func(): return session.count_of("ConnectionRemoved") > 0)
		expect(session.is_joined() and closed_reasons.is_empty(), "known local identity ignores another cid in a real TCP frame")
		socket.put_data(GwNetFrame.encode('{"ConnectionRemoved":{"connection_id":500,"reason":"Local fixture removal"}}'))
		expect(await until(func(): return session.phase == "closed"), "own removal closes an already joined production session")
		expect(closed_reasons == ["Local fixture removal"] and session.last_error == "Local fixture removal"
			and session.server_disconnect_reason == "Local fixture removal", "joined removal preserves the exact reason and emits closed once")
	session.abort()
	sessions.erase(session)
	if socket.get_status() == StreamPeerTCP.STATUS_CONNECTED:
		socket.disconnect_from_host()
	listener.stop()

func _reentry_case(refuse_b: bool) -> void:
	var suffix := "refused B" if refuse_b else "accepted empty B"
	host = ClassDB.instantiate("GwHostServer") as RefCounted
	if not expect(bool(host.call("start", "127.0.0.1", 0)), "reentry A native listener for " + suffix):
		return
	var a_address := GwNet.split_host_port(String(host.call("address")))
	var a := connect_session(int(a_address.port))
	var a_frames: Array[String] = []
	a.link.frame_received.connect(func(frame: String) -> void: a_frames.append(frame))
	a.configure_profile({"name": "Actual session A", "skin": "yellow", "face": "regular_eyes", "hat": "soldier_helmet", "level": 0})
	if not expect(await until(func(): return a.is_joined() and a.my_player_id >= 0 and a.room.names.get(a.my_player_id, "") == "Actual session A"), "actual TCP A receives its own player/profile echo"):
		a.abort()
		sessions.erase(a)
		host.call("stop")
		host = null
		return
	var player_id := a.my_player_id
	a.add_bot(0)
	var roster_ready := await until(func(): return a.room.players.size() == 2 and a.room.bots.size() == 1)
	var geometry_ready := false
	if roster_ready:
		a.send_start_game()
		geometry_ready = await until(func(): return a.count_of("PosInfo") > 0 and a.room.game_state == "WaitingForFunctions")
	if not expect(geometry_ready, "actual TCP A starts a native game with real geometry"):
		a.abort()
		sessions.erase(a)
		host.call("stop")
		host = null
		return
	var soldier_id := int(a.room.turn.soldier_id)
	a.submit_function(player_id, "1000*x")
	a.fire(player_id)
	expect(await until(func(): return a.count_of("FunctionPoints") > 0 and a.count_of("FunctionActive") > 0),
		"actual TCP A produces function points and activation before leaving")
	var a_dump := a.net_events_dump()
	var a_bridge := a.net_events
	var a_history: Array = a_bridge.call("function_history")
	expect(not (a_dump.get("positions", []) as Array).is_empty()
		and (a_dump.get("points", {}) as Dictionary).has(soldier_id)
		and (a_dump.get("active_ticks", {}) as Dictionary).has(soldier_id)
		and not (a_bridge.call("function_history") as Array).is_empty(),
		"A really populated shared geometry/function/history managers")
	a.abort()
	sessions.erase(a)
	host.call("stop")
	host = ClassDB.instantiate("GwHostServer") as RefCounted
	if not expect(bool(host.call("start", "127.0.0.1", 0)), "reentry B is a different actual native listener"):
		host = null
		return
	var b_address := GwNet.split_host_port(String(host.call("address")))
	var b := VersionSession.new()
	b.major = "1.0" if refuse_b else "2.0"
	b.request_player = false
	b.start("127.0.0.1", int(b_address.port))
	b.recording = null
	var b_frames: Array[String] = []
	b.link.frame_received.connect(func(frame: String) -> void: b_frames.append(frame))
	sessions.append(b)
	expect(await until(func(): return b.phase == "failed" if refuse_b else b.is_joined()), "A to " + suffix + " traverses the actual production start/abort lifecycle")
	expect(b.room.players.is_empty() and b.room.entities.is_empty() and b.room.functions.is_empty()
		and b.my_player_id == -1, suffix + " has no old A entries in the GDS room")
	var b_dump := b.net_events_dump()
	var empty := true
	for key in ["names", "skins", "faces", "hats", "targets", "positions", "colors", "teams", "alive",
		"entity_effects", "effects", "active_ticks", "points"]:
		var table: Variant = b_dump.get(key)
		if table == null or table.size() != 0:
			empty = false
	expect(empty, suffix + " has no old A entries in actual shared native manager tables")
	expect((b.net_events.call("function_history") as Array).is_empty()
		and b.net_events.call("function_text", soldier_id) == null
		and b.net_events.call("history_name", player_id) == null,
		suffix + " has no old A history, function text or name via uncapped native getters")
	if not reentry_artifacts.is_empty():
		var stem := "refused-b" if refuse_b else "accepted-b"
		var snapshot := {"case": suffix, "a_player": player_id, "a_soldier": soldier_id,
			"a_native": a_dump, "a_history": a_history, "b_room": b.room.duplicate(true),
			"b_native": b_dump, "b_history": b.net_events.call("function_history"),
			"b_old_name": b.net_events.call("history_name", player_id),
			"b_old_function": b.net_events.call("function_text", soldier_id)}
		_write_reentry_trace(stem, a_frames, b_frames, snapshot)
	b.abort()
	sessions.erase(b)
	host.call("stop")
	host = null

func _write_reentry_trace(stem: String, a_frames: Array[String], b_frames: Array[String], snapshot: Dictionary) -> void:
	if not expect(DirAccess.make_dir_recursive_absolute(reentry_artifacts) == OK, "actual reentry evidence directory is writable"):
		return
	var suffixes := [".a.frames.jsonl", ".b.frames.jsonl", ".native-state.json"]
	var contents := ["\n".join(a_frames) + "\n", "\n".join(b_frames) + "\n", JSON.stringify(snapshot) + "\n"]
	for index in suffixes.size():
		var path := reentry_artifacts.path_join(stem + String(suffixes[index]))
		var file := FileAccess.open(path, FileAccess.WRITE)
		if not expect(file != null, "open actual reentry evidence " + path.get_file()):
			continue
		file.store_string(String(contents[index]))
		file.flush()
		expect(file.get_error() == OK, "write actual reentry evidence " + path.get_file())
		file.close()
	print("LIVE_REENTRY_TRACE ", reentry_artifacts.path_join(stem))
