extends Node
class_name GwNet
## 联机层的外观（`App.net`）：连接、LAN 房间发现、broker 房间表。
##
## 这是**唯一**被界面持有的节点；三个通道各自是一个 `RefCounted`：
##
## ```text
## GwNet (Node, 每帧 poll)
##   ├─ lan     : GwLanDiscovery    UDP 42968，收房主的裸 GameInfo 行（`docs/24` §1.1）
##   ├─ broker  : GwBrokerClient    TCP u16+JSON，VersionInfo → GameInfo（`docs/115`）
##   └─ session : GwNetSession      TCP u16+JSON，加入一局（`docs/33`/`docs/62`）
## ```
##
## 为什么放在 `App` 的子节点而不是 autoload：`App` 已经是 autoload，多一个单例就多一个
## 初始化顺序问题；而且 `GwNet` 需要**只在** `App` 活着时轮询。
##
## Global 页异步从原版 HTTPS 地址取 broker（`graphwar_backend.rs::GLOBAL_SERVER_URL`，
## arm64 `0x48e130`），`GW2_BROKER_ADDR` / 显式地址优先。创建房间使用实际双栈 TCP 监听器。
## HTTP 超时与响应体上限是客户端选择；不把网络失败伪装成房间数据。

signal rooms_changed(mode: String)     ## "local" | "global"
signal room_changed                    ## 当前远端房间的权威快照已更新
signal joined                          ## 加入成功（握手完成）
signal join_failed(reason: String)     ## 连不上 / 握手超时
signal disconnected(reason: String)    ## 连上之后被断开
signal game_started                    ## 服务端把开局那一批发完了
signal ended(reason: String)           ## 对局正常结束（`EndingGame`）

var session: GwNetSession = null
var lan: GwLanDiscovery = null
var broker: GwBrokerClient = null
var room: Dictionary = {}

## LAN 监听端口。原版是 42968（观测）；自检里换成临时端口以免和别的实例抢。
var lan_port := GwLanDiscovery.DEFAULT_PORT
## broker 显式覆盖（"host:port"）。空 = 下次浏览时从官方 HTTPS 发现。
var broker_address := ""
const GLOBAL_SERVER_URL := "https://graphwar.com/graphwar_II_ip.txt"
var _broker_lookup: HTTPRequest = null
var _broker_error := ""

## Transport/lifecycle bridge; GwHostServer is our scaffold around the recovered managers.
var _host: RefCounted = null
var _host_advertisement: RefCounted = null
var _host_info: Dictionary = {}
var _host_info_text := ""
var _campaign_host := false
var host_error := ""

var _was_joined := false
## 本局已经**正常结束**（`GameStateInfo{EndingGame}` 到达过）。见 `_on_session_closed()`。
var _ended := false


func _ready() -> void:
	name = "Net"
	lan = GwLanDiscovery.new()
	lan.rooms_changed.connect(func(): rooms_changed.emit("local"))
	lan.failed.connect(func(reason: String):
		push_warning("[gw2/net] LAN 发现不可用：%s" % reason))
	var env := OS.get_environment("GW2_BROKER_ADDR").strip_edges()
	if not env.is_empty():
		broker_address = env
	if not env.is_empty():
		browse_global()


func _process(delta: float) -> void:
	if _host != null:
		_host.call("process", delta)
		_update_host_info()
	if lan != null:
		lan.poll(int(delta * 1000.0))
	if _host_advertisement != null:
		_host_advertisement.call("poll", delta)
	if broker != null:
		broker.poll(delta)
	if session != null:
		session.poll(delta)


