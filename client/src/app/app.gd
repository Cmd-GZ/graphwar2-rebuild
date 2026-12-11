extends Node
## App —— 极薄启动/自检/截图过渡壳（Wave 4 Slice 3A）。
##
## 全部 60 Hz 对局、回放、嵌入式服务端、联机 TCP/UDP/Broker 与 15 屏控制流已由原生 Rust
## `/root/GraphwarRootNode`（`GraphwarBackend::process` + `LiveGameClient` + `GraphwarGameServer`
## + 实时控制器）直接驱动；本壳仅保留启动期屏登记、过渡桥同步与自检辅助接口（供 Slice 3B 彻底退场）。

signal screen_shown(screen_name: String)
signal toast(text: String)
signal state_changed

var BASE_SCREENS: Array = GwRootNode.base_screen_names()

var POPUPS := [
	"ChatPopUp", "JoinIpPopUp", "ConnectingPopUp", "DisconnectedPopUp",
	"JoinLevelPopUp", "AddBotPopUp", "EndGamePopUp", "ConfirmPlayExitPopUp",
]

var store: GwStore
var state: GwGameState

var screens := {}
var current_screen := ""
var open_popups: Array[String] = []

var campaign_selected_level := 0
var pending_join_ip := ""
var last_result := {}
var automation := false
var online := false
var net_error := ""

const INTERNAL_MARKERS := ["docs/", "§", "TODO", "占位", "未观测", "原版"]
static var internal_text_violations: Array[String] = []

var _profile_synced := false
var _last_profile_counter := -1

func _ready() -> void:
	store = GwStore.new()
	store.load_all()
	state = GwGameState.new()
	state.reset_lan()
	automation = OS.get_cmdline_user_args().has("--selftest") or OS.get_cmdline_user_args().has("--dump-tree")

# ------------------------------------------------------------------ 注册与切屏（委托 Rust GraphwarRootNode）

func register_screen(screen_name: String, node: Control) -> void:
	screens[screen_name] = node
	node.visible = false

func is_popup(screen_name: String) -> bool:
	return POPUPS.has(screen_name)

func show_screen(screen_name: String) -> bool:
	if not screens.has(screen_name):
		push_error("[gw2] 未知界面：%s" % screen_name)
		return false
	if not BASE_SCREENS.has(screen_name):
		push_error("[gw2] %s 不是基础界面，用 open_popup()" % screen_name)
		return false
	var root := _native_root()
	if root != null and root.has_method("show_screen"):
		root.call("show_screen", screen_name)
	else:
		var play_node: Control = screens.get("PlayScreen")
		var plan := GwRootNode.show_plan(screen_name, false, play_node != null and play_node.visible)
		for item in plan:
			var node: Control = screens.get(String(item["name"]))
			if node == null:
				continue
			if int(item["visible"]) >= 0:
				node.visible = int(item["visible"]) == 1
			if String(item["deferred"]) != "":
				call_deferred(String(item["deferred"]))
		for p in open_popups.duplicate():
			if screens.has(p):
				(screens[p] as Control).visible = false
	current_screen = screen_name
	open_popups.clear()
	screen_shown.emit(screen_name)
	return true

func open_popup(screen_name: String) -> void:
	if not screens.has(screen_name):
		push_error("[gw2] 未知弹窗：%s" % screen_name)
		return
	var root := _native_root()
	if root != null and root.has_method("show_pop_up"):
		root.call("show_pop_up", screen_name)
	else:
		(screens[screen_name] as Control).visible = true
	if not open_popups.has(screen_name):
		open_popups.append(screen_name)

func close_popup(screen_name: String) -> void:
	var root := _native_root()
	if root != null and root.has_method("set_screen_visible"):
		root.call("set_screen_visible", screen_name, false)
	elif screens.has(screen_name):
		(screens[screen_name] as Control).visible = false
	open_popups.erase(screen_name)

func close_all_popups() -> void:
	for p in open_popups.duplicate():
		close_popup(p)

static func internal_markers_in(text: String) -> Array[String]:
	var hits: Array[String] = []
	for m in INTERNAL_MARKERS:
		if text.find(m) >= 0:
			hits.append(m)
	return hits

func notify(text: String) -> void:
	var hits := internal_markers_in(text)
	if not hits.is_empty():
		if not internal_text_violations.has(text):
			internal_text_violations.append(text)
		push_error("[gw2] 气泡文本里出现内部标记 %s：%s" % [str(hits), text])
		return
	toast.emit(text)

func changed() -> void:
	state_changed.emit()

func goto(screen_name: String) -> bool:
	return show_screen(screen_name)

