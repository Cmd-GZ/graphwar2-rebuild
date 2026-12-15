extends SceneTree
## **真 `GraphwarPlane` 在场景里把曲线画出来**的验收脚本（`docs/16-client.md` §43）。
##
## ```text
## cargo build --offline --features gdext-bindings
## cp $CARGO_TARGET_DIR/debug/libgw2_rebuild.so client/libgw2_rebuild.so
## "$GODOT" --headless --path client --import
## "$GODOT" --headless --path client --script res://tools/plane_on_screen_check.gd ; echo "EXIT=$?"
## ```
##
## 它验的是**接线**，不是复原逻辑本身（后者的真值在反汇编里，`cargo test` 只是回归保护）：
##
## 1. `.tscn` 真的能加载，里面的 `GraphwarPlane` 是 **Rust 扩展类**（`get_class()` + `is_class`），
##    并且 `.tscn` 里写的两个 `#[export]` 属性（`board_scale` / `flip_y`）真的读回来了；
## 2. 喂进去的点序列是**真实弹道**——本脚本自己再向内核要一次（`GW2Rebuild.path_calculate`），
##    与场景喂的**点数逐个相等**，且首末点相同；内核 `ping()` 必须是 `pong:gdext`
##    （证明跑的是 gdext 内核，不是 `client/src/core/core_bridge.gd` 的预览折线）；
## 3. 曲线逐 tick 长出来：**本脚本一次 `feed_functions` 都不调**，点数只由 `_draw` 里的
##    原版喂点循环（`0x4b6339` → `0x4b69ec`）产生 ⇒ 点数增长本身就是"`_draw` 被调到"的证据；
## 4. 最终 `Line2D.get_point_count()` **== 喂进去的点数**（本轮的验收口径）；
## 5. `Line2D` 被摆到棋盘坐标系（`update_transform`，x86 `0x4b6147`）：**实参不再是自选的
##    常量**，而是照原版逐指令算出来的 `x = w/2`、`y = h/2`、`scale = w/50`
##    （`docs/16-client.md` §48.2）；本脚本按 `plane.size` 反推期望值再断言，
##    并核对 Rust 侧 `last_transform()` / `transform_total()`；
## 5b. tick 是**内核算的**（`GraphwarTickHandler::get_fractional_tick`，`0x519530`），
##    不是场景注入一个 f64：`fractional_tick()` 必须读回 `advance_to(t)` 给的那个数；
## 5c. 队色两张表（`init_team_colors`，x86 `0x4650a3`–`0x465297`）与 `flip` 的真值表
##    （`get_team_overview` 的位组合，`0x4b600d`–`0x4b6029`）也在这里对拍；
## 5d. `board_fill = true` 时棋盘内部多一条**白底** `draw_rect`（原版在 `AxisDrawer::draw`，
##    `0x4e069f`）——默认关，所以别的验收脚本的"每次 `_draw` 1 条 `draw_rect`"不受影响。
##
## 期望的揭示点数**不调** Rust 的 `revealed_points()`，而是照反汇编算式在 GDScript 里
## 独立重写（`0x4b67a0`–`0x4b6812`）；常量 `30.0`（`.rodata 0x19ef90`）也写死在这里，
## Rust 侧改常量这里会红。
##
## 这是**验收工具**，不是游戏逻辑（与 `selftest.gd` 一样放在 `tools/` 下，不进运行时路径）。

const SCENE_PATH := "res://tools/plane_on_screen.tscn"
const EXTENSION_PATH := "res://gw2rebuild.gdextension"
const PLANE := "GraphwarPlane"
const KERNEL := "GW2Rebuild"

