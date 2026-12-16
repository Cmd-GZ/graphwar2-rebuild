extends SceneTree
## Use the mounted client. The independent timing and PCM traces live in
## fixtures/audio_control_truth.jsonl. Never inject a manual humm trajectory.

var main: Node
var failures := 0
var checks := 0


func _initialize() -> void:
	_run.call_deferred()


func check(value: bool, note: String) -> void:
	checks += 1
	if not value:
		failures += 1
		push_error(note)


func replay_text() -> String:
	var lines := PackedStringArray()
	var send := func(tick: int, event: Dictionary):
		lines.append(JSON.stringify({"tick": tick, "event": event}))
	send.call(1, {"GameStateInfo": {"game_state": "Connecting"}})
	send.call(2, {"GameStateInfo": {"game_state": "Setup"}})
	for id in range(210, 224):
		send.call(4, {"SoldierInfo": {"soldier_id": id, "player_id": 20}})
	send.call(5, {"TeamInfo": {"entity_id": 210, "team": "Team1"}})
	send.call(8, {"GameStateInfo": {"game_state": "WaitingForFunctions"}})
	send.call(15, {"FunctionInfo": {"owner_id": 210, "function": "x", "corrected_function": "0"}})
	send.call(16, {"FunctionActive": {"owner_id": 210, "active_tick": 100}})
	send.call(17, {"FunctionPoints": {"owner_id": 210, "start_x": -1.0, "start_y": 0.0, "end_x": 1.0}})
	for i in range(3):
		send.call(20, {"EffectInfo": {"effect_id": 400 + i, "pos_x": 2.0, "pos_y": -3.0,
			"effect_type": ["ExplosionEffect", "DeathEffect", "SparkEffect"][i],
			"start_tick": [101, 101, 150][i]}})
	send.call(160, {"EntityRemoved": {"entity_id": 213}})
	send.call(175, {"GameStateInfo": {"game_state": "EndingGame"}})
	return "\n".join(lines) + "\n"


func seek(tick: int, visible: bool, moving: bool) -> void:
	var result := int(main.call("live_replay_seek", tick))
	check(result == tick, "seek %d returned %d" % [tick, result])
	var snap: Dictionary = main.call("live_state_snapshot")
	check(int(snap.active_function_count) == int(visible), "curve visibility at %d" % tick)
	var generators := 0
	for child in main.get_children():
		if child is AudioStreamPlayer and child.stream is AudioStreamGenerator and not child.is_queued_for_deletion():
			generators += 1
			check(is_equal_approx(child.stream.mix_rate, 16000.0), "generator mix rate")
			check(is_equal_approx(child.stream.buffer_length, 0.1), "generator buffer length")
			check(child.playing, "generator is started at %d" % tick)
	check(generators == int(moving), "at %d got %d generators" % [tick, generators])


func check_plays(expected: Array) -> void:
	var log_entries: Array = main.call("audio_played_log")
	var actual: Array = []
	for row in log_entries:
		actual.append([row.path.get_file(), int(row.start_tick), int(row.played_tick), float(row.volume_db)])
	check(actual == expected, "actual plays %s, expected %s" % [actual, expected])


func _run() -> void:
	preload("res://tools/selftest_runner.gd").prepare_window(root)
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await process_frame
	await process_frame
	check(int(main.call("audio_loaded_count")) == 6, "the audio check needs the six local sound assets")
	main.call("audio_clear_played_log")
	var started := bool(main.call("live_start_replay_text", replay_text()))
	check(started, "start synthetic replay")
	if started:
		main.call("live_replay_set_paused", true)
		# Loading seeks straight to the first checkpoint at 100 + 10.
		# The popped soldier and two overdue effects compete in the same pump.
		check_plays([["pop.mp3", 0, 110, 0.0]])
		main.call("audio_clear_played_log")
		seek(6, false, false)
		var expected := [["pop.mp3", 0, 6, 0.0]]
		check_plays(expected)
		seek(100, false, false)
		check_plays(expected)
		seek(101, true, true)
		expected.append(["explosion.mp3", 101, 101, -15.0])
		check_plays(expected)
		seek(107, true, true)
		seek(108, true, false)
		seek(149, true, false)
		check_plays(expected)
		seek(150, true, false)
		expected.append(["spark.mp3", 150, 150, -15.0])
		check_plays(expected)
		seek(167, true, false)
		expected.append(["unpop.mp3", 0, 167, -5.0])
		check_plays(expected)
		seek(168, false, false)
		# A new client's callbacks must be reinstalled exactly once.
		main.call("audio_clear_played_log")
		seek(6, false, false)
		check_plays([["pop.mp3", 0, 6, 0.0]])
		seek(107, true, true)
		seek(108, true, false)
	main.call("live_disconnect")
	main.queue_free()
	await create_timer(0.65).timeout
	print("AUDIO_REPLAY %d passed, %d failed" % [checks - failures, failures])
	quit(1 if failures else 0)
