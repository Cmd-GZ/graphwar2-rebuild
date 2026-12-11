extends Node
## App —— 全局单例（autoload）。
##
## 职责划分（对照原版，见 docs/108 §2）：
##   * 原版：`GraphwarRootNode`（Rust）持有 15 个界面、按 `GraphwarButton.input_text`
##     分发命令、维护房间/玩家/模式状态。
##   * 本项目：`App` 做同一件事，只不过用 GDScript + 明写的命令表（`commands.gd`）。
##     真正的规则计算仍然交给 Rust 内核（`core_bridge.gd` 是接缝）。
##   * 音频：由 `/root/GraphwarRootNode` 持有的实时 Rust `GodotAudioControl` 直接接管
##     （5 个静态音量资源槽 `-15/-15/-15/0/-5 dB`、`humm.wav` 流式生成器与 `Master` 总线
##     `muted | hidden_muted` 静音和 `MuteButton` 图标同步）。

signal screen_shown(screen_name: String)
signal toast(text: String)
signal state_changed

## 7 个"基础界面"：同一时刻只显示一个。
## **屏名从 Rust 取**（T67 台账 A02）：`graphwar_root_node::Screen` 的 15 个名字带 `.rodata`
## 地址与长度立即数（逐位）。"基础屏 vs 弹窗"的**划分是我方的**（推断：原版 `0x3af850`
## 对 15 个屏一视同仁），依据只是名字形状。
var BASE_SCREENS: Array = GwRootNode.base_screen_names()

## 8 个"弹窗"：叠加在基础界面之上。
## ⚠️ 与原版 15 槽屏表**两处对不上**（T67 发现，`docs/06-verification.md` (6-118.6)，本轮不改）：
## ① 原版是 `ConfirmPlay`(0x1bdb0d,11 B) + `ExitPopUp`(0x1bdb18,9 B) **两个相邻槽**
## （合起来 = `"ConfirmPlayExitPopUp"` 20 B = `0x3b3783` 的长度立即数 `0x14`），我方当一个屏；
## ② `ChatPopUp` 原版 15 槽里没有（全库也没有对应 `.rodata` 名字）—— 我方自造。
var POPUPS := [
	"ChatPopUp", "JoinIpPopUp", "ConnectingPopUp", "DisconnectedPopUp",
	"JoinLevelPopUp", "AddBotPopUp", "EndGamePopUp", "ConfirmPlayExitPopUp",
]

var store: GwStore
var state: GwGameState

var screens := {}
var current_screen := ""
var open_popups: Array[String] = []

## 联机大厅的"本地/公网"开关（观测：ShowLocalButton 默认选中，docs/92 §4.4）。
var room_list_mode := "local"
## 当前在 JoinLevelPopUp 里预览的关卡号。
var campaign_selected_level := 0
## JoinIpPopUp 里最后一次输入的地址。
var pending_join_ip := ""
## 最近一局的胜负（由 PlayScreen 调 report_match_result 写入，结算框读它）。
var last_result := {}
## 自检/自动化模式标记（headless 下有些交互要跳过）。**不再用来跳过联机**：
## 连接是真的 TCP（见 `docs/134`），自检里也走同一条路径。
var automation := false

# ---------------------------------------------------------------- 联机层（docs/134）
#
# 原版的联机在 Rust 侧（`graphwar_backend.rs` 15 个方法 + `graphwar_client_connection_handler.rs`），
# 本项目把它做成 `client/src/net/` 里的一组 GDScript（`App.net`）：
#   lan / broker / session 三通道，分帧一律 `u16` 大端 + JSON（`docs/24` §1）。
## 联机层。`_ready` 里建；为空说明没建起来（所有联机分支会走"不可用"）。
var net: GwNet
## 当前是否在**联机对局**里。置真的唯一入口是 `GwNet.joined`。
var online := false
## 联机对局里服务端那份快照（`GwNetSession.snapshot()`）。
##
## ⚠️ PlayScreen 目前**还没有**读它：它的士兵/障碍是按本地规则摆的
## （`play_screen.gd::begin_match` 里"非战役 ⇒ 没有障碍"那条注释）。联机要真正同屏，
## PlayScreen 侧需要改读这个字典 —— 交接内容在 `docs/134` §6。
var online_room := {}
## 最近一次联机错误（人话；自检与排障读它，不显示在界面上）。
var net_error := ""

