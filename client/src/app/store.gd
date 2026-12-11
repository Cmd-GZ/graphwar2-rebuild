extends RefCounted
class_name GwStore
## 本地存档镜像：**原版玩家档案**（`user://player.config`）+ **原版战役进度**（`user://campaign.save`）。
##
## 两份本地文件均已迁回原版 Rust 控制器读写，本脚本仅作供尚未退役 GDScript 屏使用的只读镜像：
## 1. `user://player.config` —— 由 Rust `GraphwarPlayerConfig` 直接读写；
## 2. `user://campaign.save` —— 由 Rust `GraphwarCampaignControl` 直接读写（`level_<n>`，
##    无尾换行，单调写，启动时不自动创建，仅驱动 `CanvasItem::set_visible`）。
## 旧仿制配置 `user://gw2_client.cfg`（`[profile]` 与 `[campaign]`）已全部退役。

const PATH := "user://gw2_client.cfg"

## 原版战役存档（由 Rust `GraphwarCampaignControl` 读写）。
const CAMPAIGN_PATH := "user://campaign.save"

const SECTION_PROFILE := "profile"

## 玩家的外观选项数量。观测依据：`docs/92` §4.14 —— Skins 15 个按钮、
## Faces 15 个槽、Hats 27 个槽（5×3 / 5×3 / 9×3，来自 `shop_button_entry.tscn` 实例数 42）。
const SKIN_COUNT := 15
const FACE_COUNT := 15
const HAT_COUNT := 27

## 原版玩家的**默认外观** = yellow + regular_eyes + soldier_helmet。
##
## 三条独立证据（`docs/137` §6）：
##   ① **全新 `XDG_DATA_HOME`**（`user://player.config` 不存在）跑正版二进制 ⇒ 预览画的是
##      黄色圆 + 绿色士兵盔 + regular_eyes（截图 `truth/player_skins.png`）；
##   ② `player.config` 里**只**写 `skin: red` ⇒ 皮肤红、脸仍是 regular_eyes、帽子仍是
##      soldier_helmet ⇒ 原版是**逐键兜底**，不是"文件在就整份覆盖"；
##   ③ 用户提供的 App Store 图标 = 这三张图的合成（黄圆 → 白眼黑瞳 → 绿盔描边）。
##
## ⚠️ **不要写死下标**：`GwIcons.SKINS` 是 `.rodata` 顺序（含 `gray`/`target`），而原版
## 界面网格跳过那两张、顺序也不同（`docs/137` §6.3 把两套顺序都列出来了）。默认值表达的
## 是"yellow 这件皮肤"，所以这里写**名字**，下标在类加载时按名字解析。
const DEFAULT_SKIN_NAME := "yellow"
const DEFAULT_FACE_NAME := "regular_eyes"
const DEFAULT_HAT_NAME := "soldier_helmet"

static var DEFAULT_SKIN := 0
static var DEFAULT_FACE := 0
static var DEFAULT_HAT := 0
## 默认玩家名 = OS 登录名（`os_login_name()` 的实现与证据见下面 `profile` 那里）。
static var DEFAULT_NAME := ""

static func _static_init() -> void:
	DEFAULT_SKIN = resolve_look("skins", DEFAULT_SKIN_NAME)
	DEFAULT_FACE = resolve_look("faces", DEFAULT_FACE_NAME)
	DEFAULT_HAT = resolve_look("hats", DEFAULT_HAT_NAME)
	DEFAULT_NAME = os_login_name()

## 名字 → `GwIcons` 表下标。找不到返回 -1（调用方自己决定兜底，别在这里瞎猜 0）。
static func resolve_look(dir: String, short_name: String) -> int:
	var table: Array = []
	match dir:
		"skins": table = GwIcons.SKINS
		"faces": table = GwIcons.FACES
		"hats": table = GwIcons.HATS
		_: return -1
	return table.find("%s/%s" % [dir, short_name])

## 玩家的**默认名字**：原版 `GraphwarPlayerConfig::load` 逐位顺序 `USERNAME` → `USER` → `"player"`。
static func os_login_name() -> String:
	if OS.has_environment("USERNAME"):
		return OS.get_environment("USERNAME")
	if OS.has_environment("USER"):
		return OS.get_environment("USER")
	return "player"

var profile := {
	"name": DEFAULT_NAME,
	"skin": DEFAULT_SKIN,
	"face": DEFAULT_FACE,
	"hat": DEFAULT_HAT,
}

