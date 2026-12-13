extends SceneTree
## Run via tools/live_replay_check.py with a new disposable Godot user directory.

const REPLAYS := "user://replays/"

func _initialize():
	run.call_deferred()

func wait_for(scene: Node, state: String) -> bool:
	var deadline := Time.get_ticks_msec() + 20000
	while Time.get_ticks_msec() < deadline:
		await process_frame
		var snapshot: Dictionary = scene.live_state_snapshot()
		if snapshot.get("game_state") == state and (state != "WaitingForFunctions" or snapshot.get("can_fire", false)):
			return true
	return false

func names() -> PackedStringArray:
	if not DirAccess.dir_exists_absolute(REPLAYS):
		return PackedStringArray()
	return DirAccess.get_files_at(REPLAYS)

func check(scene: Node) -> bool:
	scene.replay_update()
	if not scene.replay_control_mounted() or scene.replay_pending_count() != 0:
		return false
	if DirAccess.dir_exists_absolute(REPLAYS) or scene.replay_entry_count() != 0:
		return false
	if not scene.live_start_campaign(7) or not await wait_for(scene, "WaitingForFunctions"):
		return false
	if not names().is_empty():
		return false
	# Level 7 has a one-turn limit. A win or a loss ends the game.
	if not scene.live_fire_expression("20*x") or not await wait_for(scene, "EndingGame"):
		return false
	var files := names()
	if files.size() != 1:
		return false
	var path := REPLAYS + files[0]
	print("AUTO ", files[0])
	scene.live_disconnect()
	if not scene.live_start_replay_path(path):
		return false
	# Replay has no recorder, so exiting it must leave the file untouched.
	await process_frame
	scene.dispatch_button_command("exit_play")
	await process_frame
	if scene.live_client_active() or names() != files:
		return false
	# Real filenames use whole seconds. Keep the two saves distinct.
	while int(Time.get_unix_time_from_system()) <= files[0].to_int():
		await process_frame
	if not scene.live_start_campaign(0) or not await wait_for(scene, "WaitingForFunctions"):
		return false
	scene.dispatch_button_command("exit_play")
	await process_frame
	var latest := names()
	if scene.live_client_active() or latest.size() != 2 or not latest.has(files[0]):
		return false
	for file in latest:
		if file != files[0]:
			print("EXIT ", file)
			if not scene.live_start_replay_path(REPLAYS + file):
				return false
			scene.live_disconnect()
	return true

func run():
	var home := OS.get_environment("GW2_TEMP_REPLAY_HOME")
	var dir := ProjectSettings.globalize_path(REPLAYS)
	if home.is_empty() or not dir.begins_with(home + "/") or not names().is_empty():
		push_error("Requires a fresh isolated user directory")
		quit(2)
		return
	print("REPLAYS ", dir)
	var scene = load("res://scenes/main.tscn").instantiate()
	root.add_child(scene)
	await process_frame
	var ok: bool = await check(scene)
	if not ok:
		print("FAILED ", scene.live_game_state(), " ", names())
	scene.audio_stop_all()
	await create_timer(0.2).timeout
	scene.live_disconnect()
	scene.lan_stop()
	scene.stop_broker()
	scene.queue_free()
	await process_frame
	await process_frame
	if ok:
		print("REPLAY_ROUNDTRIP_READY")
	quit(0 if ok else 1)