## 本机开着的房间（`{}` = 没开）。
##
## # 为什么要单独一个对象（docs/144 §1）
##
## 原版的大厅列表**不是缓存**：`GraphwarLanVBox::process` 每帧从两个活的数据源
## （`GraphwarLanBroadcasterV6` / `GraphwarServerBrokerHandler` 各自的 `GameInfo` 表）
## 里重取一次，取不到就把那一行删掉。我们这一侧没有广播器（`src/` 不动，`docs/134`），
## 所以"自己的房间"只能由这个对象代表；它的生命周期就是原版
## `start_lan_broadcaster()` / `stop_lan_broadcaster()` 的生命周期：
## `create_game` 时开、离开大厅或对局时收（`exit_lan_lobby` 那一支会
## `stop_lan_broadcaster() + stop_server_broker_handler()`，见 docs/144 §1）。
##
## **以前没有这个对象**：大厅直接用 `state.players` 拼一行"我的房间"，而 `state.players`
## 是**对局状态**、退出对局时不清 ⇒ 上一把的房间一直挂在列表里（用户实测 bug）。
var local_room := {}

func _ready() -> void:
	store = GwStore.new()
	store.load_all()
	state = GwGameState.new()
	state.reset_lan()
	automation = OS.get_cmdline_user_args().has("--selftest") or OS.get_cmdline_user_args().has("--dump-tree")
	_install_net()

# ------------------------------------------------------------------ 联机层

## 建联机层并接三条通道（`client/src/net/`）。
##
## LAN 发现一启动就绑 UDP 42968（原版的观测端口）。**绑定失败不算错**：
## 同一台机器再开一个客户端 / 原版客户端正在跑，都会占住这个端口，
## 那时只是"发现不到房间"，手动 Join IP 仍然可用（`docs/134` §5）。
func _install_net() -> void:
	net = GwNet.new()
	add_child(net)
	net.joined.connect(_on_net_joined)
	net.join_failed.connect(_on_net_join_failed)
	net.disconnected.connect(_on_net_disconnected)
	net.game_started.connect(_on_net_game_started)
	net.ended.connect(_on_net_ended)
	net.rooms_changed.connect(_on_net_rooms_changed)
	var err := net.lan_listen(GwLanDiscovery.DEFAULT_PORT)
	if err != OK:
		print("[gw2/net] LAN 发现未启用：%s" % String(net.lan.last_error))

# ------------------------------------------------------------------ 注册与路由

func register_screen(screen_name: String, node: Control) -> void:
	screens[screen_name] = node
	node.visible = false

func is_popup(screen_name: String) -> bool:
	return POPUPS.has(screen_name)

## 切到某个基础界面。**决策与节点可见性写入在 Rust**：
## `/root/GraphwarRootNode.show_screen` 直接执行原版 `0x3af850`（`apply_show_screen`）
## 遍历 `ScreensControl` 屏表写 `set_visible`；仅在无原生根节点的独立测试下退回 `GwRootNode.show_plan`。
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
	_on_screen_entered(screen_name)
	screen_shown.emit(screen_name)
	return true

func open_popup(screen_name: String) -> void:
	if not screens.has(screen_name):
		push_error("[gw2] 未知弹窗：%s" % screen_name)
		return
	if screen_name == "EndGamePopUp":
		_update_native_endgame_popup()
	var root := _native_root()
	if root != null and root.has_method("show_pop_up"):
		root.call("show_pop_up", screen_name)
	else:
		(screens[screen_name] as Control).visible = true
	if not open_popups.has(screen_name):
		open_popups.append(screen_name)
	_on_screen_entered(screen_name)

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

func _on_screen_entered(screen_name: String) -> void:
	var node: Control = screens.get(screen_name)
	if node != null and node.has_method("on_enter"):
		node.call("on_enter")

## 用户可见文本里**不许**出现内部标记。这类事故已经出现过三次
## （`advertisement slot — disabled in this build`、`战役第 0 关（占位关卡数据…）`、
## 联机大厅底部那句 `公网房间列表来源未知（docs/92 §8）`），所以做成运行期自检：
## 每条气泡在发出前先扫一遍，命中就**不发**、记进 `internal_text_violations` 并报错。
## 自检里断言这个列表为空（`selftest.gd`），于是"往气泡里写内部说明"会当场 fail。
const INTERNAL_MARKERS := ["docs/", "§", "TODO", "占位", "未观测", "原版"]

## 本次进程里被拦下的气泡（去重、保序）。自检断言为空。
static var internal_text_violations: Array[String] = []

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

## 供界面读取"我要刷新的数据变了"。
func changed() -> void:
	state_changed.emit()

