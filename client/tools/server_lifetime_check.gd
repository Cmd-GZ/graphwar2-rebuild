extends SceneTree
## Drive the same server slot via the lobby and the campaign. With a nonzero
## --server-port, first hold the port open to test a failed start and retry.

const HOST_ROOM := preload("res://tools/host_room.gd")

var main: Node
var checks := 0
var failures := 0


func _initialize() -> void:
	run.call_deferred()


func check(ok: bool, label: String) -> bool:
	checks += 1
	if not ok:
		failures += 1
		push_error(label)
	return ok


func press(screen: String, name: String, command := "") -> void:
	var page := main.find_child(screen, true, false)
	var button: BaseButton
	if page:
		for node in page.find_children(name, "GraphwarButton", true, false):
			if command.is_empty() or str(node.get("input_text")) == command:
				button = node as BaseButton
				break
	if check(button != null and button.is_visible_in_tree() and not button.disabled, screen + "/" + name):
		button.emit_signal("pressed")
	await process_frame
	await process_frame


func active(requested: int, state: String) -> int:
	var snapshot: Dictionary = main.call("live_state_snapshot")
	var port: int = main.call("live_server_port")
	check(main.call("live_server_active") and main.call("live_client_active"), "both slots active")
	check(port > 0 and (not requested or port == requested), "listening port")
	check(snapshot.get("server_port") == port and snapshot.get("game_state") == state, "snapshot " + state)
	check(snapshot.get("frames_received", 0) > 0, "received handshake")
	return port


func idle(port: int) -> void:
	check(not main.call("live_server_active") and not main.call("live_client_active"), "slots released")
	check(main.call("live_server_port") == 0, "port cache released")
	var probe := TCPServer.new()
	check(port > 0 and probe.listen(port, "::") == OK, "listener released")
	probe.stop()


func exercise(requested: int) -> void:
	await press("MainMenu", "LocalButton")
	if requested:
		var busy := TCPServer.new()
		if not check(busy.listen(requested, "::") == OK, "reserve port before create"):
			return
		await press("LanLobby", "CreateButton")
		check(main.call("live_server_active"), "failed start keeps server slot for replacement")
		check(not main.call("live_client_active"), "failed start skips client")
		check(main.call("live_server_port") == 0, "no false port after conflict")
		busy.stop()
	await press("LanLobby", "CreateButton")
	if not check(await HOST_ROOM.wait_for_roster(main, 1), "host roster after handshake"):
		return
	var host := active(requested, "Setup")
	check(main.call("lan_has_local_room"), "LAN room registered")
	await press("GameSetup", "LongPressButton")
	idle(host)
	check(main.call("lan_listening") and main.call("lan_has_local_room"), "lobby retains the advertisement")
	await press("LanLobby", "LongPressButton")
	check(not main.call("lan_listening") and not main.call("lan_has_local_room"), "leaving the lobby drops LAN")
	await press("MainMenu", "PlayButton")
	await press("Campaign", "level_0")
	await press("JoinLevelPopUp", "GraphwarButton", "start_level")
	# setup_level returns after enqueueing the level. Observe the server reply
	# on the ordinary processing path, including the frame spent in Setup.
	var deadline := Time.get_ticks_msec() + 3000
	while Time.get_ticks_msec() < deadline:
		if main.call("live_state_snapshot").get("game_state") == "WaitingForFunctions":
			break
		await process_frame
	var campaign := active(requested, "WaitingForFunctions")
	main.call("live_disconnect")
	idle(campaign)


func run() -> void:
	OS.set_environment("GW2_BROKER_ADDR", "off")
	var args := OS.get_cmdline_user_args()
	var port := 0
	for i in args.size():
		var key := args[i].replace("_", "-")
		if key.begins_with("--server-port="):
			port = args[i].get_slice("=", 1).to_int()
		elif key == "--server-port" and i + 1 < args.size():
			port = args[i + 1].to_int()
	# Linux 0x3a4723..0x3a47f9 constructs the version immediately before set_text.
	var version_key := "application/config/version"
	var configured: Variant = ProjectSettings.get_setting(version_key)
	ProjectSettings.set_setting(version_key, "test-override")
	preload("res://tools/selftest_runner.gd").prepare_window(root)
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await process_frame
	await process_frame
	ProjectSettings.set_setting(version_key, configured)
	var label := main.find_child("VersionLabel", true, false) as Label
	check(label != null and label.text == "2.0.60", "compiled version despite project override")
	await exercise(port)
	main.call("live_disconnect")
	main.call("lan_stop")
	main.queue_free()
	await create_timer(0.2).timeout
	print("SERVER_LIFETIME %d passed, %d failed, port %d" % [checks - failures, failures, port])
	quit(1 if failures else 0)