## 静音开关镜像（持久化由 Rust `GraphwarPlayerConfig` 写入 `user://player.config`）。
var muted := false
## 是否已"解锁皮肤"（由 Rust `GraphwarPlayerConfig::selection_unlocked` 镜像）。
var skins_unlocked := false

## 原版 `campaign.save` 的当前最高通关下标镜像（`-1` = 无存档/解析失败；真值在 Rust `GraphwarCampaignControl`）。
var campaign_progress := -1

## 战役总关数（`docs/92` §4.2：21 关，`level_0..level_20`）。
const LEVEL_COUNT := 21

static func _native_root() -> Node:
	var tree := Engine.get_main_loop() as SceneTree
	if tree == null or tree.root == null:
		return null
	return tree.root.get_node_or_null("GraphwarRootNode")

func load_all() -> void:
	# `[profile]` 与 `[campaign]` 均已迁回原版 Rust 控制器（`user://player.config` / `user://campaign.save`），
	# 不再读取或写入仿制文件 `user://gw2_client.cfg`。
	profile.name = os_login_name()
	profile.skin = DEFAULT_SKIN
	profile.face = DEFAULT_FACE
	profile.hat = DEFAULT_HAT
	muted = false
	apply_original_player_config()
	campaign_progress = read_campaign_progress()

## 从运行期 `/root/GraphwarRootNode` 的共享 `GraphwarPlayerConfig` 与 `GraphwarCampaignControl` 同步镜像。
func sync_from_root(root_node: Node) -> bool:
	if root_node == null or not root_node.has_method("player_config_name"):
		return false
	profile.name = String(root_node.call("player_config_name"))
	var skin_idx := resolve_look("skins", String(root_node.call("player_config_skin")))
	var face_idx := resolve_look("faces", String(root_node.call("player_config_face")))
	var hat_idx := resolve_look("hats", String(root_node.call("player_config_hat")))
	profile.skin = skin_idx if skin_idx >= 0 else DEFAULT_SKIN
	profile.face = face_idx if face_idx >= 0 else DEFAULT_FACE
	profile.hat = hat_idx if hat_idx >= 0 else DEFAULT_HAT
	muted = bool(root_node.call("player_config_muted"))
	if root_node.has_method("player_config_selection_unlocked"):
		skins_unlocked = bool(root_node.call("player_config_selection_unlocked"))
	if root_node.has_method("campaign_current_level"):
		campaign_progress = int(root_node.call("campaign_current_level"))
	return true

## 把原版 `user://player.config` 的字段读进本地镜像（写盘由 Rust `GraphwarPlayerConfig` 负责）。
func apply_original_player_config() -> void:
	if not FileAccess.file_exists(PLAYER_CONFIG_PATH):
		return
	var f := FileAccess.open(PLAYER_CONFIG_PATH, FileAccess.READ)
	if f == null:
		push_warning("[gw2] 读不到 %s" % PLAYER_CONFIG_PATH)
		return
	var kv := parse_player_config(f.get_as_text())
	f.close()
	if kv.has("name") and String(kv["name"]) != "":
		profile.name = String(kv["name"])
	if kv.has("muted"):
		muted = String(kv["muted"]) == "true"
	# 逐键：键在就解析，键不在就保持默认（原版实测语义，docs/137 §6.2）。
	for pair in [["skin", "skins"], ["face", "faces"], ["hat", "hats"]]:
		var key := String(pair[0])
		var dir := String(pair[1])
		if not kv.has(key):
			continue
		var idx := resolve_look(dir, String(kv[key]))
		if idx < 0:
			push_warning("[gw2] player.config 里 %s=%s 不认识，保留默认值" % [key, kv[key]])
			continue
		profile[key] = idx

# ---------------------------------------------------------------- 原版 campaign.save（委托 Rust GraphwarCampaignControl）

## 经 `/root/GraphwarRootNode` 读 `user://campaign.save`（绝不自动创建文件）。
func read_campaign_progress() -> int:
	var root := _native_root()
	if root != null and root.has_method("campaign_current_level"):
		campaign_progress = int(root.call("campaign_current_level"))
		return campaign_progress
	return -1

## 经 `/root/GraphwarRootNode` 单调写 `user://campaign.save`（无尾换行）并刷新 21 个按钮可见性。
func save_campaign_progress(level_index: int) -> bool:
	if level_index < 0:
		return false
	var before := read_campaign_progress()
	var root := _native_root()
	if root != null and root.has_method("campaign_save_current_level"):
		root.call("campaign_save_current_level", "level_%d" % level_index)
		campaign_progress = int(root.call("campaign_current_level"))
		return campaign_progress > before
	return false

