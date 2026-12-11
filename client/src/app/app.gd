extends Node
## App —— 全局单例（autoload）。
##
## 职责划分（对照原版，见 docs/108 §2）：
##   * 原版：`GraphwarRootNode`（Rust）持有 15 个界面、按 `GraphwarButton.input_text`
##     分发命令、维护房间/玩家/模式状态。
##   * 本项目：`App` 做同一件事，只不过用 GDScript + 明写的命令表（`commands.gd`）。
##     真正的规则计算仍然交给 Rust 内核（`core_bridge.gd` 是接缝）。
##   * 音频：`GwAudio`（`client/src/audio/gw_audio.gd`）是本节点的子节点，`App.audio`。
##     `App` 负责两件事：**静音的双向同步**（`store.muted` ↔ Master 总线）和
##     **把已知的时机分发给播放层**。事件↔音效的原版映射**仍未确定**（`docs/111` §5.1、
##     `docs/128` §3），所以下面凡是"哪个动作放哪个音"的接线都打了
##     `PENDING_MAPPING` 标记并在 `docs/128` §4 逐条注明"**自定，非原版**"。

signal screen_shown(screen_name: String)
signal toast(text: String)
signal state_changed
## 播放层真的播出了一个音效（自检/证据链用；不代表原版在这里放过这个音）。
signal sfx_played(sound: String, slot: String)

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
## 播放层（`client/src/audio/gw_audio.gd`）。全局只有这一个实例。
var audio: GwAudio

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

# ---------------------------------------------------------------- 音频接线
#
# ⚠️ **原版的"事件↔音效"映射是未知的**（`docs/111` §5.1）。本轮的补充证据只到
# "`0x4bf090` 是 `effect_info_event`（tag 44）的处理函数，按 `event[+0x20]`（= `effect_type`）
# 四臂分派"（`docs/128` §3），**证不到**哪个 `effect_type` 落哪个音效。
#
# 所以下面这三条是**本客户端自己的接线**（`docs/128` §4 表里逐条标 "自定/推断，非原版"）：
# 它们只为"让音频链路真的跑起来并可被验证"，一旦原版映射解出来就按表替换。
# 任何一条都不许在文档里写成"原版行为"。
const PENDING_MAPPING := true         # 恒为 true：提醒读者这些接线还没有原版依据
const SFX_FIRE := "explosion"         # 开火（一次 fire 内就结算完，命中/爆炸都在里面）
const SFX_WIN := "unpop"
const SFX_LOSE := "squash"


func _ready() -> void:
	store = GwStore.new()
	store.load_all()
	state = GwGameState.new()
	state.reset_lan()
	automation = OS.get_cmdline_user_args().has("--selftest") or OS.get_cmdline_user_args().has("--dump-tree")
	_install_audio()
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
	if screen_name == "PlayScreen":
		_apply_mute_to_screen()
		_align_play_mute_once()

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
				if audio != null:
					audio.set_muted(muted)
				_apply_mute_to_screen()
			"toggle_names":
				_play_toggle("toggle_names")
			"toggle_view_functions":
				_play_toggle("toggle_view_functions")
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
			# PENDING_MAPPING：原版在 `EffectInfo(ExplosionEffect)` 时播某个音效
			# （`0x3a5760` → `0x4bfe10`），但**哪个音**未知；这里先用我们自己的选择。
			_sfx(SFX_FIRE)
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
	_sfx(SFX_WIN if bool(last_result.get("human_won", false)) else SFX_LOSE)
	open_popup("EndGamePopUp")