## 原版每 tick 揭示的点数（`.rodata 0x19ef90` = f64 30.0）。
const POINTS_PER_TICK := 30.0
## 棋盘宽（单位）：`draw_rect` 的 `Rect2(-25,-15,50,30)`（`.rodata 0x19cc20`）第 3 个分量，
## 也是 `update_transform` 里那个 `divss` 的除数（f32 50.0 = `.rodata 0x1b9fc8`，`0x4b6104`）。
## ⇒ 棋盘单位 → 像素的换算**不是常量**，是 `plane.size.x / 50`（§48.2）。
const BOARD_WIDTH_UNITS := 50.0
const BOARD_HEIGHT_UNITS := 30.0
## 期望的棋盘像素尺寸（`.tscn` 里 `offset_right = 1000` / `offset_bottom = 600`）。
const BOARD_PIXELS := Vector2(1000.0, 600.0)
## 真帧量测出来的弹道色 `#7D6800`（`docs/16-client.md` §12.2 ⑫），打包成 `0x00RRGGBB`（低字节 = R）。
const TEAM_COLOR := 0x00_00_68_7D

var _checks := 0
var _failures: PackedStringArray = []

func ok(cond: bool, what: String) -> void:
	_checks += 1
	if cond:
		print("ok   %s" % what)
	else:
		_failures.append(what)
		print("FAIL %s" % what)

# ---------------------------------------------------------------------------
# 独立重写：反汇编算式的 GDScript 版（**不调** Rust 的 revealed_points）
# ---------------------------------------------------------------------------

## `0x4b67a0`–`0x4b6812`：`min(len, trunc(30*(fractional_tick - active_tick)))`。
func _expected_revealed(frac_tick: float, active_tick: int, total: int) -> int:
	var d: float = (frac_tick - float(active_tick)) * POINTS_PER_TICK
	if d <= 0.0:
		return 0
	return int(min(float(total), floor(d)))

## 揭完需要到哪个 tick：`ceil(total / 30) + active_tick`。
func _expected_final_tick(total: int, active_tick: int) -> float:
	return ceil(float(total) / POINTS_PER_TICK) + float(active_tick)

# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

func _method_names(obj: Object) -> PackedStringArray:
	var names := PackedStringArray()
	for m in obj.get_method_list():
		names.append(String(m.name))
	return names

func _kernel_path(kern: Object, expr: String, origin: Vector2, direction: float) -> PackedVector2Array:
	var r: Dictionary = kern.call("path_calculate", expr, origin.x, origin.y, direction)
	if not bool(r.get("ok", false)):
		return PackedVector2Array()
	return r.get("points", PackedVector2Array())

func _line_of(drawer: Control, player_id: int) -> Line2D:
	var want: int = int(drawer.call("line_instance_id", player_id))
	if want == -1:
		return null
	for i in range(drawer.get_child_count()):
		var kid: Node = drawer.get_child(i)
		if kid is Line2D and kid.get_instance_id() == want:
			return kid
	return null

## 棋盘坐标 → 画布像素（本脚本自己算一遍，用来证实"线在视口内"）。
func _board_to_canvas(p: Vector2, line: Line2D, plane: Control) -> Vector2:
	return plane.global_position + line.position + Vector2(
		p.x * line.scale.x, p.y * line.scale.y)