## A successful return is the connectable address of a bound native TCP listener.
## The Windows sample's ordinary Create path does not activate a provider
## (fixtures/windows_provider_activation.json). Explicit registration remains available;
## its original default endpoint and separate activation entry are unknown.
func start_host(bind_address := "::", port := 0) -> String:
	leave()
	stop_host()
	host_error = ""
	if not ClassDB.class_exists("GwHostServer"):
		host_error = "The host component is not available. Rebuild the client library."
		return ""
	_host = ClassDB.instantiate("GwHostServer") as RefCounted
	if not bool(_host.call("start", bind_address, port)):
		host_error = String(_host.call("last_error"))
		_host = null
		return ""
	_update_host_info()
	var address := String(_host.call("address"))
	var provider := OS.get_environment("GW2_PROVIDER_ADDR").strip_edges()
	if not provider.is_empty():
		var script: Script = load("res://src/net/host_advertisement.gd")
		_host_advertisement = script.new()
		if not bool(_host_advertisement.call("start", address, provider, _host_info)):
			push_warning("[gw2/net] Room registration failed: " + String(_host_advertisement.get("last_error")))
			_host_advertisement = null
	return address


## Private authority for a recovered campaign preset. App performs the same real
## identity/profile handshake and GameStartRequest as other native sessions.
func start_campaign(level: int) -> String:
	leave()
	stop_host()
	host_error = ""
	if not ClassDB.class_exists("GwHostServer"):
		host_error = "The host component is not available. Rebuild the client library."
		return ""
	_host = ClassDB.instantiate("GwHostServer") as RefCounted
	if not bool(_host.call("start_campaign", "::1", 0, level)):
		host_error = String(_host.call("last_error"))
		_host = null
		return ""
	_campaign_host = true
	_update_host_info()
	return String(_host.call("address"))


func campaign_status() -> Dictionary:
	if not _campaign_host or _host == null:
		return {}
	var parsed: Variant = JSON.parse_string(String(_host.call("campaign_status_json")))
	return parsed if parsed is Dictionary else {}


func is_campaign_host() -> bool:
	return _campaign_host and _host != null


func _update_host_info() -> void:
	var text := String(_host.call("room_info_json"))
	if text == _host_info_text:
		return
	var parsed: Variant = JSON.parse_string(text)
	if not parsed is Dictionary:
		host_error = "The host returned invalid room information."
		return
	_host_info_text = text
	_host_info = parsed
	if _campaign_host:
		return
	if lan != null:
		if not bool(lan.call("set_host_room", _host_info)):
			push_warning("[gw2/net] LAN advertisement failed: " + String(lan.last_error))
	if _host_advertisement != null:
		_host_advertisement.call("update", _host_info)
	rooms_changed.emit("local")


func host_room_info() -> Dictionary:
	return {} if _campaign_host else _host_info.duplicate(true)


func is_hosting() -> bool:
	return _host != null


func stop_host() -> void:
	if _host_advertisement != null:
		_host_advertisement.call("stop")
		_host_advertisement = null
	if lan != null and lan.has_method("stop_advertisement"):
		lan.call("stop_advertisement")
	if _host != null:
		_host.call("stop")
		_host = null
	_host_info = {}
	_host_info_text = ""
	_campaign_host = false
	rooms_changed.emit("local")


# ---------------------------------------------------------------- 加入一局

## 连一台对局服务器。`opts` 可覆盖 `auto_start` / `request_player`（见 `GwNetSession`）。
func join(host: String, port: int, opts := {}) -> bool:
	leave()
	_was_joined = false
	_ended = false
	var s := GwNetSession.new()
	s.auto_start = bool(opts.get("auto_start", false))
	s.request_player = bool(opts.get("request_player", true))
	if opts.has("profile"):
		s.configure_profile(opts["profile"])
	s.room_changed.connect(_on_room_changed)
	s.joined.connect(_on_session_joined)
	s.game_started.connect(_on_session_game_started)
	s.failed.connect(_on_session_failed)
	s.closed.connect(_on_session_closed)
	s.ended.connect(_on_session_ended)
	session = s
	s.start(host, port)
	return true


## 放弃当前连接（取消 / 离开对局）。不发任何报文，直接关 socket。
func leave() -> void:
	if session != null:
		session.abort()
		session = null
	_was_joined = false
	_ended = false
	room = {}