# ------------------------------------------------------------------ 命令总线（全量委派 Rust GraphwarRootNode）

func command(cmd: String) -> void:
	if cmd == "":
		return
	var root := _native_root()
	if root != null and root.has_method("dispatch_button_command"):
		var actions: Array = root.call("dispatch_button_command", cmd)
		_apply_root_actions(actions)
		return
	notify("原生命令总线未就绪")

func connect_to(address: String) -> bool:
	var root := _native_root()
	if root == null or not root.has_method("live_connect_remote"):
		net_error = "原生联机运行时未就绪"
		return false
	pending_join_ip = address
	net_error = ""
	var ok := bool(root.call("live_connect_remote", address, true))
	if not ok:
		net_error = "地址不合法：%s" % address
	return ok

func _on_root_screen_changed(screen_name: String, is_popup_flag: bool) -> void:
	if not screens.has(screen_name):
		return
	if is_popup_flag:
		if screen_name == "DisconnectedPopUp":
			online = false
			open_popups.erase("ConnectingPopUp")
		if not open_popups.has(screen_name):
			open_popups.append(screen_name)
	else:
		current_screen = screen_name
		open_popups.clear()
		screen_shown.emit(screen_name)

func _on_root_match_ended(human_won: bool, winner_team: int, winner_byte: int) -> void:
	last_result = {
		"human_won": human_won,
		"winner_team": winner_team,
		"winner_byte": winner_byte,
	}

func report_match_result(human_won: bool, team_won: int) -> void:
	var byte := team_won if (team_won == 0 or team_won == 1) else 2
	last_result = {
		"human_won": human_won,
		"winner_team": team_won,
		"winner_byte": byte,
	}
	var root := _native_root()
	if root != null and root.has_method("update_end_game_pop_up"):
		var players_arr: Array = []
		var positions_arr: Array = []
		var has_t1 := false
		var has_t2 := false
		for i in state.players.size():
			var p: Dictionary = state.players[i]
			var team := int(p.get("team", 0))
			if not bool(p.get("is_bot", false)):
				if team == 0:
					has_t1 = true
				else:
					has_t2 = true
			var pid := int(p.get("player_id", i + 1))
			var sk_idx := int(p.get("skin", store.profile.skin))
			var fc_idx := int(p.get("face", store.profile.face))
			var ht_idx := int(p.get("hat", store.profile.hat))
			var skin_s := String(GwIcons.SKINS[clampi(sk_idx, 0, GwIcons.SKINS.size() - 1)]) if sk_idx >= 0 else "skins/robot"
			var face_s := String(GwIcons.FACES[clampi(fc_idx, 0, GwIcons.FACES.size() - 1)]) if fc_idx >= 0 else "faces/no_face"
			var hat_s := String(GwIcons.HATS[clampi(ht_idx, 0, GwIcons.HATS.size() - 1)]) if ht_idx >= 0 else "hats/no_hat"
			players_arr.append({
				"id": pid,
				"team": team,
				"skin": skin_s,
				"face": face_s,
				"hat": hat_s,
			})
			positions_arr.append({"id": pid, "team": team})
		if players_arr.is_empty():
			has_t1 = true
			players_arr.append({
				"id": 1,
				"team": 0,
				"skin": String(GwIcons.SKINS[clampi(store.profile.skin, 0, GwIcons.SKINS.size() - 1)]),
				"face": String(GwIcons.FACES[clampi(store.profile.face, 0, GwIcons.FACES.size() - 1)]),
				"hat": String(GwIcons.HATS[clampi(store.profile.hat, 0, GwIcons.HATS.size() - 1)]),
			})
			positions_arr.append({"id": 1, "team": 0})
		root.call("update_end_game_pop_up", {
			"winner_byte": byte,
			"has_local_team1": has_t1,
			"has_local_team2": has_t2,
			"players": players_arr,
			"positions": positions_arr,
		})
	open_popup("EndGamePopUp")

