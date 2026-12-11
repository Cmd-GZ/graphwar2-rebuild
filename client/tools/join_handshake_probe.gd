extends SceneTree
## Wave 4 Slice 3A 联机握手探针（验证原生 Rust `GraphwarRootNode` + `LiveGameClient` TCP 握手）：
##   - 仅收到 `NewConnection` 时停留在 `Connecting`（绝不提前切到 `PlayScreen`）；
##   - 收到完整状态同步与 `GameStateInfo(Setup/WaitingForFunctions)` 后才完成握手迁移。

const STATE_SYNC := [
	'{"NewConnection":{"connection_id":228}}',
	'{"TurnModeInfo":{"turn_mode":"SequentialTurns"}}',
	'{"GameStateInfo":{"game_state":"Setup"}}',
	'{"GameNameInfo":{"game_name":"Graphwar Game"}}',
	'{"AxisModeInfo":{"axis_mode":"EveryUnit"}}',
	'{"FunctionModeInfo":{"function_mode":"NormalFunction"}}',
	'{"TimeModeInfo":{"time_mode":"Timer1m"}}',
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

	# 仅发 NewConnection：仍停留在 Connecting，不提前进对局
	peer.put_data(_encode_frame(STATE_SYNC[0]))
	for _i in 10:
		root.call("live_pump_once")
		OS.delay_msec(5)
	var st_a := String(root.call("live_game_state"))
	print("@@PROBE A after1 state=%s" % st_a)

	# 补齐剩余 6 条状态同步：迁到 Setup 且房名/四格模式齐全
	for i in range(1, STATE_SYNC.size()):
		peer.put_data(_encode_frame(STATE_SYNC[i]))
	for _i in 20:
		root.call("live_pump_once")
		if String(root.call("live_game_state")) == "Setup":
			break
		OS.delay_msec(5)
	var snap: Dictionary = root.call("live_state_snapshot")
	var st_b := String(snap.get("game_state", ""))
	print("@@PROBE B after_all state=%s room=%s axis=%d func=%d turn=%d time=%d" % [
		st_b, String(snap.get("room_name", "")),
		int(snap.get("axis_mode", -1)), int(snap.get("function_mode", -1)),
		int(snap.get("turn_mode", -1)), int(snap.get("time_mode", -1)),
	])
	var passed := st_a == "Connecting" and st_b == "Setup" and String(snap.get("room_name", "")) == "Graphwar Game"
	root.call("live_disconnect")
	peer.disconnect_from_host()
	srv.stop()
	root.queue_free()
	quit(0 if passed else 1)