func is_online() -> bool:
	return session != null and session.is_joined()


func _on_room_changed() -> void:
	room = session.room.duplicate(true)
	if String(room.get("game_state", "")) == "Setup":
		_ended = false
	room_changed.emit()


func _on_session_joined() -> void:
	_was_joined = true
	joined.emit()


func _on_session_game_started() -> void:
	game_started.emit()


func _on_session_failed(reason: String) -> void:
	_was_joined = false
	join_failed.emit(reason)


func _on_session_closed(reason: String) -> void:
	if _was_joined:
		_was_joined = false
		# **正常结束之后的关连接不是断线**（`docs/06` §77 两侧各验一次）：
		# 真服务端在 `GameStateInfo{EndingGame}` 之后才关 socket，那不是"你被断开了"。
		# 第一道闸在 `GwNetSession._on_link_closed()`（`phase == "ended"` 直接 return），
		# 这里是第二道：即便 `closed` 还是发出来了，也不再翻成 `DisconnectedPopUp`。
		if _ended:
			print("[gw2/net] 对局已正常结束，忽略随后的关连接：%s" % reason)
			return
		disconnected.emit(reason)
	else:
		join_failed.emit(reason)


func _on_session_ended(reason: String) -> void:
	_ended = true
	ended.emit(reason)


# ---------------------------------------------------------------- LAN 房间发现

## 开始监听 LAN 广播。`p_port` 传 0 ⇒ 系统选端口（自检用）。
func lan_listen(p_port: int = GwLanDiscovery.DEFAULT_PORT) -> int:
	if lan == null:
		return ERR_UNCONFIGURED
	var err := lan.listen(p_port)
	if err == OK:
		lan_port = lan.port
	return err


func lan_stop() -> void:
	if lan != null:
		lan.stop()


func local_rooms() -> Array[Dictionary]:
	return lan.rooms() if lan != null else []


func lan_listening() -> bool:
	return lan != null and lan.is_listening()


# ---------------------------------------------------------------- broker（Global 页）

## 显式覆盖优先。清空会停止当前请求/连接，下次 Global 浏览恢复官方发现。
func set_broker_address(addr: String) -> void:
	stop_broker()
	broker_address = addr.strip_edges()
	if not broker_address.is_empty():
		browse_global()


## 幂等：查地址/连接过程中再次进入 Global 不会重开请求或清空房间。
func browse_global() -> bool:
	if not broker_address.is_empty():
		var parsed := split_host_port(broker_address)
		if parsed.is_empty():
			stop_broker()
			_on_broker_failed("Invalid global server address: %s" % broker_address)
			return false
		return _connect_broker(parsed)
	if _broker_lookup != null or (broker != null and broker.is_active()):
		return true
	stop_broker()
	var request := HTTPRequest.new()
	request.timeout = 15.0  # 客户端选择：HTTPS 失败必须能回到可重试的界面。
	request.body_size_limit = 1024  # 只接收地址文本，不接受任意大小的页面。
	request.use_threads = true
	_broker_lookup = request
	add_child(request)
	request.request_completed.connect(_on_broker_discovered.bind(request))
	rooms_changed.emit("global")
	var err := request.request(GLOBAL_SERVER_URL)
	if err != OK:
		_cancel_broker_lookup()
		_on_broker_failed("Could not request global server address: %s" % error_string(err))
		return false
	return true


func _on_broker_discovered(result: int, code: int, _headers: PackedStringArray,
		body: PackedByteArray, request: HTTPRequest) -> void:
	if request != _broker_lookup:
		return  # 已取消/被显式地址替换的请求不能重连旧 broker。
	_broker_lookup = null
	request.queue_free()
	if result != HTTPRequest.RESULT_SUCCESS:
		var reason := "network result %d" % result
		if result == HTTPRequest.RESULT_TIMEOUT:
			reason = "request timed out"
		elif result == HTTPRequest.RESULT_TLS_HANDSHAKE_ERROR:
			reason = "TLS handshake failed"
		_on_broker_failed("Could not look up global server address (%s)." % reason)
		return
	if code < 200 or code >= 300:
		_on_broker_failed("Global server address lookup returned HTTP %d." % code)
		return
	var parsed := parse_broker_address(body.get_string_from_utf8())
	if parsed.is_empty():
		_on_broker_failed("Global server address response is not a valid IP:port.")
		return
	_connect_broker(parsed)


