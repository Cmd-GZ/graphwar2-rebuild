extends SceneTree
## Wave 4 Slice 3A 联机握手探针（验证原生 Rust `GraphwarRootNode` + `LiveGameClient` TCP 握手）：
##   - 仅收到 `NewConnection` 时停留在 `Connecting`（绝不提前切到 `PlayScreen`）；
##   - 分段送入状态、房名和模式。分别核对已处理的帧数，防止把收到 Setup 当成整组同步完成。

const STATE_SYNC := [
	'{"NewConnection":{"connection_id":228}}',
	'{"TurnModeInfo":{"turn_mode":"SimultaneousTurns"}}',
	'{"GameStateInfo":{"game_state":"Setup"}}',
	'{"GameNameInfo":{"game_name":"Graphwar Game"}}',
	'{"AxisModeInfo":{"axis_mode":"EveryFive"}}',
	'{"FunctionModeInfo":{"function_mode":"DiffEqFunction"}}',
	'{"TimeModeInfo":{"time_mode":"Timer5m"}}',
]

func _encode_frame(payload: String) -> PackedByteArray:
	var utf8 := payload.to_utf8_buffer()
	var out := PackedByteArray()
	out.resize(2 + utf8.size())
	out[0] = (utf8.size() >> 8) & 0xFF
	out[1] = utf8.size() & 0xFF
	for i in utf8.size():
		out[2 + i] = utf8[i]
	return out

func _wait_for_sync(root: Node, count: int) -> Dictionary:
	var snap: Dictionary
	var deadline := Time.get_ticks_msec() + 1500
	while Time.get_ticks_msec() < deadline:
		root.call("live_pump_once")
		snap = root.call("live_state_snapshot")
		if int(snap.get("state_sync_count", 0)) >= count:
			return snap
		OS.delay_msec(5)
	printerr("FAIL sync timeout at %d/%d" % [int(snap.get("state_sync_count", 0)), count])
	return snap


func _initialize() -> void:
	var srv := TCPServer.new()
	var err := srv.listen(0, "127.0.0.1")
	if err != OK:
		printerr("FAIL TCPServer listen err=%d" % err)
		quit(1)
		return
	var port := srv.get_local_port()
	var root: Node = ClassDB.instantiate("GraphwarRootNode")
	get_root().add_child(root)
	var ok_conn := bool(root.call("live_connect_remote", "127.0.0.1:%d" % port, false))
	var peer: StreamPeerTCP = null
	for _i in 60:
		root.call("live_pump_once")
		if peer == null and srv.is_connection_available():
			peer = srv.take_connection()
		if peer != null:
			peer.poll()
			if peer.get_available_bytes() > 0:
				break
		OS.delay_msec(10)
	if not ok_conn or peer == null:
		printerr("FAIL handshake accept ok_conn=%s peer=%s" % [str(ok_conn), str(peer)])
		srv.stop()
		root.queue_free()
		quit(1)
		return

	# 明确制造三次独立的接收，与 Nagle、调度或帧率无关。
	var passed := peer.put_data(_encode_frame(STATE_SYNC[0])) == OK
	var first := _wait_for_sync(root, 1)
	var st_a := String(first.get("game_state", ""))
	print("@@PROBE A after1 state=%s" % st_a)
	passed = passed and st_a == "Connecting" and int(first.get("connection_id", -1)) == 228
	passed = passed and int(first.get("state_sync_count", 0)) == 1
	for i in range(1, 3):
		passed = peer.put_data(_encode_frame(STATE_SYNC[i])) == OK and passed
	var middle := _wait_for_sync(root, 3)
	passed = passed and int(middle.get("state_sync_count", 0)) == 3
	passed = passed and String(middle.get("game_state", "")) == "Setup"
	passed = passed and int(middle.get("turn_mode", -1)) == 1
	for i in range(3, STATE_SYNC.size()):
		passed = peer.put_data(_encode_frame(STATE_SYNC[i])) == OK and passed
	var snap := _wait_for_sync(root, STATE_SYNC.size())
	var st_b := String(snap.get("game_state", ""))
	print("@@PROBE B after_all state=%s room=%s axis=%d func=%d turn=%d time=%d" % [
		st_b, String(snap.get("room_name", "")),
		int(snap.get("axis_mode", -1)), int(snap.get("function_mode", -1)),
		int(snap.get("turn_mode", -1)), int(snap.get("time_mode", -1)),
	])
	passed = passed and int(snap.get("state_sync_count", 0)) == STATE_SYNC.size()
	passed = passed and st_b == "Setup" and String(snap.get("room_name", "")) == "Graphwar Game"
	passed = passed and int(snap.get("axis_mode", -1)) == 2 and int(snap.get("function_mode", -1)) == 1
	passed = passed and int(snap.get("turn_mode", -1)) == 1 and int(snap.get("time_mode", -1)) == 4
	root.call("live_disconnect")
	peer.disconnect_from_host()
	srv.stop()
	root.queue_free()
	quit(0 if passed else 1)
