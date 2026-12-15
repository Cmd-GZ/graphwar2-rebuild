extends SceneTree
## 三个「基类不是 `Control`」的扩展类的验收脚本（`docs/16-client.md` 本轮新增的一节）。
##
## ```text
## cargo build --release --features gdext-bindings
## cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
## godot --headless --path client --import
## godot --headless --path client --script res://tools/base_classes_check.gd
## ```
##
## 它验证的是**三件本批特有的事**，不验证复原出来的算法本身：
##
## 1. **换基类**：`GraphwarRootNode`(`Node`) / `GraphwarLanVBox`(`VBoxContainer`) /
##    `GraphwarAdSwitch`(`Control`，C-18 已定案) 三个类都能 `class_exists` + `instantiate`，
##    `is_class()` 认对了父类，`#[func]` 方法表与 `@export` 属性在三套基类下**行为一致**；
##    `_ready` / `_process` 在 `Node` 与 `VBoxContainer` 两种基类下都真的被引擎调到
##    （⚠️ 不写 `set_process(true)`：Godot 4.7 自己开，`docs/16` §37.4 第 5 条）。
## 2. **局域网列表不排序**：`GraphwarLanVBox.probe_rooms()` 给 3 条**故意打乱**的源表，
##    子节点顺序必须**等于传入顺序**（原版 `process` 里 0 处 `sort*`）；再给一次同样的表 ⇒
##    只刷新不重建（节点实例 id 不变）；少一条 ⇒ 那一条被 `queue_free`。
##    `VBoxContainer` 还会**纵向排列**子节点 ⇒ 进树后 y 必须递增（纯 `Node` 没有这个行为）。
## 3. **根节点只做骨架也能转发**：`GraphwarRootNode` 持有子对象 `Ad_holder`
##    （`GraphwarAdSwitch`），`purchase_confirmed()` → `owned = true` → `are_ads_enabled() = false`
##    （原版 arm64 `0x3a658c` 就是写那个 `+0x18` 字节）；`show_screen()` 把
##    `graphwar_root_node::apply_show_screen` 的决策**转发成真子节点的 `set_visible`**。
##
## 与 `entity_drawer_check.gd` 的分工：那个测「`Control` 基类的模板能不能长出节点树」，
## 这个测「**换基类**之后同一个模板还成不成立」。
##
## 这是**验收工具**，不是游戏逻辑（与 `selftest.gd` 一样放在 `tools/` 下，不进运行时路径）。

const ROOT_CLASS := "GraphwarRootNode"
const VBOX_CLASS := "GraphwarLanVBox"
const AD_CLASS := "GraphwarAdSwitch"
const EXTENSION_PATH := "res://gw2rebuild.gdextension"

## 15 个屏名，顺序 = `graphwar_root_node::ALL_SCREENS`（7 基础屏 + 8 叠层弹窗，与原版 main.tscn 一致）。
## 这里**手抄一份**：脚本要独立于 Rust 侧算期望值。
const SCREENS := [
	"MainMenu", "Campaign", "LanLobby", "GameSetup", "PlayScreen",
	"ReplayLobby", "PlayerScreen", "ChatPopUp", "JoinIpPopUp", "AddBotPopUp",
	"ConfirmPlayExitPopUp", "JoinLevelPopUp", "ConnectingPopUp", "EndGamePopUp", "DisconnectedPopUp",
]

## `_ready` 里 `get_node` 过的三个 holder（`graphwar_root_node::READY_NODES`）。
const HOLDERS := ["ScreensControl", "IAP_holder", "Ad_holder"]

## 38 字节的 AdMob 单元 id（`.rodata` `0x1c43ff`）。
const AD_UNIT_ID := "ca-app-pub-3940256099942544/6300978111"

## 三条故意**乱序**的房间地址（.9 → .3 → .1）：用来证明"不排序"。
const ROOM_ADDRS := ["127.0.0.1:35249", "127.0.0.1:35243", "127.0.0.1:35241"]
const ROOM_NAMES := ["Room Nine", "Room Three", "Room One"]
const ROOM_COUNTS := [9, 3, 1]
const ROOM_LOCKED := [0, 1, 0]

