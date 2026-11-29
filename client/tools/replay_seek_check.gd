extends SceneTree
## godot --headless --path client --script res://tools/replay_seek_check.gd
## 受控 JSONL 验证接线与状态重建，不冒充官方完整回放。
## 检查点期望值独立来自 Windows 原版 GraphwarReplayPlayer::new 的指令：
## VA 0x18018eae0；ExecutingResults tick、ExplosionEffect.start_tick + 9、末事件 tick，排序去重。
## 真实控件命令见 recovered-src/play_screen.tscn:318–353；跳完暂停见
## fixtures/replay_clock_observations.tsv:351–358。完整注入时序不以本脚本声称 1:1。

const TRACE := """{"event":{"GameNameInfo":{"game_name":"Replay seek check"}},"tick":1}
{"event":{"GameStateInfo":{"game_state":"Setup"}},"tick":1}
{"event":{"AxisModeInfo":{"axis_mode":"EveryUnit"}},"tick":1}
{"event":{"FunctionModeInfo":{"function_mode":"NormalFunction"}},"tick":1}
{"event":{"TurnModeInfo":{"turn_mode":"SequentialTurns"}},"tick":1}
{"event":{"TimeModeInfo":{"time_mode":"Timer1m"}},"tick":1}
{"event":{"PlayerInfo":{"player_id":100,"connection_id":1}},"tick":1}
{"event":{"NameInfo":{"entity_id":100,"name":"Seek player"}},"tick":1}
{"event":{"SoldierInfo":{"soldier_id":101,"player_id":100}},"tick":1}
{"event":{"TargetInfo":{"target_id":201}},"tick":1}
{"event":{"TeamInfo":{"entity_id":101,"team":"Team1"}},"tick":2}
{"event":{"TeamInfo":{"entity_id":201,"team":"Team2"}},"tick":2}
{"event":{"PosInfo":{"entity_id":101,"pos_x":-10.0,"pos_y":0.0,"radius":0.5}},"tick":2}
{"event":{"PosInfo":{"entity_id":201,"pos_x":10.0,"pos_y":0.0,"radius":0.5}},"tick":2}
{"event":{"LifeInfo":{"entity_id":101,"alive":true}},"tick":2}
{"event":{"LifeInfo":{"entity_id":201,"alive":true}},"tick":2}
{"event":{"ClearObstacles":{}},"tick":2}
{"event":{"AddObstacle":{"pos_x":0.0,"pos_y":8.0,"radius":1.0}},"tick":2}
{"event":{"FunctionInfo":{"owner_id":101,"function":"x","corrected_function":null}},"tick":3}
{"event":{"FunctionPoints":{"owner_id":101,"start_x":-10.0,"start_y":0.0,"end_x":10.0}},"tick":4}
{"event":{"FunctionActive":{"owner_id":101,"active_tick":5}},"tick":5}
{"event":{"GameStateInfo":{"game_state":"ExecutingResults"}},"tick":10}
{"event":{"GameStateInfo":{"game_state":"ExecutingResults"}},"tick":10}
{"event":{"EffectInfo":{"effect_id":1,"pos_x":10.0,"pos_y":0.0,"effect_type":"ExplosionEffect","start_tick":20}},"tick":12}
{"event":{"PosInfo":{"entity_id":101,"pos_x":-8.0,"pos_y":1.0,"radius":0.5}},"tick":15}
{"event":{"LifeInfo":{"entity_id":201,"alive":false}},"tick":25}
{"event":{"GameStateInfo":{"game_state":"WaitingForFunctions"}},"tick":30}
{"event":{"FunctionInfo":{"owner_id":101,"function":"0","corrected_function":null}},"tick":31}
{"event":{"FunctionPoints":{"owner_id":101,"start_x":-8.0,"start_y":1.0,"end_x":10.0}},"tick":35}
{"event":{"FunctionActive":{"owner_id":101,"active_tick":36}},"tick":36}
{"event":{"GameStateInfo":{"game_state":"ExecutingResults"}},"tick":40}
{"event":{"ClearObstacles":{}},"tick":45}
{"event":{"EffectInfo":{"effect_id":2,"pos_x":0.0,"pos_y":0.0,"effect_type":"SparkEffect","start_tick":10}},"tick":50}
{"event":{"PosInfo":{"entity_id":101,"pos_x":-6.0,"pos_y":2.0,"radius":0.5}},"tick":55}
{"event":{"GameStateInfo":{"game_state":"EndingGame"}},"tick":60}
"""

