extends SceneTree
## Packet-fed UI regression; no socket or official-connectivity claim.
## godot --headless --path client --script res://tools/setup_check.gd

class Probe:
	extends GwNetSession
	var sent: Array[String] = []

	func _send_text(text: String) -> bool:
		sent.append(text)
		return true

var app_node: Node
var session: Probe
var checks := 0
var failures := 0

func _initialize() -> void:
	call_deferred("_run")

func expect(condition: bool, description: String) -> void:
	checks += 1
	if not condition:
		failures += 1
	print("%s %s" % ["PASS" if condition else "FAIL", description])

func feed(kind: String, body: Dictionary) -> void:
	session._on_frame(GwNetFrame.message(kind, JSON.stringify(body)))

func settle() -> void:
	await process_frame
	await process_frame

func _run() -> void:
	var scene: PackedScene = load("res://scenes/main.tscn")
	var main_node := scene.instantiate()
	root.add_child(main_node)
	await process_frame
	app_node = root.get_node("App")
	var net: GwNet = app_node.net
	net.stop_broker()
	net.lan_stop()
	# Use the production signal chain with a packet-fed transport.
	session = Probe.new()
	session.request_player = false
	session.configure_profile({"name": "Ant", "skin": "yellow", "face": "regular_eyes", "hat": "soldier_helmet"})
	session.net_events.call("begin_session", false)
	session.phase = "handshaking"
	net.session = session
	app_node.screens["PlayScreen"].call("prepare_online_session", session)
	session.room_changed.connect(net._on_room_changed)
	session.joined.connect(net._on_session_joined)
	session.game_started.connect(net._on_session_game_started)
	session.failed.connect(net._on_session_failed)
	session.closed.connect(net._on_session_closed)
	session.ended.connect(net._on_session_ended)
	var joins := [0]
	var starts := [0]
	session.joined.connect(func(): joins[0] += 1)
	session.game_started.connect(func(): starts[0] += 1)
	feed("NewConnection", {"connection_id": 228})
	feed("TurnModeInfo", {"turn_mode": "SimultaneousTurns"})
	feed("GameStateInfo", {"game_state": "Setup"})
	await settle()
	expect(not app_node.online and session.phase == "handshaking", "Setup during incomplete handshake cannot mark App online")
	feed("GameNameInfo", {"game_name": "Room"})
	feed("AxisModeInfo", {"axis_mode": "EveryUnit"})
	feed("FunctionModeInfo", {"function_mode": "NormalFunction"})
	feed("TimeModeInfo", {"time_mode": "Timer1m"})
	await settle()
	expect(app_node.online and app_node.current_screen == "GameSetup" and joins[0] == 1, "complete handshake opens the online setup screen")
	feed("PlayerInfo", {"player_id": 229, "connection_id": 228})
	feed("NameInfo", {"entity_id": 229, "name": "Ant"})
	feed("TeamInfo", {"entity_id": 229, "team": "Team1"})
	feed("SoldierInfo", {"soldier_id": 230, "player_id": 229})
	feed("TeamInfo", {"entity_id": 230, "team": "Team1"})
	feed("PosInfo", {"entity_id": 230, "pos_x": -5.0, "pos_y": 1.0, "radius": 0.5})
	feed("LifeInfo", {"entity_id": 230, "alive": true})
	await settle()
	await _check_editing()

	# Actual official ODE capture includes old SoldierInfo/LifeInfo with no PosInfo.
	feed("SoldierInfo", {"soldier_id": 543504, "player_id": 543473})
	feed("LifeInfo", {"entity_id": 543504, "alive": true})
	feed("TurnInfo", {"player_id": 229, "soldier_id": 230})
	feed("GameStateInfo", {"game_state": "WaitingForFunctions"})
	await settle()
	expect(app_node.current_screen == "PlayScreen" and starts[0] == 1, "first server turn starts the online play screen")
	var play: Control = app_node.screens["PlayScreen"]
	var positioned: Dictionary = play.call("online_state")
	expect((positioned.soldiers as Array).size() == 1 and app_node.state.players.size() == 1 and not bool(session.room.entities[543504].has_position), "unpositioned stale soldiers remain raw records without phantom sprites or setup players")
	feed("PlayerInfo", {"player_id": 235, "connection_id": 999})
	feed("TeamInfo", {"entity_id": 235, "team": "Team2"})
	feed("SoldierInfo", {"soldier_id": 236, "player_id": 235})
	feed("TeamInfo", {"entity_id": 236, "team": "Team2"})
	feed("PosInfo", {"entity_id": 236, "pos_x": 6.0, "pos_y": -2.0, "radius": 0.5})
	feed("LifeInfo", {"entity_id": 236, "alive": true})
	feed("TurnModeInfo", {"turn_mode": "SimultaneousTurns"})
	feed("TurnInfo", {"player_id": 235, "soldier_id": 236})
	await settle()
	var simultaneous: Dictionary = play.call("online_state")
	expect(int(simultaneous.turn_player) == 229 and int(simultaneous.turn_soldier) == 230 and bool(simultaneous.can_fire), "simultaneous input keeps the local native turn slot after another player's later announcement")
	feed("LifeInfo", {"entity_id": 230, "alive": false})
	var actual_result: Dictionary = app_node.online_result()
	expect(not bool(actual_result.alive_team1) and bool(actual_result.alive_team2), "unassigned stale life records cannot invent an alive team in the result")
	feed("LifeInfo", {"entity_id": 230, "alive": true})
	feed("FunctionModeInfo", {"function_mode": "DiffEqFunction"})
	feed("FunctionInfo", {"owner_id": 230, "function": "1", "corrected_function": "1"})
	feed("FunctionPoints", {"owner_id": 230, "start_x": -5.0, "start_y": 1.0, "end_x": -4.0})
	var differential: Dictionary = play.call("online_state")
	expect(absf(float(differential.shot.last_y) - 2.0) < 0.02, "official DiffEq trajectory is rendered by RK4 rather than the normal constant-function sampler")
	feed("FunctionModeInfo", {"function_mode": "NormalFunction"})
	feed("TurnModeInfo", {"turn_mode": "SequentialTurns"})
	feed("TurnInfo", {"player_id": 229, "soldier_id": 230})
	feed("GameStateInfo", {"game_state": "EndingGame"})
	await settle()
	expect(not app_node.online and net._ended and session.phase == "ended", "EndingGame marks the match ended")
	expect(app_node.current_screen == "PlayScreen" and app_node.open_popups.has("EndGamePopUp") and session.room.game_state == "EndingGame", "EndingGame retains its result screen until a server Setup packet")

	feed("GameStateInfo", {"game_state": "Setup"})
	await settle()
	expect(net.session == session and session.phase == "joined" and joins[0] == 1, "server Setup reopens the same session without another handshake")
	expect(app_node.online and not net._ended, "server Setup restores App online and clears Net ended")
	expect(app_node.current_screen == "GameSetup" and not app_node.open_popups.has("EndGamePopUp"), "server Setup returns the actual UI to setup")
	feed("TurnInfo", {"player_id": 229, "soldier_id": 230})
	feed("GameStateInfo", {"game_state": "WaitingForFunctions"})
	await settle()
	var play_state: Dictionary = app_node.screens["PlayScreen"].call("online_state")
	expect(starts[0] == 2 and app_node.current_screen == "PlayScreen" and bool(play_state["mode"]), "next game_started enters online PlayScreen on the retained connection")
	session._on_link_closed("fixture disconnect after rematch")
	await settle()
	expect(not app_node.online and app_node.net_error == "fixture disconnect after rematch" and app_node.open_popups.has("DisconnectedPopUp"), "disconnect after rematch is reported instead of ignored as an ended game")

	net.leave()
	net.stop_broker()
	app_node.audio.stop_all()
	# AudioServer releases stopped MP3 playbacks on its next mixer update.
	await create_timer(0.1).timeout
	main_node.queue_free()
	await process_frame
	print("SETUP_CHECK %d checks, %d failures (packet-fed)" % [checks, failures])
	quit(1 if failures > 0 else 0)