func goto(screen_name: String) -> bool:
	return show_screen(screen_name)

# ------------------------------------------------------------------ 命令总线

## 唯一的命令入口。原生 `GraphwarButton` 已由 Rust `ButtonManager` 直接投递给
## `/root/GraphwarRootNode` 并在 `_process` 中经 39 + 2 命令总线派发；本方法供尚未迁回
## Rust 的界面与自检脚本以同步方式调用同一条原生 Rust 命令总线。
func command(cmd: String) -> void:
	if cmd == "":
		return
	# 键盘：只在 PlayScreen 有意义（原版由 Rust 的 GraphwarFunctionInput 处理）
	if current_screen == "PlayScreen" and _is_keypad_key(cmd):
		var play: Control = screens.get("PlayScreen")
		if play != null and play.has_method("key_input"):
			play.call("key_input", cmd)
		return
	var root := _native_root()
	if root != null and root.has_method("dispatch_button_command"):
		var actions: Array = root.call("dispatch_button_command", cmd)
		_apply_root_actions(actions)
		return
	_dispatch_backend_button(cmd)

## 供 Rust `GraphwarRootNode::LiveCommandBusHost::on_is_leader_local` 同步查询：
## 纯字段读，绝不回查 `/root/GraphwarRootNode`（杜绝 gdext 重入借用）。
func _on_root_is_leader_local() -> bool:
	return not online

const _ADD_BOT_STRENGTHS := [3, 10, 25, 100, 250, 1000]

## 消费由 Rust `GraphwarRootNode` 在释放借用后产出的过渡桥动作（Batch 3B/3C 与 Wave 4 未迁屏）。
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
					_on_screen_entered(screen)
					screen_shown.emit(screen)
			"show_pop_up":
				var popup := String(action.get("popup", ""))
				if screens.has(popup):
					if not open_popups.has(popup):
						open_popups.append(popup)
					_on_screen_entered(popup)
			"select_level":
				var n := GwCampaignControl.parse_level_key(String(action.get("key", "")))
				if n >= 0:
					campaign_selected_level = clampi(n, 0, GwCampaignControl.level_count() - 1)
			"start_level":
				var n := GwCampaignControl.parse_level_key(String(action.get("key", "")))
				if n >= 0:
					campaign_selected_level = clampi(n, 0, GwCampaignControl.level_count() - 1)
				_start_level()
			"create_game":
				sync_profile()
				state.reset_lan()
				state.add_human(store.profile.name, store.profile.skin, store.profile.face, store.profile.hat)
				_open_local_room()
				changed()
				show_screen("GameSetup")
			"connect_remote":
				var addr := String(action.get("addr", ""))
				if not addr.is_empty():
					pending_join_ip = addr
					close_popup("JoinIpPopUp")
					connect_to(addr)
			"stop_match":
				var play: Control = screens.get("PlayScreen")
				if play != null and play.has_method("end_match"):
					play.call("end_match")
				if net != null:
					net.leave()
				online = false
				online_room = {}
				close_local_room()
				if current_screen == "LanLobby":
					_refresh("LanLobby")
			"start_lan_and_broker":
				if current_screen == "LanLobby":
					_refresh("LanLobby")
			"stop_lan_and_broker":
				if net != null:
					net.stop_broker()
				close_local_room()
			"add_bot":
				var strength := int(action.get("strength", 3))
				var tier := _ADD_BOT_STRENGTHS.find(strength)
				if tier >= 0:
					_add_bot(tier)
			"toggle_mute":
				var muted := bool(action.get("muted", false))
				store.muted = muted
				var root := _native_root()
				if root != null:
					_last_profile_counter = int(root.call("player_config_change_counter"))
			"toggle_names":
				var play: Control = screens.get("PlayScreen")
				if play != null and play.has_method("sync_show_names_from_root"):
					play.call("sync_show_names_from_root", bool(action.get("show_names", true)))
			"toggle_view_functions":
				var play: Control = screens.get("PlayScreen")
				if play != null and play.has_method("sync_widgets_from_root"):
					play.call("sync_widgets_from_root")
			"replay_update":
				pass
			"backend_button":
				_dispatch_backend_button(String(action.get("cmd", "")))