## 联机收场的胜负 —— **唯一判据是内核那张四行表**
## （`src/turnstate.rs::winner_byte`，`0x478133`–`0x478236`；`docs/14` §11.4）。
## 本函数只做两件 GDScript 该做的事：① 从会话模型里读出"每队还有没有活实体"；
## ② 把胜方字节翻成界面队伍号。**不重算**胜负规则，也不借用本地的 `GwLevelRules`
## （那是**战役关**的判据：靶子数/回合上限/两边有没有对手，`docs/131` §2）。
##
## 存活口径 = **生命表里的活实体**（原版 `get_alive_teams` `0x473520`：`get_all_entities`
## → `get_alive` → `get_team`）⇒ 士兵与靶子**同表**（靶子有 `LifeInfo`、玩家实体没有；
## `docs/14` §11.5、`docs/150` §Q2）。`room["entities"]` 就是那张表的镜像
## （`SoldierInfo` 建行 / `LifeInfo` 翻 alive 位 / `EntityRemoved` 删行）。
##
## `turn_limit_set` 传"**两边都还有人**"：真值那一格是"设过回合上限"（`[+0xc8] == 1`），
## 两者只在"两边都活着却进了 `EndingGame`"这一种收场上分叉，而那种收场**只可能由上限
## 触发** ⇒ 可达输入上等价（`docs/14` §11.4 的注）。服务端不发这一格，我方没有别的来源。
func online_result() -> Dictionary:
	var room := {}
	var my_pid := -1
	if net != null and net.session != null:
		room = net.session.room
		my_pid = net.session.my_player_id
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
	var team := _winner_team_of(byte)
	var human_team := _online_human_team(room, my_pid)
	return {
		"human_won": team >= 0 and team == human_team,
		"winner_team": team,
		"winner_byte": byte,
		"human_team": human_team,
		"tie": byte == 2,
		"online": true,
		"alive_team1": t1,
		"alive_team2": t2,
	}

## 内核结算数学（`GwEndGame`，`src/_scaffold/endgame_class.rs`）。缺内核 ⇒ `null`，
## 调用方退化成"判不出"（`-1`），**不**在这里补一份表。
var _endgame_math: RefCounted = null

func endgame_math() -> RefCounted:
	if _endgame_math == null:
		if not ClassDB.class_exists("GwEndGame"):
			return null
		_endgame_math = ClassDB.instantiate("GwEndGame") as RefCounted
	return _endgame_math

## 胜方字节（`0` = Team1、`1` = Team2、`2` = 没人赢）。见 `turnstate::winner_byte`。
func _winner_byte(t1_alive: bool, t2_alive: bool, turn_limit_set: bool) -> int:
	var m := endgame_math()
	if m == null:
		push_error("[gw2] 缺内核类 GwEndGame（没编 gdext-bindings / .so 没覆盖）")
		return -1
	return int(m.call("winner_byte", t1_alive, t2_alive, turn_limit_set))

## 胜方字节 → 界面队伍号（字节 `2` ⇒ `-1`）。
func _winner_team_of(byte: int) -> int:
	var m := endgame_math()
	if m == null:
		return -1
	return int(m.call("winner_team", byte))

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

# ------------------------------------------------------------------ 音频

## 建播放层，并把**存档里的静音**应用上去（`docs/128` §5）。
##
## 原版启动时也做这件事：`0x3a2e10` → `0x4bf550`（载资源）→ `0x4c11d0`（静音初始化，
## `0x3a4413`）。顺序一样：先建播放层，再设静音。
func _install_audio() -> void:
	audio = GwAudio.new()
	audio.name = "Audio"
	add_child(audio)
	audio.played.connect(_on_sfx_played)
	audio.mute_changed.connect(_on_mute_changed)
	# store → bus（原版语义：静音就是 **Master 总线**静音，不是逐 player 调音量）
	audio.set_muted(bool(store.muted))
	_apply_mute_to_screen()

func _on_sfx_played(sound: String, slot: String) -> void:
	sfx_played.emit(sound, slot)

## 播放一个音效。缺资产时 `GwAudio.play()` 返回 false —— 这里**不**提示用户、
## **不**崩（缺资产的入口在 `main.gd` 的硬检查里已经报过）。
func _sfx(sound: String) -> bool:
	if audio == null:
		return false
	return audio.play(sound)

## 当前是否静音（读的是**总线**，不是某个界面里的私有标志）。
func is_muted() -> bool:
	return audio != null and audio.is_muted()

## 切静音：直接委派给原生 Rust `GraphwarRootNode` 命令总线（`toggle_mute`）。
func toggle_mute() -> void:
	command(GwCommands.TOGGLE_MUTE)

## 是否已经跟 PlayScreen 的静音显示对齐过（原版 Rust `apply_mute_to_tree` 已直接更新 `MuteButton` 图标）。
var _play_mute_aligned := false

func _align_play_mute_once() -> void:
	var play: Control = screens.get("PlayScreen")
	if play == null or _play_mute_aligned:
		return
	_play_mute_aligned = true
	if play.has_method("set_muted"):
		play.call("set_muted", is_muted())

