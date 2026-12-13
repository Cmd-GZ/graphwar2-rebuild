extends SceneTree
## `EntityDrawer` 真节点类的验收脚本（`docs/16-client.md` §37）。
##
## ```text
## cargo build --release --features gdext-bindings
## cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
## godot --headless --path client --import
## godot --headless --path client --script res://tools/entity_drawer_check.gd
## ```
##
## 它验证的是「**复原的纯逻辑能不能真的变成一棵节点树**」这一句，不验证复原逻辑本身：
##
## 1. 类注册成 `Control` 子类，9 个方法都在，两个导出属性可读写；
## 2. `spawn_entity()` 之后**子节点个数 == 4**，类型是 3 个 `Sprite2D` + 1 个 `RichTextLabel`；
## 3. 三个 `Sprite2D.texture` 都非空、都是 `Texture2D`、三层互不相同；**贴图链接上了**（§51）：
##    名字（`yellow` / `regular_eyes` / `soldier_helmet`）→ `GraphwarTextureLoader` 三张表 →
##    `res://skins|faces|hats/<名>.svg` → **`res://assets/<dir>/<名>.ctex`**（本机有 assets 时）；
##    **没有 assets 的机器优雅退化成程序生成的纯色 `ImageTexture`**（这一条在任何机器上都要断言）；
## 4. 位置 / 缩放 / 翻面 == `entity_drawer::sprite_transform` 的手算期望（§37.3 那张表）；
## 5. 名字标签的属性 == `recovered-src/name_label.tscn`（`fit_content` / `scroll_active` /
##    `autowrap_mode` / 初始尺寸 25×40），文本与不透明度跟着 `set_entity_name` /
##    `set_entity_dead_ticks` 走；
## 6. 进树之后 `_ready` / `_process` / `resized` **真的被引擎调到**，尺寸变了会重摆；
## 7. **准备圈真的发出去了**（§50）：`set_ring()` 之后每次 `_draw` 发 **3 条 `draw_arc` +
##    3 个 `draw_polygon`**，逐条对 `docs/16` §12 的立即数
##    （半径 = `pos_radius×1.5×k`、起止角 `A_i ∓ H`、10 折点、线宽 0.3、关 AA、
##    中分角 2π/3 与 4π/3、箭头尖端在 `r`、底边在 `r+0.5`、张 12°），
##    **关掉准备态（`clear_ring`）之后一条都不发**；
## 8. `remove_entity()` 的 `queue_free` 真的释放了那 4 个节点；
## 9. 贴图三态（第 15 组）：**有 assets** ⇒ `texture.resource_path = res://assets/…ctex`、
##    每层按**自己**贴图的宽度算缩放（`no_face` 是 128、皮肤 512）；**没有 assets**
##    （`assets_root = ""`）⇒ 纯色兜底 + `missing_assets()` 点名缺什么；**名字不在表里** ⇒ 同样兜底；
## 10. **位置表真的接进了绘制**（第 16 组，§46）：原版 `EntityDrawer::draw`（`0x4b2890`）在
##    `0x4b2e32` 调 `GraphwarPlanePosManager::get_all_positions`、循环里 `0x4b314b`
##    `get_position` 取三份 f64。本类先按 **id 升序**再画（原版是散列序 ⇒ 排序是我方差异），
##    断言：表里 3 个 → 画 3 个（圆心/半径来自**表**而非 `set_ring`）；**两个不同插入顺序 ⇒
##    画出来的顺序与 9 条弧的 12 个实参逐条一致**；表里有、准备态里没有 ⇒ 不画；
##    `pos_table_enabled = false` ⇒ 回到 `prep` 代偿路径。
## 11. **门控从近似换成真查询**（第 18 组，§48，任务 46）：原版 `draw` 在 `0x4b3199` 调
##    `LifeManager::get_alive`、`0x4b31ac` 调 `TurnManager::is_on_turn`，判据是
##    `0x4b32e2 test r14b,r14b`（**整字节非零**，查不到的 2 也算过）与 `0x4b34c3 test bl,bl`。
##    断言：**活着+轮到 ⇒ 画** / **死了 ⇒ 不画** / **活着但没轮到 ⇒ 不画** /
##    游标一动下一帧跟着变 / **manager 不可用 ⇒ 回落 `prep`**（detach 与开关两种）/
##    查不到（状态 2）的实体在门 1 里算"可画"。
##
## 与 `client/tools/gdext_check.gd` 的分工：那个测「换绑定层对客户端透明」，这个测
## 「`EntityDrawer` 能不能长出节点树 + 把准星画出来」。
## 与 `client/tools/draw_classes_check.gd` 的分工：那个用计数验"发了几个图元"，
## 这里连**实参**一起钉（`last_arc()` / `last_polygon()`）。
##
## 这是**验收工具**，不是游戏逻辑（与 `selftest.gd` 一样放在 `tools/` 下，不进运行时路径）。

const NODE_CLASS := "EntityDrawer"
const EXTENSION_PATH := "res://gw2rebuild.gdextension"

## 控件尺寸与队伍色：手算期望值的三个输入（§37.3）。
## 纯红 `0xff` ⇒ 打包色低字节是 R、G 位不置顶 ⇒ `entity_drawer::team_mirror` 为 false ⇒ 不翻面。
const W := 500.0
const H := 300.0
const TEAM_COLOR := 0xff

## 准备圈那几条**立即数**（`docs/16` §12，逐条 objdump 得来的）。
##
## ```text
## 0x19f620 = 120.0                     A0 = V/120
## 0x19f9e8 = 2.0943951023931953        A1 = A0 + 2π/3
## 0x19fbf8 = 4.1887902047863905        A2 = A0 + 4π/3
## 0x19f2e8 = 0.5235987755982988        H 的下限 π/6
## 0x19f0a8 = 1.0733774899765125        H 的封顶（≈61.5°）
## 0x1b9b98 = 1.5f32                    r = pos_radius × 1.5
## 0x1bb2b4 = 0.3f32                    线宽
## mov $0xa,%esi                        每段 10 折点
## xor %ecx,%ecx                        关抗锯齿
## 0x19f6d0 = 0.5                      箭头外沿 r + 0.5
## 0x19fb68 / 0x19fc80 = ±0.20943951023931953   箭头张角 ±6°
## ```
const HALF_ANGLE_MIN := 0.5235987755982988
const HALF_ANGLE_MAX := 1.0733774899765125
const SEGMENT_STEP := 2.0943951023931953
const SEGMENT_STEP2 := 4.1887902047863905
const RADIUS_SCALE := 1.5
const ARC_WIDTH := 0.3
const ARC_POINTS := 10
const ARROW_RADIUS_DELTA := 0.5
const ARROW_HALF_SPREAD := 0.20943951023931953

## 准备圈的队伍色：`#7D6800` 打包成 `u32`（低字节 = R）⇒ `0x00687d`。
## 这就是 `docs/16-client.md` §49.5 第 1 条点名的那个玩家色，`team_mirror` 判据为 false（不翻面）。
const RING_COLOR := 0x00687d

## `PosInfo` 的第 3 个 f64（**未标定的半径量**）。取 2.0 是为了让画出来的半径
## = 2×1.5×(500/50) = **30 px**，与"箭头外沿 35 px"一起好手算。
const RING_POS_RADIUS := 2.0

var _checks := 0
var _failures: PackedStringArray = []

func ok(cond: bool, what: String) -> void:
	_checks += 1
	if cond:
		print("ok   %s" % what)
	else:
		_failures.append(what)
		print("FAIL %s" % what)

## 浮点比较：`is_equal_approx` 的相对容差随量级变，角度的绝对值又小
## ⇒ 这里用固定的绝对容差（f32 → f64 的误差量级是 1e-8）。
func _near(a: float, b: float, eps: float = 1e-5) -> bool:
	return absf(a - b) <= eps

## id 序列是不是严格升序（位置表的"排序生效"判据之一）。
func _ids_ascending(ids: PackedInt64Array) -> bool:
	for i in range(1, ids.size()):
		if int(ids[i - 1]) >= int(ids[i]):
			return false
	return true

## 两个 id 序列是不是**同一个集合**（排序只改顺序、不改集合）。
func _same_id_set(a: PackedInt64Array, b: PackedInt64Array) -> bool:
	if a.size() != b.size():
		return false
	var sa := []
	var sb := []
	for i in range(a.size()):
		sa.append(int(a[i]))
		sb.append(int(b[i]))
	sa.sort()
	sb.sort()
	return sa == sb

## 两个 id 序列是不是**逐位相同**（两个插入顺序画出来的顺序一致）。
func _same_ids(a: PackedInt64Array, b: PackedInt64Array) -> bool:
	if a.size() != b.size():
		return false
	for i in range(a.size()):
		if int(a[i]) != int(b[i]):
			return false
	return true

## 屏幕上**精灵四边形**的边长（px）—— 只看两个**可观测**的量：贴图尺寸 × |scale|。
##
## 它是 T50 用来替掉镜像断言的那把尺子：一条断言如果只比 `scale` 与
## `expect_sprite()` 的 `scale`，两边是同一套算术（实例 A 就是这么绿的）；换成
## "tex × |scale| = 多少 px" 之后，期望值可以**从真帧/二进制闭式**取，而不是从实现抄。
func sprite_quad_px(s: Sprite2D) -> Vector2:
	return Vector2(float(s.texture.get_width()) * absf(s.scale.x),
		float(s.texture.get_height()) * absf(s.scale.y))

## 真值：**屏幕上精灵四边形的边长**（px），两套几何各一个。
##
## 来源（不是把实现的中间量抄一遍）：
##
## 1. **二进制闭式**（x86 `0x4b9530` 尾部 / arm64 `0x4bf418`，指令表见 `docs/06-verification.md` (6-58)）：
##    `|scale| = (k/60)·(128/tex_w)`，`k = size.x/50`
##    ⇒ 四边形边长 = `tex_h·|scale.y| = 128·k/60`（方形贴图 `tex_h = tex_w`）
##    ⇒ **与 tex_w 无关**（这是下面"各向同性 / 贴图宽度无关"两条的根据）。
## 2. **真机承载矩形实测**（`fixtures/board_geometry_equiv.tsv` 行 `measured_live_1920x1160`）：
##    原版帧黑框实测 `R_w = 1279.0000`，两侧运行时同值 ⇒ 真机 `k = 1279/50 = 25.58`
##    ⇒ 四边形边长 = **54.5707 px**。
##
## 但**真正的外部真值是真帧量到的**：`docs/06-verification.md` (6-59.8) 第 1 条记着原版真机上
## "三层 sprite 各 **54.6 屏幕 px**"（同处还给出 `scale=(±0.083333, −0.083333)`、
## 512×512 贴图 ⇒ 42.67 画布 px，再乘 1273/1000 的画布放大）。上面闭式给的 54.5707
## 与它差 **0.03 px** —— 两条独立来源（指令闭式 / 真帧像素）互相印证。
## 另外同参数下真帧士兵三层**合成 bbox** = 73×72 px、靶子**可见内容** = 26×26 px
## （`docs/06-verification.md` (6-58)）：内容小于四边形，因为贴图内容并不填满 128×128 的画布。
const SPRITE_QUAD_K10 := 21.333333    # 21.3333… = 128·10/60（验收控件 500×300 ⇒ k = 10）
const SPRITE_QUAD_REAL := 54.5707     # = 128·(1279.0/50)/60；真帧实测读数 54.6（§59.8）

## `entity_drawer::sprite_transform` 的 GDScript 版（**独立重算，不调 Rust**）。
##
## ⚠️ T50 审计（`docs/06-verification.md` (6-100)）：**这个函数是镜像 helper**（与 `src/entity_drawer.rs::
## sprite_transform` 是同一套算术）。它保留只用于"契约/接线"类断言（变换有没有被调用、
## 符号对不对），**不许再拿它当"算式对不对"的证据** —— 它证明不了算式对不对，
## 实例 A（`scale.x` 漏 `k`，活了 19 天 / 557 commit）就是它跟着一起错。真正验算式的
## 是下面 `sprite_quad_px()` 那几条（屏幕像素真值 + 各向同性 + 贴图宽度无关）。
##
## ```text
## k = size.x / 50
## position = ( size.x/2 + s·k·x ,  size.y/2 − k·y )
## scale    = ( (s·k/60)·(128/tex_w) ,  (k/−60)·(128/tex_w) )
##   ⚠️ 2026-11-26 更正：x 分量原来漏了 `k`（旧版写 `s/60`）⇒ 精灵恒 2.13 px 宽。
##   指令级复核见 `src/entity_drawer.rs::sprite_transform` 的"2026-11-26 更正"一段。
## flip_h   = x > 0
## ```
## 它与 `src/entity_drawer.rs::sprite_transform` 是**同一条算式**——两边算出来不一样就是有一边错了。
func expect_sprite(size: Vector2, packed_color: int, tex_width: int, x: float, y: float) -> Dictionary:
	var k: float = size.x / 50.0
	var s: float = -1.0 if _team_mirror(packed_color) else 1.0
	var unit: float = 128.0 / float(tex_width)
	return {
		"position": Vector2(size.x * 0.5 + s * k * x, size.y * 0.5 - k * y),
		"scale": Vector2((s * k / 60.0) * unit, (k / -60.0) * unit),
		"flip_h": x > 0.0,
	}

