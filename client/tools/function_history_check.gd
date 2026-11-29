extends SceneTree
## Focused UI regression against the recovered Windows consumer contract.
## These are explicit unit-test inputs, not recorded historic or campaign events.
## No recorder or filesystem output is created by this driver.

var checks := 0
var failures := 0
var session: GwNetSession
var play: Control
var label: RichTextLabel
var bridge: RefCounted
var app_node: Node

func _initialize() -> void:
	call_deferred("_run")

func expect(ok: bool, description: String) -> void:
	checks += 1
	if not ok:
		failures += 1
	print("%s %s" % ["PASS" if ok else "FAIL", description])

func feed(kind: String, payload: Dictionary) -> void:
	session.call("_on_frame", JSON.stringify({kind: payload}))

func displayed() -> String:
	return label.get_parsed_text()

func _run() -> void:
	bridge = ClassDB.instantiate("GwNetEvents") as RefCounted if ClassDB.class_exists("GwNetEvents") else null
	if bridge == null or not bridge.has_method("function_history"):
		expect(false, "source-built native function-history bridge is available")
		quit(1)
		return
	root.add_child(load("res://scenes/main.tscn").instantiate())
	await process_frame
	app_node = root.get_node("App")
	play = app_node.screens["PlayScreen"]
	session = GwNetSession.new()
	app_node.net.session = session
	play.call("prepare_online_session", session)
	app_node.online = true
	feed("NewConnection", {"connection_id": 8})
	feed("PlayerInfo", {"player_id": 9001, "connection_id": 8})
	feed("PlayerInfo", {"player_id": 9002, "connection_id": 8})
	feed("SoldierInfo", {"soldier_id": 9101, "player_id": 9001})
	feed("SoldierInfo", {"soldier_id": 9102, "player_id": 9002})
	feed("NameInfo", {"entity_id": 9001, "name": "History owner"})
	feed("NameInfo", {"entity_id": 9101, "name": "Wrong soldier name"})
	feed("ColorInfo", {"entity_id": 9001, "color": {"r": 12, "g": 34, "b": 56}})
	feed("ColorInfo", {"entity_id": 9101, "color": {"r": 255, "g": 0, "b": 0}})
	feed("FunctionModeInfo", {"function_mode": "NormalFunction"})
	feed("TurnModeInfo", {"turn_mode": "SequentialTurns"})
	feed("GameStateInfo", {"game_state": "WaitingForFunctions"})
	feed("TurnInfo", {"player_id": 9001, "soldier_id": 9101})
	# A nullable correction is not history; an actual Some("") is a real row.
	feed("FunctionInfo", {"owner_id": 9101, "function": "x", "corrected_function": null})
	expect((bridge.call("function_history") as Array).is_empty(), "null corrected_function does not append history")
	for index in 40:
		feed("FunctionInfo", {"owner_id": 9101, "function": "x", "corrected_function": "x+%d" % index})
	feed("FunctionInfo", {"owner_id": 9101, "function": "x", "corrected_function": "x+39"})
	feed("FunctionInfo", {"owner_id": 9101, "function": "x", "corrected_function": ""})
	feed("FunctionInfo", {"owner_id": 9102, "function": "x", "corrected_function": "missing-name-row"})
	feed("FunctionInfo", {"owner_id": 9999, "function": "x", "corrected_function": "unknown-soldier-row"})
	feed("FunctionInfo", {"owner_id": 9101, "function": "x", "corrected_function": "sin(x)+2*x"})
	app_node.call("_sync_state_from_net")
	app_node.call("_begin_match")
	label = play.get("_view_functions_label") as RichTextLabel
	label.size.x = 500.0
	var right_keys: Control = play.get("_right_grid")
	var y_key := right_keys.get_node("YButton") as Button
	expect(y_key.disabled, "Normal mode disables the actual Y button")
	expect(int(play.get("_view_mode")) == 0 and displayed().is_empty(), "Windows recent mode is default zero and clears the label")
	play.call("toggle_view_functions")
	var text := displayed()
	var lines := text.split("\n", false)
	expect(int(play.get("_view_mode")) == 1 and lines.size() == 44, "all mode retains current row plus every named history row without a cap")
	expect(String(lines[0]) == "History owner: f(x) = x", "state 2 prepends the actual current-turn function")
	expect(String(lines[1]) == "History owner: f(x) = sin\u200b(\u200bx\u200b)\u200b\u200b+\u200b2\u200b*\u200bx", "formatter surrounds only expression operators with U+200B")
	expect(String(lines[2]) == "History owner: f(x) = ", "Some empty corrected text remains a visible history row")
	expect(text.count("x\u200b+\u200b39") == 2, "duplicate history entries are retained")
	expect(String(lines[lines.size() - 1]) == "History owner: f(x) = x\u200b+\u200b0", "all history is displayed in reverse insertion order")
	expect(not text.contains("Wrong soldier name") and not text.contains("missing-name-row")
		and not text.contains("unknown-soldier-row"), "names resolve by actual player id; missing names and unknown owners are skipped")
	var color: Color = bridge.call("history_color", 9001)
	expect(color.is_equal_approx(Color8(12, 34, 56)), "uncapped per-player color lookup uses live manager metadata")
	var missing: Color = bridge.call("history_color", 9002)
	expect(missing.is_equal_approx(Color8(50, 50, 50)), "missing color uses the original RGB 50 fallback")
	feed("NameInfo", {"entity_id": 9001, "name": "Renamed owner"})
	expect(displayed().contains("Renamed owner:") and not displayed().contains("History owner:"), "existing history resolves names again after actual NameInfo")
	feed("GameStateInfo", {"game_state": "ExecutingResults"})
	expect(displayed().split("\n", false).size() == 43, "outside state 2 the panel shows history without the current-turn prefix row")
	feed("FunctionModeInfo", {"function_mode": "DiffEqFunction"})
	app_node.call("_sync_state_from_net")
	play.call("_refresh_mode_indicators")
	play.call("_refresh_function_list")
	expect(displayed().contains("dy/dx = ") and not displayed().contains("f(x) = "), "ODE mode uses the recovered dy/dx prefix")
	play.call("_set_replay_input_enabled", false)
	expect(y_key.disabled, "replay input gate keeps Y disabled even in ODE mode")
	play.call("_set_replay_input_enabled", true)
	expect(not y_key.disabled, "restoring input recomputes Y from the actual ODE mode")
	play.call("toggle_view_functions")
	expect(int(play.get("_view_mode")) == 0 and displayed().is_empty(), "second toggle returns to recent and clears text")
	play.call("toggle_view_functions")
	expect(int(play.get("_view_mode")) == 1, "third toggle returns to all instead of inventing a third state")
	app_node.command("exit_play")
	print("FUNCTION_HISTORY_CHECK %d checks, %d failures" % [checks, failures])
	quit(0 if failures == 0 else 1)
