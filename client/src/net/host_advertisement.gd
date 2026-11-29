extends RefCounted
class_name GwHostAdvertisement
## Explicit provider connection, not the broker's browsing endpoint.
## Original Windows RoomServerRoomProvider::process VA 0x1800e8700 sends changed
## GameInfo, GameRemoved, then GameHeartbeat when elapsed > 10 s (0x1800e911b).
## No VersionInfo/Subscribe preamble is sent. The identified ordinary Windows
## create_game path does not activate a provider (windows_provider_activation.json).
## The independent provider entry/default endpoint remain unknown; require an explicit address.

signal failed(reason: String)
var state := "idle"  # idle | connecting | registered (sent, no acknowledgement) | failed
var last_error := ""
var _link: GwNetLink = null
var _game_address := ""
var _payload := ""
var _heartbeat_elapsed := 0.0


func start(actual_address: String, provider_address: String, info: Dictionary) -> bool:
	stop()
	last_error = ""
	var game := GwNet.split_host_port(actual_address)
	var provider := GwNet.split_host_port(provider_address)
	if game.is_empty() or provider.is_empty():
		_fail("Game and provider endpoints must be explicit host:port addresses.")
		return false
	# Original provider replaces the ::1 sentinel with its TCP peer IP and keeps
	# the game port (ProviderConnectionServer VA 0x18019ecf3..0x18019f028).
	_game_address = GwLanV6.local_address(int(game.port))
	_payload = _room_payload(info)
	if _payload.is_empty():
		_fail("Host advertisement is not a valid nine-field GameInfo.")
		return false
	_link = GwNetLink.new()
	_link.connected.connect(_on_connected)
	_link.link_failed.connect(_fail)
	_link.link_closed.connect(_fail)
	state = "connecting"
	_link.start(String(provider.host), int(provider.port))
	return state != "failed"


func update(info: Dictionary) -> void:
	var payload := _room_payload(info)
	if payload.is_empty():
		_fail("Updated host advertisement is not a valid GameInfo.")
		return
	if payload == _payload:
		return
	_payload = payload
	if state == "registered":
		_send(GwNetFrame.message("GameInfo", '{"game_info":%s}' % _payload))


func poll(delta: float) -> void:
	if _link == null:
		return
	_link.poll(delta)
	if state == "registered":
		_heartbeat_elapsed += delta
		if _heartbeat_elapsed > 10.0:
			_heartbeat_elapsed = 0.0
			_send('{"GameHeartbeat":{}}')


func stop() -> void:
	if _link != null:
		var closing := _link
		_link = null
		var removal_sent := false
		if state == "registered" and closing.is_open():
			removal_sent = closing.send_text(GwNetFrame.message("GameRemoved", '{"game_address":%s}' %
				GwNetFrame.json_string(_game_address)))
		closing.connected.disconnect(_on_connected)
		closing.link_failed.disconnect(_fail)
		closing.link_closed.disconnect(_fail)
		if removal_sent:
			# Client choice, not an original delay: the original Windows provider
			# drops its current event batch if it sees EOF in the same process pass.
			# Keep deletion and EOF in separate receiver polling passes.
			var tree := Engine.get_main_loop() as SceneTree
			tree.create_timer(0.1).timeout.connect(func(): closing.shutdown())
		else:
			closing.shutdown()
	state = "idle"
	_payload = ""
	_heartbeat_elapsed = 0.0


func _on_connected() -> void:
	_heartbeat_elapsed = 0.0
	if _send(GwNetFrame.message("GameInfo", '{"game_info":%s}' % _payload)):
		state = "registered"


func _send(text: String) -> bool:
	if not _link.send_text(text):
		_fail("Provider write failed: %s" % _link.last_error)
		return false
	return true


func _fail(reason: String) -> void:
	last_error = reason
	if _link != null:
		_link.shutdown()
		_link = null
	state = "failed"
	failed.emit(reason)


func _room_payload(info: Dictionary) -> String:
	var room := info.duplicate()
	room["address"] = _game_address
	if room.has("current_player_count"):
		room.current_player_count = int(room.current_player_count)
	var parsed := GwLanDiscovery.parse_broadcast(JSON.stringify(room))
	if parsed.is_empty():
		return ""
	return GwWireSamples.broadcast(String(parsed.room_name), String(parsed.game_state),
		int(parsed.current_player_count), _game_address, String(parsed.axis_mode),
		String(parsed.function_mode), String(parsed.turn_mode), String(parsed.time_mode), bool(parsed.locked))