## 处理由原版命令总线兜底给未迁后端/过渡屏的按钮命令（Wave 4 迁完后随过渡层一起退役）。
func _dispatch_backend_button(cmd: String) -> void:
	if current_screen == "PlayScreen" and _is_keypad_key(cmd):
		var play: Control = screens.get("PlayScreen")
		if play != null and play.has_method("key_input"):
			play.call("key_input", cmd)
		return
	match cmd:
		GwCommands.SHOW_LOCAL:
			room_list_mode = "local"
			_refresh("LanLobby")
		GwCommands.SHOW_GLOBAL:
			room_list_mode = "global"
			if net != null:
				net.browse_global()
			_refresh("LanLobby")
		GwCommands.LOCK_GAME:
			state.locked = not state.locked
			_refresh("GameSetup")
		GwCommands.START_GAME:
			_start_game()
		GwCommands.TOGGLE_CHAT:
			if open_popups.has("ChatPopUp"):
				close_popup("ChatPopUp")
			else:
				open_popup("ChatPopUp")
		GwCommands.FIRE:
			_play_call("fire")
		GwCommands.PLAY_REPLAY:
			_play_replay()
		_:
			notify("这个按钮还没有接上")

func _is_keypad_key(cmd: String) -> bool:
	var keys := [
		"C", "π", "e", "1", "2", "3", "4", "5", "6", "7", "8", "9", "0", ".", "(", ")",
		"+", "-", "*", "/", "^", "x", "y", "y'", "abs(", "ln(", "sqrt(", "sin(", "cos(",
		"tan(", "exp(", "⌫", "⌦", "←", "→", "⇤", "⇥", "e",
	]
	return keys.has(cmd)

# ------------------------------------------------------------------ 各命令的实现

## 开一间本机房间。`create_game` 调它。
func _open_local_room() -> void:
	local_room = {
		"room_name": state.room_name,
		"address": "",
		"game_state": "Setup",
	}

## 收掉本机房间（原版 `stop_lan_broadcaster()` 的等价物）。幂等。
func close_local_room() -> void:
	local_room = {}

## 大厅要画的那一行"我的房间"。**人数是实时读的**（原版每帧从 `GameInfo` 重取，
## 不是建表时拍一张快照 —— docs/144 §3）。返回 `{}` = 没开房间。
func local_room_row() -> Dictionary:
	if local_room.is_empty():
		return {}
	var row := local_room.duplicate()
	row["players"] = state.players.size()
	return row

func _refresh(screen_name: String) -> void:
	var node: Control = screens.get(screen_name)
	if node != null and node.has_method("on_enter"):
		node.call("on_enter")

func _add_bot(tier: int) -> void:
	if state.players.size() >= (GwGameState.MAX_PLAYERS_PER_TEAM * 2):
		notify("玩家/机器人已满（每队 %d）" % GwGameState.MAX_PLAYERS_PER_TEAM)
		return
	state.add_bot(tier)
	changed()
	close_popup("AddBotPopUp")
	_refresh("GameSetup")
	notify("加入 %s（档 %d）" % [GwGameState.BOT_NAMES[clampi(tier, 0, 5)], tier])

func _start_game() -> void:
	if not state.can_start():
		# 原版行为：不加 Bot 直接 Start 会**静默无操作**（docs/22 §5.1）。
		# 这里保留"不开始"，但额外给一句提示（有意偏离，写在 docs/108 §7）。
		notify("至少还需要一个对手：先加一个 Bot")
		return
	_begin_match()

func _start_level() -> void:
	sync_profile()
	var lv := GwCampaignControl.clamped_level(campaign_selected_level)
	if not store.is_level_unlocked(int(lv.index)):
		notify("第 %d 关尚未解锁" % int(lv.index))
		return
	state.reset_campaign(int(lv.index))
	state.axis_mode = int(lv.axis)
	state.function_mode = int(lv.function)
	state.turn_mode = int(lv.turn)
	state.time_mode = int(lv.time)
	# 士兵数与 Bot 难度档**来自真数据**（docs/118 §7.1 的 S/C/R 三源对照表）：
	# 前 16 关的对手关（5/9/11/14/15/18/19/20）各 1 个 Bot，档位 0/2/3/3/4/3/3/4；
	# 其余关卡没有对手，只有靶子（靶子由 PlayScreen 绘制）。
	state.add_human(store.profile.name, store.profile.skin, store.profile.face, store.profile.hat)
	state.players[state.players.size() - 1]["soldiers"] = int(lv.soldiers)
	if int(lv.bot_tier) >= 0:
		state.add_bot(int(lv.bot_tier))
	close_popup("JoinLevelPopUp")
	_begin_match()

func _begin_match() -> void:
	show_screen("PlayScreen")
	var play: Control = screens.get("PlayScreen")
	if play != null and play.has_method("begin_match"):
		play.call("begin_match")