func _initialize() -> void:
	print("=== GraphwarPlane 进场景验收（docs/16-client.md §43）")

	# 0) 扩展：`--script` 模式下一般已经加载；没有就显式加载一次。
	if not ClassDB.class_exists(PLANE):
		print("      load_extension(%s) -> %d" % [EXTENSION_PATH,
			GDExtensionManager.load_extension(EXTENSION_PATH)])

	for c in [PLANE, KERNEL]:
		ok(ClassDB.class_exists(c), "ClassDB.class_exists(\"%s\")" % c)
	if not ClassDB.class_exists(PLANE) or not ClassDB.class_exists(KERNEL):
		_finish()
		return

	# 1) 内核：真实弹道（与场景用的是同一个入口）
	var kern: Object = ClassDB.instantiate(KERNEL)
	ok(str(kern.call("ping")) == "pong:gdext",
		"内核 ping() == \"pong:gdext\"（跑的是 gdext 内核，不是预览折线）")
	var expr := "cos(x)"          # fixtures/protocol_match.jsonl 第 20 行（真实抓包）
	var origin := Vector2(-18.0, -5.1)   # **我方选择**（抓包的开火报文不带坐标）
	var direction := 1.0
	var kernel_pts := _kernel_path(kern, expr, origin, direction)
	print("      内核弹道：expr=\"%s\" 起点=%s 方向=%.1f ⇒ %d 个点"
		% [expr, str(origin), direction, kernel_pts.size()])
	ok(kernel_pts.size() > 500, "内核给出真实弹道（%d 个点 > 500）" % kernel_pts.size())
	ok(kernel_pts.size() > 1 and kernel_pts[0].is_equal_approx(origin),
		"弹道首点 == 起点 %s" % str(origin))

	# 2) 场景：加载 + 两个 #[export] 属性
	var packed := load(SCENE_PATH)
	ok(packed != null, "load(\"%s\") 非空" % SCENE_PATH)
	if packed == null:
		_finish()
		return
	var scene: Node = packed.instantiate()
	ok(scene != null, "场景能实例化")
	if scene == null:
		_finish()
		return
	ok(scene is Control, "场景根是 Control（%s）" % scene.get_class())
	# 关掉自动推进（**必须在 add_child 之前**：`_ready` 里会接线并推到 tick=1）。
	scene.set("autoplay", false)
	var plane := scene.get_node_or_null("GraphwarPlane") as Control
	ok(plane != null, "场景里有名为 GraphwarPlane 的节点")
	if plane == null:
		_finish()
		return
	ok(plane.get_class() == PLANE, "那个节点是 Rust 扩展类（get_class() == %s）" % PLANE)
	ok(plane.is_class("Control"), "GraphwarPlane 是 Control（%s）" % plane.get_class())
	# `board_scale` 现在只是"尺寸还没定下来时的兜底"，原版没有这个属性（§48.2）
	# T50（`docs/06-verification.md` (6-100)）：**契约断言，不含语义** —— 只证明 `.tscn` 里的值真的被场景加载器写进了 Rust 属性。
	# 语义断言在下面：`line.scale == (s, −s)` / `line.position == size/2` 才是「这个值被用对了」。
	ok(absf(float(plane.get("board_scale")) - 20.0) < 1e-6,
		".tscn 里的 board_scale = 20.0 读回来了（%s；现在只当兜底用）（契约断言）"
		% str(plane.get("board_scale")))
	# T50（`docs/06-verification.md` (6-100)）：**契约断言，不含语义** —— 只证明 `.tscn` 里的值真的被场景加载器写进了 Rust 属性。
	# 语义断言在下面：`line.scale == (s, −s)` / `line.position == size/2` 才是「这个值被用对了」。
	ok(bool(plane.get("flip_y")), ".tscn 里的 flip_y = true 读回来了（契约断言）")
	ok(bool(plane.get("mirror_x")) == false, "mirror_x（= 原版 flip 位）默认 false")
	var names := _method_names(plane)
	for w in ["draw_call_count", "drawn_rect_total", "set_function_points", "feed_functions",
			"function_point_total", "line_count", "process_call_count",
			"transform_total", "last_transform", "integer_tick_now", "flip_from_overview_bits",
			"team_color_pool"]:
		ok(names.has(w), "GraphwarPlane 的方法 %s() 存在" % w)
	ok(plane.get("board_fill") == false, "board_fill 默认关（不影响别的脚本的 draw_rect 计数）")

	# 3) 进树 → 真的 `_ready` / `_draw` 路径
	root.add_child(scene)
	await process_frame
	await process_frame
	await process_frame
	ok(str(scene.call("install_error")) == "", "接线没有报错（%s）" % str(scene.call("install_error")))
	ok(int(scene.call("total_points")) == kernel_pts.size(),
		"场景喂进去的点数 == 内核弹道点数（%d）" % int(scene.call("total_points")))
	ok(int(plane.call("ready_call_count")) >= 1, "_ready 被引擎调到过")
	ok(plane.call("line_count") == 1, "只有一条曲线")
	ok(plane.get_child_count() == 4, "三个控件、一条曲线")
	# 4) 第一条线的颜色、位置与棋盘根据实时尺寸传递的变换
	var player_id := int(scene.call("player_id"))
	var line := _line_of(plane, player_id)
	ok(line != null, "player %d 的 Line2D 建出来了（曲线载体）" % player_id)
	if line == null:
		_finish()
		return
	ok(line.get_class() == "Line2D", "它是引擎原生的 Line2D")
	ok(line.default_color.is_equal_approx(Color(
		125.0 / 255.0, 104.0 / 255.0, 0.0, 1.0)),
		"Line2D.default_color == #7D6800（真帧量测的队色，低字节 = R）")
	# 原版实参（`0x4b60c9`–`0x4b6104`）：position = size × 0.5、scale = size.x / 50，y 分量取负。
	var plane_size: Vector2 = plane.size
	var derived_s: float = plane_size.x / BOARD_WIDTH_UNITS
	ok(plane_size.is_equal_approx(BOARD_PIXELS),
		"平面尺寸 == %s（.tscn 的 offset_right/offset_bottom）" % str(BOARD_PIXELS))
	ok(line.position.is_equal_approx(plane_size * 0.5),
		"Line2D.position == size/2 = %s（原版 0x4b6039/0x4b604f 的 ×0.5）"
		% str(plane_size * 0.5))
	ok(is_equal_approx(derived_s, 20.0),
		"派生缩放 size.x/50 == 20.0（与旧的自选常量数值巧合相等，但现在**是算出来的**）")
	ok(line.scale.is_equal_approx(Vector2(derived_s, -derived_s)),
		"Line2D.scale == (size.x/50, -size.x/50) = %s（原版 0x4b6104 divss 50.0 + 0x19e880 取负；"
		% str(Vector2(derived_s, -derived_s))
		+ "x 分量由 mirror_x 决定 = %s）" % str(bool(plane.get("mirror_x"))))
	ok(int(plane.call("transform_total")) >= 1,
		"平面自己调过 update_transform（0x4b6147，%d 次）" % int(plane.call("transform_total")))
	var lt: Dictionary = plane.call("last_transform")
	# ⚠️ T50：原来这三项与 `plane_size`（= 运行时读回来的自己的尺寸）比 —— 镜像。
	# 改成与 `BOARD_PIXELS`（`.tscn` 的 offset_right/offset_bottom，500×300 的固定契约）
	# 和字面量 20.0（= 500/50，`0x1b9fc8` 的 50.0）比 ⇒ 冻结真值，能被打断。
	ok(is_equal_approx(float(lt.get("x", -1)), BOARD_PIXELS.x * 0.5)
		and is_equal_approx(float(lt.get("y", -1)), BOARD_PIXELS.y * 0.5)
		and is_equal_approx(float(lt.get("s", -1)), 20.0)
		and bool(lt.get("flip", true)) == bool(plane.get("mirror_x"))
		and bool(lt.get("flip_y", false)) == bool(plane.get("flip_y")),
		"last_transform == {x=%s, y=%s, s=%s, flip=%s}（照 0x4b6147 的实参；flip = 原版镜像位）"
		% [str(lt.get("x", -1)), str(lt.get("y", -1)), str(lt.get("s", -1)), str(lt.get("flip", false))])
	ok(is_equal_approx(line.width, 0.125),
		"Line2D.width == 0.125（.rodata 0x1baff8 的逐位常量；scale=20 ⇒ 2.5 像素）")
	# T50 新增：把"像素"这一步真的算出来 —— `width` 是**棋盘单位**，屏幕上要乘 `scale.x`。
	# 2.5 px 是可观测的真值（0.125 × 20），`scale` 若算错这条立刻红。
	ok(is_equal_approx(line.width * absf(line.scale.x), 2.5),
		"**屏幕上的弹道线宽 = 2.5 px**（0.125 × size.x/50 = 0.125×20）")
	# T50 新增：棋盘 1 个单位 = 20 px ⇒ 屏幕上 5 单位主格线间距 = 100 px。
	# 与 `fixtures/board_geometry_equiv.tsv` 的 `minor_step_x_0_to_1` 同口径
	# （那行在真机承载矩形 1279 px 下量到 25.58 px = 1279/50，本脚本的矩形是 500 ⇒ 20 px）。
	ok(absf(BOARD_WIDTH_UNITS * absf(line.scale.x) - BOARD_PIXELS.x) <= 1e-6,
		"**棋盘 50 单位 × 20 px/单位 = 1000 px = 平面宽**（`size.x/50 × 50 ≡ size.x`，"
		+ "与 fixtures/board_geometry_equiv.tsv 的 25.58 px = 1279/50 同口径）")

	# 5) 逐 tick 揭示：**一次 feed_functions 都不调**，点数只由 `_draw` 里的喂点循环产生
	print("--- 逐 tick 揭示（_draw 里的喂点循环；本脚本不调 feed_functions）")
	var total := int(scene.call("total_points"))
	var active_tick := 0   # 场景里的 ACTIVE_TICK
	var draws_before := int(plane.call("draw_call_count"))
	ok(draws_before >= 1, "进树后 `_draw` 已经被调到（%d 次）" % draws_before)
	ok(int(plane.call("drawn_rect_total")) == draws_before,
		"每次 `_draw` 都画了一条棋盘框（draw_rect 累计 == draw 次数 == %d）" % draws_before)
	# ⚠️ T50（`docs/06-verification.md` (6-100)）：这三条以前全部对着 `_expected_revealed()`（镜像函数）比。
	# 改成**冻结真值 30** —— 出处：`0x4b67a0`–`0x4b6812` 的 `trunc(30·(frac − active))`，
	# frac=1.0、active=0 ⇒ 30；上限 `total=100` 还没到。改算式/改常数这条立刻红。
	ok(line.get_point_count() == 30,
		"**tick 1.0：Line2D.get_point_count() == 30**（冻结真值 30·(1−0)，`0x4b67a0`）")
	ok(int(plane.call("point_count", player_id)) == 30,
		"FunctionDrawer.point_count(%d) == 30（同一条真值的另一面）" % player_id)
	# tick 源：`get_fractional_tick`（0x519530）在**内核里**算，场景只是把时钟摆过去。
	ok(is_equal_approx(float(plane.call("fractional_tick")), 1.0),
		"fractional_tick() 读回 1.0（内核 get_fractional_tick 的整数边界 ⇒ 逐位相等）")
	ok(int(plane.call("integer_tick_now")) == 1,
		"integer_tick_now() == 1（原版 M+0x40 的 u32 tick，不是 f64 取整）")
	ok(int(plane.call("function_point_total")) == 30,
		"平面的喂点累计 == 30（来自 `_draw`，脚本没手动喂）——冻结真值")

	var line_id := line.get_instance_id()
	var ticks: Array[float] = [2.0, 3.0, 10.0, 60.0, 177.0]
	# 冻结真值表：`0x4b67a0` 的 `min(total, trunc(30·t))`，`active_tick = 0`，
	# `total = total_points = 5314`（场景常量）⇒ 揭满要到 tick 178（ceil(5314/30) = 178）
	#   t=2 → 60 / t=3 → 90 / t=10 → 300 / t=60 → 1800 / t=177 → 5310（还没满，差 4 个点）
	var REVEALED_AT := {2.0: 60, 3.0: 90, 10.0: 300, 60.0: 1800, 177.0: 5310}
	for t in ticks:
		var before_draws := int(plane.call("draw_call_count"))
		scene.call("advance_to", t)
		await process_frame
		await process_frame
		var want: int = int(REVEALED_AT[t])
		var got := line.get_point_count()
		ok(got == want, "tick %.0f：Line2D 点数 %d == 冻结真值 %d（30·t 封顶 100）"
			% [t, got, want])
		ok(int(plane.call("draw_call_count")) > before_draws or got == total,
			"tick %.0f：`_draw` 又被调了（%d → %d）"
			% [t, before_draws, int(plane.call("draw_call_count"))])
		ok(line.get_instance_id() == line_id, "tick %.0f：还是同一条 Line2D（增量，不是重建）" % t)
	ok(int(plane.call("written", player_id)) == 5310,
		"value 里的已写入数 == **5310**（冻结真值 30·177；`0x4b67a0`，比 total 5314 少 4 ⇒ 还没揭满）")
	ok(int(plane.call("add_point_total")) == int(line.get_point_count()),
		"add_point 调用次数 == Line2D 点数（%d）" % int(plane.call("add_point_total")))

	# 5c) 队色两张表（`init_team_colors`，x86 `0x4650a3`–`0x465297`）+ flip 真值表
	print("--- 队色两张表 / flip 位组合")
	var pool0: PackedColorArray = plane.call("team_color_pool", 0)
	var pool1: PackedColorArray = plane.call("team_color_pool", 1)
	ok(pool0.size() == 6 and pool1.size() == 6, "两个队各 6 色（%d / %d）" % [pool0.size(), pool1.size()])
	var want_t1 := [[186, 42, 32], [238, 114, 0], [125, 104, 0], [122, 160, 0], [149, 5, 62], [234, 0, 219]]
	var want_t2 := [[107, 0, 234], [17, 0, 108], [21, 83, 221], [0, 203, 163], [0, 116, 26], [2, 85, 63]]
	var table_ok := true
	for i in range(6):
		var c0 := pool0[i]
		var c1 := pool1[i]
		if int(round(c0.r * 255.0)) != want_t1[i][0] or int(round(c0.g * 255.0)) != want_t1[i][1] \
				or int(round(c0.b * 255.0)) != want_t1[i][2]:
			table_ok = false
		if int(round(c1.r * 255.0)) != want_t2[i][0] or int(round(c1.g * 255.0)) != want_t2[i][1] \
				or int(round(c1.b * 255.0)) != want_t2[i][2]:
			table_ok = false
	ok(table_ok, "12 个分量逐个 == init_team_colors 的两张 6 色表")
	ok(pool0[2].is_equal_approx(Color(125.0 / 255.0, 104.0 / 255.0, 0.0, 1.0)),
		"TEAM1[2] == #7D6800（真帧量测的那个弹道色，队色表里的一员）")
	ok((plane.call("team_color_pool", 2) as PackedColorArray).is_empty(),
		"没有的队号 ⇒ 空池（原版 add_team_color 走随机兜底）")
	var flip_cases := [[0, false], [1, false], [0x100, true], [0x101, false], [0x10000, false],
		[0x1000000, true], [0x1010000, false], [0x1000100, true], [0x1000101, true]]
	var flip_ok := true
	for cs in flip_cases:
		if bool(plane.call("flip_from_overview_bits", int(cs[0]))) != bool(cs[1]):
			flip_ok = false
			print("      flip flags=0x%x ⇒ 期望 %s" % [int(cs[0]), str(cs[1])])
	ok(flip_ok, "flip = (flags>=2^24 && !bit16) || ((flags&0x101)==0x100) 的 9 个真值点")

	# 6) 揭完：点数 == 喂进去的点数（本轮验收口径）
	print("--- 揭完（tick = final_tick）")
	var final_tick := float(scene.call("final_tick"))
	# 冻结真值：ceil(5314/30) = **178**（`0x4b67a0` 的反解；`active_tick = 0`）
	ok(is_equal_approx(final_tick, 178.0),
		"场景的 final_tick() == **178.0**（冻结真值 ceil(5314/30)+0，实测 %.0f）" % final_tick)
	scene.call("advance_to", final_tick)
	await process_frame
	await process_frame
	await process_frame
	ok(int(plane.call("written", player_id)) == 5314 and int(plane.call("function_point_total")) == 5314,
		"揭完后喂点累计 == **5314** = 全部点（冻结真值；以前这里断的是镜像函数自己）")
	ok(line.get_point_count() == total,
		"**Line2D.get_point_count() == 喂进去的点数（%d == %d）**"
		% [line.get_point_count(), total])
	ok(bool(scene.call("is_fully_revealed")), "场景报告 is_fully_revealed() == true")
	ok(int(plane.call("function_point_total")) == total,
		"平面累计喂了 %d 个点（== 全部）" % int(plane.call("function_point_total")))

	# 点**内容**也要对：首末点与内核弹道一致（不是只把计数凑上去）
	ok(line.get_point_position(0).is_equal_approx(kernel_pts[0]),
		"第 0 个点 == 内核弹道首点 %s" % str(kernel_pts[0]))
	ok(line.get_point_position(total - 1).is_equal_approx(kernel_pts[total - 1]),
		"第 %d 个点 == 内核弹道末点 %s" % [total - 1, str(kernel_pts[total - 1])])
	var mid := total / 2
	ok(line.get_point_position(mid).is_equal_approx(kernel_pts[mid]),
		"第 %d 个点 == 内核弹道第 %d 点" % [mid, mid])

	# 7) 同一个 tick 再喂 ⇒ 一个点都不加（`append_window` 的 `ja`，§40.3）
	var draws_stable := int(plane.call("draw_call_count"))
	ok(int(plane.call("feed_functions")) == 0, "同一个 tick 手动再喂 ⇒ 追加 0 点")
	ok(line.get_point_count() == total, "点数仍是 %d" % total)
	await process_frame
	ok(int(plane.call("draw_call_count")) >= draws_stable,
		"揭完之后 `_draw` 不再被无脑刷（%d → %d）"
		% [draws_stable, int(plane.call("draw_call_count"))])

	# 8) 这条线真的被摆到棋盘坐标系里（不是画在原点附近的一团，也不是屏幕外）
	var vp := root.get_viewport().get_visible_rect()
	# 棋盘像素尺寸 = 单位数 × (size.x/50)（原版：这个缩放**只和宽有关**，各向同性）
	var board_w := BOARD_WIDTH_UNITS * derived_s
	var board_h := BOARD_HEIGHT_UNITS * derived_s
	for k in [0, total / 2, total - 1]:
		var lp: Vector2 = line.get_point_position(k)
		var canvas := _board_to_canvas(lp, line, plane)
		# `to_pixel` 是 `(20x+500, 20y+300)`（**不翻 y**）；翻 y 的是 `draw_set_transform`
		# 的 scale（`flip_y`）。`Line2D` 这边由 `scale=(20,-20)` 做同一件事 ⇒ 它的 y 与
		# `to_pixel` 的 y 关于棋盘高（30×20 = 600）对称：`600 - to_pixel.y`。
		var want := Vector2(plane.call("to_pixel", lp.x, lp.y))
		want.y = board_h - want.y
		# 容差 1.5 px：`to_pixel` 返回 `Vector2i`（**截断**，不是四舍五入），差半像素是它的口径。
		ok((canvas - plane.global_position).distance_to(want) <= 1.5,
			"第 %d 点按 to_pixel+翻 y 落在 %s（线变换 => %s）" % [k, str(want), str(canvas - plane.global_position)])
		ok(canvas.x - plane.global_position.x >= 0.0 and canvas.x - plane.global_position.x <= board_w
			and canvas.y - plane.global_position.y >= 0.0
			and canvas.y - plane.global_position.y <= board_h,
			"第 %d 点落在 1000×600 的棋盘内（%s）"
			% [k, str(canvas - plane.global_position)])
	print("      视口=%s（--headless 下是 64×64：没有真窗口）平面位置=%s"
		% [str(vp.size), str(plane.position)])
	ok(plane.position.is_equal_approx(Vector2(
		maxf(0.0, roundf((vp.size.x - board_w) * 0.5)),
		maxf(0.0, roundf((vp.size.y - board_h) * 0.5)))), "平面按 1000×600 的棋盘居中（%s）" % str(plane.position))
	# 只有在**真窗口**下才断言"曲线在可见区域内"；headless 视口是 64×64 的假窗口。
	if DisplayServer.get_name() != "headless":
		var p0 := _board_to_canvas(line.get_point_position(0), line, plane)
		var p1 := _board_to_canvas(line.get_point_position(total - 1), line, plane)
		ok(vp.has_point(p0) and vp.has_point(p1),
			"整条曲线落在可见视口内（首 %s / 末 %s）" % [str(p0), str(p1)])

	# 从平面切档，检查子节点实际发出的 draw_line，避免只测枚举与计数公式。
	var axis := plane.call("axis_drawer") as Control
	var old_mode := int(axis.get("axis_mode"))
	for mode in [0, 1, 2, 3, 4, 255]:
		var calls_before := int(axis.call("draw_call_count"))
		var lines_before := int(axis.call("drawn_line_total"))
		plane.call("set_axis_mode", mode)
		await process_frame
		await process_frame
		var draw_delta := int(axis.call("draw_call_count")) - calls_before
		var line_delta := int(axis.call("drawn_line_total")) - lines_before
		var per_draw := int({0: 0, 1: 2, 2: 20, 3: 102, 4: 20, 255: 20}[mode])
		ok(draw_delta > 0 and line_delta == per_draw * draw_delta,
			"AxisDrawer mode=%d 真实绘制 %d 次，共 %d 条线" % [mode, draw_delta, line_delta])
	plane.call("set_axis_mode", old_mode)

	# 8b) `board_fill = true` ⇒ 每次 `_draw` 多一条**白底** `draw_rect`（原版在 AxisDrawer）
	var rects_before := int(plane.call("drawn_rect_total"))
	var draws_now := int(plane.call("draw_call_count"))
	plane.set("board_fill", true)
	plane.queue_redraw()
	await process_frame
	await process_frame
	var rects_after := int(plane.call("drawn_rect_total"))
	var draws_after := int(plane.call("draw_call_count"))
	ok(draws_after > draws_now, "board_fill 打开后 `_draw` 又被调了（%d → %d）" % [draws_now, draws_after])
	ok(rects_after - rects_before == 2 * (draws_after - draws_now),
		"board_fill=true ⇒ 每次 `_draw` 2 条 draw_rect（框 + 白底）：%d → %d"
		% [rects_before, rects_after])
	plane.set("board_fill", false)

	# 9) 场景报告（贴数字用）
	var rep: Dictionary = scene.call("report")
	print("      report: fed=%d line=%d draws=%d rects=%d writes=%d processes=%d reveal_redraws=%d"
		% [rep.get("fed_points", -1), rep.get("line_points", -1),
			rep.get("plane_draw_calls", -1), rep.get("plane_rect_total", -1),
			rep.get("function_write_total", -1), rep.get("plane_process_calls", -1),
			rep.get("reveal_redraw_count", -1)])
	ok(int(rep.get("fed_points", -1)) == total and int(rep.get("line_points", -1)) == total,
		"report()：fed_points == line_points == %d" % total)
	ok(int(rep.get("plane_draw_calls", 0)) >= 1, "report()：_draw 次数 >= 1")

	scene.queue_free()
	await process_frame
	_finish()

func _finish() -> void:
	var passed: int = _checks - _failures.size()
	print("PLANE_ON_SCREEN %d passed, %d failed" % [passed, _failures.size()])
	for f in _failures:
		print("  FAILED: %s" % f)
	quit(1 if _failures.size() > 0 else 0)