var _checks := 0
var _failures: PackedStringArray = []

func ok(cond: bool, what: String) -> void:
	_checks += 1
	if cond:
		print("ok   %s" % what)
	else:
		_failures.append(what)
		print("FAIL %s" % what)

## 明确指定 hash 表迭代顺序。实机房间行、按钮和容器由同一段 Rust 代码创建。
func project(list: Node, host: Node, names: Array, counts: Array, locks: Array) -> int:
	var rows := []
	for i in names.size():
		rows.append([ROOM_ADDRS[i], {
			"room_name": names[i], "game_state": "Setup", "current_player_count": counts[i],
			"address": ROOM_ADDRS[i], "axis_mode": "EveryUnit", "function_mode": "NormalFunction",
			"turn_mode": "SequentialTurns", "time_mode": "Timer1m", "locked": bool(locks[i]),
		}])
	return int(list.call("probe_rooms", host, JSON.stringify(rows)))


func room_texts(list: Node, node_name: String) -> Array:
	var texts := []
	for row in list.get_children():
		var label := row.find_child(node_name, true, false) as Label
		texts.append(label.text if label else null)
	return texts


## 某节点的全部方法名。
func method_names(obj: Object) -> PackedStringArray:
	var out := PackedStringArray()
	for m in obj.get_method_list():
		out.append(String(m.name))
	return out

## 某节点的全部属性名。
func property_names(obj: Object) -> PackedStringArray:
	var out := PackedStringArray()
	for p in obj.get_property_list():
		out.append(String(p.name))
	return out