func _play_call(method: String) -> void:
	var play: Control = screens.get("PlayScreen")
	if play != null and play.has_method(method):
		play.call(method)
	else:
		notify("当前不在对局里")

func _play_toggle(method: String) -> void:
	_play_call(method)

func _play_replay() -> void:
	var lobby: Control = screens.get("ReplayLobby")
	if lobby != null and lobby.has_method("selected_replay"):
		state.reset_replay(lobby.call("selected_replay"))
	_begin_match()

# ------------------------------------------------------------------ 联机：加入一台服务器

## 连一台对局服务器（`host:port`）。返回 false = 地址不合法或联机层没建起来。
##
## 大厅里点房间条目的 Join 以及 `JoinIpPopUp`（Rust 校验 `SocketAddr` 后发出的
## `connect_remote` 动作）都走这里。
func connect_to(address: String) -> bool:
	var parsed := GwNet.split_host_port(address)
	if parsed.is_empty():
		notify("地址要写成 host:port")
		return false
	if net == null:
		notify("联机层不可用")
		return false
	# 去连别人的房间 = 自己不再开房（原版 `stop_server()` + `stop_lan_broadcaster()`
	# 就在 `start_client_to_*` 之前，docs/144 §1）。
	close_local_room()
	pending_join_ip = address
	net_error = ""
	close_popup("DisconnectedPopUp")
	open_popup("ConnectingPopUp")
	net.join(String(parsed["host"]), int(parsed["port"]))
	return true


# ---------------------------------------------------------------- 联机：信号处理

## 握手完成。把服务端那份房间状态搬进 `state`，然后照常进对局界面。
##
## 搬什么、为什么：
## * 四个模式串（`EveryUnit` / `NormalFunction` / `SequentialTurns` / `Timer1m` …）
##   是**服务端说了算**（`docs/33` §1 的状态同步就是干这个的）；
## * 玩家表从 `SoldierInfo` + `TeamInfo` 反推（`docs/24` §3 的实体分配）；
## * 名字/皮肤/段位要 `NameInfo`/`SkinGraphicsInfo` 才有 —— 我们的服务端**没实现**
##   这一层（`docs/33` §4），所以名字退化成 `Player <id>`（第一个用本机档案名）。
func _on_net_joined() -> void:
	close_popup("ConnectingPopUp")
	online = true
	net_error = ""
	print("[gw2/net] joined %s (connection_id=%d)" % [
		pending_join_ip, net.session.my_connection_id if net.session != null else -1])
	_sync_state_from_net()
	_begin_match()


func _on_net_game_started() -> void:
	if not online:
		return
	# 开局那一批（障碍/士兵/位置/轮到谁）到齐后再刷一次状态。
	# PlayScreen 不在本轮改动范围内，所以这里用**它已有的** `begin_match()` 重建战场；
	# 服务器下发的坐标要真正同屏，还得 PlayScreen 侧改读 `online_room`（docs/134 §6）。
	_sync_state_from_net()
	if current_screen == "PlayScreen":
		var play: Control = screens.get("PlayScreen")
		if play != null and play.has_method("begin_match"):
			play.call("begin_match")


func _on_net_join_failed(reason: String) -> void:
	online = false
	online_room = {}
	net_error = reason
	print("[gw2/net] join failed: %s" % reason)
	close_popup("ConnectingPopUp")
	open_popup("DisconnectedPopUp")


func _on_net_disconnected(reason: String) -> void:
	online = false
	online_room = {}
	net_error = reason
	print("[gw2/net] disconnected: %s" % reason)
	close_popup("ConnectingPopUp")
	open_popup("DisconnectedPopUp")
	if current_screen == "PlayScreen":
		var play: Control = screens.get("PlayScreen")
		# **断线**这条路：原版 `GraphwarRootNode::process` 只做 `GraphwarGameClient::disconnect()` +
		# 写 `DisconnectedLabel` + 显示 `DisconnectedPopUp`，**不重算版式**；但它带来的两个可见
		# 后果必须复现 —— 平面绘制闸门关掉（棋盘 3 px 黑框不再画）+ 顶栏 ∨ 保持原判据
		# （`docs/06-verification.md` (6-161.3)）。所以先通知播放屏，再走我方自己的收摊（`end_match()`）。
		if play != null and play.has_method("on_net_disconnected"):
			play.call("on_net_disconnected")
		if play != null and play.has_method("end_match"):
			play.call("end_match")