func _apply_root_actions(actions: Array) -> void:
	for item in actions:
		if not (item is Dictionary):
			continue
		var action: Dictionary = item
		var op := String(action.get("op", ""))
		match op:
			"show_screen":
				var screen := String(action.get("screen", ""))
				if screens.has(screen):
					current_screen = screen
					open_popups.clear()
					screen_shown.emit(screen)
			"show_pop_up":
				var popup := String(action.get("popup", ""))
				if screens.has(popup) and not open_popups.has(popup):
					open_popups.append(popup)
			"select_level":
				var n := GwCampaignControl.parse_level_key(String(action.get("key", "")))
				if n >= 0:
					campaign_selected_level = clampi(n, 0, GwCampaignControl.level_count() - 1)
			"start_level":
				var n := GwCampaignControl.parse_level_key(String(action.get("key", "")))
				if n >= 0:
					campaign_selected_level = clampi(n, 0, GwCampaignControl.level_count() - 1)
				state.reset_campaign(campaign_selected_level)
			"connect_remote":
				var addr := String(action.get("addr", ""))
				if not addr.is_empty():
					pending_join_ip = addr
			"stop_match":
				online = false
			"toggle_mute":
				store.muted = bool(action.get("muted", false))
				var root := _native_root()
				if root != null:
					_last_profile_counter = int(root.call("player_config_change_counter"))
			"sync_setup_state":
				_pull_setup_state_from_root()
			"backend_button":
				notify("未识别按钮命令：%s" % String(action.get("cmd", "")))

func _pull_setup_state_from_root() -> void:
	var root := _native_root()
	if root == null or not root.has_method("setup_state_snapshot"):
		return
	var snap: Dictionary = root.call("setup_state_snapshot")
	if not snap.is_empty():
		_sync_setup_state_from_root(snap)

func _sync_setup_state_from_root(snap: Dictionary) -> void:
	if not bool(snap.get("active_client", false)):
		return
	state.kind = GwGameState.Kind.LAN
	state.room_name = String(snap.get("room_name", "Graphwar Game"))
	state.locked = bool(snap.get("locked", false))
	state.axis_mode = int(snap.get("axis_mode", GwModes.AXIS_DEFAULT))
	state.function_mode = int(snap.get("function_mode", GwModes.FUNCTION_DEFAULT))
	state.turn_mode = int(snap.get("turn_mode", GwModes.TURN_DEFAULT))
	state.time_mode = int(snap.get("time_mode", GwModes.TIME_DEFAULT))
	var synced_players: Array[Dictionary] = []
	for item in Array(snap.get("players", [])):
		if not (item is Dictionary):
			continue
		var p: Dictionary = item
		var is_bot := bool(p.get("is_bot", false))
		var skin_idx := -1
		var face_idx := -1
		var hat_idx := -1
		if not is_bot:
			var sk_name := String(p.get("skin_name", ""))
			var fc_name := String(p.get("face_name", ""))
			var ht_name := String(p.get("hat_name", ""))
			skin_idx = GwIcons.SKINS.find("skins/" + sk_name)
			if skin_idx < 0:
				skin_idx = store.profile.skin
			face_idx = GwIcons.FACES.find("faces/" + fc_name) if fc_name != "no_face" else -1
			hat_idx = GwIcons.HATS.find("hats/" + ht_name) if ht_name != "no_hat" else -1
		synced_players.append({
			"player_id": int(p.get("player_id", 0)),
			"name": String(p.get("name", "Player")),
			"team": int(p.get("team", 0)),
			"is_bot": is_bot,
			"bot_tier": int(p.get("bot_tier", -1)),
			"soldiers": int(p.get("soldiers", 2)),
			"skin": skin_idx,
			"face": face_idx,
			"hat": hat_idx,
			"rank": int(p.get("rank", -1)),
		})
	state.players = synced_players
	changed()

# ------------------------------------------------------------------ 音频与档案同步（全部委托 Rust）

func is_muted() -> bool:
	var root := _native_root()
	if root != null and root.has_method("audio_effective_muted"):
		return bool(root.call("audio_effective_muted"))
	var bus := AudioServer.get_bus_index("Master")
	return bus >= 0 and AudioServer.is_bus_mute(bus)

func toggle_mute() -> void:
	command(GwCommands.TOGGLE_MUTE)

func _native_root() -> Node:
	var root := get_node_or_null("/root/GraphwarRootNode")
	if root != null and root.has_method("player_config_change_counter"):
		return root
	return null

func sync_profile() -> void:
	var root := _native_root()
	if root == null:
		return
	var counter := int(root.call("player_config_change_counter"))
	if _profile_synced and counter == _last_profile_counter:
		return
	_profile_synced = true
	_last_profile_counter = counter
	store.sync_from_root(root)

func _process(_delta: float) -> void:
	sync_profile()
	var root := _native_root()
	if root != null and root.has_method("live_client_active"):
		var active := bool(root.call("live_client_active"))
		var st := int(root.call("live_game_state_byte"))
		online = active and int(root.call("app_mode")) == 2 and st >= 1 and st <= 6
		var reason := String(root.call("live_last_disconnect_reason"))
		if not reason.is_empty():
			net_error = reason
