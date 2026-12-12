extends SceneTree
## Regression for unloading the extension while a bot is scoring candidates.
## The caller must also check the process exit code after the last marker.

func _initialize():
	run.call_deferred()

func is_bot_turn(state: Dictionary) -> bool:
	if state.get("game_state") != "WaitingForFunctions" or state.get("turn_mode") != 1:
		return false
	for entity in state.entities:
		if not state.turn_soldiers.has(entity.id):
			continue
		for player in state.players:
			if player.player_id == entity.owner_id and player.is_bot:
				return true
	return false

func start_bot(scene: Node) -> bool:
	if scene.live_create_host() <= 0:
		return false
	var deadline := Time.get_ticks_msec() + 15000
	var added := false
	var switched := false
	var started := false
	while Time.get_ticks_msec() < deadline:
		await process_frame
		var state: Dictionary = scene.live_state_snapshot()
		if not added and state.get("players", []).size() == 1:
			added = scene.live_send_add_bot(251)
		elif added and not switched and state.get("players", []).size() == 2:
			# Start both players at once, without waiting for a human shot.
			var setup := scene.find_child("GameSetup", true, false)
			setup.find_child("TurnModeButton", true, false).emit_signal("pressed")
			switched = true
		elif switched and not started and state.get("turn_mode") == 1:
			# Let the audio mixer release the setup pop effects before starting
			# the search. Do not add a delay between disconnect and shutdown.
			scene.audio_stop_all()
			await create_timer(0.15).timeout
			started = scene.live_send_start_game()
		elif started and is_bot_turn(state):
			print("BOT_TURN ", state.turn_count)
			return true
	return false

func run():
	var scene = load("res://scenes/main.tscn").instantiate()
	root.add_child(scene)
	await process_frame
	var entered: bool = await start_bot(scene)
	await process_frame
	scene.live_disconnect()
	scene.lan_stop()
	scene.stop_broker()
	scene.queue_free()
	await process_frame
	await process_frame
	if entered:
		print("BOT_SHUTDOWN_READY")
	quit(0 if entered else 1)