## 服务端发 `GameStateInfo{game_state:"EndingGame"}`：**正常结束**，不是断线
## （`src/graphwar_game_server.rs` 在它之后才关连接）。所以这条路上**不**走
## `_on_net_disconnected()`（那条路会弹 `DisconnectedPopUp` 并 `end_match()` 拆掉战场，
## 而原版这一屏底下那一屏是**留着**的：面板不压暗背景、`docs/06-verification.md` (6-68.4) 面板外只差 0.67 %）。
##
## 三件事，顺序有讲究（`docs/06-verification.md` (6-77)）：
## ① **先**算胜负写进 `last_result`（`EndGamePopUp.on_enter()` 读它）；
## ② 打开结算框 —— 原版收到收场三条之后画的就是它（真机真帧，`docs/06-verification.md` (6-68.4)）；
## ③ 音效（胜/负各一）；**不**动战场、**不**关连接（会话自己会在正常结束后忽略对端关闭，
##    `GwNet._on_session_closed()`）。
func _on_net_ended(reason: String) -> void:
	print("[gw2/net] match ended (%s)" % reason)
	online = false
	last_result = online_result()
	# 诊断行（复跑时从 `game.log` 就能读到这一局的判据与结论，不用猜）：
	print("[gw2/net] 收场判据：Team1 有活体=%s / Team2 有活体=%s ⇒ 胜方字节 %d（0=Team1、1=Team2、2=没人赢）；我方队 %d ⇒ %s" % [
		bool(last_result.get("alive_team1", false)), bool(last_result.get("alive_team2", false)),
		int(last_result.get("winner_byte", -1)), int(last_result.get("human_team", -1)),
		"我方获胜" if bool(last_result.get("human_won", false)) else "我方未获胜"])
	open_popup("EndGamePopUp")

func online_result() -> Dictionary:
	var room := {}
	var my_pid := -1
	var my_conn := -1
	if net != null and net.session != null:
		room = net.session.room
		my_pid = net.session.my_player_id
		my_conn = net.session.my_connection_id
	var alive := {0: false, 1: false}
	var entities: Dictionary = room.get("entities", {})
	for eid in entities:
		var e: Dictionary = entities[eid]
		if not bool(e.get("alive", true)):
			continue
		var t := int(e.get("team", 0))
		if alive.has(t):
			alive[t] = true
	var t1 := bool(alive[0])
	var t2 := bool(alive[1])
	var byte := _winner_byte(t1, t2, t1 and t2)
	var team := byte if (byte == 0 or byte == 1) else -1
	var human_team := _online_human_team(room, my_pid)
	var has_local_t1 := false
	var has_local_t2 := false
	var players: Dictionary = room.get("players", {})
	if my_pid >= 0 and players.has(my_pid):
		var pt := int((players[my_pid] as Dictionary).get("team", -1))
		if pt == 0:
			has_local_t1 = true
		elif pt == 1:
			has_local_t2 = true
	elif my_conn >= 0:
		for pid in players:
			var p: Dictionary = players[pid]
			if int(p.get("connection_id", -1)) != my_conn:
				continue
			var pt := int(p.get("team", -1))
			if pt == 0:
				has_local_t1 = true
			elif pt == 1:
				has_local_t2 = true
	return {
		"human_won": team >= 0 and team == human_team,
		"winner_team": team,
		"winner_byte": byte,
		"human_team": human_team,
		"has_local_team1": has_local_t1,
		"has_local_team2": has_local_t2,
		"tie": byte == 2,
		"online": true,
		"alive_team1": t1,
		"alive_team2": t2,
	}

## 胜方字节（`0` = Team1、`1` = Team2、`2` = 没人赢），直接委托 `/root/GraphwarRootNode`（`turnstate::winner_byte`）。
func _winner_byte(t1_alive: bool, t2_alive: bool, turn_limit_set: bool) -> int:
	var root := _native_root()
	if root != null and root.has_method("end_game_winner_byte"):
		return int(root.call("end_game_winner_byte", t1_alive, t2_alive, turn_limit_set))
	push_error("[gw2] 缺 /root/GraphwarRootNode.end_game_winner_byte")
	return -1

## "我在哪一队"。`PlayerInfo{player_id, connection_id}` 给了我方自己的 player id
## （本剧本 229 / Team1，`fixtures/frame_endgame_events.txt` 的 phase1），拿它在玩家表里
## 查队；服务端不发 `PlayerInfo` 时退回 `match_summary()` 的老口径（第一个玩家），
## 那是**降级**，不是第二套判据。
func _online_human_team(room: Dictionary, my_pid: int) -> int:
	var players: Dictionary = room.get("players", {})
	if my_pid >= 0 and players.has(my_pid):
		return int((players[my_pid] as Dictionary).get("team", 0))
	var ids: Array = players.keys()
	ids.sort()
	if not ids.is_empty():
		return int((players[ids[0]] as Dictionary).get("team", 0))
	return 0


