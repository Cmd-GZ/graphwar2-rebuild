extends SceneTree
## Packet-fed regression check; this does not prove connectivity to an official server.
## Run after the coordinated extension build/import:
## godot --headless --path client --script res://tools/session_check.gd

class Probe:
	extends GwNetSession
	var sent: Array[String] = []

	func _send_text(text: String) -> bool:
		sent.append(text)
		return true

var _checks := 0
var _failures := 0

func _initialize() -> void:
	_check_identity()
	_check_results()
	_check_room_and_rematch()
	print("session_check: %d checks, %d failures (packet-fed, no live-server claim)" % [_checks, _failures])
	quit(0 if _failures == 0 else 1)

func _ok(condition: bool, description: String) -> void:
	_checks += 1
	if not condition:
		_failures += 1
	print("%s %s" % ["PASS" if condition else "FAIL", description])

func _fresh(request_player := true) -> Probe:
	var session := Probe.new()
	session.request_player = request_player
	session.configure_profile({"name": "user", "skin": "yellow", "face": "regular_eyes", "hat": "soldier_helmet"})
	session.net_events.call("begin_session", request_player)
	return session

func _feed(session: Probe, kind: String, body: Dictionary) -> void:
	session._on_frame(GwNetFrame.message(kind, JSON.stringify(body)))

func _points(session: Probe, owner: int) -> void:
	_feed(session, "FunctionPoints", {"owner_id": owner, "start_x": 0.0, "start_y": 0.0, "end_x": 1.0})

func _check_identity() -> void:
	var session := _fresh()
	_ok(not session.auto_start, "production sessions default to manual start")
	var fixture_path := ProjectSettings.globalize_path("res://../fixtures/protocol_match.jsonl")
	var captured := FileAccess.get_file_as_string(fixture_path)
	_ok(not captured.is_empty(), "read captured official protocol_match.jsonl")
	var expected: Array[String] = []
	for line in captured.split("\n", false):
		var message := GwNetFrame.parse_message(line)
		if message.is_empty():
			continue
		var kind := String(message["kind"])
		var body: Dictionary = message["body"]
		if kind == "NewConnection" or kind == "PlayerInfo":
			session._on_frame(line)
		if kind == "NewPlayerRequest" or (kind in ["NameRequest", "SkinGraphicsRequest", "FaceGraphicsRequest", "HatGraphicsRequest", "RankRequest"] and int(body.get("entity_id", -1)) == 229):
			expected.append(line.strip_edges())
	_ok(expected.size() == 6 and session.sent == expected,
		"captured NewPlayerRequest and ordered human metadata match bytes, no bot metadata")
	_ok(session.my_player_id == 229 and session.room["players"].has(232),
		"human229 stays local identity when bot232 shares connection228")
	var before := session.sent.size()
	_feed(session, "PlayerInfo", {"player_id": 999, "connection_id": 777})
	_feed(session, "PlayerInfo", {"player_id": 229, "connection_id": 228})
	_feed(session, "NewConnection", {"connection_id": 777})
	_ok(session.sent.size() == before and session.my_player_id == 229 and session.my_connection_id == 228,
		"foreign/duplicate info cannot replace identity or resend metadata")
	session._mark_joined()
	_ok(session.sent.size() == before, "joining does not repeat NewPlayerRequest or auto-start")
	session.auto_start = true
	session._joined_once = false
	session._mark_joined()
	_ok(session.sent.back() == '{"GameStartRequest":{}}', "explicit harness auto_start remains supported")
	session = _fresh(false)
	_feed(session, "NewConnection", {"connection_id": 228})
	_ok(session.sent.is_empty(), "explicit request_player=false suppresses NewPlayerRequest")
	var name_with_controls := "Ant\"\\\n\t" + String.chr(1)
	session.configure_profile({"name": name_with_controls, "skin": "yellow", "face": "regular_eyes", "hat": "soldier_helmet", "level": 7})
	_feed(session, "PlayerInfo", {"player_id": 229, "connection_id": 228})
	var name_message: Dictionary = JSON.parse_string(session.sent[0])
	var rank_message: Dictionary = JSON.parse_string(session.sent[4])
	_ok(name_message["NameRequest"]["name"] == name_with_controls and rank_message["RankRequest"]["rank"] == 7,
		"typed serde preserves profile controls and rank level")
	session.net_events.call("begin_session", true)
	_feed(session, "NewConnection", {"connection_id": 300})
	_feed(session, "PlayerInfo", {"player_id": 301, "connection_id": 300})
	_ok(session.my_player_id == 301, "new connection session clears old local-player manager state")

