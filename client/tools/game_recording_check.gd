extends SceneTree
## Offline recording acceptance: genuine captured official completed frames ->
## production GwNetSession -> native recorder -> actual gzip file -> both readers.
## This re-ingests observations; it does not claim to recover the original per-
## event receive clock. TickReply writes only the installed handler counter outside
## states 4/5; the recorder must retain that counter, including repeated values.
## godot --headless --path client --script res://tools/game_recording_check.gd -- NORMAL_JSONL ODE_JSONL

const CONTROLLER = preload("res://src/net/game_recording.gd")
const REPLAY_FILE = preload("res://src/play/replay_file.gd")
var failures := 0
var checks := 0

func _initialize() -> void:
	call_deferred("_run")

func expect(ok: bool, description: String) -> void:
	checks += 1
	if not ok:
		failures += 1
	print("%s %s" % ["PASS" if ok else "FAIL", description])

func _run() -> void:
	for native_name in ["GwGameRecording", "GwNetEvents", "KernelProcessHost", "GwReplayDriver"]:
		if not ClassDB.class_exists(native_name):
			expect(false, "required source-built native class: " + native_name)
			quit(1)
			return
	var args := OS.get_cmdline_user_args()
	var fixture_root := ProjectSettings.globalize_path("res://").path_join("../fixtures")
	var paths := [fixture_root.path_join("windows_official_flow.jsonl"),
		fixture_root.path_join("windows_official_ode_flow.jsonl")]
	if args.size() >= 2:
		paths = [String(args[0]), String(args[1])]
	for index in paths.size():
		if index > 0:
			# Original filenames have one-second precision; avoid overwriting the
			# first acceptance artifact while retaining the original filename rule.
			await create_timer(1.1).timeout
		_run_fixture(String(paths[index]), index == 1)
	print("GAME_RECORDING_CHECK %d checks, %d failures" % [checks, failures])
	quit(0 if failures == 0 else 1)

func _run_fixture(path: String, ode: bool) -> void:
	if not FileAccess.file_exists(path):
		expect(false, "official captured fixture exists: " + path)
		return
	var clock = ClassDB.instantiate("KernelProcessHost")
	clock.call("reset")
	var session := GwNetSession.new()
	# No live connection in this offline driver. start() normally constructs the
	# same controller before the first poll. All ingestion still uses _on_frame.
	session.recording = CONTROLLER.new()
	var recorder: RefCounted = session.recording
	var expected: Array[String] = []
	var finished := false
	var saved_before_ended := [false]
	session.ended.connect(func(_reason: String) -> void:
		saved_before_ended[0] = FileAccess.file_exists(String(recorder.get("last_saved_path"))))
	var observed_tick := 0
	var observed_state := ""
	var counter_mismatches := 0
	for raw in FileAccess.get_file_as_string(path).split("\n"):
		var frame := String(raw).strip_edges()
		if frame.is_empty():
			continue
		var message: Dictionary = JSON.parse_string(frame)
		if message.has("GameStateInfo"):
			observed_state = String(message.GameStateInfo.game_state)
		# Original static handler evidence: windows_execution_timing_truth.json,
		# wire_tick_reply_appendix. States 4/5 ignore replies; all other states
		# write only the counter, without advancing the clock or pumping events.
		if message.has("TickReply") and observed_state not in ["SynchronizingResults", "ExecutingResults"]:
			observed_tick = int(message.TickReply.current_tick)
		var before := int(recorder.call("count"))
		session.call("_on_frame", frame)
		var counter := int(clock.call("tick_handler_tick"))
		if counter != observed_tick:
			counter_mismatches += 1
		var after := int(recorder.call("count"))
		if after == before + 1:
			expected.append('{"event":' + frame + ',"tick":' + str(counter) + '}')
		elif after == 0:
			expected.clear()
		if message.get("GameStateInfo", {}).get("game_state", "") == "EndingGame":
			finished = true
			break
	expect(counter_mismatches == 0, "every frame preserves the installed TickReply counter observations")
	expect(finished, "official captured session actually reaches EndingGame")
	expect(int(recorder.get("save_count")) == 1, "EndingGame persists exactly one file")
	expect(saved_before_ended[0], "EndingGame signal sees the already persisted replay")
	expect(String(recorder.get("last_error")).is_empty(), "recording IO reports success")
	var saved_path := String(recorder.get("last_saved_path"))
	if saved_path.is_empty() or not FileAccess.file_exists(saved_path):
		expect(false, "real replay exists on the filesystem")
		return
	expect(saved_path.get_base_dir() == "user://replays", "saved into ReplayLobby scan directory")
	expect(saved_path.get_file().is_valid_int() and saved_path.get_extension().is_empty(),
		"original unix-seconds filename has no suffix")
	var bytes := FileAccess.get_file_as_bytes(saved_path)
	expect(bytes.size() >= 18 and bytes[0] == 0x1f and bytes[1] == 0x8b and bytes[2] == 8,
		"persisted bytes are real gzip with DEFLATE magic")
	var text := REPLAY_FILE._gunzip(bytes).get_string_from_utf8()
	expect(text == "\n".join(expected) + "\n", "gzip JSONL preserves actual frame text and native observation ticks")
	var invalid_rows := 0
	for line in text.strip_edges().split("\n"):
		var row = JSON.parse_string(line)
		if not (row is Dictionary and row.has("event") and row.has("tick")):
			invalid_rows += 1
	expect(invalid_rows == 0, "all persisted JSONL rows are parseable")
	var replay = REPLAY_FILE.load_path(saved_path)
	expect(replay.ok() and replay.gzipped and replay.skipped_lines == 0, "existing GDS replay parser loads actual saved file")
	var listed := false
	for entry in REPLAY_FILE.list_dir("user://replays"):
		if String(entry.path) == saved_path:
			listed = true
	expect(listed, "ReplayLobby directory scanner discovers the recording")
	var driver = ClassDB.instantiate("GwReplayDriver")
	expect(bool(driver.call("load", ProjectSettings.globalize_path(saved_path))), "native ReplayDriver loads actual saved gzip")
	expect(int(driver.call("event_count")) == expected.size(), "native replay retains all recorded events")
	driver.call("seek", int(driver.call("last_tick")) + 1)
	var snapshot: Dictionary = driver.call("snapshot")
	expect(String(snapshot.get("game_state", "")) == "EndingGame", "native playback reaches recorded ending")
	expect(String(snapshot.get("function_mode", "")) == ("DiffEqFunction" if ode else "NormalFunction"),
		"saved playback retains official normal/ODE mode")
	session.call("_on_frame", '{"GameStateInfo":{"game_state":"EndingGame"}}')
	expect(int(recorder.get("save_count")) == 1 and FileAccess.get_file_as_bytes(saved_path) == bytes,
		"duplicate EndingGame does not rewrite the replay")
	session.call("_on_frame", '{"GameStateInfo":{"game_state":"Setup"}}')
	expect(int(recorder.call("count")) == 0 and int(recorder.call("state")) == 1,
		"original Setup-after-Ending transition clears the appended Setup too")
	print("CAPTURE_REINGEST_REPLAY ", ProjectSettings.globalize_path(saved_path))
	# A captured-frame acceptance artifact is not a user's historical replay.
	# Remove it after verifying actual persistence and playback.
	var remove_error := DirAccess.remove_absolute(saved_path)
	expect(remove_error == OK and not FileAccess.file_exists(saved_path), "offline acceptance replay removed after verification")
	session.call("abort")