## 原版用 SocketAddr::from_str（graphwar_backend.rs）。现有绑定没有该解析出口，
## 因此只在 HTTPS 边界校验 IP 字面量与端口；显式 override 仍支持 DNS 主机名。
static func parse_broker_address(text: String) -> Dictionary:
	var t := text.strip_edges()
	var parsed := split_host_port(t)
	if parsed.is_empty():
		return {}
	var host := String(parsed["host"])
	if not host.is_valid_ip_address() or t.begins_with("[") != host.contains(":"):
		return {}
	for c in t.substr(t.rfind(":") + 1):
		if c < "0" or c > "9":
			return {}
	return parsed


func _connect_broker(parsed: Dictionary) -> bool:
	if broker != null and broker.is_active() and broker.host == String(parsed["host"]) \
			and broker.port == int(parsed["port"]):
		return true
	stop_broker()
	var b := GwBrokerClient.new()
	b.rooms_changed.connect(func(): rooms_changed.emit("global"))
	b.opened.connect(func(): rooms_changed.emit("global"))
	b.failed.connect(_on_broker_failed)
	broker = b
	b.start(String(parsed["host"]), int(parsed["port"]))
	rooms_changed.emit("global")
	return b.is_active()


func _on_broker_failed(reason: String) -> void:
	_broker_error = reason
	rooms_changed.emit("global")


func _cancel_broker_lookup() -> void:
	if _broker_lookup != null:
		_broker_lookup.cancel_request()
		_broker_lookup.queue_free()
		_broker_lookup = null


func stop_broker() -> void:
	_cancel_broker_lookup()
	if broker != null:
		broker.stop()
		broker = null
	_broker_error = ""
	rooms_changed.emit("global")


func _exit_tree() -> void:
	leave()
	stop_host()
	lan_stop()
	stop_broker()


func global_rooms() -> Array[Dictionary]:
	return broker.rooms() if broker != null else []


func broker_browsing() -> bool:
	return _broker_lookup != null or (broker != null and broker.is_active())


func global_status() -> String:
	if _broker_lookup != null:
		return "Looking up global server…"
	if not _broker_error.is_empty():
		return "%s Select Global to retry." % _broker_error
	if broker != null:
		if broker.state == "connecting":
			return "Connecting to global server…"
		if broker.state == "browsing":
			return "No public rooms are currently listed." if broker.room_count() == 0 else ""
	return "Select Global to find public rooms."


# ---------------------------------------------------------------- 地址解析

## `host:port` → `{"host": …, "port": …}`；不合法返回 `{}`。
##
## 规则与 `App._looks_like_host_port` 一致（**观测**：原版只写 IP 时毫无反应，
## `docs/92` §4.7）。另外允许 `[::1]:1234` 这种 IPv6 写法 —— 抓包里的对局地址就是
## `[::1]:35245` 形状（`docs/24` §1.1）。
static func split_host_port(s: String) -> Dictionary:
	var t := s.strip_edges()
	if t.is_empty():
		return {}
	var idx := t.rfind(":")
	if idx <= 0 or idx == t.length() - 1:
		return {}
	var host := t.substr(0, idx)
	var port_s := t.substr(idx + 1)
	if not port_s.is_valid_int():
		return {}
	var p := port_s.to_int()
	if p < 1 or p > 65535:
		return {}
	if host.begins_with("[") and host.ends_with("]"):
		host = host.substr(1, host.length() - 2)
	if host.strip_edges().is_empty():
		return {}
	return {"host": host, "port": p}