## `entity_drawer::team_mirror` 的 GDScript 版（同一条判据）。
func _team_mirror(packed_color: int) -> bool:
	var green_bit: bool = (packed_color & 0x101) == 0x100
	var alpha: int = 0 if (packed_color & 0x10000) != 0 else (packed_color >> 24)
	return green_bit or (alpha & 1) != 0

## `entity_drawer::name_label_layout` 的 GDScript 版（**独立重算**）。
##
## 入参 `label` 只用来读两个引擎值：`size`（= 原版的 `label_size`）与 `get_minimum_size()`
## （= 原版的 `mw/mh`，`fit_content = true` 时它跟着文本走）。
## ⚠️ **2026-11-26 更正（T7，`docs/06-verification.md` (6-59)）**：`update_name_label` 的 `k = w/50` 里的 `w`
## 是**控件尺寸**（`EntityDrawer::get_size()`，1000×600 ⇒ k = 20），**不是标签自己的尺寸**。
## 依据：算式末尾把结果夹进 `[0, w − mw]`——只有 `w` = 控件宽时 `[0, w−mw]` 才是一个有意义
## 的取值区间（`tests/entity_drawer.rs::name_label_layout_matches_update_name_label_arithmetic`
## 传的第一个实参就是控件尺寸 500×300）。这个镜像以前跟着 `src/_scaffold` 里同一个错误
## 一起用 `label.size` 当 `w`（k 变成 58/50）⇒ 检查"全绿"而画面上名字标签被夹到控件左上角。
func expect_label_position(label: RichTextLabel, ctrl: Vector2, packed_color: int, x: float, y: float) -> Vector2:
	var w: float = ctrl.x
	var h: float = ctrl.y
	var mw: float = label.get_minimum_size().x
	var mh: float = label.get_minimum_size().y
	var k: float = w / 50.0
	var s: float = -1.0 if _team_mirror(packed_color) else 1.0

	var cx: float = w * 0.5 + s * k * x - mw * 0.5
	cx = maxf(cx, 0.0)
	var px: float = cx
	if mw + cx > w:
		px = w - mw

	var base_y: float = (h * 0.5 - k * y) + k * (-1.5) - mh * 0.5
	var py: float = base_y
	if base_y < 0.0:
		py = base_y + (k * 1.75 + mh * 0.5)
	return Vector2(px, py)