func _initialize() -> void:
	# 0) 扩展加载了吗？第一次跑到（没有 `.godot/extension_list.cfg`）时不会，显式补一次。
	for cls in [ROOT_CLASS, VBOX_CLASS, AD_CLASS]:
		if not ClassDB.class_exists(cls):
			var err: int = GDExtensionManager.load_extension(EXTENSION_PATH)
			print("      GDExtensionManager.load_extension(%s) -> %d" % [EXTENSION_PATH, err])
			break

	# ------------------------------------------------------------------
	# 1) 三个类都注册了、都能实例化，父类分别是 Node / VBoxContainer / Control
	# ------------------------------------------------------------------
	for cls in [ROOT_CLASS, VBOX_CLASS, AD_CLASS]:
		ok(ClassDB.class_exists(cls), "ClassDB.class_exists(\"%s\")" % cls)
	if not (ClassDB.class_exists(ROOT_CLASS) and ClassDB.class_exists(VBOX_CLASS) \
			and ClassDB.class_exists(AD_CLASS)):
		_finish()
		return

	var root_node: Node = ClassDB.instantiate(ROOT_CLASS)
	var vbox: Node = ClassDB.instantiate(VBOX_CLASS)
	var ad: Node = ClassDB.instantiate(AD_CLASS)
	ok(root_node != null and root_node is Node, "%s 能实例化且是 Node" % ROOT_CLASS)
	ok(vbox != null and vbox is VBoxContainer, "%s 能实例化且是 VBoxContainer" % VBOX_CLASS)
	ok(ad != null and ad is Control, "%s 能实例化且是 Control（C-18）" % AD_CLASS)
	if root_node == null or vbox == null or ad == null:
		_finish()
		return
	print("      root=%s vbox=%s ad=%s"
		% [root_node.get_class(), vbox.get_class(), ad.get_class()])

	# 父类判据（换基类的核心断言）
	ok(root_node.is_class("Node"), "GraphwarRootNode.is_class(\"Node\")")
	ok(vbox.is_class("VBoxContainer"), "GraphwarLanVBox.is_class(\"VBoxContainer\")")
	ok(vbox.is_class("Container"), "GraphwarLanVBox.is_class(\"Container\")（继承链）")
	ok(vbox.is_class("Control"), "GraphwarLanVBox.is_class(\"Control\")（继承链）")
	ok(ad.is_class("Control"), "GraphwarAdSwitch.is_class(\"Control\")（C-18）")
	ok(ad.is_class("CanvasItem"), "GraphwarAdSwitch.is_class(\"CanvasItem\")（继承链）")
	ok(ad.is_class("Node"), "GraphwarAdSwitch.is_class(\"Node\")（继承链）")

	# ------------------------------------------------------------------
	# 2) `#[func]` 方法表：同一套宏在三套基类下都生成了方法
	# ------------------------------------------------------------------
	var root_methods := method_names(root_node)
	for wanted in ["build_scene_graph", "show_screen", "screen_count", "screen_names",
			"visible_screens", "set_screen_visible", "deferred_log", "ads_enabled",
			"purchase_confirmed", "purchase_denied", "ready_call_count", "process_call_count"]:
		ok(root_methods.has(wanted), "GraphwarRootNode.%s() 存在" % wanted)

	var vbox_methods := method_names(vbox)
	for wanted in ["probe_rooms", "row_count", "source_name", "drain_join_requests"]:
		ok(vbox_methods.has(wanted), "GraphwarLanVBox.%s() 存在" % wanted)

	var ad_methods := method_names(ad)
	for wanted in ["are_ads_enabled", "get_ad_unit_id", "owned_raw", "owned_field_offset"]:
		ok(ad_methods.has(wanted), "GraphwarAdSwitch.%s() 存在" % wanted)
	# 原版只有 2 个导出方法，而且**一个虚方法都不覆写**（这正是它的基类定不出来的原因）
	ok(not ad_methods.has("ready") and not ad_methods.has("process"),
		"GraphwarAdSwitch **不**实现 ready/process（原版 6 个函数全是注册驱动）")
	ok(ad_methods.has("notification") and ad_methods.has("set_owned"),
		"方法表里只有引擎方法 + 2 个 getter（`set_owned` 是 `@export owned` 自动生成的）")

	# ------------------------------------------------------------------
	# 3) 属性机制：三套基类的 `@export` 都能读写
	# ------------------------------------------------------------------
	root_node.set("ads_slot", true)
	# T50（`docs/06-verification.md` (6-100)）：**契约断言，不含语义** —— 只证明 `@export` 属性真的接到了
	# Rust 字段（setter/getter 转发），不证明这个值在游戏里被用对。同组的语义断言在下一行/本节后段。
	ok(bool(root_node.get("ads_slot")), "属性 ads_slot 往返一致（true）（契约断言）")
	root_node.set("ads_slot", false)
	# T50（`docs/06-verification.md` (6-100)）：**契约断言，不含语义** —— 只证明 `@export` 属性真的接到了
	# Rust 字段（setter/getter 转发），不证明这个值在游戏里被用对。同组的语义断言在下一行/本节后段。
	ok(not bool(root_node.get("ads_slot")), "属性 ads_slot 往返一致（false）（契约断言）")

	vbox.set("show_global", true)
	# T50（`docs/06-verification.md` (6-100)）：**契约断言，不含语义** —— 只证明 `@export` 属性真的接到了
	# Rust 字段（setter/getter 转发），不证明这个值在游戏里被用对。同组的语义断言在下一行/本节后段。
	ok(bool(vbox.get("show_global")), "属性 show_global 往返一致（true）（契约断言）")
	ok(String(vbox.call("source_name")) == "Broker", "show_global = true ⇒ 源 = Broker")
	vbox.set("show_global", false)
	ok(String(vbox.call("source_name")) == "Lan", "show_global = false ⇒ 源 = Lan")

	ad.set("owned", false)
	# T50（`docs/06-verification.md` (6-100)）：**契约断言，不含语义** —— 只证明 `@export` 属性真的接到了
	# Rust 字段（setter/getter 转发），不证明这个值在游戏里被用对。同组的语义断言在下一行/本节后段。
	ok(bool(ad.get("owned")) == false, "属性 owned 往返一致（false）（契约断言）")
	ok(bool(ad.call("are_ads_enabled")) == true, "owned = false ⇒ are_ads_enabled() = true")
	ad.set("owned", true)
	ok(bool(ad.call("owned_raw")) == true, "属性 owned 写回字段本身（owned_raw）")
	ok(bool(ad.call("are_ads_enabled")) == false, "owned = true ⇒ are_ads_enabled() = false")
	print("      ad.get(\"owned\")=%s are_ads_enabled()=%s"
		% [ad.get("owned"), ad.call("are_ads_enabled")])

	# 属性表里真的有这三条（`get_property_list` 是引擎口径）
	ok(property_names(root_node).has("ads_slot"), "属性表里有 ads_slot")
	ok(property_names(vbox).has("show_global"), "属性表里有 show_global")
	ok(property_names(ad).has("owned"), "属性表里有 owned（推断：属性可写）")

	# ------------------------------------------------------------------
	# 4) `GraphwarAdSwitch` 的语义（纯 getter）
	# ------------------------------------------------------------------
	var ad_id := String(ad.call("get_ad_unit_id"))
	print("      ad_unit_id = \"%s\"（%d 字节）" % [ad_id, ad_id.length()])
	ok(ad_id == AD_UNIT_ID, "get_ad_unit_id() 返回 38 字节的 AdMob 测试单元 id")
	ok(ad_id.length() == 38, "单元 id 长度 == 38")
	ok(int(ad.call("owned_field_offset")) == 0x18, "owned 的字段偏移 == 0x18（arm64 逐位）")

	# ------------------------------------------------------------------
	# 5) `GraphwarLanVBox`：3 个子项、顺序 = 插入顺序（**无排序**）
	# ------------------------------------------------------------------
	var created := project(vbox, root_node, ROOM_NAMES, ROOM_COUNTS, ROOM_LOCKED)
	ok(created == 3 and int(vbox.call("row_count")) == 3, "三个表键对应三行")
	ok(vbox.get_child_count() == 3, "三个房间场景已实例化")
	if vbox.get_child_count() != 3:
		_finish()
		return
	var first_ids := []
	for i in ROOM_ADDRS.size():
		var row: Node = vbox.get_child(i)
		ok(row is HBoxContainer and row.scene_file_path.ends_with("game_room_entry.tscn"), "实际房间行场景")
		first_ids.append(row.get_instance_id())
		var join := row.find_child("JoinButton", true, false) as Button
		ok(join != null and join.is_class("GraphwarButton"), "使用原版按钮类")
		ok(join and join.disabled == bool(ROOM_LOCKED[i]), "房间锁定状态传给按钮")
		ok(join and join.get_meta("room_address") == ROOM_ADDRS[i], "房间行依次使用源表地址")
		ok(join and join.call("subscriber_count") == 1, "建行时注册一次加入回调")
	ok(room_texts(vbox, "RoomName") == ROOM_NAMES, "原样保留传入顺序和名称")
	ok(room_texts(vbox, "PlayerCount") == ["  9  ", "  3  ", "  1  "], "人数前后各两个空格")

	var again := project(vbox, root_node, ["A", "B", "C"], [1, 2, 3], [1, 0, 0])
	ok(again == 3, "刷新三行")
	for i in first_ids.size():
		var row: Node = vbox.get_child(i)
		ok(row.get_instance_id() == first_ids[i], "复用行节点")
		var join := row.find_child("JoinButton", true, false) as Button
		ok(join and join.disabled == (i == 0), "原位刷新按钮")
		ok(join and join.call("subscriber_count") == 1, "刷新不重复订阅")
	ok(room_texts(vbox, "RoomName") == ["A", "B", "C"], "原位刷新标签")
	ok(room_texts(vbox, "PlayerCount") == ["  1  ", "  2  ", "  3  "], "原位刷新人数")
	var doomed: Node = vbox.get_child(2)
	ok(project(vbox, root_node, ["A", "B"], [1, 2], [0, 0]) == 2, "目录缩小为两行")
	await process_frame
	await process_frame
	ok(vbox.get_child_count() == 2 and not is_instance_valid(doomed), "过期行被释放")
	ok(room_texts(vbox, "RoomName") == ["A", "B"], "清除后保留原顺序")

	# ------------------------------------------------------------------
	# 6) `GraphwarRootNode`：骨架 + 转发（持有子对象，转发一次调用）
	# ------------------------------------------------------------------
	var built: int = int(root_node.call("build_scene_graph"))
	print("      root 直接子节点 = %d" % built)
	ok(built == 4, "build_scene_graph() 建出 4 个直接子节点（3 个 holder + module 容器）")
	ok(PackedStringArray(root_node.call("holder_names")) == PackedStringArray(HOLDERS),
		"holder_names() == [ScreensControl, IAP_holder, Ad_holder]")
	for h in HOLDERS:
		ok(root_node.has_node(NodePath(h)), "子节点 %s 存在" % h)

	# 15 个屏挂在 ScreensControl 下
	var screens_control: Node = root_node.get_node("ScreensControl")
	ok(screens_control.get_child_count() == 15,
		"ScreensControl 下有 15 个屏节点（实际 %d）" % screens_control.get_child_count())
	var screen_names := PackedStringArray(root_node.call("screen_names"))
	ok(screen_names == PackedStringArray(SCREENS), "screen_names() == 15 个屏名（表序）")
	var all_present := true
	for s in SCREENS:
		if not screens_control.has_node(NodePath(s)):
			all_present = false
	ok(all_present, "15 个屏名都是 ScreensControl 的子节点")
	ok(int(root_node.call("screen_count")) == 15, "screen_count() == 15")
	ok(int(root_node.call("manager_slot_count")) == 25, "manager_slot_count() == 25（模块槽）")
	ok(int(root_node.call("manager_registration_count")) == 22,
		"manager_registration_count() == 22（GraphwarGameClient::new 的注册点）")

	# Ad_holder 是**另一个扩展类**
	var ad_holder: Node = root_node.get_node("Ad_holder")
	ok(bool(root_node.call("ad_holder_present")), "ad_holder_present()")
	ok(ad_holder.is_class("GraphwarAdSwitch"),
		"Ad_holder 的身份是 GraphwarAdSwitch（跨类持有，class_exists 级别的证据）")

	# —— 转发一次调用：purchase_confirmed → 子对象的 owned = true ——
	ok(bool(ad_holder.call("are_ads_enabled")) == false, "初始 owned = true ⇒ 不显示广告")
	ok(bool(root_node.call("purchase_denied")) == true,
		"purchase_confirmed/denied 转发链：purchase_denied() ⇒ ads_enabled() = true")
	ok(bool(ad_holder.call("are_ads_enabled")) == true,
		"**转发真的写进了子对象的字段**（Ad_holder.are_ads_enabled() = true）")
	ok(bool(ad_holder.call("owned_raw")) == false, "Ad_holder.owned == false")
	ok(bool(root_node.call("purchase_confirmed")) == false,
		"purchase_confirmed() ⇒ ads_enabled() = false（买断 ⇒ 关广告）")
	ok(bool(ad_holder.call("owned_raw")) == true, "Ad_holder.owned == true")

	# —— 转发一次调用：show_screen → 真子节点的 set_visible ——
	root_node.set("ads_slot", false)
	var writes: int = int(root_node.call("show_screen", "Campaign"))
	print("      show_screen(\"Campaign\") 写了 %d 次 set_visible" % writes)
	ok(writes == 15, "show_screen 遍历了全部 15 个条目（每个都写一次 set_visible）")
	var visible := PackedStringArray(root_node.call("visible_screens"))
	ok(visible == PackedStringArray(["Campaign"]),
		"只有被点名的那个屏可见（实际 %s）" % visible)
	ok(screens_control.get_node("Campaign").visible == true,
		"**转发到了真节点**：ScreensControl/Campaign.visible == true")
	ok(screens_control.get_node("MainMenu").visible == false,
		"其余屏被隐藏：ScreensControl/MainMenu.visible == false")
	ok(String(root_node.call("last_queried_screen")) == "Campaign",
		"last_queried_screen() == Campaign")

	# PlayScreen 进出口要动广告（`0x3af850` 的两个单列分支）：
	#   * 离开 PlayScreen（可见 → 隐藏）⇒ create_ad_view；
	#   * 进入 PlayScreen（隐藏 → 可见）⇒ destroy_ad_view；
	#   * 已可见再次 show_screen("PlayScreen") ⇒ 不重复拆广告。
	root_node.call("set_screen_visible", "PlayScreen", true)
	root_node.set("ads_slot", true)
	root_node.call("show_screen", "Campaign")
	ok(screens_control.get_node("PlayScreen").visible == false,
		"ads_slot = true 时，离开 PlayScreen ⇒ PlayScreen 被隐藏")
	var deferred := PackedStringArray(root_node.call("deferred_log"))
	print("      deferred_log = %s" % deferred)
	ok(deferred.size() >= 1 and deferred[deferred.size() - 1] == "create_ad_view",
		"离开 PlayScreen（可见→隐藏）⇒ call_deferred(\"create_ad_view\") 被记下")
	# PlayScreen 此时为隐藏态 ⇒ 进入 PlayScreen（隐藏→可见）拆广告
	var before := deferred.size()
	root_node.call("show_screen", "PlayScreen")
	var deferred2 := PackedStringArray(root_node.call("deferred_log"))
	ok(deferred2.size() == before + 1 and deferred2[deferred2.size() - 1] == "destroy_ad_view",
		"进入 PlayScreen（隐藏→可见）⇒ call_deferred(\"destroy_ad_view\")")
	ok(screens_control.get_node("PlayScreen").visible == true, "PlayScreen 现在可见")
	var visible2 := PackedStringArray(root_node.call("visible_screens"))
	ok(visible2 == PackedStringArray(["PlayScreen"]), "只剩 PlayScreen 可见（实际 %s）" % visible2)
	# 已可见时再次切到 PlayScreen 不重复拆广告
	root_node.call("show_screen", "PlayScreen")
	var deferred3 := PackedStringArray(root_node.call("deferred_log"))
	ok(deferred3.size() == deferred2.size(), "PlayScreen 已可见再次进入不重复 destroy_ad_view")

	# 叠层弹窗：show_pop_up 只打开弹窗不隐藏底层基础屏；show_screen 关闭弹窗
	ok(bool(root_node.call("show_pop_up", "ConfirmPlayExitPopUp")),
		"show_pop_up(\"ConfirmPlayExitPopUp\") 成功")
	var stacked := PackedStringArray(root_node.call("visible_screens"))
	ok(stacked == PackedStringArray(["PlayScreen", "ConfirmPlayExitPopUp"]),
		"show_pop_up 叠层显示，不隐藏 PlayScreen（实际 %s）" % stacked)
	root_node.set("ads_slot", false)
	root_node.call("show_screen", "PlayScreen")
	ok(PackedStringArray(root_node.call("visible_screens")) == PackedStringArray(["PlayScreen"]),
		"show_screen(\"PlayScreen\") 关掉弹窗只留底层屏")

	# 控制面初始状态（C-09：app_mode=1, previous_game_state=None -> 8）
	ok(int(root_node.call("app_mode")) == 1, "GraphwarRootNode 初始 app_mode == 1")
	ok(int(root_node.call("previous_game_state_raw")) == 8,
		"GraphwarRootNode 初始 previous_game_state_raw == 8（Option::None niche）")

	# 真场景守卫：若树里已有 ScreensControl，不重复构造 4 个占位子节点
	var live_root: Node = ClassDB.instantiate(ROOT_CLASS)
	var live_sc := Control.new()
	live_sc.name = "ScreensControl"
	var live_main := Control.new()
	live_main.name = "MainMenu"
	live_main.visible = false
	var live_popup := Control.new()
	live_popup.name = "ChatPopUp"
	live_popup.visible = false
	live_sc.add_child(live_main)
	live_sc.add_child(live_popup)
	live_root.add_child(live_sc)
	var live_children: int = int(live_root.call("build_scene_graph"))
	ok(live_children == 1, "已有 ScreensControl 时不生成占位子节点（实际 %d）" % live_children)
	ok(int(live_root.call("screen_count")) == 2,
		"真场景模式动态收录 ScreensControl 的 2 个子节点（实际 %d）" % int(live_root.call("screen_count")))
	live_root.call("show_screen", "MainMenu")
	live_root.call("show_pop_up", "ChatPopUp")
	ok(live_main.visible and live_popup.visible, "真场景模式 show_screen + show_pop_up 生效")
	live_root.free()

	# 非屏名（原版 `background` 那条单列分支）不写可见性、也不报错
	root_node.set("ads_slot", false)
	var writes_bg: int = int(root_node.call("show_screen", "background"))
	ok(writes_bg == 15, "「background」不在屏表里 ⇒ 15 个真屏各写一次（不 panic）")
	ok(PackedStringArray(root_node.call("visible_screens")).is_empty(),
		"没有屏叫 background ⇒ 一个都不可见")
	var _bad := bool(root_node.call("set_screen_visible", "nonsense", true))
	ok(_bad == false, "set_screen_visible(非法名) → false")

	# ------------------------------------------------------------------
	# 7) 进树：`_ready` / `_process` 在**两种基类**下都真的被引擎调到
	# ------------------------------------------------------------------
	root_node.set("ads_slot", false)
	root_node.name = "GraphwarRootNode"
	root.add_child(root_node)
	vbox.set("show_global", true)
	root.add_child(vbox)
	ok(root_node.is_inside_tree() and vbox.is_inside_tree(), "两个节点都进了场景树")
	await process_frame
	await process_frame
	var rc: int = int(root_node.call("ready_call_count"))
	var pc: int = int(root_node.call("process_call_count"))
	ok(rc >= 1, "根节点收到 ready")
	ok(pc >= 1, "根节点收到 process")
	ok(vbox.is_processing() and vbox.get_child_count() == 2, "列表 process 从后端再次装载两个房间")
	ok(project(vbox, root_node, [], [], []) == -1, "进入真实场景后不接受离线注入")
	var live_labels := room_texts(vbox, "RoomName")
	live_labels.sort()
	ok(live_labels == ["A", "B"], "真实迭代器输出同一批房间")
	var joined := vbox.find_child("JoinButton", true, false) as Button
	var addr := String(joined.get_meta("room_address"))
	joined.emit_signal("pressed")
	var drained := PackedStringArray(vbox.call("drain_join_requests"))
	ok(drained == PackedStringArray([addr]), "真实按钮投递一次，列表在下一次 process 才消费")
	ok(PackedStringArray(vbox.call("drain_join_requests")).is_empty(), "通道已空")

	# `VBoxContainer` 会纵向排列：y 必须随子节点序号递增（纯 Node 没有这个行为）
	var y0: float = vbox.get_child(0).position.y
	var y1: float = vbox.get_child(1).position.y
	print("      VBoxContainer 排列: child0.y=%f child1.y=%f" % [y0, y1])
	ok(y1 > y0, "VBoxContainer 把第 2 行排在 1 行下面（y 递增）—— 基类真的是 VBoxContainer")

	# ------------------------------------------------------------------
	# 8) 回收：`Gd<Node>` 不保活，删节点自己 queue_free
	# ------------------------------------------------------------------
	root_node.queue_free()
	vbox.queue_free()
	await process_frame
	await process_frame
	ok(not is_instance_valid(root_node), "GraphwarRootNode 被 queue_free 回收")
	ok(not is_instance_valid(vbox), "GraphwarLanVBox 被 queue_free 回收")
	ok(not is_instance_valid(ad_holder), "子对象 Ad_holder 随父节点一起被回收（没有单独 free）")
	ok(not is_instance_valid(screens_control), "屏容器随父节点一起被回收")
	# 单独造的那个 `GraphwarAdSwitch` 不在树里 ⇒ 必须自己 free（`Gd<Node>` 不保活）
	ad.free()
	await process_frame
	ok(not is_instance_valid(ad), "单独实例化的 GraphwarAdSwitch 被显式 free")

	_finish()

func _finish() -> void:
	var passed: int = _checks - _failures.size()
	print("BASE_CLASSES %d passed, %d failed" % [passed, _failures.size()])
	for f in _failures:
		print("  FAILED: %s" % f)
	quit(1 if _failures.size() > 0 else 0)