func _on_net_rooms_changed(_mode: String) -> void:
	if current_screen == "LanLobby":
		_refresh("LanLobby")


## 把 `GwNetSession.room` 搬到 `state`（并留一份快照给 PlayScreen 侧）。
func _sync_state_from_net() -> void:
	sync_profile()
	if net == null or net.session == null:
		return
	var room: Dictionary = net.session.room
	online_room = net.session.snapshot()
	state.reset_lan()
	var room_name := String(room.get("room_name", ""))
	state.room_name = room_name if not room_name.is_empty() else "Graphwar Game"
	state.axis_mode = GwNetSession.axis_mode_index(String(room.get("axis_mode", "")))
	state.function_mode = GwNetSession.function_mode_index(String(room.get("function_mode", "")))
	state.turn_mode = GwNetSession.turn_mode_index(String(room.get("turn_mode", "")))
	state.time_mode = GwNetSession.time_mode_index(String(room.get("time_mode", "")))
	var players: Dictionary = room.get("players", {})
	var ids := players.keys()
	ids.sort()
	var first := true
	for pid in ids:
		var p: Dictionary = players[pid]
		var team := int(p.get("team", 0))
		var soldiers := maxi((p.get("soldiers", []) as Array).size(), 1)
		state.players.append({
			"name": store.profile.name if first else "Player %d" % int(pid),
			"team": team,
			"is_bot": false,
			"bot_tier": -1,
			"soldiers": soldiers,
			"skin": int(team) * 3,
			"face": -1,
			"hat": -1,
			"player_id": int(pid),
			"connection_id": int(p.get("connection_id", -1)),
		})
		first = false
	if state.players.is_empty():
		# 服务端还没告诉我们有谁（没开局）：先放自己一个，保证对局界面能建起来。
		state.add_human(store.profile.name, store.profile.skin, store.profile.face, store.profile.hat)
	changed()

# ------------------------------------------------------------------ 音频（全部委托 Rust GodotAudioControl）

## 当前是否有效静音（直接读 `/root/GraphwarRootNode.audio_effective_muted()`，即 `muted | hidden_muted`）。
func is_muted() -> bool:
	var root := _native_root()
	if root != null and root.has_method("audio_effective_muted"):
		return bool(root.call("audio_effective_muted"))
	var bus := AudioServer.get_bus_index("Master")
	return bus >= 0 and AudioServer.is_bus_mute(bus)

## 切静音：直接委派给原生 Rust `GraphwarRootNode` 命令总线（`toggle_mute`）。
func toggle_mute() -> void:
	command(GwCommands.TOGGLE_MUTE)

## 原版共享 `GraphwarRootNode`（`/root/GraphwarRootNode`）上的玩家档案同步状态。
var _profile_synced := false
var _last_profile_counter := -1

func _native_root() -> Node:
	var root := get_node_or_null("/root/GraphwarRootNode")
	if root != null and root.has_method("player_config_change_counter"):
		return root
	return null

## 把 `/root/GraphwarRootNode` 持有的共享 `GraphwarPlayerConfig` 同步到 `store.profile`/`store.muted`。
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

## 根节点档案计数器轮询（音频静音已由 Rust `GodotAudioControl` 单一权威驱动）。
func _process(_delta: float) -> void:
	sync_profile()

# ------------------------------------------------------------------ 对局结果（委托 Rust GodotEndGamePopUpHost）

## 由 PlayScreen 在"一方全灭"时调用；战役模式下推进解锁并经 Rust `GodotEndGamePopUpHost` 填充 `EndGamePopUp`。
func report_match_result(human_won: bool, team_won: int) -> void:
	var byte := team_won if (team_won == 0 or team_won == 1) else 2
	last_result = {
		"human_won": human_won,
		"winner_team": team_won,
		"winner_byte": byte,
	}
	if state.kind == GwGameState.Kind.CAMPAIGN and human_won:
		store.mark_completed(state.level_index)
		notify("第 %d 关通关，已解锁第 %d 关" % [state.level_index, state.level_index + 1])
	open_popup("EndGamePopUp")