func _initialize() -> void:
	# 0) 扩展加载了吗？第一次跑到（没有 `.godot/extension_list.cfg`）时不会，显式补一次。
	if not ClassDB.class_exists(NODE_CLASS):
		var err: int = GDExtensionManager.load_extension(EXTENSION_PATH)
		print("      GDExtensionManager.load_extension(%s) -> %d" % [EXTENSION_PATH, err])

	ok(ClassDB.class_exists(NODE_CLASS), "ClassDB.class_exists(\"%s\")" % NODE_CLASS)
	if not ClassDB.class_exists(NODE_CLASS):
		_finish()
		return

	# 1) 实例 + 属性 + 方法表
	var drawer: Object = ClassDB.instantiate(NODE_CLASS)
	ok(drawer != null and drawer is Control, "%s 能实例化且是 Control" % NODE_CLASS)
	if drawer == null:
		_finish()
		return
	print("      drawer.get_class() = %s" % drawer.get_class())
	ok(drawer.is_class("Control"), "is_class(\"Control\") 为真（父类正确）")

	var wanted := [
		"spawn_entity", "remove_entity", "entity_count", "relayout",
		"set_entity_name", "set_entity_dead_ticks",
		"ready_call_count", "process_call_count", "resized_call_count",
		# 准备圈（`_draw`）的输入口与观测口（§50）
		"set_ring", "set_ring_base", "clear_ring_base", "clear_ring", "ring_count",
		"draw_call_count", "drawn_arc_total", "drawn_polygon_total",
		"last_arc_count", "last_arc", "last_polygon",
		# 贴图链（`GraphwarTextureLoader` 三张表，§51）
		"set_entity_look", "entity_look", "sprite_texture_path",
		"texture_stats", "missing_assets", "assets_available",
		# 位置表（`GraphwarPlanePosManager`，任务 41 / §46）
		"pos_set_position", "pos_remove", "pos_count", "pos_ids_raw",
		"pos_ids_sorted", "pos_get_position", "pos_drawn_ids", "pos_event_count",
	]
	var names := PackedStringArray()
	for m in drawer.get_method_list():
		names.append(String(m.name))
	for w in wanted:
		ok(names.has(w), "方法 %s() 存在" % w)

	drawer.set("team_color", TEAM_COLOR)
	# T50（`docs/06-verification.md` (6-100)）：**契约断言，不含语义** —— 只证明 `@export` 属性接到了 Rust 字段。
	# 队色的**语义**断言在准备圈那一段（`RING_COLOR` / 画出来的 `last_polygon()` 颜色），不在这里。
	ok(int(drawer.get("team_color")) == TEAM_COLOR, "属性 team_color 往返一致（%d）（契约断言）" % TEAM_COLOR)
	drawer.set("texture_size", 8)

	# T50（`docs/06-verification.md` (6-100)）：**契约断言，不含语义** —— 只证明 `@export` 属性接到了 Rust 字段。
	# 队色的**语义**断言在准备圈那一段（`RING_COLOR` / 画出来的 `last_polygon()` 颜色），不在这里。
	ok(int(drawer.get("texture_size")) == 8, "属性 texture_size 往返一致（8）（契约断言）")

	# 2) 摆位置用的输入：控件尺寸（原版 `process` 每帧读的就是它）
	var control: Control = drawer
	control.set_size(Vector2(W, H))
	ok(control.size.is_equal_approx(Vector2(W, H)), "控件尺寸设为 %s" % Vector2(W, H))

	# 3) spawn：一个实体 = 4 个子节点
	var created: int = int(drawer.call("spawn_entity", 0, 5.0, 5.0))
	ok(created == 4, "spawn_entity(0, 5, 5) 返回 4（建了几个子节点）")
	ok(control.get_child_count() == 4, "子节点个数 == 4（实际 %d）" % control.get_child_count())

	var kids: Array = []
	for i in range(control.get_child_count()):
		kids.append(control.get_child(i))
	ok(kids.size() == 4, "能取到 4 个子节点")
	if kids.size() != 4:
		_finish()
		return

	# 4) 类型：前三个 Sprite2D、第四个 RichTextLabel（顺序 = `entity_drawer::ENTITY_CHILD_NODES`）
	ok(kids[0] is Sprite2D, "子节点 0 是 Sprite2D（皮肤）")
	ok(kids[1] is Sprite2D, "子节点 1 是 Sprite2D（脸）")
	ok(kids[2] is Sprite2D, "子节点 2 是 Sprite2D（帽子）")
	ok(kids[3] is RichTextLabel, "子节点 3 是 RichTextLabel（名字）")
	print("      子节点名: %s / %s / %s / %s"
		% [kids[0].name, kids[1].name, kids[2].name, kids[3].name])
	# 命名也照原版的节点树 dump（`docs/16` §2.1.10）：三个 sprite 是**引擎自动名**
	# `@Sprite2D@N`，名字标签是场景根名 `RichTextLabel`。
	ok(String(kids[0].name).begins_with("@Sprite2D@"), "子节点 0 是引擎自动名 @Sprite2D@N（原版 dump 如此）")
	ok(String(kids[1].name).begins_with("@Sprite2D@"), "子节点 1 是引擎自动名 @Sprite2D@N")
	ok(String(kids[2].name).begins_with("@Sprite2D@"), "子节点 2 是引擎自动名 @Sprite2D@N")
	ok(String(kids[3].name).begins_with("RichTextLabel"),
		"子节点 3 叫 RichTextLabel*（= name_label.tscn 的根节点名；同名冲突时引擎会加 @N）")

	# 5) 贴图：**名字 → `GraphwarTextureLoader` 三张表 → res://…svg → client/assets/**.ctex**（§51）
	#
	# 原版 `ready` 订了 skin/face/hat 三个 graphics 事件，名字进 `HashMap<i32, String>`（+0x30），
	# `get_entity_skin_sprite`（x86 0x4bb6b0）拿名字去 loader 的皮肤表（+0x150）查 `Gd<Texture2D>`。
	# 本机有 client/assets/ ⇒ 真 `.ctex`（皮肤/脸/帽子都是 512×512）；没有 ⇒ 纯色兜底。
	var asset_mode: bool = bool(drawer.call("assets_available"))
	print("      assets_available = %s（assets_root = %s）"
		% [asset_mode, String(drawer.get("assets_root"))])
	ok(asset_mode == FileAccess.file_exists("res://assets/MANIFEST.tsv"),
		"assets_available() 与 GwAssets 同判据（<root>/MANIFEST.tsv 在不在）")
	var expected_paths := [
		"res://assets/skins/yellow.ctex",
		"res://assets/faces/regular_eyes.ctex",
		"res://assets/hats/soldier_helmet.ctex",
	]
	var textures: Array = []
	for i in range(3):
		var tex: Variant = kids[i].texture
		ok(tex != null, "子节点 %d 的 texture 非空" % i)
		ok(tex is Texture2D, "子节点 %d 的 texture 是 Texture2D" % i)
		if tex is Texture2D:
			textures.append(tex.get_instance_id())
			ok(String(drawer.call("sprite_texture_path", 0, i)) == String(tex.resource_path),
				"子节点 %d：sprite_texture_path(0, %d) == 贴图的 resource_path" % [i, i])
			if asset_mode:
				ok(String(tex.resource_path) == expected_paths[i],
					"子节点 %d 的贴图来自 %s（实际 \"%s\"）" % [i, expected_paths[i], tex.resource_path])
				ok(int(tex.get_width()) == 512 and int(tex.get_height()) == 512,
					"子节点 %d 的真贴图是 512×512（pck 里的 .ctex 就是 512²）" % i)
			else:
				ok(String(tex.resource_path) == "",
					"子节点 %d 是纯色兜底（ImageTexture 没有 resource_path）" % i)
				ok(int(tex.get_width()) == 8 and int(tex.get_height()) == 8,
					"子节点 %d 的兜底贴图是 8×8（texture_size）" % i)
		else:
			textures.append(-1)
			ok(false, "子节点 %d 的 text 不是 Texture2D，后面几条贴图断言无从验起" % i)
	# 统计口：本机要么 3 张全来自磁盘、要么 3 张全退化（同一个实例只 spawn 过一个实体）
	var stats: PackedInt64Array = drawer.call("texture_stats")
	if asset_mode:
		ok(int(stats[0]) == 3 and int(stats[1]) == 0 and int(stats[2]) == 0,
			"texture_stats() = [3 加载, 0 退化, 0 缺失]（实际 %s）" % [stats])
	else:
		ok(int(stats[0]) == 0 and int(stats[1]) == 3 and int(stats[2]) == 3,
			"没资产 ⇒ texture_stats() = [0, 3, 3]（实际 %s）" % [stats])
	# 三个 sprite 的两个原版常量
	ok(kids[0].flip_v == true and kids[1].flip_v == true and kids[2].flip_v == true,
		"三个 Sprite2D 都 flip_v = true（entity_drawer::SPRITE_FLIP_V）")
	ok(int(kids[0].texture_filter) == 4 and int(kids[1].texture_filter) == 4
			and int(kids[2].texture_filter) == 4,
		"三个 Sprite2D 都 texture_filter = 4（entity_drawer::SPRITE_TEXTURE_FILTER）")
	ok(textures.size() == 3 and textures[0] != textures[1] and textures[1] != textures[2]
			and textures[0] != textures[2],
		"三层贴图互不相同（皮肤 / 脸 / 帽子）")

	# 6) 位置 / 缩放 / 翻面 == 手算期望（§37.3）
	#
	# ⚠️ `tex_w` 不是常数：原版 `update_sprite` 读**这一层自己**的 `Texture2D::get_width()`
	# 算 `unit = 128/tex_w`。有 assets 时皮肤是 512（⇒ unit = 0.25），没 assets 时是兜底的 8。
	var tex_w0: int = int(kids[0].texture.get_width())
	print("      皮肤层贴图宽度 tex_w = %d（unit = 128/%d = %f）"
		% [tex_w0, tex_w0, 128.0 / float(tex_w0)])
	var want: Dictionary = expect_sprite(Vector2(W, H), TEAM_COLOR, tex_w0, 5.0, 5.0)
	print("      sprite0 position=%s scale=%s flip_h=%s"
		% [kids[0].position, kids[0].scale, kids[0].flip_h])
	print("      期望   position=%s scale=%s flip_h=%s"
		% [want["position"], want["scale"], want["flip_h"]])
	# ⚠️ T50（`docs/06-verification.md` (6-100)）：下面这两条原来是**纯镜像** —— 期望值由本脚本的
	# `expect_sprite()` 用**同一套算术**算出（实例 A 的第 3 处：`update_sprite` 的
	# `scale.x` 漏 `k` 时两边一起错、断言全绿，bug 活了 19 天 / 557 commit）。
	# 现在：
	#   · position 的期望值写成**字面量**（冻结真值），出处 `0x4b9530`：`size×0.5 ± k·x`
	#     / `size×0.5 − k·y`，k = 10 时就是 250+50 / 150−50；
	#   · scale **不再**与 `expect_sprite()` 比，改问"这具精灵在屏幕上多大"
	#     （`sprite_quad_px()`：贴图尺寸 × |scale|，见下面三条）。
	ok(kids[0].position.is_equal_approx(Vector2(300.0, 100.0)),
		"位置 == (300, 100)（k=10: 250+10·5, 150−10·5；与 tex_w 无关）——冻结真值，不是镜像")
	var q0: Vector2 = sprite_quad_px(kids[0])
	print("      屏幕上精灵四边形 = %.4f × %.4f px（k=10 ⇒ 闭式 128·k/60 = %.4f）"
		% [q0.x, q0.y, SPRITE_QUAD_K10])
	ok(absf(q0.y - SPRITE_QUAD_K10) <= 0.05,
		"**屏幕上的精灵高度 = 21.333 px ±0.05**（真值 = 128·k/60，k=10；来源见 SPRITE_QUAD_K10 注释）")
	ok(absf(q0.x - q0.y) <= 0.01,
		"屏幕上的精灵**宽 == 高**（各向同性）——`scale.x` 漏 k 时这条立刻红（实测会是 0.426 vs 21.33 px）")
	ok(absf(kids[0].scale.x + kids[0].scale.y) <= 1e-6,
		"scale.x == −scale.y（`0x4b9745`/`0x4b9749` 两条 mulss 的绝对值相同）——漏 k 时红")
	ok(kids[0].flip_h == true, "x > 0 ⇒ flip_h = true")
	ok(kids[1].position.is_equal_approx(kids[0].position)
			and kids[2].position.is_equal_approx(kids[0].position),
		"三层 sprite 位置相同（同一具士兵）")

	# 6b) **真机几何上的屏幕尺寸真值**（T50 新增；这是"这具精灵在屏幕上多大"的正主）
	#
	# 用**真帧实测的承载矩形** 1279.0 × 767.4（`fixtures/board_geometry_equiv.tsv` 行
	# `measured_live_1920x1160`：原版帧黑框 300..1578 × 195..961，两侧运行时同值）建一具，
	# 于是 k = 1279/50 = 25.58、四边形边长 = 128·k/60 = **54.5707 px**。
	# 这条断言**与 `update_sprite` 的内部量无关**：它把 `tex × |scale|` 换算成屏幕像素，
	# 再与上面那个由真帧承载矩形算出的数比 —— 漏 `k` 时会变成 0.426×128/60 = 0.9 px。
	var real_drawer: Object = EntityDrawer.new()
	if real_drawer != null:
		var rc: Control = real_drawer
		rc.set_size(Vector2(1279.0, 767.4))
		ok(int(real_drawer.call("spawn_entity", 0, 1.0, 1.0)) == 4,
			"真机几何实例 spawn_entity(0, 1, 1) == 4")
		var r_sprite: Sprite2D = rc.get_child(0)
		if r_sprite != null:
			var qr: Vector2 = sprite_quad_px(r_sprite)
			print("      真机几何(1279×767.4)：屏幕精灵 = %.4f × %.4f px（真值 %.4f）"
				% [qr.x, qr.y, SPRITE_QUAD_REAL])
			ok(absf(qr.y - SPRITE_QUAD_REAL) <= 0.5,
				"**屏幕上的精灵高度 = 54.57 px ±0.5**（真值 = 128·(1279/50)/60；R_w=1279 是真帧实测，"
				+ "见 fixtures/board_geometry_equiv.tsv、docs/06-verification.md (6-58/6-59.8) 的真帧 54.6 px）")
			ok(absf(qr.x - qr.y) <= 0.01,
				"真机几何下同样**宽 == 高**（各向同性，与 tex_w 无关）")
		rc.free()

	# 7) 名字标签：属性照 `recovered-src/name_label.tscn`
	var label: RichTextLabel = kids[3]
	ok(label.fit_content == true, "fit_content = true（name_label.tscn）")
	ok(label.scroll_active == false, "scroll_active = false（name_label.tscn）")
	ok(int(label.autowrap_mode) == 0, "autowrap_mode = 0 = OFF（name_label.tscn）")
	ok(label.size.is_equal_approx(Vector2(25.0, 40.0)),
		"初始尺寸 25×40（offset_right / offset_bottom，实际 %s）" % label.size)

	drawer.call("set_entity_name", 0, "Bob")
	ok(String(label.text) == "Bob", "set_entity_name 后 text == \"Bob\"（实际 \"%s\"）" % label.text)
	# ⚠️ T50（`docs/06-verification.md` (6-100)）：原来这里只有一条**镜像**断言
	# `label.position ≈ expect_label_position(...)`（同一套算术，`docs/06-verification.md` (6-59) 记的那次
	# "w 取成 label.size 而不是控件 size" 就是这么绿过去的）。现在留一条契约断言
	# （变换有没有被写下，**契约断言，不含语义**），再补两条**能被真实错误打破**的
	# 几何不变量 —— 布局意图是"标签水平居中在精灵上、垂直在精灵上方"，这两句与
	# `name_label_layout` 的具体算式无关，算错就红。
	var want_label: Vector2 = expect_label_position(label, Vector2(W, H), TEAM_COLOR, 5.0, 5.0)
	print("      label position=%s（镜像算 %s）min_size=%s"
		% [label.position, want_label, label.get_minimum_size()])
	ok(label.position.is_equal_approx(want_label),
		"名字标签位置 == name_label_layout 的手算结果（**契约断言，不含语义**：镜像）")
	# 布局用的是 `get_minimum_size()`（= 原版 `mw/mh`），**不是** `label.size`。
	# ⚠️ headless 下没有字体 ⇒ `mw = mh = 0`，所以这里只能说"标签左上角落在精灵 x 上、
	# 上沿在精灵中心上方"；真窗口下才是"标签矩形居中"。这一点写在断言消息里，免得误读。
	var mw: float = label.get_minimum_size().x
	var mh: float = label.get_minimum_size().y
	var label_cx: float = label.position.x + mw * 0.5
	var label_cy: float = label.position.y + mh * 0.5
	print("      [T50] label.position=%s mw/mh=%s ; sprite0.position=%s"
		% [str(label.position), str(Vector2(mw, mh)), str(kids[0].position)])
	ok(absf(label_cx - kids[0].position.x) <= 0.5,
		"标签**水平中心**落在精灵 x 上（按 mw 计；headless 下 mw=0 ⇒ 左上角对齐）"
		+ "——`w` 取错成 `label.size` 时这条会红")
	ok(label_cy <= kids[0].position.y,
		"标签**垂直中心**在精灵中心上方（k·(−1.5) 那一段；headless 下 mh=0 ⇒ 上沿在上方）"
		+ "——布局被夹到下方时红")

	# 8) 死亡淡出：alpha 来自 `entity_drawer::death_alpha`（0→1.0 / 30→0.5 / ≥60→0）
	var death_alpha_zero := float(drawer.call("set_entity_dead_ticks", 0, 0))
	ok(death_alpha_zero == 1.0 and label.visible and label.modulate.a == 1.0, "死亡当刻标签仍不透明")
	for i in range(3):
		ok(not kids[i].visible, "死亡当刻隐藏精灵层 %d" % i)
	drawer.call("relayout")
	var a30: float = float(drawer.call("set_entity_dead_ticks", 0, 30))
	for i in range(3):
		ok(not kids[i].visible, "淡出期间保持隐藏，层 %d" % i)
	ok(is_equal_approx(a30, 0.5), "死了 30 刻 ⇒ alpha = 0.5（实际 %f）" % a30)
	ok(is_equal_approx(label.modulate.a, 0.5), "label.modulate.a == 0.5（实际 %f）" % label.modulate.a)
	var a60: float = float(drawer.call("set_entity_dead_ticks", 0, 60))
	ok(is_equal_approx(a60, 0.0) and label.visible == false, "死了 ≥60 刻 ⇒ alpha = 0 且标签隐藏")
	for i in range(3):
		ok(not kids[i].visible, "淡出结束仍隐藏，层 %d" % i)
	var a_back: float = float(drawer.call("set_entity_dead_ticks", 0, -1))
	for i in range(3):
		ok(kids[i].visible and kids[i] == control.get_child(i), "复活复用并显示原精灵层 %d" % i)
	ok(is_equal_approx(a_back, 1.0) and label.visible == true, "复活（ticks = −1）⇒ alpha = 1 且标签可见")

	# 9) 第二个实体：独立布局（x < 0 ⇒ 不翻面）
	var created2: int = int(drawer.call("spawn_entity", 1, -5.0, 3.5))
	ok(created2 == 4, "第二个实体也建 4 个子节点")
	ok(int(drawer.call("entity_count")) == 2, "entity_count() == 2")
	ok(control.get_child_count() == 8, "两个实体 ⇒ 8 个子节点（实际 %d）" % control.get_child_count())
	var s1: Sprite2D = control.get_child(4)
	print("      sprite4 position=%s flip_h=%s" % [s1.position, s1.flip_h])
	# 冻结真值（`0x4b9530`：size×0.5 + s·k·x / size×0.5 − k·y，k=10、x=−5、y=3.5、s=+1）
	ok(s1.position.is_equal_approx(Vector2(200.0, 115.0)),
		"第二个实体位置 == (250−50, 150−35) = (200, 115)——冻结真值，不是镜像")
	ok(absf(sprite_quad_px(s1).y - SPRITE_QUAD_K10) <= 0.05,
		"第二个实体的屏幕精灵高度同样是 21.333 px ±0.05（尺寸与实体无关）")
	ok(s1.flip_h == false, "x < 0 ⇒ flip_h = false")

	# 10) remove_entity：queue_free 真的释放（要等一帧，延迟释放）
	var doomed: Node = control.get_child(7)
	ok(drawer.call("remove_entity", 1) == true, "remove_entity(1) 返回 true")
	ok(drawer.call("remove_entity", 1) == false, "remove_entity(1) 再调一次返回 false（不报错）")
	ok(int(drawer.call("entity_count")) == 1, "entity_count() 回到 1")
	await process_frame
	await process_frame
	ok(control.get_child_count() == 4,
		"queue_free 之后回到 4 个子节点（实际 %d）" % control.get_child_count())
	ok(not is_instance_valid(doomed), "被移除实体的子节点已经真的被释放（is_instance_valid == false）")

	# 11) GDScript 的 `EntityDrawer.new()`：第三条实例化路径
	var fresh: Object = EntityDrawer.new()
	ok(fresh != null and fresh is Control, "EntityDrawer.new() 出来的是 Control")
	if fresh != null:
		var fresh_control: Control = fresh
		fresh_control.set_size(Vector2(W, H))
		ok(int(fresh.call("spawn_entity", 7, 1.0, 2.0)) == 4, "新实例也能 spawn_entity")
		ok(fresh_control.get_child_count() == 4, "新实例有 4 个子节点")
		fresh_control.free()

	# 12) 进树：`_ready` / `_process` / `resized` 真的被引擎调到
	root.add_child(control)
	ok(control.is_inside_tree(), "节点能挂进场景树")
	await process_frame
	await process_frame
	var ready_calls: int = int(drawer.call("ready_call_count"))
	var process_calls: int = int(drawer.call("process_call_count"))
	print("      引擎回调: ready=%d process=%d resized=%d"
		% [ready_calls, process_calls, int(drawer.call("resized_call_count"))])
	ok(ready_calls >= 1, "_ready 被引擎调到（%d 次）" % ready_calls)
	ok(process_calls >= 1, "_process 被引擎调到（%d 次；实测不用 set_process，Godot 4.7 自己开）" % process_calls)

	# 13) 准备圈：`_draw` 真的把 3 段弧 + 3 个外凸箭头发出来了（`0x4b2890`，§50）
	#
	# 原版在 `EntityDrawer::draw` 里对**每一具**准备态士兵发 6 条图元：
	# 3 次 `draw_polygon`（箭头，`0x4b30b7`/`0x4b30e8`/`0x4b3119`，都经 `0x4b9a70`）
	# + 3 次 `draw_arc`（弧，`0x4b366c`/`0x4b36fd`/`0x4b378a`，经 GOT 槽 `0x9bc020`）。
	# 这里验的正是"那 6 条真的发到了引擎，而且实参就是那几条立即数"。
	var draws_before: int = int(drawer.call("draw_call_count"))
	var arcs_before: int = int(drawer.call("drawn_arc_total"))
	var polys_before: int = int(drawer.call("drawn_polygon_total"))

	ok(int(drawer.call("ring_count")) == 0, "还没有准备态实体 ⇒ ring_count() == 0")
	await process_frame
	await process_frame
	print("      _draw 累计 %d 次（+%d）" % [int(drawer.call("draw_call_count")),
		int(drawer.call("draw_call_count")) - draws_before])
	ok(int(drawer.call("draw_call_count")) > draws_before, "_draw 被引擎调到（每帧 queue_redraw ⇒ 每帧一次）")
	ok(int(drawer.call("drawn_arc_total")) == arcs_before,
		"**没有准备态 ⇒ 一条 draw_arc 都不发**（`_draw` 只看 prep 表）")
	ok(int(drawer.call("drawn_polygon_total")) == polys_before,
		"没有准备态 ⇒ 一个 draw_polygon 都不发")

	# 13.1 打开准备态：棋盘 (5,5)、pos_radius = 2.0、V = 0、base 查不到（⇒ H 恒 π/6）
	drawer.set("team_color", RING_COLOR)
	drawer.call("set_ring", 0, 5.0, 5.0, RING_POS_RADIUS, 0.0)
	ok(int(drawer.call("ring_count")) == 1, "set_ring(0, 5, 5, 2.0, 0.0) ⇒ ring_count() == 1")

	draws_before = int(drawer.call("draw_call_count"))
	arcs_before = int(drawer.call("drawn_arc_total"))
	polys_before = int(drawer.call("drawn_polygon_total"))
	await process_frame
	await process_frame
	var draws_delta: int = int(drawer.call("draw_call_count")) - draws_before
	var arcs_delta: int = int(drawer.call("drawn_arc_total")) - arcs_before
	var polys_delta: int = int(drawer.call("drawn_polygon_total")) - polys_before
	print("      _draw +%d 次 ⇒ draw_arc +%d、draw_polygon +%d（期望 3 倍 / 3 倍）"
		% [draws_delta, arcs_delta, polys_delta])
	ok(draws_delta >= 1, "准备态下 _draw 被调到（+%d 次）" % draws_delta)
	ok(arcs_delta == 3 * draws_delta, "每次 _draw 发 3 条 draw_arc（一具士兵三段弧）")
	ok(polys_delta == 3 * draws_delta, "每次 _draw 发 3 个 draw_polygon（一具士兵三个外凸箭头）")
	ok(int(drawer.call("last_arc_count")) == 3, "最近一次 _draw 的弧条数 == 3")

	# 13.2 逐条对立即数。⚠️ **2026-11-26（T21）语义更正**：原版把投影交给
	#      `draw_set_transform`（`0x4b2af8`：`pos = size×0.5`、`scale = (mirror ? -k : k, -k)`、
	#      `k = size.x/50`），所以 `draw_arc` / `draw_polygon` 收到的实参是**棋盘单位**：
	#      圆心就是 `PosInfo` 的 `(5,5)`、半径 `= pos_radius×1.5 = 3.0`（**不是** 30 px）。
	#      这里改的是**实参语义**（px → 棋盘单位），容差一个数没动；同时补一条断言钉住那条变换。
	var k: float = W / 50.0
	var center := Vector2(5.0, 5.0)                       # = PosInfo 的 x/y 原值
	var tf: PackedFloat64Array = drawer.call("last_transform")
	print("      期望圆心 %s（棋盘单位）/ 半径 %.3f；变换 = %s" % [center, RING_POS_RADIUS * RADIUS_SCALE, tf])
	ok(tf.size() == 4
			and _near(tf[0], W * 0.5) and _near(tf[1], H * 0.5)
			and _near(tf[2], k) and _near(tf[3], -k),
		"draw_set_transform == 槽 0x9bc018 的实参 (size×0.5, 0, (k,−k))，k = size.x/50 = %.1f" % k)

	var a0: PackedFloat64Array = drawer.call("last_arc", 0)
	print("      arc0 = %s" % [a0])
	ok(a0.size() == 12,
		"last_arc(0) 返回 12 个数：cx, cy, r, start, end, 折点, 线宽, AA, r, g, b, a")
	ok(_near(a0[0], center.x) and _near(a0[1], center.y),
		"第 1 条 draw_arc 的圆心 == PosInfo 的 (%.1f, %.1f)（棋盘单位，变换负责投影）" % [center.x, center.y])
	ok(_near(a0[2], RING_POS_RADIUS * RADIUS_SCALE),
		"半径 == pos_radius×1.5 == 3.0 棋盘单位（1.5 = 槽 0x1b9b98）")
	ok(_near(a0[3], -HALF_ANGLE_MIN) and _near(a0[4], HALF_ANGLE_MIN),
		"第 1 条弧 start/end == ∓π/6（A0 − H / A0 + H：subsd 0x4b3620 / addsd 0x4b362c）")
	ok(int(a0[5]) == ARC_POINTS, "point_count == 10（mov $0xa,%esi @0x4b3655/0x4b36e6/0x4b3773）")
	ok(_near(a0[6], ARC_WIDTH), "width == 0.3（f32 0x3e99999a，槽 0x1bb2b4）")
	ok(a0[7] == 0.0, "antialiased == false（xor %ecx,%ecx）")
	ok(_near(a0[8], 0x7d / 255.0) and _near(a0[9], 0x68 / 255.0)
			and _near(a0[10], 0.0) and _near(a0[11], 1.0),
		"颜色 == #7D6800（team_color 0x00687d 按「低字节 = R」展开，alpha 1.0）")

	var a1: PackedFloat64Array = drawer.call("last_arc", 1)
	var a2: PackedFloat64Array = drawer.call("last_arc", 2)
	ok(_near((a1[3] + a1[4]) * 0.5, SEGMENT_STEP),
		"第 2 条弧的中分角 == 2π/3 = 2.0943951023931953（槽 0x19f9e8）")
	ok(_near((a2[3] + a2[4]) * 0.5, SEGMENT_STEP2),
		"第 3 条弧的中分角 == 4π/3 = 4.1887902047863905（槽 0x19fbf8）")
	ok(_near(a0[3] + 2.0 * HALF_ANGLE_MIN, a0[4]),
		"张开态单段张角 == 2×π/6 = 60°（三段合计 180°，画面上是断开的）")
	# 13.3 箭头：3 个顶点，尖端在 r、底边两点在 r+0.5、张 12°
	var p0: PackedVector2Array = drawer.call("last_polygon", 0)
	print("      arrow0 = %s" % [p0])
	ok(p0.size() == 3, "第 1 个箭头是 3 顶点多边形（原版走 draw_polygon）")
	ok(_near(p0[0].x, center.x + RING_POS_RADIUS * RADIUS_SCALE)
			and _near(p0[0].y, center.y),
		"尖端 == 圆心 + 3.0 棋盘单位（θ = A0 = 0 ⇒ 落在 +x 方向）")
	ok(_near(p0[0].distance_to(center), RING_POS_RADIUS * RADIUS_SCALE),
		"尖端在半径 r 上（3.0 棋盘单位 = pos_radius×1.5）")
	ok(_near(p0[1].distance_to(center), RING_POS_RADIUS * RADIUS_SCALE + ARROW_RADIUS_DELTA),
		"底边两点在 r + 0.5 上（3.5 棋盘单位；0.5 是槽 0x19f6d0）")
	ok(_near(absf((p0[1] - center).angle_to(p0[2] - center)), 2.0 * ARROW_HALF_SPREAD),
		"底边张角 == 2×6° = 12°（槽 0x19fb68 / 0x19fc80）")

	# 13.3b **队色的语义**（替掉第 1 组那条 `team_color` 往返契约断言 T50）：
	# 改 `team_color` 之后画出来的图元颜色必须跟着变 —— 这条能被打断
	# （属性没接到 Rust 字段、或画的时候没用队色，都会红）。
	# `last_arc()` 的 [8..11] 是颜色的 r/g/b/a 四个分量（见上面那条 #7D6800 断言）
	var arc_ca: PackedFloat64Array = drawer.call("last_arc", 0)
	drawer.set("team_color", 0xff0000)      # 0x0000ff 打包 ⇒ 低字节 R = 0xff
	drawer.call("set_ring", 0, 5.0, 5.0, RING_POS_RADIUS, 0.0)
	await process_frame
	await process_frame
	var arc_cb: PackedFloat64Array = drawer.call("last_arc", 0)
	print("      team_color 0x%x ⇒ 图元色 r=%.3f ／ 0xff0000 ⇒ r=%.3f"
		% [RING_COLOR, arc_ca[8], arc_cb[8]])
	ok(not _near(arc_ca[8], arc_cb[8]),
		"**改 team_color ⇒ 画出来的图元颜色跟着变**（队色真的接进了绘制，不只是 set/get 往返）")
	drawer.set("team_color", RING_COLOR)
	drawer.call("set_ring", 0, 5.0, 5.0, RING_POS_RADIUS, 0.0)
	await process_frame
	await process_frame

	# 13.4 闭合：base 命中 ⇒ H = min(π/6 + (V−base)/60, 61.5°)，V = 60 ⇒ 封顶
	ok(bool(drawer.call("set_ring_base", 0, 0.0)) == true,
		"set_ring_base(0, 0.0) 命中哈希表（0x4b34e6 的 je 不跳）⇒ true")
	drawer.call("set_ring", 0, 5.0, 5.0, RING_POS_RADIUS, 60.0)
	await process_frame
	await process_frame
	var c0: PackedFloat64Array = drawer.call("last_arc", 0)
	print("      闭合态 arc0 = %s" % [c0])
	ok(_near(c0[4] - c0[3], 2.0 * HALF_ANGLE_MAX),
		"闭合态单段张角 == 2×61.5° = 123°（H 被 minsd 封顶到 1.0733774899765125）")
	ok(_near((c0[3] + c0[4]) * 0.5, 60.0 / 120.0),
		"中分角 == V/120 == 0.5（槽 0x19f620 = 120.0）")
	ok(_near(c0[2], RING_POS_RADIUS * RADIUS_SCALE), "半径与 V 无关（仍是 3.0 棋盘单位）")

	# 13.5 关掉准备态：一条都不再发（"该有的分支判断"）
	arcs_before = int(drawer.call("drawn_arc_total"))
	polys_before = int(drawer.call("drawn_polygon_total"))
	ok(bool(drawer.call("clear_ring", 0)) == true, "clear_ring(0) 返回 true（之前在准备态）")
	ok(int(drawer.call("ring_count")) == 0, "clear_ring 之后 ring_count() == 0")
	ok(bool(drawer.call("clear_ring", 0)) == false, "再 clear_ring(0) 返回 false（不报错）")
	await process_frame
	await process_frame
	ok(int(drawer.call("drawn_arc_total")) == arcs_before, "**关掉准备态之后不再发 draw_arc**")
	ok(int(drawer.call("drawn_polygon_total")) == polys_before, "关掉准备态之后不再发 draw_polygon")
	ok(int(drawer.call("last_arc_count")) == 0, "last_arc_count() 回到 0")

	# 恢复队色：后面两段按 `TEAM_COLOR` 手算 sprite 位置（这里只影响镜像位，两个值都不翻面）
	drawer.set("team_color", TEAM_COLOR)

	# 14) 尺寸变了 ⇒ `resized` ⇒ 重摆（k 从 10 变 20）
	control.set_size(Vector2(W * 2.0, H * 2.0))
	await process_frame
	var resized_calls: int = int(drawer.call("resized_call_count"))
	ok(resized_calls >= 1, "resized 信号真的连上了（on_resized 被调到 %d 次）" % resized_calls)
	print("      放大后 sprite0 position=%s" % [kids[0].position])
	# 冻结真值（k 从 10 变 20 ⇒ 500+20·5 / 300−20·5）
	ok(kids[0].position.is_equal_approx(Vector2(600.0, 200.0)),
		"控件放大到 1000×600 ⇒ 位置重摆成 (600, 200)——冻结真值")
	# 屏幕尺寸**随 k 线性**（k 翻倍 ⇒ 四边形边长翻倍）。这条与"抄一遍算式"无关：
	# 只要 k 的取法错（例如取成控件高度的一半、或忘了 /50），比例就不再是 2。
	var q_resized: Vector2 = sprite_quad_px(kids[0])
	ok(absf(q_resized.y - 2.0 * SPRITE_QUAD_K10) <= 0.05,
		"控件宽翻倍 ⇒ 屏幕精灵高度翻倍 = 42.667 px ±0.05（k = size.x/50 的线性性）")

	# 15) 贴图链的三种取法（§51）——**三种都要验**，因为"有 assets"不是所有机器都成立
	#
	# ```text
	# 16.1 有 assets：名字 → loader 表 → res://assets/**.ctex；每层按**自己**的 tex_w 算缩放
	# 16.2 没有 assets（assets_root = ""）：优雅退化成纯色，不崩
	# 16.3 名字不在 GraphwarTextureLoader 的表里：同样退化，且 missing_assets() 点名
	# ```
	#
	# 这几种都建**新实例**，不碰上面那个 `drawer`（它的子节点索引被前面几组断言钉死了）。

	# 15.1 bot 的外观：真机 dump 里 Bot 用 `skins/bot_2.svg` + `faces/no_face.svg` + `hats/no_hat.svg`
	#      （`docs/16-client.md` §2.1.10，**观测**）。注意三者宽度不同：512 / 128 / 512。
	var bot: Object = EntityDrawer.new()
	ok(bot != null, "EntityDrawer.new() 还能建第二个实例（贴图验收用）")
	if bot != null:
		var bc: Control = bot
		bc.set_size(Vector2(W, H))
		ok(int(bot.call("spawn_entity", 0, 5.0, 5.0)) == 4, "bot 实例 spawn_entity(0, 5, 5) == 4")
		ok(bool(bot.call("set_entity_look", 0, "bot_2", "no_face", "no_hat")) == true,
			"set_entity_look(0, \"bot_2\", \"no_face\", \"no_hat\") == true")
		var look: PackedStringArray = bot.call("entity_look", 0)
		ok(look.size() == 3 and String(look[0]) == "bot_2" and String(look[1]) == "no_face"
				and String(look[2]) == "no_hat",
			"entity_look(0) 往返一致（%s）" % [look])
		if asset_mode:
			ok(String(bot.call("sprite_texture_path", 0, 0)) == "res://assets/skins/bot_2.ctex",
				"bot 的皮肤层 = res://assets/skins/bot_2.ctex")
			ok(String(bot.call("sprite_texture_path", 0, 1)) == "res://assets/faces/no_face.ctex",
				"bot 的脸层 = res://assets/faces/no_face.ctex")
			ok(String(bot.call("sprite_texture_path", 0, 2)) == "res://assets/hats/no_hat.ctex",
				"bot 的帽子层 = res://assets/hats/no_hat.ctex")
			var b0: Sprite2D = bc.get_child(0)
			var b1: Sprite2D = bc.get_child(1)
			ok(int(b0.texture.get_width()) == 512 and int(b1.texture.get_width()) == 128,
				"bot 皮肤 512×512、脸 no_face 128×128（pck 里就是这样，%d/%d）"
				% [b0.texture.get_width(), b1.texture.get_width()])
			# `update_sprite` 的 `unit = 128/tex_w` 是**每层自己的**贴图宽度 ⇒ 两层的 scale 不同
			# 冻结真值（`0x4b9745`：|scale| = (k/60)·(128/tex_w)，k=10）
			#   tex 512 ⇒ |scale| = (10/60)·(128/512) = 0.0416667
			#   tex 128 ⇒ |scale| = (10/60)·(128/128) = 0.1666667
			ok(absf(absf(b0.scale.y) - 0.0416667) <= 1e-6,
				"皮肤层 |scale| = (10/60)·(128/512) = 0.0416667（冻结真值，tex_w=512）")
			ok(absf(absf(b1.scale.y) - 0.1666667) <= 1e-6,
				"脸层 |scale| = (10/60)·(128/128) = 0.1666667（冻结真值，tex_w=128）")
			ok(not b0.scale.is_equal_approx(b1.scale), "两层 scale 不同（各读自己的贴图宽度）")
			# **真正咬 k 与 tex_w 关系的那条**：屏幕上两层一样大（= 128·k/60，与 tex_w 无关）。
			# `unit = 128/tex_w` 若漏掉或 tex_w 取错，这条立刻红。
			var qb0: Vector2 = sprite_quad_px(b0)
			var qb1: Vector2 = sprite_quad_px(b1)
			print("      512 层屏幕 %s px / 128 层屏幕 %s px" % [str(qb0), str(qb1)])
			ok(absf(qb0.y - qb1.y) <= 0.01 and absf(qb0.y - SPRITE_QUAD_K10) <= 0.05,
				"**512 层与 128 层在屏幕上一样大 = 21.333 px**（unit 各读自己的 tex_w ⇒ tex×|scale| 与 tex_w 无关）")
		bc.free()

	# 15.2 没有 assets 的机器：`assets_root = ""` 就是同一件事（不读盘）
	var noassets: Object = EntityDrawer.new()
	ok(noassets != null, "第三个实例（模拟没有 assets 的机器）")
	if noassets != null:
		var nc: Control = noassets
		nc.set_size(Vector2(W, H))
		noassets.set("assets_root", "")
		ok(bool(noassets.call("assets_available")) == false,
			"assets_root = \"\" ⇒ assets_available() == false（等价于没有 client/assets/）")
		ok(int(noassets.call("spawn_entity", 0, 5.0, 5.0)) == 4,
			"**没有 assets 也照样 spawn**（4 个子节点，不崩）")
		var fb_paths_ok := true
		var fb_sizes_ok := true
		for i in range(3):
			var sp: Sprite2D = nc.get_child(i)
			var t: Variant = sp.texture
			if t == null or not (t is Texture2D) or String(t.resource_path) != "":
				fb_paths_ok = false
			elif int(t.get_width()) != 8 or int(t.get_height()) != 8:
				fb_sizes_ok = false
		ok(fb_paths_ok, "没资产 ⇒ 三层都是纯色兜底（texture 非空、resource_path 为空）")
		ok(fb_sizes_ok, "没资产 ⇒ 兜底贴图 8×8（texture_size 默认值）")
		var st2: PackedInt64Array = noassets.call("texture_stats")
		ok(int(st2[0]) == 0 and int(st2[1]) == 3,
			"没资产 ⇒ texture_stats() = [0 加载, 3 退化]（实际 %s）" % [st2])
		var miss2: PackedStringArray = noassets.call("missing_assets")
		ok(miss2.size() == 3 and miss2.has("skins/yellow")
				and miss2.has("faces/regular_eyes") and miss2.has("hats/soldier_helmet"),
			"没资产 ⇒ missing_assets() 点名缺哪三个（%s）" % [miss2])
		# 换外观也照样退化，而且不会崩
		ok(bool(noassets.call("set_entity_look", 0, "bot_2", "no_face", "no_hat")) == true,
			"没资产时 set_entity_look 仍然返回 true")
		ok(String(noassets.call("sprite_texture_path", 0, 2)) == "",
			"没资产 + 换外观 ⇒ 帽子层仍是纯色（resource_path 为空）")
		var st3: PackedInt64Array = noassets.call("texture_stats")
		ok(int(st3[1]) == 6, "没资产 + 换外观 ⇒ 退化计数涨到 6（三张默认 + 三张新名字）")
		nc.free()

	# 15.3 名字不在 loader 的表里（不是资产问题，是名字错）
	var odd: Object = EntityDrawer.new()
	ok(odd != null, "第四个实例（验「名字不在表里」）")
	if odd != null:
		var oc: Control = odd
		oc.set_size(Vector2(W, H))
		odd.set("assets_root", String(drawer.get("assets_root")))
		ok(int(odd.call("spawn_entity", 0, 5.0, 5.0)) == 4, "第四个实例也能 spawn")
		ok(bool(odd.call("set_entity_look", 0, "no_such_skin", "regular_eyes", "soldier_helmet")) == true,
			"set_entity_look 接受表里没有的名字（不崩）")
		ok(String(odd.call("sprite_texture_path", 0, 0)) == "",
			"表里没有的名字 ⇒ 皮肤层退化成纯色")
		var miss3: PackedStringArray = odd.call("missing_assets")
		ok(miss3.has("skins/no_such_skin"),
			"missing_assets() 里点名 skins/no_such_skin（%s）" % [miss3])
		if asset_mode:
			ok(String(odd.call("sprite_texture_path", 0, 1)) == "res://assets/faces/regular_eyes.ctex"
					and String(odd.call("sprite_texture_path", 0, 2)) == "res://assets/hats/soldier_helmet.ctex",
				"只有皮肤那一层退化，脸/帽子仍是真贴图")
		ok(bool(odd.call("set_entity_look", 99, "yellow", "no_face", "no_hat")) == false,
			"set_entity_look 对不存在的实体返回 false")
		oc.free()


	# 16) 位置表：`GraphwarPlanePosManager::get_all_positions` 接进 `_draw` / `relayout`（§46）
	#
	# 原版 `EntityDrawer::draw`（x86 `0x4b2890`）在 `0x4b2e32` 调 `get_all_positions`，
	# 拿到的 `Vec<u32>` **原序**直接喂循环（`0x4b3135 mov r15d,[rcx]`），循环里
	# `0x4b314b` 调 `get_position` 取三份 f64（x / y / 半径 → `[rsp+0xb0]/[rsp+0xa8]/[rsp+0x60]`）；
	# 取表到循环头那一段**没有排序调用** ⇒ 原版顺序 = 散列序（§45.8 标 `未知`）。
	# 本类先 `get_all_positions` 再按 id 升序（**我方差异**），所以下面两组断言要能证明：
	#   ① 表里有 N 个 ⇒ 画 N 个（而且圆心/半径来自表，不是 `set_ring` 那份坐标）；
	#   ② 两个不同插入顺序 ⇒ 画出来的顺序与 9 条弧实参**完全一致**。
	var pos_a: Object = EntityDrawer.new()
	var pos_b: Object = EntityDrawer.new()
	ok(pos_a != null and pos_b != null, "位置表用两个新实例（正序 / 逆序插入）")
	if pos_a != null and pos_b != null:
		var ca: Control = pos_a
		var cb: Control = pos_b
		for c in [ca, cb]:
			c.set_size(Vector2(W, H))
		pos_a.set("team_color", TEAM_COLOR)
		pos_b.set("team_color", TEAM_COLOR)
		ok(int(pos_a.call("pos_count")) == 0, "新实例的位置表是空的（pos_count() == 0）")
		var drawn0: PackedInt64Array = pos_a.call("pos_drawn_ids")
		ok(drawn0.size() == 0, "还没画过 ⇒ pos_drawn_ids() 为空")

		# 三条 `PosInfo` 的三份 f64（x / y / radius）。id 故意乱序写进表。
		var rows := [
			{"id": 2, "pos": Vector3(2.0, -3.0, 2.0)},
			{"id": 0, "pos": Vector3(0.0, 4.0, 1.0)},
			{"id": 1, "pos": Vector3(-4.0, 1.0, 3.0)},
		]
		for r in rows:
			ok(bool(pos_a.call("pos_set_position", r["id"], r["pos"].x, r["pos"].y, r["pos"].z)) == true,
				"pos_set_position(%d, %s) == true" % [r["id"], r["pos"]])
		# 第二个实例：同一批数据**逆序**插入（用于"两顺序插入 → 结果一致"）
		for i in range(rows.size() - 1, -1, -1):
			var rr: Dictionary = rows[i]
			pos_b.call("pos_set_position", rr["id"], rr["pos"].x, rr["pos"].y, rr["pos"].z)

		ok(int(pos_a.call("pos_count")) == 3, "写了 3 条 ⇒ pos_count() == 3")
		var raw_ids: PackedInt64Array = pos_a.call("pos_ids_raw")
		var sorted_ids: PackedInt64Array = pos_a.call("pos_ids_sorted")
		ok(raw_ids.size() == 3, "pos_ids_raw() = get_all_positions() 的原序，3 个 id（实际 %s）" % [raw_ids])
		ok(sorted_ids.size() == 3 and _ids_ascending(sorted_ids),
			"pos_ids_sorted() 是 id 升序 [0,1,2]（实际 %s）" % [sorted_ids])
		ok(_same_id_set(raw_ids, sorted_ids), "排序只改顺序、不改集合（原序 %s）" % [raw_ids])
		var got2: PackedFloat64Array = pos_a.call("pos_get_position", 2)
		ok(got2.size() == 3 and _near(got2[0], 2.0) and _near(got2[1], -3.0) and _near(got2[2], 2.0),
			"pos_get_position(2) == 写进去的三份 f64 [2, −3, 2]（实际 %s）" % [got2])
		ok(int(pos_a.call("pos_event_count")) == 3,
			"set_position 每条发一条 PosInfo(26) ⇒ 事件队列 3 条（原版 0x3c659f 的 tag）")

		# 门：只有"准备态"（`prep`）里的实体才画。原版这里是 `get_alive`（0x454950）+
		# `is_on_turn`（0x462b50）两个 manager 的门，本类用 `prep` 近似（§46 的推断）。
		# 故意把 `set_ring` 的坐标写成 (0,0)、半径 0.25：**与表里的值完全不同**，
		# 这样"圆心/半径到底来自哪张表"才断得住。
		for r in rows:
			pos_a.call("set_ring", r["id"], 0.0, 0.0, 0.25, 0.0)
			pos_b.call("set_ring", r["id"], 0.0, 0.0, 0.25, 0.0)
		ok(int(pos_a.call("ring_count")) == 3, "三具都在准备态（ring_count() == 3）")

		root.add_child(ca)
		root.add_child(cb)
		await process_frame
		await process_frame

		var drawn: PackedInt64Array = pos_a.call("pos_drawn_ids")
		print("      位置表画出来的 id 顺序: %s（原序 %s）" % [drawn, raw_ids])
		ok(drawn.size() == 3 and int(drawn[0]) == 0 and int(drawn[1]) == 1 and int(drawn[2]) == 2,
			"表驱动 ⇒ 画的是 id 升序 [0,1,2]（实际 %s）" % [drawn])
		ok(int(pos_a.call("last_arc_count")) == 9, "3 具 × 3 段弧 == 9 条 draw_arc")

		# 圆心 = 表里的 (x,y) **原值**（棋盘单位；投影交给 `draw_set_transform`，T21 语义更正）；
		# 半径 = 表里 radius × 1.5（棋盘单位）。
		# 数据：id 0 (0,4,r=1) → 中心 (0,4)、半径 1.5；id 1 (−4,1,r=3) → (−4,1)、4.5；
		#       id 2 (2,−3,r=2) → (2,−3)、3.0。
		var k_pos: float = W / 50.0
		var want_centers := [Vector2(0.0, 4.0), Vector2(-4.0, 1.0), Vector2(2.0, -3.0)]
		var want_radii := [1.0 * RADIUS_SCALE, 3.0 * RADIUS_SCALE, 2.0 * RADIUS_SCALE]
		var centers_ok := true
		var radii_ok := true
		for e in range(3):
			var arc: PackedFloat64Array = pos_a.call("last_arc", e * 3)
			if not (_near(arc[0], want_centers[e].x) and _near(arc[1], want_centers[e].y)):
				centers_ok = false
			if not _near(arc[2], want_radii[e]):
				radii_ok = false
		ok(centers_ok, "三条弧的圆心 == 表里 x/y 的原值（(0,4)/(−4,1)/(2,−3)），不是 set_ring 的 (0,0)")
		ok(radii_ok, "半径 == 表里 radius×1.5（1.5 / 4.5 / 3.0 棋盘单位）")

		# 表里有、准备态里没有 ⇒ 不画（门在起作用）
		ok(bool(pos_a.call("pos_set_position", 7, 1.0, 1.0, 2.0)) == true,
			"表里再加一条 id 7（**不**进准备态）")
		await process_frame
		await process_frame
		var drawn3: PackedInt64Array = pos_a.call("pos_drawn_ids")
		ok(int(pos_a.call("last_arc_count")) == 9 and drawn3.size() == 3,
			"表里有 / 准备态里没有 ⇒ 不画（门 = 0x454950 get_alive + 0x462b50 is_on_turn 的近似）")

		# ② 两个不同插入顺序 ⇒ 结果一致（这条才是"排序有效"的证明）
		var drawn_b: PackedInt64Array = pos_b.call("pos_drawn_ids")
		ok(drawn_b.size() == 3 and int(drawn_b[0]) == 0 and int(drawn_b[1]) == 1
				and int(drawn_b[2]) == 2,
			"逆序插入的那个实例，画出来也是 [0,1,2]（实际 %s）" % [drawn_b])
		ok(_same_ids(drawn, drawn_b), "两个插入顺序 ⇒ pos_drawn_ids() 完全一致")
		var arcs_equal := true
		if int(pos_b.call("last_arc_count")) != 9:
			arcs_equal = false
		else:
			for i in range(9):
				var xa: PackedFloat64Array = pos_a.call("last_arc", i)
				var xb: PackedFloat64Array = pos_b.call("last_arc", i)
				if xa.size() != 12 or xb.size() != 12:
					arcs_equal = false
					break
				for j in range(12):
					if not _near(xa[j], xb[j]):
						arcs_equal = false
						break
				if not arcs_equal:
					break
		ok(arcs_equal, "两个插入顺序 ⇒ 9 条 draw_arc 的 12 个实参逐条一致（排序真的生效）")

		# ③ 代偿路径：`pos_table_enabled = false` ⇒ 回到 `prep`（`set_ring` 那套坐标）
		pos_a.set("pos_table_enabled", false)
		await process_frame
		await process_frame
		ok(int(pos_a.call("last_arc_count")) == 9,
			"关掉位置表 ⇒ 仍按 prep 画 3 具（代偿路径保留，一条没删）")
		var fb: PackedFloat64Array = pos_a.call("last_arc", 0)
		ok(_near(fb[0], 0.0) and _near(fb[1], 0.0),
			"代偿路径的圆心 == prep 里的 (0,0)（棋盘单位原值）")
		ok(_near(fb[2], 0.25 * RADIUS_SCALE), "代偿路径的半径 == prep 的 0.25×1.5（0.375 棋盘单位）")
		pos_a.set("pos_table_enabled", true)
		await process_frame
		await process_frame

		# ④ `process`/`relayout` 那条读表（原版 `0x4b4f24` get_all_positions、`0x4b5004`
		#    get_position）：`spawn_entity` 给的坐标会被表里的覆盖
		ok(int(pos_a.call("spawn_entity", 0, 9.0, 9.0)) == 4,
			"spawn_entity(0, 9, 9)：先按 (9,9) 建 4 个子节点")
		pos_a.call("relayout")
		var sp0: Sprite2D = ca.get_child(0)
		var texw: int = int(sp0.texture.get_width())
		print("      sprite0 position=%s（按表坐标 (0,4) ⇒ 冻结真值 (250, 110)）" % sp0.position)
		# 冻结真值（`0x4b9530`：250 + 10·0 = 250、150 − 10·4 = 110）——**不是**镜像
		ok(sp0.position.is_equal_approx(Vector2(250.0, 110.0)),
			"spawn_entity 的 (9,9) 被表里的 (0,4) 覆盖 ⇒ sprite 位置 == (250, 110)（冻结真值）")

		# 0x4b347a 从当前实体取得颜色。两具实体同帧绘制，另一具颜色不能被覆盖。
		pos_a.call("spawn_entity", 1, 9.0, 9.0)
		pos_a.call("set_entity_name_color", 0, Color(0.25, 0.5, 0.75))
		pos_a.call("set_entity_name_color", 1, Color(0.875, 0.125, 0.5))
		ca.queue_redraw()
		await process_frame
		await process_frame
		var ring_a: PackedFloat64Array = pos_a.call("last_arc", 0)
		var ring_b: PackedFloat64Array = pos_a.call("last_arc", 3)
		ok(_near(ring_a[8], 0.25) and _near(ring_a[9], 0.5) and _near(ring_a[10], 0.75),
			"同帧第一具实体的准备圈保留自己的 RGB")
		ok(_near(ring_b[8], 0.875) and _near(ring_b[9], 0.125) and _near(ring_b[10], 0.5),
			"同帧第二具实体的准备圈独立取色")

		# ⑤ 删表：只认 tag 14，返回"原来有没有"
		ok(bool(pos_a.call("pos_remove", 7)) == true, "pos_remove(7) == true（表里有）")
		ok(bool(pos_a.call("pos_remove", 7)) == false, "pos_remove(7) 再调一次 == false（不报错）")
		ok(int(pos_a.call("pos_count")) == 3, "删掉 id 7 ⇒ 回到 3 条")

		ca.queue_free()
		cb.queue_free()
		await process_frame
		await process_frame
		ok(not is_instance_valid(pos_a) and not is_instance_valid(pos_b),
			"两个位置表实例都被 queue_free 回收")

	# 17) **内核事件通道**（任务 42，`docs/16-client.md` §47）：把两条链路真跑一遍
	#
	# 原版逐环节（地址见 §47）：
	#
	# ```text
	# 生产  GraphwarPlanePosManager::set_position        x86 0x3c64c0
	#         └─ GraphwarEventQueue::add_event(PosInfo=26) x86 0x3d3530
	# 派发  GraphwarEventHandler::process_events         arm64 0x486970
	# 订阅  EntityDrawer::ready 的 6 次 subscribe         x86 0x4b4130 → 0x514b40
	#         └─ 闭包唯一副作用： self[+0x108] = 1         x86 0x4b4990
	# 消费  EntityDrawer::draw / process **直接读位置表** x86 0x4b2890 / 0x4b4b60
	# ```
	#
	# ⇒ 这里验的正是那三件事：**事件只置脏**、**数据是拉出来**的、
	#   拉出来的东西真的进了 `_draw`（而不是靠播放屏按回合状态代填）。
	ok(int(drawer.call("kernel_subscriptions")) == 0, "还没调 kernel_subscribe ⇒ 订阅数 0")
	var subs: int = int(drawer.call("kernel_subscribe"))
	ok(subs == 6, "kernel_subscribe() 订上 6 条（= `ready` 的 6 个事件名，实际 %d）" % subs)
	ok(int(drawer.call("kernel_subscriptions")) == 6, "订阅数读回 6")
	ok(int(drawer.call("ring_count")) == 0, "通道开着但位置表空 ⇒ 环仍是 0（不凭空画）")

	# 16.1 生产端：真调 `GraphwarPlanePosManager::set_position`（x86 0x3c64c0）
	ok(bool(drawer.call("kernel_push_position", 0, 5.0, 5.0, RING_POS_RADIUS)) == true,
		"kernel_push_position(0, 5, 5, 2.0) 真的写进位置表")
	ok(int(drawer.call("ring_count")) == 0,
		"事件还在队列里、没 pump ⇒ 一个环都不画（**原版的事件只是脏信号**）")
	ok(bool(drawer.call("kernel_dirty")) == false, "还没 pump ⇒ 脏标志 +0x108 仍是 false")

	# 16.2 投递 + 拉：pump 之后 `prep` 表由**位置表**填（不是事件载荷，也不是调用方代填）
	var events0: int = int(drawer.call("kernel_events"))
	var delivered: int = int(drawer.call("kernel_pump"))
	ok(delivered >= 1, "kernel_pump() 投递了 ≥1 条订阅事件（实际 %d）" % delivered)
	ok(int(drawer.call("kernel_events")) > events0, "累计投递数涨了")
	ok(bool(drawer.call("kernel_dirty")) == false,
		"拉完清脏（原版 `process` 末尾 x86 0x4b5409 `mov byte [rbx+0x108],0`）")
	var tags: PackedInt64Array = drawer.call("kernel_last_tags")
	ok(tags.size() >= 1 and int(tags[tags.size() - 1]) == 26,
		"投递的最后一条是 PosInfo(26)（`kernel_last_tags` = %s）" % [tags])
	ok(int(drawer.call("ring_count")) == 1, "拉完 ⇒ prep 表里 1 条（ring_count == 1）")
	ok(int(drawer.call("kernel_pulled")) >= 1, "累计拉到 ≥1 条位置")
	ok(int(drawer.call("kernel_pulls")) >= 1, "累计拉过 ≥1 次")

	# 16.3 拉到的东西真的进了 `_draw`：圆心/半径就是位置表那三个 f64
	#
	# 驱动量 `V` 是原版 `draw` 里 `0x4b2e10 call 0x519530` 的返回值。容器里那台
	# `GraphwarTickHandler` 的基准是 `(0,0)`（epoch）⇒ 真读数是 epoch 量级，角度没法手算。
	# 所以先把**虚拟时钟**摆到 0（同 `graphwar_plane_class::set_fractional_tick` 的做法，
	# 只摆时钟、不碰数据），再逐位对角度。
	ok(bool(drawer.call("kernel_set_clock", 0.0)) == true, "kernel_set_clock(0.0) 摆好虚拟时钟")
	ok(String(drawer.call("kernel_clock_source")) == "override", "时钟来源 == override")
	ok(int(drawer.call("kernel_pump")) >= 0, "再 pump 一次（让 V = 0 进 prep 表）")
	await process_frame
	await process_frame
	var k2: float = control.size.x / 50.0
	var c_center := Vector2(5.0, 5.0)        # 表里 (pos_x, pos_y) 的原值（棋盘单位）
	var g0: PackedFloat64Array = drawer.call("last_arc", 0)
	print("      内核链条 arc0 = %s" % [g0])
	ok(int(drawer.call("last_arc_count")) == 3, "位置表 1 条 ⇒ `_draw` 发 3 段弧")
	ok(g0.size() == 12 and _near(g0[0], c_center.x) and _near(g0[1], c_center.y),
		"圆心 == 位置表的 (pos_x, pos_y) = (%.1f, %.1f)（棋盘单位）" % [c_center.x, c_center.y])
	ok(_near(g0[2], RING_POS_RADIUS * RADIUS_SCALE),
		"半径 == 位置表的 pos_radius×1.5 == 3.0 棋盘单位（第 3 个 f64 就是半径）")
	# 驱动量 V 来自 `GraphwarTickHandler::get_fractional_tick`（x86 0x519530）——
	# 本局那个 tick handler 没推进过 ⇒ V = 0 ⇒ 张开态（∓π/6）。
	ok(_near(g0[3], -HALF_ANGLE_MIN) and _near(g0[4], HALF_ANGLE_MIN),
		"V 来自 tick handler 的 get_fractional_tick()（=0）⇒ 张开态 ∓π/6")

	# 16.4 **代偿让位给真链路**：调用方再按老办法 `set_ring(...)` 塞别的坐标，
	#      下一次"事件 → 拉表"会把它**覆盖**成位置表里的值。
	drawer.call("set_ring", 0, -5.0, -5.0, 9.0, 60.0)
	ok(int(drawer.call("ring_count")) == 1, "手工 set_ring 也在同一张表里（1 条）")
	ok(bool(drawer.call("kernel_push_position", 0, 6.0, -3.0, 1.0)) == true,
		"位置表改成 (6, -3, 1.0)")
	ok(int(drawer.call("kernel_pump")) >= 1, "再来一次 pump")
	var c2 := Vector2(6.0, -3.0)             # 表里新值的原值（棋盘单位）
	await process_frame
	await process_frame
	var g1: PackedFloat64Array = drawer.call("last_arc", 0)
	print("      覆盖之后 arc0 = %s" % [g1])
	ok(_near(g1[0], c2.x) and _near(g1[1], c2.y),
		"拉表把手工 set_ring 的 (-5,-5) 覆盖成位置表的 (6,-3)（%.1f, %.1f）" % [c2.x, c2.y])
	ok(_near(g1[2], 1.0 * RADIUS_SCALE), "半径也跟着变成 1.0×1.5 == 1.5 棋盘单位")

	# 16.5 位置表清空 ⇒ 环自己消失（不需要调用方逐个 `clear_ring`）
	ok(bool(drawer.call("kernel_push_position", 0, 0.0, 0.0, 1.0)) == true, "再写一格")
	ok(int(drawer.call("kernel_pump")) >= 1, "pump 一次")
	ok(int(drawer.call("ring_count")) == 1, "表里还有 1 条")
	# 16.6 外观链（51/53/55）：同样"写表 + 事件 → 拉表 → 换贴图"
	ok(bool(drawer.call("kernel_push_graphics", 0, 0, "target")) == true,
		"set_skin_graphics(0, 'target')（x86 0x468c70）")
	ok(bool(drawer.call("kernel_push_graphics", 0, 1, "no_face")) == true,
		"set_face_graphics(0, 'no_face')（x86 0x468b60）")
	ok(bool(drawer.call("kernel_push_graphics", 0, 2, "no_hat")) == true,
		"set_hat_graphics(0, 'no_hat')（x86 0x468a50）")
	var looks_before: PackedStringArray = drawer.call("entity_look", 0)
	ok(looks_before == PackedStringArray(["yellow", "regular_eyes", "soldier_helmet"]),
		"事件还没投递 ⇒ 外观仍是默认三件套（%s）" % [looks_before])
	ok(int(drawer.call("kernel_pump")) >= 1, "pump（位置 + 三条 graphics 事件一起投递）")
	var gtags: PackedInt64Array = drawer.call("kernel_last_tags")
	ok(gtags.size() >= 3 and int(gtags[gtags.size() - 3]) == 51
			and int(gtags[gtags.size() - 2]) == 53 and int(gtags[gtags.size() - 1]) == 55,
		"投递的三条事件判别值依次是 51 / 53 / 55（%s）" % [gtags])
	ok(int(drawer.call("kernel_graphics_applied")) >= 1, "拉表后至少换过一次外观")
	var looks_after: PackedStringArray = drawer.call("entity_look", 0)
	ok(looks_after == PackedStringArray(["target", "no_face", "no_hat"]),
		"外观表的三个名字进了实体（%s）" % [looks_after])

	# 18) 门控：`get_alive`(0x454950) + `is_on_turn`(0x462b50) 从 `prep` 近似换成真查询
	#     （任务 46，`docs/16-client.md` §48）
	#
	# 原版 `EntityDrawer::draw` 的循环体里两个门：
	#
	# ```text
	# 0x4b3199 call 0x454950  ; get_alive(id)  → 状态字节（1 活 / 0 死 / 2 查不到）
	# 0x4b31ac call 0x462b50  ; is_on_turn(id) → bool
	# 0x4b32e2 test r14b,r14b ; je 跳过   ⇒ 门 1：**整字节非零**才过（2 "查不到" 也算过）
	# 0x4b34c3 test bl,bl     ; je 跳过   ⇒ 门 2
	# ```
	#
	# 本节实体 id 取 10/11/12（避开演示容器里的玩家 1/2 与士兵 1/2/3），
	# 回合表里**新登记玩家 9001**：士兵表 [10, 11, 12]，游标 0 ⇒ 当前士兵 = 10。
	var wanted_gate := [
		"gate_attach", "gate_detach", "gate_available", "gate_enabled", "gate_set_enabled",
		"gate_source", "gate_queried", "gate_alive", "gate_on_turn",
		"gate_current_players", "gate_current_soldiers",
		"gate_set_alive", "gate_set_turn", "gate_advance_turn",
	]
	for w in wanted_gate:
		ok(names.has(w), "方法 %s() 存在" % w)

	var gate_obj: Object = EntityDrawer.new()
	ok(gate_obj != null and gate_obj is Control, "门控用一个新实例")
	if gate_obj != null:
		var gate_ctl: Control = gate_obj
		gate_ctl.set_size(Vector2(W, H))
		gate_obj.set("team_color", TEAM_COLOR)
		root.add_child(gate_ctl)
		gate_obj.call("kernel_set_clock", 0.0)  # V 摆到 0（§47.6 第 2 条；这里只求可复现）

		ok(bool(gate_obj.call("gate_available")) == false,
			"还没 attach ⇒ gate_available() == false（= 拿不到 manager）")
		ok(bool(gate_obj.call("gate_enabled")) == true, "开关默认 true（导出属性 gate_query_enabled）")
		ok(String(gate_obj.call("gate_source")) == "prep", "没 attach ⇒ 门的数据源是 prep（回落）")

		# 三条位置 + 三个准备态（与第 16 组同一套写法；坐标故意与表里不同）
		var g_rows := [
			{"id": 10, "pos": Vector3(1.0, 2.0, 1.0)},
			{"id": 11, "pos": Vector3(-2.0, 3.0, 2.0)},
			{"id": 12, "pos": Vector3(3.0, -1.0, 3.0)},
		]
		for r in g_rows:
			ok(bool(gate_obj.call("pos_set_position", r["id"], r["pos"].x, r["pos"].y, r["pos"].z)) == true,
				"pos_set_position(%d) == true" % [r["id"]])
			gate_obj.call("set_ring", r["id"], 0.0, 0.0, 0.25, 0.0)
		ok(int(gate_obj.call("ring_count")) == 3, "三具都在准备态（ring_count() == 3）")
		await process_frame
		await process_frame
		var drawn_fb0: PackedInt64Array = gate_obj.call("pos_drawn_ids")
		ok(drawn_fb0.size() == 3,
			"**回落断言 1**：拿不到 manager ⇒ 三具全按 prep 画（实际 %s）" % [drawn_fb0])

		# attach：= 原版 `draw` 里两次 `get_module`（Life 0x46c2c0 / Turn 0x46b740）
		ok(bool(gate_obj.call("gate_attach")) == true, "gate_attach() 取回 Life/Turn 两份 manager")
		ok(bool(gate_obj.call("gate_available")) == true, "attach 之后 gate_available() == true")

		# 生产者（原版这些写在远端事件处理器 / game_state_manager 里）：
		# 生命 10 活 / 11 死 / 12 活；回合玩家 9001 的士兵表 [10,11,12]
		ok(bool(gate_obj.call("gate_set_alive", 10, true)) == true, "set_alive(10, true)（0x454b40）")
		ok(bool(gate_obj.call("gate_set_alive", 11, false)) == true, "set_alive(11, false)")
		ok(bool(gate_obj.call("gate_set_alive", 12, true)) == true, "set_alive(12, true)")
		ok(int(gate_obj.call("gate_alive", 10)) == 1, "get_alive(10) == 1（活）")
		ok(int(gate_obj.call("gate_alive", 11)) == 0, "get_alive(11) == 0（死）")
		ok(int(gate_obj.call("gate_alive", 99)) == 2, "get_alive(99) == 2（查不到）")
		ok(bool(gate_obj.call("gate_set_turn", 9001, PackedInt64Array([10, 11, 12]))) == true,
			"登记玩家 9001：士兵 [10, 11, 12]（游标 0 ⇒ 当前 10）")
		var cur_sol: PackedInt64Array = gate_obj.call("gate_current_soldiers")
		var cur_pl: PackedInt64Array = gate_obj.call("gate_current_players")
		ok(cur_sol.has(10) and not cur_sol.has(11) and not cur_sol.has(12),
			"get_current_turn_soldiers() 只含游标处的 10（实际 %s）" % [cur_sol])
		ok(cur_pl.has(9001), "get_current_turn_players() 含玩家 9001（实际 %s）" % [cur_pl])
		ok(bool(gate_obj.call("gate_on_turn", 10)) == true, "is_on_turn(10) == true（当前士兵）")
		ok(bool(gate_obj.call("gate_on_turn", 11)) == false, "is_on_turn(11) == false（同玩家别的士兵）")
		ok(bool(gate_obj.call("gate_on_turn", 9001)) == true, "is_on_turn(9001) == true（玩家 id 也在集合里）")
		await process_frame
		await process_frame

		# ① 活着 + 轮到 ⇒ 画；② 死了 ⇒ 不画；③ 活着但没轮到 ⇒ 不画
		var drawn1: PackedInt64Array = gate_obj.call("pos_drawn_ids")
		print("      门控第一帧画出来的 id: %s" % [drawn1])
		ok(String(gate_obj.call("gate_source")) == "managers", "门的数据源 == managers（真查询）")
		ok(int(gate_obj.call("gate_queried")) > 0, "gate_queried() > 0（门真的走了 manager）")
		ok(drawn1.size() == 1 and int(drawn1[0]) == 10,
			"① 活着+轮到 ⇒ 画 10；② 死了（11）不画；③ 活着但没轮到（12）不画（实际 %s）" % [drawn1])
		ok(int(gate_obj.call("last_arc_count")) == 3,
			"一具士兵 == 3 段弧（实际 %d）" % [int(gate_obj.call("last_arc_count"))])

		# ④ 门控输入变化 ⇒ 下一帧跟着变：推进游标（11 死 ⇒ 跳到 12）
		var next_soldier: int = int(gate_obj.call("gate_advance_turn", 9001))
		ok(next_soldier == 12,
			"gate_advance_turn(9001) ⇒ 当前士兵 12（跳过死的 11；实际 %d）" % [next_soldier])
		await process_frame
		await process_frame
		var drawn2: PackedInt64Array = gate_obj.call("pos_drawn_ids")
		ok(drawn2.size() == 1 and int(drawn2[0]) == 12,
			"轮到 12 ⇒ 只画 12；10 活着但没轮到了（实际 %s）" % [drawn2])

		# ⑤ 门 1 判的是**整字节非零**（0x4b32e2）：查不到（2）也算过 —— 把**玩家 id 9001**
		#    本身放进位置表（它在 players 集合里 ⇒ is_on_turn 为真，但 life 表里没有它 ⇒ 状态 2）
		ok(bool(gate_obj.call("pos_set_position", 9001, -4.0, 4.0, 1.0)) == true,
			"位置表加一条 id 9001（= 那个玩家 id）")
		gate_obj.call("set_ring", 9001, 0.0, 0.0, 0.25, 0.0)
		await process_frame
		await process_frame
		var drawn3: PackedInt64Array = gate_obj.call("pos_drawn_ids")
		ok(int(gate_obj.call("gate_alive", 9001)) == 2 and bool(gate_obj.call("gate_on_turn", 9001)),
			"9001：get_alive == 2（查不到）+ is_on_turn == true")
		ok(drawn3.size() == 2 and _same_ids(drawn3, PackedInt64Array([12, 9001])),
			"门 1 只排除 0 ⇒ 查不到的 9001 也画（实际 %s）" % [drawn3])

		# ⑥ manager 不可用 ⇒ 回落 prep（detach）
		ok(bool(gate_obj.call("gate_detach")) == true, "gate_detach() 丢掉缓存的 manager")
		await process_frame
		await process_frame
		var drawn4: PackedInt64Array = gate_obj.call("pos_drawn_ids")
		ok(String(gate_obj.call("gate_source")) == "prep", "detach 之后门的数据源回到 prep")
		ok(drawn4.size() == 4,
			"**回落断言 2**：manager 不可用 ⇒ 四具全按 prep 画（实际 %s）" % [drawn4])

		# ⑦ 开关关掉：即使 attach 过也走 prep（回退口）
		ok(bool(gate_obj.call("gate_attach")) == true, "再 attach 回来")
		ok(bool(gate_obj.call("gate_set_enabled", false)) == false, "gate_set_enabled(false) ⇒ 开关关")
		await process_frame
		await process_frame
		var drawn5: PackedInt64Array = gate_obj.call("pos_drawn_ids")
		ok(String(gate_obj.call("gate_source")) == "prep" and drawn5.size() == 4,
			"开关关掉 ⇒ 回落 prep，四具全画（实际 %s）" % [drawn5])
		ok(bool(gate_obj.call("gate_set_enabled", true)) == true, "开关打开（gate_set_enabled(true)）")
		ok(bool(gate_obj.get("gate_query_enabled")) == true, "导出属性 gate_query_enabled 读到 true")
		await process_frame
		await process_frame
		var drawn6: PackedInt64Array = gate_obj.call("pos_drawn_ids")
		ok(drawn6.size() == 2 and _same_ids(drawn6, PackedInt64Array([12, 9001])),
			"开关打开 ⇒ 又只画当前回合的 12 与查不到的 9001（实际 %s）" % [drawn6])

		gate_ctl.queue_free()
		await process_frame
		await process_frame
		ok(not is_instance_valid(gate_obj), "门控实例被 queue_free 回收")

	# 18b) 回合模式 + 顺序支（任务 50：`TurnData[+0x58]`、`set_turn` 0x4638f0）
	#      `docs/16-client.md` §50
	#
	# 门 2 `is_on_turn`(0x462b50) 的两个集合来自 `get_current_turn_players`(0x4627c0) /
	# `get_current_turn_soldiers`(0x4628d0)，而这两个 getter 按 `TurnData[+0x58]` 分两支：
	#
	# ```text
	# 0x4627e3 / 0x4628fc  cmp byte ptr [rsi+0x58], 0   ; 0 = SequentialTurns（顺序支）
	# 0x462846 …           rax = [rsi+0x10] (序表 len) / rdi = [rsi+0x18] (当前玩家游标)
	# 0x4629de …           entry = 玩家表[current]；士兵 = entry.soldiers[entry 游标]
	# 0x4638f0 set_turn    ; 顺序支那两个游标的唯一写者（+ 发 TurnInfo(43)）
	# ```
	#
	# 断言分三段：① 默认状态（顺序模式 + 序表空 + 回落）；② 关掉回落 = 逐字二进制（空集）；
	# ③ `set_turn` 之后收窄到"当前玩家 + 它当前那个士兵"，并与同时回合对照。
	var wanted_seq := [
		"gate_turn_mode", "gate_set_turn_mode", "gate_announce_turn", "gate_turn_order",
		"gate_current_player", "gate_sequential_state", "gate_sequential_fallback",
		"gate_set_sequential_fallback",
	]
	for w in wanted_seq:
		ok(names.has(w), "方法 %s() 存在" % w)

	var seq_obj: Object = EntityDrawer.new()
	ok(seq_obj != null and seq_obj is Control, "顺序支断言用一个新实例")
	if seq_obj != null:
		var seq_ctl: Control = seq_obj
		seq_ctl.set_size(Vector2(W, H))
		seq_obj.set("team_color", TEAM_COLOR)
		root.add_child(seq_ctl)
		seq_obj.call("kernel_set_clock", 0.0)
		# 位置表：10/11/12（玩家 9001 的士兵）+ 14（玩家 9002 的士兵）+ 9001/9002（玩家 id 本身）
		var seq_rows := [
			{"id": 10, "pos": Vector3(1.0, 2.0, 1.0)},
			{"id": 11, "pos": Vector3(-2.0, 3.0, 2.0)},
			{"id": 12, "pos": Vector3(3.0, -1.0, 3.0)},
			{"id": 14, "pos": Vector3(2.5, 1.5, 1.0)},
			{"id": 9001, "pos": Vector3(-4.0, 4.0, 1.0)},
			{"id": 9002, "pos": Vector3(-5.0, 5.0, 1.0)},
		]
		for r in seq_rows:
			ok(bool(seq_obj.call("pos_set_position", r["id"], r["pos"].x, r["pos"].y, r["pos"].z)) == true,
				"顺序支位置表写 id %d" % [int(r["id"])])
		ok(bool(seq_obj.call("gate_attach")) == true, "顺序支：attach 取回同一份 Life/Turn manager")
		# 生命：10 活 / 11 死 / 12 活 / 14 查不到(2) / 9001、9002 查不到(2) ⇒ 门 1 只排 0
		ok(bool(seq_obj.call("gate_set_alive", 10, true)) == true, "set_alive(10, true)")
		ok(bool(seq_obj.call("gate_set_alive", 11, false)) == true, "set_alive(11, false)")
		ok(bool(seq_obj.call("gate_set_alive", 12, true)) == true, "set_alive(12, true)")

		# ① 默认状态 = 二进制 `GraphwarTurnData::new` 的初值：模式 0（顺序），序表空
		ok(int(seq_obj.call("gate_turn_mode")) == 0,
			"`TurnData[+0x58]` 初值 == 0（SequentialTurns；get_turn_mode 0x462c10）")
		ok(int(seq_obj.call("gate_turn_order").size()) == 0,
			"出场序表还是空的（group 18 只 add_player，没 set_turn 过）")
		ok(int(seq_obj.call("gate_current_player")) == -1, "当前玩家游标还没有目标（-1）")
		ok(bool(seq_obj.call("gate_sequential_state")) == false, "顺序支的状态**不齐**")
		ok(bool(seq_obj.call("gate_sequential_fallback")) == true, "回落开关默认 true（我方开关）")
		var fb_players: PackedInt64Array = seq_obj.call("gate_current_players")
		var fb_soldiers: PackedInt64Array = seq_obj.call("gate_current_soldiers")
		ok(fb_players.has(9001) and fb_players.has(1),
			"**回落断言 A**：顺序支缺状态 ⇒ 回落到同时支全集（含 9001 与演示玩家 1；实际 %s）" % [fb_players])
		ok(fb_soldiers.has(12),
			"**回落断言 B**：士兵集合也回落到「每人当前那个」（含 12；实际 %s）" % [fb_soldiers])
		ok(bool(seq_obj.call("gate_on_turn", 12)) == true, "回落时 is_on_turn(12) == true（旧行为）")

		# ② 关掉回落 = 逐字二进制：顺序支缺状态返回**空集**（0x46284d je 0x462878）
		ok(bool(seq_obj.call("gate_set_sequential_fallback", false)) == false, "关掉回落开关")
		ok(int(seq_obj.call("gate_current_players").size()) == 0,
			"**原版语义断言 1**：顺序支 + 序表空 ⇒ players 是空集（0x46284d je）")
		ok(int(seq_obj.call("gate_current_soldiers").size()) == 0,
			"**原版语义断言 2**：soldiers 也是空集（0x4629e2 je）")
		ok(bool(seq_obj.call("gate_on_turn", 12)) == false, "于是 is_on_turn(12) == false")
		await process_frame
		await process_frame
		ok(int(seq_obj.call("pos_drawn_ids").size()) == 0,
			"**原版语义断言 3**：顺序支还没人宣告回合 ⇒ 一具都不画（实际 %s）"
			% [seq_obj.call("pos_drawn_ids")])
		ok(bool(seq_obj.call("gate_set_sequential_fallback", true)) == true, "回落开关开回来")

		# ③ 同时回合（`+0x58 != 0`）：全部登记玩家 + 每人当前士兵
		ok(bool(seq_obj.call("gate_set_turn_mode", 1)) == true, "set_turn_mode(1)（0x462d20）")
		ok(int(seq_obj.call("gate_turn_mode")) == 1, "get_turn_mode() == 1（同时回合）")
		var sim_players: PackedInt64Array = seq_obj.call("gate_current_players")
		ok(sim_players.has(9001) and sim_players.has(1) and sim_players.has(2),
			"同时回合 ⇒ players 是玩家表全部键（实际 %s）" % [sim_players])
		ok(bool(seq_obj.call("gate_set_turn_mode", 2)) == false,
			"set_turn_mode(2) 被拒（严格版只认 0/1；二进制本身非 0 一律当同时回合）")
		ok(bool(seq_obj.call("gate_set_turn_mode", 0)) == true, "set_turn_mode(0) 回顺序回合")

		# ④ `set_turn`（0x4638f0）：公告"玩家 9001 现在用士兵 12" ⇒ 收窄到 1 人 + 1 士兵
		ok(bool(seq_obj.call("gate_announce_turn", 9001, 12)) == true,
			"gate_announce_turn(9001, 12)（= GraphwarTurnData::set_turn 0x4638f0）")
		var seq_order: PackedInt64Array = seq_obj.call("gate_turn_order")
		ok(seq_order.size() == 1 and int(seq_order[0]) == 9001,
			"出场序表 = [9001]（0x463997 追加；实际 %s）" % [seq_order])
		ok(int(seq_obj.call("gate_current_player")) == 9001, "当前玩家游标 = 9001（0x4639a3）")
		ok(bool(seq_obj.call("gate_sequential_state")) == true, "顺序支状态齐了")
		var seq_pl: PackedInt64Array = seq_obj.call("gate_current_players")
		var seq_sol: PackedInt64Array = seq_obj.call("gate_current_soldiers")
		ok(seq_pl.size() == 1 and int(seq_pl[0]) == 9001,
			"顺序支 players 只含当前玩家 9001（实际 %s）" % [seq_pl])
		ok(seq_sol.size() == 1 and int(seq_sol[0]) == 12,
			"顺序支 soldiers 只含它当前的 12（实际 %s）" % [seq_sol])
		ok(bool(seq_obj.call("gate_on_turn", 9001)) == true, "is_on_turn(9001) == true（当前玩家）")
		ok(bool(seq_obj.call("gate_on_turn", 12)) == true, "is_on_turn(12) == true（它的当前士兵）")
		ok(bool(seq_obj.call("gate_on_turn", 10)) == false, "is_on_turn(10) == false（同一玩家的别的士兵）")
		ok(bool(seq_obj.call("gate_on_turn", 1)) == false,
			"**收窄的判据**：is_on_turn(演示玩家 1) == false（同时回合下它是 true）")
		await process_frame
		await process_frame
		var seq_drawn: PackedInt64Array = seq_obj.call("pos_drawn_ids")
		ok(seq_drawn.size() == 2 and _same_ids(seq_drawn, PackedInt64Array([12, 9001])),
			"顺序回合：只画 12（士兵）与 9001（玩家 id）（实际 %s）" % [seq_drawn])

		# ⑤ 游标跟着 `set_turn` 换人：再登记玩家 9002（士兵 13/14）并公告 14
		ok(bool(seq_obj.call("gate_set_turn", 9002, PackedInt64Array([13, 14]))) == true,
			"登记玩家 9002：士兵 [13, 14]")
		ok(bool(seq_obj.call("gate_announce_turn", 9002, 14)) == true, "公告 9002 用 14")
		var seq_order2: PackedInt64Array = seq_obj.call("gate_turn_order")
		ok(seq_order2.size() == 2 and int(seq_order2[1]) == 9002,
			"出场序表 = [9001, 9002]（first-seen 顺序；实际 %s）" % [seq_order2])
		ok(int(seq_obj.call("gate_current_player")) == 9002, "当前玩家游标换成 9002")
		var seq_sol2: PackedInt64Array = seq_obj.call("gate_current_soldiers")
		ok(seq_sol2.size() == 1 and int(seq_sol2[0]) == 14, "soldiers 换成 9002 的 14（实际 %s）" % [seq_sol2])
		ok(bool(seq_obj.call("gate_on_turn", 12)) == false, "上一个玩家的士兵 12 出局")
		ok(bool(seq_obj.call("gate_on_turn", 14)) == true, "新当前士兵 14 在回合内")
		await process_frame
		await process_frame
		var seq_drawn2: PackedInt64Array = seq_obj.call("pos_drawn_ids")
		ok(seq_drawn2.size() == 2 and _same_ids(seq_drawn2, PackedInt64Array([14, 9002])),
			"换人之后画的是 14 与 9002（实际 %s）" % [seq_drawn2])

		# ⑥ 公告 0（`TurnInfo{soldier_id: 0}` 那条路径）：删掉该玩家**整条记录**，
		#    出场序表不动 ⇒ 两个 getter 不对称（0x463a8b vs 0x462846）
		ok(bool(seq_obj.call("gate_announce_turn", 9002, 0)) == true, "公告 (9002, 0)（全灭哨兵）")
		var zero_pl: PackedInt64Array = seq_obj.call("gate_current_players")
		ok(zero_pl.size() == 1 and int(zero_pl[0]) == 9002,
			"players 仍返回 9002（出场序表不删；实际 %s）" % [zero_pl])
		ok(int(seq_obj.call("gate_current_soldiers").size()) == 0,
			"soldiers 是空集（玩家记录被删，0x462a81 那一路）")
		ok(bool(seq_obj.call("gate_on_turn", 9002)) == true and bool(seq_obj.call("gate_on_turn", 14)) == false,
			"于是 9002 仍算在回合内、它的士兵 14 不算")

		# ⑦ 同时回合 vs 顺序回合的**画面对照**（同一张位置表、同一套生命状态）
		ok(bool(seq_obj.call("gate_set_turn", 9001, PackedInt64Array([10, 11, 12]))) == true,
			"重新登记 9001（士兵 [10, 11, 12]）")
		ok(bool(seq_obj.call("gate_set_turn", 9002, PackedInt64Array([13, 14]))) == true,
			"重新登记 9002（士兵 [13, 14]；第 ⑥ 步把它整条删了）")
		ok(bool(seq_obj.call("gate_announce_turn", 9002, 14)) == true,
			"公告 (9002, 14) ⇒ 它的士兵游标落在 14")
		ok(bool(seq_obj.call("gate_announce_turn", 9001, 12)) == true, "公告 (9001, 12) ⇒ 当前玩家回到 9001")
		await process_frame
		await process_frame
		var narrow: PackedInt64Array = seq_obj.call("pos_drawn_ids")
		ok(narrow.size() == 2 and _same_ids(narrow, PackedInt64Array([12, 9001])),
			"顺序回合画 [12, 9001]（实际 %s）" % [narrow])
		ok(bool(seq_obj.call("gate_set_turn_mode", 1)) == true, "切到同时回合")
		await process_frame
		await process_frame
		var wide: PackedInt64Array = seq_obj.call("pos_drawn_ids")
		ok(wide.size() == 4 and _same_ids(wide, PackedInt64Array([12, 14, 9001, 9002])),
			"同时回合画 4 具 [12, 14, 9001, 9002]（比顺序支多 14/9002；实际 %s）" % [wide])
		ok(bool(seq_obj.call("gate_set_turn_mode", 0)) == true, "切回顺序回合")
		await process_frame
		await process_frame
		var narrow2: PackedInt64Array = seq_obj.call("pos_drawn_ids")
		ok(narrow2.size() == 2 and _same_ids(narrow2, PackedInt64Array([12, 9001])),
			"切回顺序 ⇒ 又只画 [12, 9001]（实际 %s）" % [narrow2])
		# 状态齐了 ⇒ 回落开关关不关都不影响（只在"缺状态"时起作用）
		ok(bool(seq_obj.call("gate_set_sequential_fallback", false)) == false,
			"状态齐时关掉回落开关")
		await process_frame
		await process_frame
		var narrow3: PackedInt64Array = seq_obj.call("pos_drawn_ids")
		ok(narrow3.size() == 2 and _same_ids(narrow3, PackedInt64Array([12, 9001])),
			"**回落开关只在缺状态时生效**：这里仍是 [12, 9001]（实际 %s）" % [narrow3])
		ok(bool(seq_obj.call("gate_set_sequential_fallback", true)) == true, "回落开关恢复默认")

		seq_ctl.queue_free()
		await process_frame
		await process_frame
		ok(not is_instance_valid(seq_obj), "顺序支实例被 queue_free 回收")

	# 19) 回收：queue_free 整棵树，子节点跟着走
	var child_of_doomed: Node = kids[0]
	control.queue_free()
	await process_frame
	await process_frame
	ok(not is_instance_valid(drawer), "整棵 EntityDrawer 被 queue_free 回收")
	ok(not is_instance_valid(child_of_doomed), "子节点随父节点一起被回收（没有单独 free）")

	_finish()

func _finish() -> void:
	var passed: int = _checks - _failures.size()
	print("ENTITY_DRAWER %d passed, %d failed" % [passed, _failures.size()])
	for f in _failures:
		print("  FAILED: %s" % f)
	quit(1 if _failures.size() > 0 else 0)