var _checks := 0
var _failures: Array[String] = []
var _app: Node
var _play: Control
var _scene: Node
var _fixture_dir := ""

func _initialize() -> void:
	call_deferred("_run")

func _check(condition: bool, message: String) -> void:
	_checks += 1
	if not condition:
		_failures.append(message)
		printerr("FAIL replay_seek: %s" % message)

func _frames(count: int = 2) -> void:
	for i in count:
		await process_frame

func _button(command: String) -> Button:
	for node in GwButton.native_buttons(_play):
		if String(node.get("input_text")) == command:
			return node as Button
	return null

func _click(command: String) -> void:
	var button := _button(command)
	_check(button != null, "recovered button exists: %s" % command)
	if button == null:
		return
	var emissions := int(button.call("input_selected_emit_count"))
	button.emit_signal("pressed")
	_check(int(button.call("input_selected_emit_count")) == emissions + 1,
		"one native click dispatches one command: %s" % command)

func _at(tick: int, target_alive: bool, obstacles: int, position: Vector2, function_text: String) -> void:
	var replay: Dictionary = _play.call("replay_state")
	var plane: Dictionary = _play.call("plane_state")
	var soldiers: Array = _play.get("_soldiers")
	var input := _play.find_child("GraphwarFunctionInput", true, false)
	_check(int(replay.get("tick", -1)) == tick and not bool(replay.get("playing", true)),
		"checkpoint %d is reached exactly once and paused (actual %s)" % [tick, replay.get("tick", -1)])
	_check(int(plane.get("targets", -1)) == (1 if target_alive else 0),
		"checkpoint %d restores target life in the rendered model" % tick)
	_check(int(plane.get("obstacles", -1)) == obstacles,
		"checkpoint %d restores obstacle table" % tick)
	_check(soldiers.size() == 1 and (soldiers[0]["pos"] as Vector2).is_equal_approx(position),
		"checkpoint %d restores recorded soldier position %s" % [tick, position])
	_check(input != null and String(input.get("text")) == function_text,
		"checkpoint %d restores recorded function text %s" % [tick, function_text])

