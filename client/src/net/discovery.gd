extends RefCounted
class_name GwLanDiscovery
## LAN UDP transport. The original Rust model owns parsing, sender-keyed rooms,
## elapsed > 1 s transmission and age >= 10 s expiry. Windows process
## VA 0x1801913d6..0x18019143c replaces GameInfo.address with sender IP + game port.
## Native I/O preserves IPv6 interface scopes that Godot IP_Address discards.

signal rooms_changed
signal failed(reason: String)

const DEFAULT_PORT := 42968
const MULTICAST_GROUP := "ff02::1"
var room_ttl_ms := GwNetConsts.entry_ttl_ms()
var port := 0
var last_error := ""
var packets_sent := 0
var multicast_interfaces := 0
var _udp: PacketPeerUDP = null
var _native := false
var _v6: GwLanV6 = null
var _clock_ms := 0
var _packets := 0
var _last_rows: Array = []
var _advertising := false


func _init() -> void:
	_v6 = GwLanV6.new()


func is_listening() -> bool:
	return _native or _udp != null


func listen(p_port: int = DEFAULT_PORT, bind_address: String = "*") -> int:
	stop()
	last_error = ""
	_clock_ms = 0
	# Dynamic calls let already-running clients parse this file before their DLL
	# is replaced. A rebuilt source client always takes this scoped native path.
	if (bind_address == "*" or bind_address == "::") and _v6.has_method("open_socket"):
		var indices := PackedInt32Array()
		for iface in IP.get_local_interfaces():
			for address in iface.addresses:
				if String(address).contains(":"):
					indices.append(int(iface.index))
					break
		var result: Dictionary = _v6.call("open_socket", p_port, indices)
		if not result.ok:
			_report_error("LAN multicast unavailable: %s" % result.error)
			return ERR_CANT_OPEN
		port = int(result.port)
		multicast_interfaces = int(result.interfaces)
		_native = true
		return OK
	# Explicit bind addresses retain PacketPeerUDP for IPv4 fixtures/local tools.
	_udp = PacketPeerUDP.new()
	var err := _udp.bind(p_port, bind_address)
	if err != OK:
		_udp = null
		_v6.clear_bind()
		_report_error("UDP port %d could not bind (%s)." % [p_port, error_string(err)])
		return err
	port = _udp.get_local_port()
	_v6.start(port)
	if bind_address == "*" or bind_address == "::":
		for iface in IP.get_local_interfaces():
			if _udp.join_multicast_group(MULTICAST_GROUP, String(iface.name)) == OK:
				multicast_interfaces += 1
	return OK


func stop() -> void:
	stop_advertisement()
	if _udp != null:
		_udp.close()
		_udp = null
	_native = false
	multicast_interfaces = 0
	_v6.stop()
	_last_rows = []


## info is the host's actual 9-field GameInfo, including its listening TCP port.
## Serialization remains in Rust and keeps the original [::1]:game_port sentinel.
func set_host_room(info: Dictionary) -> bool:
	var wire_info := info.duplicate()
	# Godot JSON.parse_string turns the native u32 into a float. Restore its wire
	# type before Rust's strict serde parser; UDP input itself stays unmodified.
	if wire_info.has("current_player_count"):
		wire_info.current_player_count = int(wire_info.current_player_count)
	var parsed := parse_broadcast(JSON.stringify(wire_info))
	var address := GwNet.split_host_port(String(parsed.get("address", "")))
	if parsed.is_empty() or address.is_empty():
		_report_error("Host room metadata is not a valid GameInfo with a TCP address.")
		return false
	if not _v6.has_method("clear_room_info"):
		_report_error("LAN hosting requires the rebuilt native extension.")
		return false
	if not is_listening() and listen() != OK:
		return false
	_v6.set_room_info(String(parsed.room_name), String(parsed.game_state),
		int(parsed.current_player_count), String(parsed.axis_mode), String(parsed.function_mode),
		String(parsed.turn_mode), String(parsed.time_mode), bool(parsed.locked), int(address.port))
	if not _advertising:
		_v6.due_to_broadcast(_clock_ms)
	_advertising = true
	return true


func stop_advertisement() -> void:
	_advertising = false
	if _v6.has_method("clear_room_info"):
		_v6.call("clear_room_info")


func poll(delta_ms: int = 0) -> void:
	_clock_ms += maxi(delta_ms, 0)
	if not is_listening():
		return
	if _native:
		_packets += int(_v6.call("receive_packets", _clock_ms))
	else:
		while _udp.get_available_packet_count() > 0:
			var packet := _udp.get_packet()
			_packets += 1
			var from := "%s:%d" % [_udp.get_packet_ip(), _udp.get_packet_port()]
			_v6.ingest(from, packet, _clock_ms)
	_v6.expire_stale(_clock_ms)
	if _advertising and _v6.due_to_broadcast(_clock_ms):
		if _native:
			var sent := int(_v6.call("send_broadcast"))
			packets_sent += sent
			if sent == 0:
				_report_error("LAN multicast send failed: %s" % _v6.call("socket_error"))
		else:
			_report_error("LAN hosting needs a scoped IPv6 multicast listener.")
	var rows: Array = _v6.rooms(_clock_ms)
	if rows != _last_rows:
		_last_rows = rows
		rooms_changed.emit()


func _report_error(reason: String) -> void:
	if reason != last_error:
		last_error = reason
		failed.emit(reason)


func rooms() -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for row in _v6.rooms(_clock_ms):
		out.append(row)
	return out


func room_count() -> int:
	return _v6.room_count()


func packets_seen() -> int:
	return _packets


static func parse_broadcast(line: String) -> Dictionary:
	var parsed := GwLanV6.parse_broadcast(line)
	parsed.erase("time_mode_known")
	return parsed


static func is_known_time_mode(value: String) -> bool:
	return GwLanV6.time_mode_known(value)