func _check_editing() -> void:
	var setup: Control = app_node.screens["GameSetup"]
	var edit := setup.get_node("GraphwarSetupControl/MarginContainer/VBoxContainer/HBoxContainer/RoomName/RoomNameLineEdit") as LineEdit
	edit.grab_focus()
	await process_frame
	expect(edit.has_focus(), "room-name edit retains actual GUI focus")
	edit.text = "A"
	edit.text_changed.emit(edit.text)
	edit.text = "AB"
	edit.text_changed.emit(edit.text)
	feed("GameNameInfo", {"game_name": "A"})
	await settle()
	expect(edit.text == "AB" and app_node.state.room_name == "A", "delayed echo A updates server state while focused input remains AB")
	edit.caret_column = edit.text.length()
	edit.insert_text_at_caret("C")
	edit.text_changed.emit(edit.text)
	var request := GwNetFrame.parse_message(session.sent.back())
	expect(edit.text == "ABC" and request["kind"] == "GameNameRequest" and request["body"]["game_name"] == "ABC", "typing C after the delayed echo sends ABC without losing B")
	edit.release_focus()
	feed("GameNameInfo", {"game_name": "ABC"})
	await settle()
	expect(edit.text == "ABC" and app_node.state.room_name == "ABC", "unfocused room-name edit adopts the authoritative echo")