## 把静音状态推给界面（只对**主动提供** `set_muted` 的界面生效；没有就不管，
## 因为不能要求每个界面都实现它 —— 原版也只有 PlayScreen 顶栏有这个开关）。
func _apply_mute_to_screen() -> void:
	var play: Control = screens.get("PlayScreen")
	if play == null:
		return
	if play.has_method("set_muted"):
		play.call("set_muted", is_muted())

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
	if audio != null:
		audio.set_muted(bool(store.muted))
		_apply_mute_to_screen()

## 总线 → store 的**另一半**同步 + 根节点档案计数器轮询。
func _process(_delta: float) -> void:
	sync_profile()
	if audio != null and audio.adopt_bus():
		_apply_mute_to_screen()

func _on_mute_changed(muted: bool) -> void:
	store.muted = muted
	var root := _native_root()
	if root != null and bool(root.call("player_config_muted")) != muted:
		root.call("set_player_config_muted", muted)
		_last_profile_counter = int(root.call("player_config_change_counter"))

# ------------------------------------------------------------------ 对局结果

## 由 PlayScreen 在"一方全灭"时调用；战役模式下推进解锁。
func report_match_result(human_won: bool, team_won: int) -> void:
	last_result = {"human_won": human_won, "winner_team": team_won}
	# PENDING_MAPPING：原版的播放层订阅了 `game_state_info_event`（docs/128 §3.3），
	# 说明对局状态变化**会**触发音频；具体哪个音未知。下面两个是我们自己的选择。
	_sfx(SFX_WIN if human_won else SFX_LOSE)
	if state.kind == GwGameState.Kind.CAMPAIGN and human_won:
		store.mark_completed(state.level_index)
		notify("第 %d 关通关，已解锁第 %d 关" % [state.level_index, state.level_index + 1])
	open_popup("EndGamePopUp")

## 结算框里的展示数据（EndGamePopUp 读它）。
##
## 2026-11-26（`docs/06-verification.md` (6-77)）：多了三项，都是**联机收场**要用、而以前只能靠界面自己猜的：
## `winner_byte`（内核那张四行表的结果，`2` = 没人赢 ⇒ 文案 `Tie!`）、`human_team`
## （`online_result()` 已经从 `PlayerInfo` 查过，别再按"第一个非 Bot"重猜）、
## `winners`（胜利者展示位，一个士兵一格；三层贴图给**资产相对路径**）。
func match_summary() -> Dictionary:
	var human_team := int(last_result.get("human_team", -1))
	if human_team < 0:
		human_team = 0
		for p in state.players:
			if not p.is_bot:
				human_team = int(p.team)
				break
	var winner_team := int(last_result.get("winner_team", 0))
	return {
		"players": state.players,
		"human_team": human_team,
		"human_won": bool(last_result.get("human_won", false)),
		"winner_team": winner_team,
		# 本地/战役没有字节（`report_match_result()` 只给队伍号）⇒ 用队伍号当字节：
		# 字节的语义就是"哪一队赢"，两者在这条路上是同一个事实。
		"winner_byte": int(last_result.get("winner_byte", winner_team)),
		"kind": state.kind,
		"level": state.level_index,
		"room_name": state.room_name,
		"winners": _victory_winners(winner_team),
	}