func _run() -> void:
	_app = root.get_node("App")
	_app.set("automation", true)
	_app.get("net").set_broker_address("127.0.0.1:0")
	_fixture_dir = ProjectSettings.globalize_path("user://replay_seek_check_%d" % OS.get_process_id())
	if DirAccess.make_dir_recursive_absolute(_fixture_dir) != OK:
		_check(false, "temporary fixture directory is writable")
		_finish()
		return
	var plain := _fixture_dir.path_join("plain")
	var compressed := _fixture_dir.path_join("gzip")
	for path in [plain, compressed]:
		var file := FileAccess.open(path, FileAccess.WRITE)
		if file == null:
			_check(false, "temporary replay is writable: %s" % path)
			_finish()
			return
		var bytes := TRACE.to_utf8_buffer()
		file.store_buffer(bytes.compress(FileAccess.COMPRESSION_GZIP) if path == compressed else bytes)
		file.close()

	_scene = (load("res://scenes/main.tscn") as PackedScene).instantiate()
	root.add_child(_scene)
	current_scene = _scene
	await _frames(3)
	_play = _app.get("screens").get("PlayScreen") as Control
	_check(_play != null and _play.has_method("replay_command"), "playback controller exposes command entry")
	if _play == null or not _play.has_method("replay_command"):
		await _cleanup()
		return
	var toasts: Array[String] = []
	var capture_toast := func(message: String) -> void: toasts.append(message)
	_app.connect("toast", capture_toast)
	for path in [plain, compressed]:
		_app.command("exit_play")
		_app.command("replay")
		var lobby: Control = _app.get("screens").get("ReplayLobby")
		lobby.call("_on_play", path)
		await _frames(3)
		_check(_app.get("current_screen") == "PlayScreen", "App enters actual playback: %s" % path.get_file())
		_check(Array(_play.call("replay_state")["checkpoints"]) == [10, 29, 40, 60],
			"native constructor rules: result ticks + explosion start_tick+9 + final tick, sorted and deduplicated")
		_at(10, true, 1, Vector2(-10.0, 0.0), "x")
		var before: String = _play.call("replay_canonical")
		_click(GwCommands.KEY_PREV)
		_check(String(_play.call("replay_canonical")) == before, "previous at first checkpoint preserves the exact state")
		_click(GwCommands.PLAY_PAUSE)
		_check(bool(_play.call("replay_state").get("playing", false)), "one play click starts playback once")
		_click(GwCommands.PLAY_PAUSE)
		_check(not bool(_play.call("replay_state").get("playing", true)), "one pause click stops playback once")
		_app.command(GwCommands.KEY_NEXT)
		_at(29, false, 1, Vector2(-8.0, 1.0), "x")
		_click(GwCommands.KEY_NEXT)
		_at(40, false, 1, Vector2(-8.0, 1.0), "0")
		_click(GwCommands.KEY_NEXT)
		_at(60, false, 0, Vector2(-6.0, 2.0), "0")
		before = _play.call("replay_canonical")
		_app.command(GwCommands.KEY_NEXT)
		_check(String(_play.call("replay_canonical")) == before, "next at final checkpoint preserves exact state")
		_click(GwCommands.KEY_PREV)
		_at(40, false, 1, Vector2(-8.0, 1.0), "0")
		_app.command(GwCommands.KEY_PREV)
		_at(29, false, 1, Vector2(-8.0, 1.0), "x")
		_click(GwCommands.KEY_PREV)
		_at(10, true, 1, Vector2(-10.0, 0.0), "x")
		_click(GwCommands.PLAY_PAUSE)
		_click(GwCommands.KEY_NEXT)
		_at(29, false, 1, Vector2(-8.0, 1.0), "x")
		var paused: Dictionary = _play.call("replay_state")
		_play.call("replay_advance_for_test", 5.0)
		_check(_play.call("replay_state").get("tick", -1) == paused.get("tick", -2),
			"seek during playback remains paused over subsequent time")
	_app.command("exit_play")
	var canonical_before: String = _play.call("replay_canonical")
	for command in [GwCommands.KEY_PREV, GwCommands.KEY_NEXT, GwCommands.PLAY_PAUSE]:
		_app.command(command)
	_check(_app.get("current_screen") == "MainMenu" and String(_play.call("replay_canonical")) == canonical_before,
		"replay commands outside playback do not revive or mutate a replay")
	_check(toasts.is_empty(), "replay controls no longer show unimplemented jump notices: %s" % str(toasts))
	_app.disconnect("toast", capture_toast)
	await _cleanup()

func _cleanup() -> void:
	if _app != null:
		_app.get("net").leave()
		_app.get("net").stop_broker()
		_app.get("net").lan_stop()
	if _scene != null:
		_scene.queue_free()
		current_scene = null
	await _frames(3)
	_finish()

func _finish() -> void:
	for filename in ["plain", "gzip"]:
		var path := _fixture_dir.path_join(filename)
		if FileAccess.file_exists(path):
			DirAccess.remove_absolute(path)
	if not _fixture_dir.is_empty():
		DirAccess.remove_absolute(_fixture_dir)
	print("REPLAY_SEEK_CHECK %d passed, %d failed" % [_checks - _failures.size(), _failures.size()])
	quit(0 if _failures.is_empty() else 1)