func _check_results() -> void:
	var session := _fresh()
	_feed(session, "TurnModeInfo", {"turn_mode": "SequentialTurns"})
	_feed(session, "TurnInfo", {"player_id": 229, "soldier_id": 230})
	_feed(session, "GameStateInfo", {"game_state": "WaitingForFunctions"})
	_points(session, 230)
	_ok(session.sent.is_empty(), "WaitingForFunctions packets do not ACK or consume pending owner")
	_feed(session, "GameStateInfo", {"game_state": "CalculatingResults"})
	_points(session, 999)
	_ok(session.sent.is_empty(), "unrelated owner cannot clear a nonempty pending list")
	_points(session, 230)
	_ok(session.sent == ['{"FunctionsCalculated":{}}'], "sequential last owner produces FunctionsCalculated")
	_feed(session, "GameStateInfo", {"game_state": "ExecutingResults"})
	_points(session, 230)
	_ok(session.sent.size() == 1, "ExecutingResults does not ACK points")

	session = _fresh()
	_feed(session, "TurnModeInfo", {"turn_mode": "SimultaneousTurns"})
	_feed(session, "TurnInfo", {"player_id": 229, "soldier_id": 230})
	_feed(session, "TurnInfo", {"player_id": 232, "soldier_id": 233})
	_feed(session, "GameStateInfo", {"game_state": "WaitingForFunctions"})
	_feed(session, "GameStateInfo", {"game_state": "CalculatingResults"})
	_points(session, 230)
	_points(session, 230)
	_ok(session.sent.is_empty(), "simultaneous batch waits for every owner, including duplicate first packet")
	_points(session, 233)
	_ok(session.sent == ['{"FunctionsCalculated":{}}'], "simultaneous last owner ACKs once")
	_feed(session, "GameStateInfo", {"game_state": "SynchronizingResults"})
	_points(session, 230)
	_ok(session.sent.size() == 1, "SynchronizingResults refreshes both pending owners")
	_points(session, 233)
	_ok(session.sent.size() == 2, "SynchronizingResults also ACKs when its pending list empties")

	session = _fresh()
	_feed(session, "GameStateInfo", {"game_state": "Setup"})
	_points(session, 230)
	_feed(session, "GameStateInfo", {"game_state": "UnknownState"})
	_points(session, 230)
	_ok(session.sent.is_empty(), "Setup and unknown states do not ACK")
	_feed(session, "GameStateInfo", {"game_state": "CalculatingResults"})
	_points(session, 230)
	_ok(session.sent == ['{"FunctionsCalculated":{}}'], "original GSM empty-list case is preserved in an eligible state")

func _check_room_and_rematch() -> void:
	var session := _fresh()
	_feed(session, "NewConnection", {"connection_id": 228})
	_feed(session, "BotAdded", {"connection_id": 228, "player_id": 232, "level": 3})
	_feed(session, "LockInfo", {"lock": true})
	_feed(session, "RankInfo", {"entity_id": 229, "rank": 7})
	_feed(session, "RankInfo", {"entity_id": 232, "rank": null})
	_ok(session.room["bots"].get(232) == 3 and session.room["locked"] and session.room["ranks"].get(229) == 7 and session.room["ranks"].has(232) and session.room["ranks"][232] == null,
		"room retains bot level, lock flag, and nullable ranks")
	_feed(session, "EntityRemoved", {"entity_id": 232})
	_ok(not session.room["players"].has(232) and not session.room["bots"].has(232) and not session.room["ranks"].has(232),
		"removing a player clears its lobby metadata")
	_ok(session.add_bot(0) and GwNetFrame.parse_message(session.sent.back())["body"]["level"] == 3,
		"add_bot tier uses the existing Rust command mapping")
	_ok(not session.add_bot(6), "invalid bot tier does not send a request")
	var starts := [0]
	session.game_started.connect(func() -> void: starts[0] += 1)
	session._mark_joined()
	_feed(session, "TurnInfo", {"player_id": 229, "soldier_id": 230})
	_feed(session, "GameStateInfo", {"game_state": "EndingGame"})
	_feed(session, "GameStateInfo", {"game_state": "Setup"})
	_ok(session.phase == "joined" and not session.room["ending"], "Setup returns an ended session to the room")
	_feed(session, "TurnInfo", {"player_id": 229, "soldier_id": 230})
	_ok(starts[0] == 2, "rematch emits game_started again")