## 结算框的"胜利者展示位"：**一个士兵一格**（原版真帧：Team1 只有玩家 229 一具士兵
## ⇒ 1 个格子；`docs/06-verification.md` (6-68.4) 的合并墨迹 376×281）。每格三层贴图：
##
## | 层 | 联机（线上外观事件） | 本地/战役（玩家档案下标） | 缺省 |
## |---|---|---|---|
## | `SkinIcon` | `SkinGraphicsInfo` → `res://skins/<名>.svg` | `p.skin` 下标 | `skins/yellow` |
## | `FaceIcon` | `FaceGraphicsInfo` → `res://faces/<名>.svg` | `p.face` 下标 | `faces/regular_eyes` |
## | `HatIcon` | `HatGraphicsInfo` → `res://hats/<名>.svg` | `p.hat` 下标 | `hats/soldier_helmet` |
##
## ⚠️ **"一格 = 一个士兵"是推断**：本样本里"Team1 的玩家数（1）"与"其士兵数（1）"相等，
## 真帧分不开这两种口径（`docs/06-verification.md` (6-77) 遗留）。
func _victory_winners(team: int) -> Array:
	if team < 0:
		return []
	# ⚠️ 判"这一局是不是联机"**不能**看 `online`：`_on_net_ended()` 先把它置 false
	# （`GwNet.is_online()` 也会随 `phase="ended"` 变成 false），而 `match_summary()` 是
	# 在 `open_popup()` 之后才被调的 ⇒ 那个时刻 `online` 已经是 false 了（§77 踩过）。
	# 用"会话对象还在 + 收场记录说是联机"。
	if net != null and net.session != null and bool(last_result.get("online", false)):
		return _online_victory_winners(team)
	# 本地/战役：沿用老口径（玩家 × 士兵数），贴图从玩家档案的三个下标来；
	# 下标 `-1` = 该层不画（与老实现一致，别改成"补默认"—— 那会让档案为空的人突然有脸）。
	var out := []
	for p in state.players:
		if int(p.team) != team:
			continue
		# 皮肤：档案里的 `skin` 下标；Bot 的 `skin` 是 `-1`（`state.add_bot()` 的约定）⇒
		# 回到老口径 `skins/bot_<tier>`，**不改**局部路径的既有行为。
		var skin_rel := ""
		if int(p.skin) >= 0:
			skin_rel = GwIcons.path_for("skin_%d" % int(p.skin))
		else:
			skin_rel = GwIcons.path_for("bot_%d" % int(p.get("bot_tier", 0)))
		# 脸/帽子：`-1` = 该层不画（老行为；与原版"Bot 是 no_face/no_hat 两张透明图"是同一视觉效果）。
		var face_rel := GwIcons.path_for("face_%d" % int(p.face)) if int(p.face) >= 0 else ""
		var hat_rel := GwIcons.path_for("hat_%d" % int(p.hat)) if int(p.hat) >= 0 else ""
		for i in int(p.soldiers):
			out.append({
				"name": String(p.name),
				"skin": skin_rel,
				"face": face_rel,
				"hat": hat_rel,
			})
	return out

## 联机的胜利者展示位：外观取**线上外观事件**（与对局屏同一个来源，`play_screen._look_for()`）。
## 实体 id 优先（士兵 = 画面上那个人），其次玩家自己那个实体；两处都没有 ⇒ 补默认三件套
## （原版 `EntityDrawer::spawn_entity` 的默认 `yellow/regular_eyes/soldier_helmet`）。
func _online_victory_winners(team: int) -> Array:
	var room: Dictionary = net.session.room
	var players: Dictionary = room.get("players", {})
	var look: Dictionary = room.get("look", {})
	var names: Dictionary = room.get("names", {})
	var out := []
	var ids: Array = players.keys()
	ids.sort()
	for pid in ids:
		var p: Dictionary = players[pid]
		if int(p.get("team", 0)) != team:
			continue
		var soldiers: Array = p.get("soldiers", [])
		var got := {}
		for eid in soldiers:
			if look.has(int(eid)):
				got = look[int(eid)]
				break
		if got.is_empty() and look.has(int(pid)):
			got = look[int(pid)]
		var count := maxi(soldiers.size(), 1)
		for i in count:
			out.append({
				"name": String(names.get(int(pid), "Player %d" % int(pid))),
				"skin": _graphics_path("skins", String(got.get("skin", "")), GwIcons.DEFAULT_SKIN),
				"face": _graphics_path("faces", String(got.get("face", "")), GwIcons.DEFAULT_FACE),
				"hat": _graphics_path("hats", String(got.get("hat", "")), GwIcons.DEFAULT_HAT),
			})
	return out

## 线上外观名（`"asian_hat"` 这种，不带目录/扩展名）→ 资产相对路径（`"hats/asian_hat"`）。
## 这个名字口径与 `play_screen._look_for()` 喂给 `EntityDrawer.set_entity_look()` 的**同一批**。
## 资产里查不到 ⇒ 该层用默认值（**不编路径**，`GwAssets` 只返回真资产）。
static func _graphics_path(dir_name: String, name: String, fallback: String) -> String:
	if name == "":
		return fallback
	var rel := "%s/%s" % [dir_name, name]
	if GwAssets.find(rel, GwAssets.TEXTURE_EXTS) != "":
		return rel
	return fallback
