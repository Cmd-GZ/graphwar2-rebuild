extends Node
class_name GwNet
## 联机层的外观（`App.net`）：对局 TCP 会话（`GwNetSession`，留给 Wave 4）+
## 转发至原生 Rust `/root/GraphwarRootNode`（LAN UDP `42968` 与 Global Broker TCP）。
##
## Batch 3C 起，`discovery.gd`（`GwLanDiscovery`）与 `broker.gd`（`GwBrokerClient`）已退役，
## 局域网广播发现与公网 Broker 浏览全部由 Rust `GraphwarBackend` 内的活体
## `GraphwarLanBroadcasterV6` / `GraphwarServerBrokerHandler` 实时驱动并直接投影到 `GraphwarLanVBox`。

signal rooms_changed(mode: String)     ## "local" | "global"
signal joined                          ## 加入成功（握手完成）
signal join_failed(reason: String)     ## 连不上 / 握手超时
signal disconnected(reason: String)    ## 连上之后被断开
signal game_started                    ## 服务端把开局那一批发完了
signal ended(reason: String)           ## 对局正常结束（`EndingGame`）

const DEFAULT_LAN_PORT := 42968

var session: GwNetSession = null

## LAN 监听端口（默认 42968；自检可改绑临时端口）。
var lan_port := DEFAULT_LAN_PORT
## broker 地址（"host:port"）。空 = 不连（绝不自动发外网 HTTP 请求）。
var broker_address := ""

var _was_joined := false
var _ended := false


func _ready() -> void:
	name = "Net"
	var env := OS.get_environment("GW2_BROKER_ADDR").strip_edges()
	if not env.is_empty():
		broker_address = env


func _process(delta: float) -> void:
	if session != null:
		session.poll(delta)


func _native_root() -> Node:
	var root := get_node_or_null("/root/GraphwarRootNode")
	if root != null and root.has_method("lan_listen"):
		return root
	return null


# ---------------------------------------------------------------- 加入一局

## 连一台对局服务器。`opts` 可覆盖 `auto_start` / `request_player`（见 `GwNetSession`）。
func join(host: String, port: int, opts := {}) -> bool:
	leave()
	_was_joined = false
	_ended = false
	var s := GwNetSession.new()
	s.auto_start = bool(opts.get("auto_start", true))
	s.request_player = bool(opts.get("request_player", true))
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


func is_online() -> bool:
	return session != null and session.is_joined()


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
		if _ended:
			print("[gw2/net] 对局已正常结束，忽略随后的关连接：%s" % reason)
			return
		disconnected.emit(reason)
	else:
		join_failed.emit(reason)


func _on_session_ended(reason: String) -> void:
	_ended = true
	ended.emit(reason)


# ---------------------------------------------------------------- LAN 房间发现（委托 Rust）

## 启动实时 Rust LAN UDP 监听。`p_port` 传 0 ⇒ 操作系统分配临时端口。
func lan_listen(p_port: int = DEFAULT_LAN_PORT) -> int:
	var root := _native_root()
	if root == null:
		return ERR_UNCONFIGURED
	var bound := int(root.call("lan_listen", p_port))
	if bound <= 0:
		return ERR_CANT_CREATE
	lan_port = bound
	rooms_changed.emit("local")
	return OK


func lan_stop() -> void:
	var root := _native_root()
	if root != null:
		root.call("lan_stop")
	rooms_changed.emit("local")


func local_rooms() -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	var root := _native_root()
	if root == null:
		return out
	var raw: Array = root.call("lan_rooms")
	for item in raw:
		if item is Dictionary:
			out.append(item)
	return out


func lan_room_count() -> int:
	var root := _native_root()
	return int(root.call("lan_room_count")) if root != null else 0


func lan_packets_received() -> int:
	var root := _native_root()
	return int(root.call("lan_packets_received")) if root != null else 0


func lan_listening() -> bool:
	var root := _native_root()
	return bool(root.call("lan_listening")) if root != null else false


# ---------------------------------------------------------------- broker（Global 页，委托 Rust）

## 设置 broker 地址（"host:port"）。空串 = 停掉并清空 Global 列表。
func set_broker_address(addr: String) -> void:
	broker_address = addr.strip_edges()
	var root := _native_root()
	if root != null:
		root.call("set_broker_address", broker_address)
	rooms_changed.emit("global")


func browse_global() -> bool:
	var root := _native_root()
	if root == null:
		return false
	if broker_address.is_empty():
		return false
	return bool(root.call("browse_global"))


func stop_broker() -> void:
	var root := _native_root()
	if root != null:
		root.call("stop_broker")
	rooms_changed.emit("global")


func global_rooms() -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	var root := _native_root()
	if root == null:
		return out
	var raw: Array = root.call("global_rooms")
	for item in raw:
		if item is Dictionary:
			out.append(item)
	return out


func broker_browsing() -> bool:
	var root := _native_root()
	return bool(root.call("broker_browsing")) if root != null else false


# ---------------------------------------------------------------- 地址解析

## `host:port` → `{"host": …, "port": …}`；不合法返回 `{}`。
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