## 组装原版 `update_end_game_pop_up` 所需的最小玩家/实体表并交由 `/root/GraphwarRootNode` 落地到 `EndGamePopUp` 节点树。
func _update_native_endgame_popup() -> void:
	var root := _native_root()
	if root == null or not root.has_method("update_end_game_pop_up"):
		return
	root.call("update_end_game_pop_up", _endgame_payload())

func _endgame_payload() -> Dictionary:
	var winner_team := int(last_result.get("winner_team", 0))
	var default_byte := winner_team if (winner_team == 0 or winner_team == 1) else 2
	var winner_byte := int(last_result.get("winner_byte", default_byte))
	var is_online_end := net != null and net.session != null and bool(last_result.get("online", false))
	var players_arr: Array = []
	var positions_arr: Array = []
	var has_local_t1 := false
	var has_local_t2 := false

	if is_online_end:
		var room: Dictionary = net.session.room
		var players_map: Dictionary = room.get("players", {})
		var look: Dictionary = room.get("look", {})
		var ids: Array = players_map.keys()
		ids.sort()
		for pid in ids:
			var p: Dictionary = players_map[pid]
			var soldiers: Array = p.get("soldiers", [])
			var got := {}
			for eid in soldiers:
				if look.has(int(eid)):
					got = look[int(eid)]
					break
			if got.is_empty() and look.has(int(pid)):
				got = look[int(pid)]
			players_arr.append({
				"id": int(pid),
				"team": int(p.get("team", 0)),
				"skin": _short_look_name(String(got.get("skin", "")), "skins/", "yellow"),
				"face": _short_look_name(String(got.get("face", "")), "faces/", "regular_eyes"),
				"hat": _short_look_name(String(got.get("hat", "")), "hats/", "soldier_helmet"),
			})
		var entities_map: Dictionary = room.get("entities", {})
		var eids: Array = entities_map.keys()
		eids.sort()
		for eid in eids:
			var e: Dictionary = entities_map[eid]
			var got: Dictionary = look.get(int(eid), {})
			var is_target := String(e.get("kind", "")) == "target"
			positions_arr.append({
				"id": int(eid),
				"team": int(e.get("team", 0)),
				"skin": _short_look_name(String(got.get("skin", "")), "skins/", "target" if is_target else "yellow"),
				"face": _short_look_name(String(got.get("face", "")), "faces/", "" if is_target else "regular_eyes"),
				"hat": _short_look_name(String(got.get("hat", "")), "hats/", "" if is_target else "soldier_helmet"),
			})
		has_local_t1 = bool(last_result.get("has_local_team1", false))
		has_local_t2 = bool(last_result.get("has_local_team2", false))
	else:
		for i in state.players.size():
			var p: Dictionary = state.players[i]
			var t := int(p.get("team", 0))
			if not bool(p.get("is_bot", false)):
				if t == 0:
					has_local_t1 = true
				elif t == 1:
					has_local_t2 = true
			var skin_short := ""
			if int(p.get("skin", -1)) >= 0:
				skin_short = _short_look_name(GwIcons.path_for("skin_%d" % int(p.skin)), "skins/", "yellow")
			else:
				skin_short = "bot_%d" % int(p.get("bot_tier", 0))
			var face_short := _short_look_name(GwIcons.path_for("face_%d" % int(p.face)), "faces/", "") if int(p.get("face", -1)) >= 0 else ""
			var hat_short := _short_look_name(GwIcons.path_for("hat_%d" % int(p.hat)), "hats/", "") if int(p.get("hat", -1)) >= 0 else ""
			players_arr.append({
				"id": i + 1,
				"team": t,
				"skin": skin_short,
				"face": face_short,
				"hat": hat_short,
			})
		if state.kind == GwGameState.Kind.CAMPAIGN:
			positions_arr.append({
				"id": 1000,
				"team": 1,
				"skin": "target",
				"face": "",
				"hat": "",
			})
		if last_result.has("has_local_team1"):
			has_local_t1 = bool(last_result.get("has_local_team1", false))
		if last_result.has("has_local_team2"):
			has_local_t2 = bool(last_result.get("has_local_team2", false))

	return {
		"winner_byte": winner_byte,
		"has_local_team1": has_local_t1,
		"has_local_team2": has_local_t2,
		"players": players_arr,
		"positions": positions_arr,
	}

static func _short_look_name(raw: String, prefix: String, fallback: String) -> String:
	var s := raw.strip_edges()
	if s.begins_with(prefix):
		s = s.substr(prefix.length())
	return s if not s.is_empty() else fallback