## 当前最高可玩关卡下标（含；无存档时为 0，由 Rust `GraphwarCampaignControl` 计算）。
func highest_unlocked_level() -> int:
	var root := _native_root()
	if root != null and root.has_method("campaign_highest_unlocked_level"):
		return int(root.call("campaign_highest_unlocked_level"))
	return clampi(campaign_progress + 1, 0, LEVEL_COUNT - 1)

func is_level_unlocked(level_index: int) -> bool:
	return level_index >= 0 and level_index <= highest_unlocked_level() and level_index < LEVEL_COUNT

## `[profile]` 与 `[campaign]` 持久化均已退役至原版 Rust 控制器，不再写 `user://gw2_client.cfg`。
func save_all() -> void:
	pass

## 通关一关：委托 Rust `GraphwarCampaignControl::save_current_level` 单调写 `user://campaign.save`。
func mark_completed(level_index: int) -> void:
	save_campaign_progress(level_index)

func is_completed(level_index: int) -> bool:
	return level_index >= 0 and level_index <= read_campaign_progress()

# ------------------------------------------------------- 原版 player.config（格式参考）
#
# 原版 `user://player.config`（`.rodata 0x1bfe12`，长度 0x14 = 20）的形状是**逐位验证/观测**的
# （`docs/118` §3.2）：
#
#   * 纯文本，`FileAccess::store_string`（不是 ConfigFile / store_var / JSON / 二进制）；
#   * **每行 `key: value`，没有 `[section]` 头**（`0x417700` 起可见 `fol…": "` 的立即数、
#     `0x4176d9` 写 `'\n'`；`0x416911` 用长度 1 的 `":"` 切）；
#   * 5 个键：`name` / `skin` / `face` / `hat` / `muted`（用户真机文件转述 + 协议字段一一对应）。
#
# 我们只**读**它：`read_player_config()` 把 `key: value` 行解成字典，容错（坏行跳过）。
# 写回原版文件是**故意不做**的（值的编码没有证据），见 `muted` 字段的注释。

const PLAYER_CONFIG_PATH := "user://player.config"

## 解析 `key: value` 文本（每行一条、无 section 头）。返回 {key: value(String)}。
## 容错规则（都写明了，因为这是一份"没有逐位验证过 match 分支"的格式）：
##   * 空行、以及 `#` 开头的注释行跳过；
##   * 没有 `:` 的行跳过（不猜）；
##   * key/value 两端去空白；**值里允许再有 `:`**（只按第一个 `:` 切）。
static func parse_player_config(text: String) -> Dictionary:
	var out := {}
	for line in text.split("\n"):
		var t := line.strip_edges()
		if t.is_empty() or t.begins_with("#"):
			continue
		var idx := t.find(":")
		if idx <= 0:
			continue
		var key := t.substr(0, idx).strip_edges()
		var value := t.substr(idx + 1).strip_edges()
		if key.is_empty():
			continue
		out[key] = value
	return out

## 反向：把字典写成原版的 `key: value` 行（每行一个 `\n`，**没有** section 头）。
## 仅用于单测/格式自证；不写原版文件。
static func format_player_config(fields: Dictionary) -> String:
	var keys := fields.keys()
	keys.sort()
	var lines: Array[String] = []
	for k in keys:
		lines.append("%s: %s" % [String(k), String(fields[k])])
	if lines.is_empty():
		return ""
	return "\n".join(lines) + "\n"

## 读原版 `player.config`（存在才读）。返回 {} 表示"没有这个文件"。
func read_player_config() -> Dictionary:
	if not FileAccess.file_exists(PLAYER_CONFIG_PATH):
		return {}
	var f := FileAccess.open(PLAYER_CONFIG_PATH, FileAccess.READ)
	if f == null:
		return {}
	var raw := f.get_as_text()
	f.close()
	return parse_player_config(raw)

## 原版文件里的静音值 → bool。**取值编码未定**（`docs/118` §3.2.1 判推断），
## 所以这里只接受几种常见写法，遇到不认识的**返回 null**（不猜）。
static func muted_from_config(value: String):
	var v := value.strip_edges().to_lower()
	if v in ["1", "true", "yes", "on"]:
		return true
	if v in ["0", "false", "no", "off"]:
		return false
	return null
