# Reverse-Engineering Annotations: `src/entity_drawer.rs`

- **Baseline source**: `master @ 670cee9f` (`src/entity_drawer.rs`)
- **Current location**: `src/entity_drawer.rs`
- **Migrated comment lines**: 1117 full-line comments (476 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L32`

```rust
//! `entity_drawer.rs` — 原版棋盘实体绘制（Rust 侧）的复原。
//!
//! **范围**：本模块的 **10 个有源级名字的函数**全部落地址并解算术（§2 起）；
//! §1 是其中的 `draw` = **vaddr `0x4b2890`**（Ghidra `0x5b2890`），
//! 函数体 `0x4b2890..=0x4b3fea`（`0x4b3feb` 起是 `int3` 填充；`0x4b3ff0` 是 `IControl::init`）。
//!
//! 纯布局函数与 GDExtension 控制器共用计算。`tools/entity_ring_oracle.py`、
//! `tools/entity_layout_oracle.py` 从 Linux ELF 取图元、属性与标签生命周期。
//!
//! # 它画什么（证据档位见每一条）
//!
//! `EntityDrawer::draw` 的绘制原语只有两类：
//!
//! | 原语 | 包装函数 | GOT 槽 | 调用点 | 档位 |
//! |---|---|---|---|---|
//! | `draw_arc` ×3 | `0x8abca0` | `0x9bc020` | `0x4b366c` `0x4b36fd` `0x4b378a` | **观测** |
//! | `draw_polygon` ×3（经 `0x4b9a70`） | — | — | `0x4b30b7` `0x4b30e8` `0x4b3119` | **观测** |
//!
//! ⚠️ 定位这些原语**必须**走 GOT 槽 + `.rela.dyn`：包装函数没有 `call rel32` 调用者，
//! 只看直接调用会得出"原版什么都不画"的错误结论。
//!
//! # 士兵/靶子**不在** `draw` 里（本轮补全，见 §2.2 与 `docs/16-client.md` §21）
//!
//! `draw` 里 `draw_texture_rect` 与 `draw_line` 的调用点数都是 **0**
//! （同一张 GOT 表全量扫过）——这是对的，但**不代表**"士兵由别的函数用 `draw_*` 画"。
//! 实际情况是：`EntityDrawer` 有一棵**子节点树**，
//!
//! * 皮肤 / 脸 / 帽子 = 3 个 `Sprite2D`（贴图来自 `GraphwarTextureLoader`），
//! * 士兵所属玩家有名字时才建 `RichTextLabel`（`res://name_label.tscn`）。
//!
//! 三层精灵和标签分四张表缓存。阵亡当帧隐藏精灵，已有名字的士兵仍淡出 60 tick。
//! `draw` 先发三段弧，本机的人类玩家再发三个箭头。
```

### `L1181–L1298`

```rust
//! 原版 `Control` 子类。Linux `panic::Location` 把 `ready`、`process`、`draw`、
//! 四个子节点 getter 与 `update_sprite` 锚在 `src/entity_drawer.rs`。
//!
//! 实机从当前客户端模块读待提交名单、本地归属、回合和标签。
//! 实机订阅六条后端事件。process 读位置、生命、计时和共用贴图加载器，按需查询外观。
//! 独立的 `pos_*`、`kernel_*`、`gate_*`、`set_ring` 接口和缺图纯色仅供无后端检查。
//! 证据范围与差异见 `docs/16-client.md` §87 和 §109。
//!
//! # 怎么打开
//!
//! ```text
//! cargo build --release --features gdext-bindings
//! cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
//! godot --headless --path client --import
//! godot --headless --path client --script res://tools/entity_drawer_check.gd
//! ```
//!
//! 默认**关闭**：不打开 `gdext-bindings` 时本文件整个不参与编译，crate 仍然零依赖。
//!
//! # 暴露给 GDScript 的契约
//!
//! ```text
//! EntityDrawer : Control
//!   @export team_color : int      # 打包队伍色（低字节 = R，见 entity_drawer::Color::from_packed_rgb）
//!   @export texture_size : int    # **兜底**纯色贴图的边长（像素），默认 8
//!   @export assets_root : String  # 资产根（默认 "res://assets"；空串 ⇒ 不碰磁盘，等价"没有 assets 的机器"）
//!   @export pos_table_enabled : bool  # true（默认）= `_draw` 读位置表；false ⇒ 走 `prep` 代偿路径
//!   @export gate_query_enabled : bool # true（默认）= 门走真 manager 查询（**attach 过才有**）；
//!                                     # false 或没 attach / 拿不到 manager ⇒ 回落 `prep`（任务 46）
//!
//!   spawn_entity(id: int, x: float, y: float) -> int   # 建 4 个子节点并摆位，返回建了几个（恒 4）
//!   remove_entity(id: int) -> bool                     # queue_free 那 4 个子节点并丢掉句柄
//!   entity_count() -> int
//!
//!   # ---- 贴图（`GraphwarTextureLoader` 三张表的入口，§51）----
//!   set_entity_look(id: int, skin: String, face: String, hat: String) -> bool
//!   entity_look(id: int) -> PackedStringArray          # [skin, face, hat]
//!   sprite_texture_path(id: int, layer: int) -> String  # 该层贴图的 resource_path（纯色兜底 = ""）
//!   texture_stats() -> PackedInt64Array                # [加载成功, 退化纯色, 缺失名字数]
//!   missing_assets() -> PackedStringArray              # 缺失的 "skins/<名>" 之类（去重、保序）
//!   assets_available() -> bool                         # 资产根下有 MANIFEST.tsv
//!   relayout() -> void                                 # 手动跑一遍「摆位置」
//!   set_entity_name(id: int, name: String) -> void
//!   set_entity_dead_ticks(id: int, ticks: int) -> float  # 走 entity_drawer::death_alpha，返回 alpha
//!
//!   # ---- 准备圈（`draw`，vaddr 0x4b2890）----
//!   set_ring(id: int, x: float, y: float, pos_radius: float, v: float) -> void
//!   set_ring_base(id: int, base: float) -> bool   # 哈希表命中 ⇒ H 走 min(π/6+(V−base)/60, 61.5°)
//!   clear_ring_base(id: int) -> bool              # 查不到 ⇒ H 恒 π/6（0x4b34e6 je 0x4b35b4）
//!   clear_ring(id: int) -> bool                   # 这具士兵**不在**准备态 ⇒ 它的环一个图元都不发
//!   ring_count() -> int
//!
//!   # ---- 位置表（`GraphwarPlanePosManager`，任务 41：`_draw`/`relayout` 的数据源）----
//!   pos_set_position(id: int, x: float, y: float, radius: float) -> bool   # 写表 + 发 PosInfo(26)
//!   pos_remove(id: int) -> bool                   # 删一格（只认 tag 14，不发事件）
//!   pos_count() -> int
//!   pos_ids_raw() -> PackedInt64Array             # get_all_positions() 的原序（**散列序**，观测用）
//!   pos_ids_sorted() -> PackedInt64Array          # 排序版（id 升序，用于诊断）
//!   pos_get_position(id: int) -> PackedFloat64Array   # [pos_x, pos_y, radius]
//!   pos_drawn_ids() -> PackedInt64Array           # 最近一次 `_draw` 实际画的 id 顺序
//!   pos_event_count() -> int                      # 表的事件队列长度（set_position 每条 +1）
//!
//!   # ---- 门控（任务 46：`get_alive` 0x454950 + `is_on_turn` 0x462b50 的真查询）----
//!   gate_attach() -> bool          # 从 KernelBus 的容器 get_module 取 Life/Turn 两份 manager
//!   gate_detach() -> bool          # 丢掉缓存（模拟"拿不到 manager"⇒ 回落 prep）
//!   gate_available() -> bool       # 有没有 attach 到两份 manager
//!   gate_enabled() -> bool         # 开关当前值（= 导出属性 gate_query_enabled）
//!   gate_set_enabled(on: bool) -> bool      # 改开关（false ⇒ 一律走 prep 近似）
//!   gate_source() -> String        # 最近一次 `_draw` 实际用的是 "managers" 还是 "prep"
//!   gate_queried() -> int          # 累计走真查询判过的 id 次数（观测点）
//!   gate_alive(id: int) -> int     # LifeManager::get_alive 的原始状态字节（1 活 / 0 死 / 2 查不到）
//!   gate_on_turn(id: int) -> bool  # TurnManager::is_on_turn（0x462b50）
//!   gate_current_players() -> PackedInt64Array    # get_current_turn_players（0x4627c0；按 +0x58 两支）
//!   gate_current_soldiers() -> PackedInt64Array   # get_current_turn_soldiers（0x4628d0；按 +0x58 两支）
//!   gate_set_alive(id: int, alive: bool) -> bool  # 真调 LifeManager::set_alive（0x454b40；验收生产者）
//!   gate_set_turn(player_id: int, soldiers: PackedInt64Array) -> bool  # add_player（验收生产者）
//!   gate_advance_turn(player_id: int) -> int      # next_turn 的轮转那一半：推进到下一个活着的士兵
//!   # ---- 回合模式 / 顺序支（任务 50：TurnData[+0x58]、set_turn 0x4638f0）----
//!   gate_turn_mode() -> int                       # get_turn_mode（0x462c10）：0 顺序 / 1 同时
//!   gate_set_turn_mode(mode: int) -> bool         # set_turn_mode（0x462d20）：写字节 + 发 TurnModeInfo(47)
//!   gate_announce_turn(player_id: int, soldier_id: int) -> bool   # set_turn（0x4638f0）
//!   gate_turn_order() -> PackedInt64Array         # 出场序表（TurnData[+0x8]/[+0x10]）
//!   gate_current_player() -> int                  # 当前玩家游标（TurnData[+0x18]）；-1 = 没有
//!   gate_sequential_state() -> bool               # 顺序支所需状态齐不齐（= 会不会回落）
//!   gate_sequential_fallback() -> bool            # 回落开关当前值（默认 true）
//!   gate_set_sequential_fallback(on: bool) -> bool  # 改回落开关（false = 逐字二进制：空集）
//!
//!   ready_call_count() / process_call_count() / resized_call_count() -> int
//!   draw_call_count() -> int                      # `_draw` 被引擎调到几次
//!   drawn_arc_total() / drawn_polygon_total() -> int
//!   last_arc_count() -> int                       # 最近一次 `_draw` 发了几条弧（一具士兵 = 3）
//!   last_arc(i: int) -> PackedFloat64Array        # 12 个数：cx, cy, r, start, end, 折点数, 线宽, AA, r, g, b, a
//!   last_polygon(i: int) -> PackedVector2Array    # 箭头顶点（棋盘坐标）
//! ```
//!
//! 计数与 `last_*` 是**观测点**：没有它们，headless 里分不清"引擎没回调 `_draw`"和
//! "回调了但一个图元都没发"，也钉不住"发出去的半径/角度/线宽是不是那几条立即数"。
//! `last_arc` 返回的是 **f32 加宽成 f64** 的值——即引擎真正收到的数，不是我们内部的 f64。
//!
//! # 写这种类必须知道的五条（**本轮全部实测**，`docs/16-client.md` §33.4）
//!
//! 1. **`Gd<Node>` 不保活。** `RawGd::drop` 的文档写死了"手动管理的对象什么也不做"
//!    （`godot-core/src/obj/raw_gd.rs`）⇒ 缓存句柄既不会延长寿命、也不会代替 `free`。
//!    节点归**父节点**所有：父节点被回收时子节点由引擎一起回收（验收脚本第 14 组断言）。
//!    所以 [`EntityDrawer::remove_entity`] 必须显式 `queue_free`。
//! 2. **句柄必须先失效再用不。** 外部把某个子节点 `free()` 掉之后再调 `relayout()`，
//!    gdext 的 balanced safeguard 会打出
//!    `Sprite2D::upcast_ref: access to instance with ID … after it has been freed`，
//!    整次 `#[func]` 调用变成 `Invalid call error code 1337`，**进程随后卡死**（60 s 超时被杀）。
//!    ⇒ 句柄与节点必须同生共死；本切片没有加 `is_instance_valid` 防御（原版也不加）。
//! 3. **树外 `add_child` 只记父子关系。** `--script` 模式的 `_initialize()` 跑在根节点进树之前，
//!    那一刻 `is_inside_tree()` 还是 false、子节点的 `_ready` / `_process` 都不会来。
//!    本类**不依赖**这些：`spawn_entity` 自己调一次 `relayout()`，位置立刻就是对的。
//! 4. **`resized` 是 `_ready` 里才连的** ⇒ 树外 `set_size` 不会自动重摆（连都还没连）。
//! 5. **不用 `set_process(true)`**：实测（把它删掉重编）`_process` 照样被调到
//!    —— Godot 4.7 对"实现了该虚方法的扩展类"自动开；原版 `ready` 的证据里也没有这一句。
//!    另外 `self.entities.get_mut(id)` 与 `self.relayout()` **不能写在同一个表达式里**
//!    （`E0499`，两次可变借用），要先结束前者的借用。
```

## Item & Inline Reverse-Engineering Comments

### `L34` — const PI: f64 = std::f64::consts::PI

```rust
/// 圆周率，仅用于把二进制里的弧度临界值表达成人能读的角度。
```

### `L37–L39`

```rust
// ---------------------------------------------------------------------------
// 常量表：每一个都指明 `.rodata` 地址与在指令里的用法，方便复核
// ---------------------------------------------------------------------------
```

### `L41` — const ARC_POINT_COUNT: u32 = 10

```rust
/// 每段弧的折点数。`mov $0xa,%esi` @ `0x4b3655` / `0x4b36e6` / `0x4b3773`。**观测**
```

### `L44–L45` — const ARC_WIDTH: f32 = 0.3

```rust
/// 弧的线宽（f32）。槽 `0x1bb2b4` = `0x3e99999a` = `0.3f32`；
/// `movss 0x1bb2b4(%rip),%xmm5` @ `0x4b3662` / `0x4b36f3` / `0x4b3780`。**逐位（立即数）**
```

### `L48` — const ARC_ANTIALIASED: bool = false

```rust
/// 抗锯齿开关：`xor %ecx,%ecx` @ `0x4b366a`（每次调用前都清零）⇒ **关**。**观测**
```

### `L51` — const SEGMENT_COUNT: usize = 3

```rust
/// 段数。三段方位角为 `A0 = V/120`、`A0 + 2π/3`、`A0 + 4π/3`。**逐位（立即数）**
```

### `L54` — const SEGMENT_STEP_RAD: f64 = 2.0943951023931953

```rust
/// 相邻两段的方位角差 `2π/3`。槽 `0x19f9e8` = `2.0943951023931953`。**逐位（立即数）**
```

### `L57` — const SEGMENT_STEP2_RAD: f64 = 4.1887902047863905

```rust
/// `A2 = A0 + 4π/3` 直接用的一条独立常量。槽 `0x19fbf8` = `4.1887902047863905`。**逐位（立即数）**
```

### `L60` — const ANGLE_DIVISOR: f64 = 120.0

```rust
/// `A0 = V / 120.0`。槽 `0x19f620` = `120.0`，`divsd` @ `0x4b2e9d`。**逐位（立即数）**
```

### `L63` — const HALF_ANGLE_MIN_RAD: f64 = 0.5235987755982988

```rust
/// 半张角的下限 / 默认值 `π/6`（30°）。槽 `0x19f2e8` = `0.5235987755982988`。**逐位（立即数）**
```

### `L66` — const HALF_ANGLE_MAX_RAD: f64 = 1.0733774899765125

```rust
/// 半张角的封顶 `1.0733774899765125`（≈61.5°）。槽 `0x19f0a8`，`minsd` @ `0x4b359c`。**逐位（立即数）**
```

### `L69` — const HALF_ANGLE_GROWTH_DIVISOR: f64 = 60.0

```rust
/// 半张角随 `V` 增长的除数 `60.0`。槽 `0x19f918`，`divsd` @ `0x4b358c`。**逐位（立即数）**
```

### `L72–L75` — const RADIUS_SCALE: f64 = 1.5

```rust
/// 绘制半径 = `PosInfo.radius × 1.5`
/// * 弧：`mulss 0x1b9b98(%rip)` @ `0x4b35be`，槽 `0x1b9b98` = `1.5f32`。**逐位（立即数）**
/// * 箭头：`mulsd 0x19f8e0(%rip)` @ `0x4b3083`，槽 `0x19f8e0` = `1.5f64`。**逐位（立即数）**
/// 两者是**同一个 1.5**，所以环心半径与箭头基半径共用一个量。
```

### `L78–L80` — const ARROW_HALF_SPREAD_RAD: f64 = 0.20943951023931953

```rust
/// 箭头（`0x4b9a70`）的张角半宽 = `π/30`（6°，即整口 12°）。
/// 槽 `0x19fb68` = `0.20943951023931953`，`addsd` @ `0x4b9ac0`（加）
/// 与 `0x19fc80` = `-0.20943951023931953`，`addsd` @ `0x4b9b74`（减）。**逐位（立即数）**
```

### `L83` — const ARROW_RADIUS_DELTA: f64 = 0.5

```rust
/// 箭头外沿比环心半径多出的量 `0.5`。槽 `0x19f6d0`，`addsd` @ `0x4b9b5c`。**逐位（立即数）**
```

### `L86–L88`

```rust
// ---------------------------------------------------------------------------
// 基础类型
// ---------------------------------------------------------------------------
```

### `L90` — struct Vec2

```rust
/// 二维点。
```

### `L101` — fn polar(self, r: f64, theta: f64) -> Self
- Scope: `impl Vec2`

```rust
/// 极坐标偏移：`self + r·(cos θ, sin θ)`。
```

### `L110` — struct Color

```rust
/// RGBA 颜色，分量已经归一化到 `[0, 1]`（与 Godot `Color` 同域）。
```

### `L124–L128` — fn from_packed_rgb(packed: u32) -> Self
- Scope: `impl Color`

```rust
/// 把打包成 `u32` 的颜色（低字节 = R）展开成 `Color`。
///
/// 依据：`0x4b347a` 起读 `-0x4(%rcx,%r8,8)` 的第 0 字节（`movzbl`）与
/// 第 1..2 字节（`movzwl`），转 f32 后 `divps {255,255,255,1}`（槽 `0x19c7c0`）
/// ⇒ 三个通道各除以 255。**观测**（第 4 通道未参与除法 ⇒ 直接取 1.0，**推断**，与真帧不透明一致）
```

### `L139` — enum Primitive

```rust
/// 一个待绘制图元。字段即 `CanvasItem` 调用实参，客户端可一对一映射。
```

### `L142` — `enum Primitive`

```rust
/// `CanvasItem::draw_arc(center, radius, start_angle, end_angle, point_count, color, width, antialiased)`
```

### `L153` — `enum Primitive`

```rust
/// `CanvasItem::draw_polygon(points, colors)` —— 实心多边形。
```

### `L160–L162`

```rust
// ---------------------------------------------------------------------------
// 几何
// ---------------------------------------------------------------------------
```

### `L164–L168` — fn segment_angles(v: f64) -> [f64; SEGMENT_COUNT]

```rust
/// 三段弧的方位角 `A_i`（弧度）。
///
/// `A0 = V / 120`；`A1 = A0 + 2.0943951023931953`；`A2 = A0 + 4.1887902047863905`。
/// 指令：`0x4b2e9d divsd` / `0x4b2eb1 addsd` / `0x4b2ebe addsd`。
/// **逐位（立即数）**；三段间隔正好 `2π/3`（120°）。
```

### `L174–L179` — fn half_angle(v: f64, base: Option<f64>) -> f64

```rust
/// 单段弧的半张角 `H = min(π/6 + (V − base)/60, 1.0733774899765125)`。
///
/// `base` = 该士兵在哈希表里的"起始量"（`map[i]`，读 `-0x8(%r8)`）；
/// 查不到时 `H` 直接取 `π/6`（`0x4b34e6 je 0x4b35b4`）。
/// 指令：`0x4b3586 subsd` / `0x4b358c divsd` / `0x4b3594 addsd` / `0x4b359c minsd`。
/// **逐位（立即数）**。
```

### `L194–L197` — fn drawn_radius(pos_radius: f64) -> f64

```rust
/// 实际送进 `draw_arc` 的半径：`f32(pos_radius) × 1.5f32`，随后按 `f64` 使用。
///
/// 注意是**先转 f32 再乘**（`cvtsd2ss` @ `0x4b35ba`，`mulss` @ `0x4b35be`），
/// 与箭头侧的 `f64×1.5`（`0x4b3083 mulsd`）不是同一条算式；两者各按各自精度实现。
```

### `L202–L219` — fn arrow_head(center: Vec2, r: f64, theta: f64) -> [Vec2; 3]

```rust
/// 箭头（实心多边形）的三个顶点，按原版 **push 顺序**。
///
/// `0x4b9a70` 里逐点 `center + r·(cos θ, sin θ)` 后 `push`：
///
/// 1. `P0 = C + r·(cos θ, sin θ)`                      —— 顶点落在环心半径上
/// 2. `P1 = C + (r+0.5)·(cos(θ−12°), sin(θ−12°))`
/// 3. `P2 = C + (r+0.5)·(cos(θ+12°), sin(θ+12°))`
///
/// ⚠️ 2026-11-28 更正（T108）：旧注释写 `∓6°`、本段末尾又写"张 12°"，**都错了**。
/// 槽 `0x19fb68` 的 8 字节是 `d5 eb 7b f3 e9 ce ca 3f` = `0.20943951023931953` = **12°**
/// ⇒ 半张角 12°、总张角 24°（与 `docs/16` §12 的"±12°"一致）。判据 = 常量位模式，
/// 见 `tests/entity_drawer.rs::arrow_head_is_the_three_points_from_0x4b9a70`。
///
/// 指令：`0x4b9b13`（P0）/ `0x4b9b56`（`r += 0.5`）/ `0x4b9b6e`（`θ − 12°`，立即数在槽 `0x19fc80`）/
/// `0x4b9b92`（P1）/ `0x4b9bcf`（P2）。**观测**（指令顺序 + 立即数地址）
///
/// 形态：**向心三角**（尖端在环心半径上，底边在外侧 `r+0.5`、张 24°）。
/// 与真帧实测"外沿等半径扇形、外径/环心 = 1.55"独立吻合（**推断**，见 docs/16-client.md §12）。
```

### `L229` — struct EntityRingInput

```rust
/// 一次绘制调用的全部输入。对应 `EntityDrawer::draw` 内层循环取到的一具士兵。
```

### `L232` — `struct EntityRingInput`

```rust
/// 棋盘坐标（`PosInfo` 的第 1、2 个 f64；栈槽 `0xb0` / `0xa8`）。
```

### `L234` — `struct EntityRingInput`

```rust
/// `PosInfo` 的第 3 个 f64（栈槽 `0x90` → `0x60`）——**未标定的半径量**。
```

### `L236` — `struct EntityRingInput`

```rust
/// 驱动张开/闭合的时间量 `V`（`0x4b2e10` 返回的 f64，栈槽 `0x128`）。
```

### `L238` — `struct EntityRingInput`

```rust
/// 该士兵在哈希表里的起始量；`None` ⇒ `H` 取 `π/6`。
```

### `L240` — `struct EntityRingInput`

```rust
/// 该士兵的颜色（哈希表里取出的打包 RGB）。
```

### `L244–L247` — fn ring_primitives(input: EntityRingInput) -> Vec<Primitive>

```rust
/// 三段弧的图元清单。
///
/// 每段：`start = A_i − H`、`end = A_i + H`、`point_count = 10`、`width = 0.3`、
/// `antialiased = false`。**逐位（立即数）**
```

### `L266–L269` — fn arrow_primitives(input: EntityRingInput) -> Vec<Primitive>

```rust
/// 三个箭头（实心多边形）的图元清单，角度与三段弧一一对应。
///
/// 原版为每个箭头 push 同一个颜色 3 份（`0x4b9c19` / `0x4b9c3c` / `0x4b9c5c`），
/// 均在 `movupd (%r14)` 后 push。**观测**
```

### `L281–L282` — fn entity_primitives(input: EntityRingInput) -> Vec<Primitive>

```rust
/// 本地非电脑玩家当前行动士兵的全部图元。Linux `0x4b366c..0x4b378a`
/// 先发三段弧，满足本地归属条件时回跳 `0x4b2fa1` 再发三个箭头。
```

### `L289–L291` — const HALF_ANGLE_SWEEP_RAD: f64 = HALF_ANGLE_MAX_RAD - HALF_ANGLE_MIN_RAD

```rust
/// 半张角从张开到闭合走过的总角度（弧度）——给客户端做动画插值用。
///
/// `= 1.0733774899765125 − π/6`（≈31.5°）。**逐位**
```

### `L294–L311`

```rust
// ===========================================================================
// §2  本模块其余 9 个函数：地址表 + 逐个规格
// ===========================================================================
//
// 名字来源：**2.0.60 Android arm64 未 strip 的 `.symtab`**
// （`.rea-work/apk/arm64/lib/arm64-v8a/libgraphwarrust.so`，14,992 KB）。
// 地址来源：Linux x86-64 `2026-08-28/libgraphwarrust.so`（`sha256 9a538115…`）。
// 两边 `src/*.rs` 的 `panic::Location` 三元组 2,035 个、交集 2,035、差 0
// ⇒ 同一份源码，所以**跨架构按语义指纹定位**是合法的，只需逐条给判据。
//
// 判据的写法（本节 9 条全部这样验过，不只靠函数大小——`docs/02` §19 已证否）：
//   * arm64 侧用 `llvm-objdump --arch-name=aarch64` 反汇编（大小取自 `.symtab` 的 `st_size`）；
//   * 把 arm64 的**结构性指纹**（调用了哪些具名函数、`.rodata` 里的浮点常量、
//     方法名字符串的**内容与长度**）搬到 x86 侧找唯一匹配；
//   * 最强的一条是 `process`：它在 arm64 与 x86 两侧**同址性**地各调
//     `get_entity_{skin,face,hat}_sprite` 2 次、`get_entity_name_label` 2 次、
//     `update_sprite` 3 次、`update_name_label` 2 次。多重集逐一相等 ⇒
//     这一次校验同时钉死了 6 个地址，而不是 6 个独立的猜测。
```

### `L313–L317` — const ENTITY_DRAWER_FUNCS: [(&str, u32, u32); 10] = [

```rust
/// `EntityDrawer` 10 个有源级名字的方法：`(源级名, x86 vaddr, arm64 st_size)`。
///
/// 第 2 列是 **x86-64** 的虚地址；Ghidra 里要 `+0x100000`。
/// 第 3 列是 arm64 的字节数，留着是为了让人一眼看出 x86/arm64 的比值都落在
/// `1.02 … 1.28`（不是判据，只是自洽检查）。
```

### `L319`

```rust
// 唯一的 Godot 虚函数 `_draw`：只画环 + 箭头，不画贴图
```

### `L321`

```rust
// `_ready`：连 1 个信号 + 订 6 个后端事件
```

### `L323`

```rust
// `_process`：每帧驱动 4 个子节点的位置/缩放/可见性
```

### `L325`

```rust
// 把一具士兵的贴图节点摆到棋盘坐标对应的像素位置
```

### `L327`

```rust
// 把名字标签摆到士兵上方/下方，并做死亡淡出
```

### `L329`

```rust
// 画一支向心三角（`draw_polygon`）——`draw` 的 3 个箭头就是它
```

### `L337–L365`

```rust
// ---------------------------------------------------------------------------
// §2.0b  四个取子节点的函数（`get_entity_*`）—— T102 落码
// ---------------------------------------------------------------------------
//
// 原版有 **4 个 lazy get-or-create 函数**，各管一张 `HashMap<i32, Gd<…>>`：
//
// | 函数 | x86 | arm64 | `st_size` | x86 FDE |
// |---|---|---|---|---|
// | `get_entity_skin_sprite` | `0x4bb6b0` | `0x4c1068` | 1236 | `0x60d` |
// | `get_entity_face_sprite` | `0x4bb0a0` | `0x4c0b94` | 1236 | `0x60d` |
// | `get_entity_hat_sprite`  | `0x4b9e70` | `0x4bfbb0` | 1236 | `0x62c` |
// | `get_entity_name_label`  | `0x4ba4a0` | `0x4c0084` | 2832 | `0xbf9` |
//
// **判别性证据（逐位）**：三个 sprite getter **逐指令同形**，只在"读哪张表"这一对上差 0x30：
//
// ```text
// skin  cmp qword ptr [rsi+0x60],0     lea rdi,[r15+0x68]
// face  cmp qword ptr [rsi+0x90],0     lea rdi,[r15+0x98]
// hat   cmp qword ptr [rsi+0xc0],0     lea rdi,[r15+0xc8]
// label             [rsi+0xd8]                          [rsi+0xf0]
// ```
//
// 步长 `0x30` = `HashMap<u32, String>` 的 48 B（`docs/16` §46.3 记过）；基址寄存器是
// `GraphwarGraphicsManager`（`0x46a8e0` = `get_module::<GraphwarGraphicsManager>`），
// `+0x18` 是 `RcBox` 数据起点 ⇒ 指令里的 `+0x60/+0x90/+0xc0/+0xd8` 对应管理器自己的
// `+0x48/+0x78/+0xa8/+0xc0` 四张表。
// 「这三格是**名字**表」= **观测**（`GraphwarGraphicsManager::set_*_graphics` 写 +0x18/+0x48/+0x78，
// `docs/16` §46.3 的链路 + `0x46a8e0` 定名）；哪一格是 skin/face/hat = 本表（`st_size` 与
// `get_skin_texture`/`get_face_texture`/`get_hat_texture` 的调用者集合两端一致）。
```

### `L367–L375` — const ENTITY_GETTER_NAME_MAP_OFFSETS: [(&str, u32, u32, EntityChildNode); 3] = [

```rust
/// 三个 sprite getter 各自读的**名字表**位置：`[(函数名, 48 B 块起点, 指令里的 `cmp` 立即数, 层)]`。
///
/// 两个数都给，因为它们是**两个不同的事实**：
/// * **块起点** = `HashMap<u32, String>` 在 `GraphwarGraphicsManager` 里的字段偏移（0x48 / 0x78 / 0xa8）；
/// * **`cmp` 立即数** = 指令里真正出现的那个数（0x60 / 0x90 / 0xc0）= 块起点 **+ 0x18**，
///   即 `HashMap` 内部第 4 个字（`items`/`ctrl` 那一位；`+0x18` 与 [`Self`] 无关，
///   是**该结构自己**的布局）。
/// 0x30 的步长 = 一个 `HashMap<u32, String>` 的大小（48 B）。
/// 档位：块起点 = **观测**（`docs/16` §46.3 的三张 setter 表）；`cmp` 立即数 = **逐位**。
```

### `L382–L385` — const ENTITY_GETTER_NAME_LABEL_MAP_BASE: u32 = 0xd8

```rust
/// `get_entity_name_label` 读的第 4 张表：块起点 `0xd8`（= 帽子那张 `0xa8` + 0x30）。
///
/// 指令里的两个立即数是 `[rsi+0xd8]`（块首）与 `[rsi+0xf0]`（= 0xd8 + 0x18，同一位）。
/// 档位：**逐位**（`addr_probe.py dis 0x4ba4a0`）。
```

### `L388` — const ENTITY_GETTER_NAME_LABEL_CMP_IMMEDIATE: u32 = 0xf0

```rust
/// 见 [`ENTITY_GETTER_NAME_LABEL_MAP_BASE`]：`cmp` 用的那个立即数（= 块起点 + 0x18）。
```

### `L391–L401` — const ENTITY_GETTER_ENGINE_CALLS: [(&str, u32, &str); 3] = [

```rust
/// 三个 sprite getter 建完节点后依次调的两个引擎方法（thunk 里那两对 `(名,长度)` 字面量）。
///
/// ```text
/// 槽 0x9bc0b8 → thunk 0x8ad2e0 → ('CanvasItem',10) + ('set_texture_filter',18)
/// 槽 0x9bc0c0 → thunk 0x89e550 → ('Sprite2D',8)   + ('set_flip_v',10)
/// 槽 0x9bb260 → thunk 0x8aeff0 → ('Node',4)       + ('add_child',9)
/// ```
///
/// ⇒ `set_texture_filter(4)` → `set_flip_v(true)` → `add_child`，**实参取**
/// [`SPRITE_TEXTURE_FILTER`] / [`SPRITE_FLIP_V`]（arm64 `0x4bfe10` / `0x4bfe30` 的立即数）。
/// 档位：槽→thunk→名字 = **逐位**；"这三个调用属于创建路径" = **观测**（调用序在 body 里）。
```

### `L408–L413` — const ENTITY_DRAWER_INIT_ADDR: u32 = 0x4b_3ff0

```rust
/// `EntityDrawer` 的 `_init`（**不在上面 10 个里**，是 gdext 的对象构造器）。
///
/// `0x4b3ff0`（320 B；arm64 `0x4ba8e4`，608 B）——位置在 `draw` 结束与 `ready` 之间，
/// 且体内 `call __tls_get_addr` 取对象 id 计数器、`movups` 从 `.data.rel.ro`
/// （x86 `0x95e2e0` / `0x95e2f0`）搬默认字段值写 `+0x18/+0x28/+0x48/+0x58`，
/// 与 arm64 同构 ⇒ 是 `IControl::init`（构造器），不是业务逻辑。**观测**
```

### `L416–L418`

```rust
// ---------------------------------------------------------------------------
// §2.1  `ready`：1 个信号 + 6 个后端事件
// ---------------------------------------------------------------------------
```

### `L420–L421` — const RESIZED_SIGNAL: &str = "resized"

```rust
/// `ready` 里 `Object::connect` 的信号名（x86 `0x1c2a8e` = arm64 `0x1a138a`，长 7）。
/// `mov w2,#0x7` @ arm64 `0x4babc0` / x86 同位置。**观测（字符串内容 + 长度）**
```

### `L424–L425` — const RESIZED_HANDLER: &str = "on_resized"

```rust
/// `resized` 的接收方法名（x86 `0x1c2a7a` = arm64 `0x1a1380`，长 10）。
/// `Callable::from_object_method` @ arm64 `0x4bab88`。**观测**
```

### `L428–L432` — const READY_EVENTS: [&str; 6] = [

```rust
/// `ready` 里 6 次 `GraphwarBackend::subscribe_to_event` 的事件名，**按调用顺序**。
///
/// x86 `0x1c2a95 / 0x1c2aa3 / 0x1c2ab2 / 0x1c2ac6 / 0x1c2ade / 0x1c2af6`
/// ＝ arm64 `0x1a1391 / 0x1a139f / 0x1a13ae / 0x1a13c2 / 0x1a13da / 0x1a13f2`，
/// 两侧是**同一串连续字面量**（偏移差恒为 0x7a 与 0x7a），长度逐个一致。**观测**
```

### `L442–L444` — const READY_FLAG_OFFSET: usize = 0x108

```rust
/// `ready` 连接 resized 后、订阅后端事件前置位的 `bool` 字段偏移。
/// arm64 `0x4babd4`：`strb w8(1),[x20,#0x108]`；x86 `0x4b41be`：
/// `mov BYTE PTR [rbx+0x108],0x1`（两侧同一位置、同一字节值）。0x4b4a13 六个事件回调也置位，process 完成布局后清零。
```

### `L447–L449`

```rust
// ---------------------------------------------------------------------------
// §2.2  士兵由**子节点**画，不是由 `draw()` 画（本节最重要的一条）
// ---------------------------------------------------------------------------
```

### `L451–L454` — const NAME_LABEL_SCENE: &str = "res://name_label.tscn"

```rust
/// 名字标签场景路径（x86 `0x1c2bb9`，`0x4baa29` 取址）。
///
/// `get_entity_name_label` 里 `godot_core::tools::save_load::load("res://name_label.tscn")`
/// → `PackedScene::instantiate_as::<RichTextLabel>()`。**观测（字符串 + 两个具名调用）**
```

### `L457–L462` — enum EntityChildNode

```rust
/// 士兵由哪几个**子节点**组成。每个实体 id 在 4 张 `HashMap<i32, Gd<…>>` 里
/// 各有一份（懒建 + 复用），`process` 每帧取出来摆位置。
///
/// ⇒ **`EntityDrawer::draw` 里没有 `draw_texture_rect` 不是漏，
/// 士兵/靶子根本不是 `draw()` 画的**——是下面这 4 个 `CanvasItem` 子节点。
/// 证据见 [`ENTITY_CHILD_NODES`] 与 `docs/16-client.md` §21。
```

### `L465` — `enum EntityChildNode`

```rust
/// `Sprite2D`，贴图 = `GraphwarTextureLoader::get_skin_texture`
```

### `L467` — `enum EntityChildNode`

```rust
/// `Sprite2D`，贴图 = `GraphwarTextureLoader::get_face_texture`
```

### `L469` — `enum EntityChildNode`

```rust
/// `Sprite2D`，贴图 = `GraphwarTextureLoader::get_hat_texture`
```

### `L471` — `enum EntityChildNode`

```rust
/// `RichTextLabel`，实例自 `res://name_label.tscn`
```

### `L476` — fn is_sprite(self) -> bool
- Scope: `impl EntityChildNode`

```rust
/// 是否为 `Sprite2D`（三个贴图层），`false` ⇒ 名字标签。
```

### `L481–L483` — fn texture_method(self) -> Option<&'static str>
- Scope: `impl EntityChildNode`

```rust
/// 懒建时取的贴图方法名（`GraphwarTextureLoader` 上的具名方法，
/// 来自 arm64 `.symtab`：`get_skin_texture` / `get_face_texture` / `get_hat_texture`）。
/// 名字标签没有贴图 ⇒ `None`。**观测（符号名）**
```

### `L493–L494` — fn sprite_index(self) -> Option<usize>
- Scope: `impl EntityChildNode`

```rust
/// 这一层在 [`ENTITY_CHILD_NODES`] 里的序号（= `add_child` 顺序 = 叠放顺序）。
/// 独立缓存表的下标，与 `0x4b503b` 后三次 getter 的调用顺序一致。
```

### `L505–L506` — const ENTITY_CHILD_NODES: [EntityChildNode; 4] = [

```rust
/// `EntityDrawer` 拥有的 4 类子节点，按 `process` 里**首次取用**的顺序。
/// 顺序即叠放顺序（`Node::add_child` 的先后）：皮肤在最下、帽子在最上。**观测（调用顺序）**
```

### `L514–L518` — const SPRITE_TEXTURE_FILTER: i32 = 4

```rust
/// 三个贴图 `Sprite2D` 建好后统一设的 `CanvasItem.texture_filter` = **4**。
///
/// `mov w1,#0x4` @ arm64 `0x4bfe10` → `CanvasItem::set_texture_filter`。
/// Godot 4 的 `CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS` = 4。**观测（立即数）**
/// （枚举名是查 Godot 文档得来的 = **推断**；数值本身是观测。）
```

### `L521–L522` — const SPRITE_FLIP_V: bool = true

```rust
/// 三个贴图 `Sprite2D` 建好后统一 `set_flip_v(true)`。
/// `mov w1,#0x1` @ arm64 `0x4bfe30` → `Sprite2D::set_flip_v`。**观测**
```

### `L525–L527`

```rust
// ---------------------------------------------------------------------------
// §2.3  镜像取决于本地真人所属队与当前回合。
// ---------------------------------------------------------------------------
```

### `L529–L535` — fn team_mirror(packed: u32) -> bool

```rust
/// `0x4be6e0` / arm64 `0x4c3b38` 返回四个布尔字节，见 [`crate::graphwar_draw_util`]。
/// 只有二队有本地真人，或只有二队有本地真人在行动时翻转。
///
/// 指令（x86 `0x4b9892..0x4b98c7`，arm64 `0x4bf548..0x4bf57c`）：
/// `test eax,0x10000` / `sete cl` / `cmp eax,0x1000000` / `setae dl` / `and dl,cl` /
/// `and eax,0x101` / `cmp eax,0x100` / `je` ⇒ 负号。**观测（逐条立即数）**
/// 0x4b856f..0x4b85ea 读 0x4be6e0 的本地阵营与回合标志。
```

### `L542` — fn team_mirror_sign(packed: u32) -> f32

```rust
/// [`team_mirror`] 的符号形式：`-1.0` / `+1.0`（原版就是 `fneg` + `fcsel`/`xorps`）。
```

### `L547–L551` — const PIXELS_PER_UNIT_DIVISOR: f32 = 50.0

```rust
/// 棋盘单位 → 控件像素的比例除数：`k = 控件宽 / 50.0`。
///
/// 槽 x86 `0x1b9fc8` = `0x42480000` = `50.0f32`（arm64 是 `mov w8,#0x42480000` 立即数）。
/// `divss xmm3,[0x1b9fc8]` @ x86 `0x4b9679`（`update_sprite`）
/// 与 `divss xmm0,[0x1b9fc8]` @ x86 `0x4b987d`（`update_name_label`）——**同一个常量两处用**。**观测**
```

### `L554–L559` — const SPRITE_BASE_SIZE: f32 = 128.0

```rust
/// 贴图缩放基准边长 `128.0`。
///
/// 它**不是一条独立常量**：arm64 用 `movi v1.2s,#0x43,lsl #24`（立即数 128.0f32，
/// 不进 `.rodata`），x86 则从槽 `0x19c630` 取一个 4-float 向量、**用它的第 2 个 lane**
/// （`0x19c630` = `0.0`、`0x19c634` = **`128.0`**、`0x19c638` = `0.0`），
/// `divps` @ x86 `0x4b972e`、`shufps …,0x55` @ `0x4b9741` 把 lane1 广播出来。**观测**
```

### `L562–L564` — const SPRITE_SCALE_DIVISOR: f32 = 60.0

```rust
/// 贴图缩放的除数 `60.0`（槽 x86 `0x19d1b0` = `0x42700000`；arm64 `mov w8,#0x42700000`）。
/// 用在 **x 方向**：`scale.x = (sign / 60.0) · (128 / tex_width)`。
/// `divps` @ x86 `0x4b972e`。**观测**
```

### `L567–L570` — const SPRITE_SCALE_DIVISOR_NEG: f32 = -60.0

```rust
/// 贴图缩放的除数 `-60.0`（槽 x86 `0x1baacc` = `0xC2700000`；arm64 `mov w8,#-0x3d900000`）。
/// 用在 **y 方向**：`scale.y = (k / -60.0) · (128 / tex_width)`
/// ⇒ y 方向天然是负的，这就是 Godot 里"屏幕 y 向下、棋盘 y 向上"的翻转，
/// 和下面 [`sprite_transform`] 里 `h/2 − k·y` 的减号是同一件事。`divss` @ x86 `0x4b9736`。**观测**
```

### `L573–L575` — struct SpriteTransform

```rust
/// 一具士兵的三个 `Sprite2D` 该被摆成什么样。
///
/// 字段即 `Node2D` 调用的实参，客户端可一对一映射。
```

### `L578` — `struct SpriteTransform`

```rust
/// `Node2D::set_position`（x86 GOT `0x9bb230` / arm64 `0x7ca2a0`）
```

### `L580` — `struct SpriteTransform`

```rust
/// `Node2D::set_scale`（x86 GOT `0x9bb238` / arm64 `0x7ca50c`）
```

### `L582` — `struct SpriteTransform`

```rust
/// `Sprite2D::set_flip_h`（arm64 `0x7bd260`）；`x > 0.0`
```

### `L586–L632` — fn sprite_transform(

```rust
/// `update_sprite` 的算术计算，供默认特性和 Godot 节点共用。
///
/// 入参：`self` 的 `Control` 尺寸 `size`（`Control::get_size`，返回两个 `f32`）、
/// 队伍色 `packed`（[`team_mirror`]）、贴图宽度 `tex_width`（`Texture2D::get_width`，
/// `i32` → `f32` 走 `scvtf` @ arm64 `0x4bf5a4`）、棋盘坐标 `(x, y)`。
///
/// 设 `k = size.x / 50`、`s = `[`team_mirror_sign`]：
///
/// ```text
/// position = ( size.x/2 + s·k·x ,  size.y/2 − k·y )
/// scale    = ( (s·k/60)·(128/tex_w) ,  (k/−60)·(128/tex_w) )
/// flip_h   = x > 0.0
/// ```
///
/// # 2026-11-26 更正：x 分量原来**漏了 `k`**（真 bug，两个架构都对过）
///
/// 旧版写的是 `scale.x = (s/60)·(128/tex_w)` —— 于是一具士兵的精灵恒为
/// `128 × (1/60) ≈ 2.13 px` 宽（而真机帧里是 **46–54 px 量级**），看起来像"根本没画"。
/// 这个错是**客户端像素对拍**发现的（`docs/06-verification.md` (6-55)：回放屏 8.07% 差异里最重的一块就是士兵）。
///
/// 指令级复核（x86，常量从 `.rodata` 核验）：
/// ```text
/// 4b9674  movss  xmm3,[rsp]        ; size.x
/// 4b9679  divss  xmm3,[0x1b9fc8]   ; k = size.x / 50.0        （50.0f）
/// 4b9681  movaps xmm4,[0x19e880]   ; {−0.0,−0.0,−0.0,−0.0}
/// 4b9688  xorps  xmm4,xmm3         ; −k
/// 4b968e  test dl,1 / 4b9693 movaps xmm1,xmm3   ; ±k（团队镜像选择）
/// 4b96ab  movaps xmm4,xmm1         ; xmm4 = ±k
/// 4b96ae  movaps [rsp+0x60],xmm4   ; **存 ±k**（后面 scale.x 用）
/// 4b9714  movaps xmm0,[0x19c630]   ; {0.0, 128.0, 0.0, 0.0}
/// 4b9720  movss  xmm0,xmm2         ; xmm0 = {±k, 128.0, …}    ← 低 lane 是 ±k
/// 4b9724  movaps xmm2,[0x19d1b0]   ; {60.0, 0, 0, 0}
/// 4b972b  unpcklps xmm2,xmm1       ; {60.0, tex_w, …}
/// 4b972e  divps  xmm0,xmm2         ; {±k/60, 128/tex_w, …}
/// 4b9731  movaps xmm2,[rsp+0x20]   ; {k,0,0,0}
/// 4b9736  divss  xmm2,[0x1baacc]   ; k / (−60)
/// 4b9741  shufps xmm1,xmm0,0x55    ; xmm1 = 128/tex_w
/// 4b9745  mulss  xmm0,xmm1         ; scale.x = (±k/60)·(128/tex_w)   ← 带 k
/// 4b9749  mulss  xmm1,xmm2         ; scale.y = (128/tex_w)·(k/−60)
/// 4b974d  call   set_scale(Vector2)
/// ```
/// **arm64（`0x4bf418`）结构相同**：`fdiv s12,s11,s0`（k=size.x/50）→ `fneg`
/// → `fcsel s13,s0,s12,ne`（±k）→ 两个 `fmul` 都以 `s1 = 128/tex_w` 收尾
/// （`fmul s0,s0,s1` / `fmul s1,s2,s1`），即两个分量都带 `k`。
/// ⇒ 旧公式是**复原错误**，不是实现选择；已按指令改回。
///
/// **观测**（除"这套变换的含义"是 **推断**）
```

### `L652–L653` — `fn sprite_transform(`

```rust
// ⚠️ **2026-11-26 更正**：x 分量原来漏了 `k`（写成 `s/60`），见本函数文档的
// "2026-11-26 更正"一段 —— 两个架构的指令都表明 x 分量是 `±k/60`。
```

### `L661–L663`

```rust
// ---------------------------------------------------------------------------
// §2.4  名字标签的布局
// ---------------------------------------------------------------------------
```

### `L665` — struct NameLabelLayout

```rust
/// 名字标签一帧的摆法。
```

### `L668–L669` — `struct NameLabelLayout`

```rust
/// `Control::set_position_full`（arm64 `0x7d7278`）的 `(x, y)`；第三个实参恒 `false`
/// （`mov w1,wzr` @ arm64 `0x4bf824`）。
```

### `L671–L673` — `struct NameLabelLayout`

```rust
/// `CanvasItem::set_modulate`（arm64 `0x7e6ff0`）的 `Color`。
/// RGB 恒 `(1,1,1)`（`fmov v4.2s,#1.0` + `str w8(1.0)` @ arm64 `0x4bf7d4/0x4bf7e0`；
/// x86 侧是 `0x19e880` 那组立即数），第 4 通道 = 入参 `alpha`。**观测**
```

### `L677–L694` — fn name_label_layout(

```rust
/// `update_name_label`（x86 `0x4b9810` / arm64 `0x4bf690`，496 B）的全部算术。
///
/// 设 `k = label_size.x / 50`、`s = `[`team_mirror_sign`]、
/// `mw/mh = `Control::get_minimum_size` 的两个分量（`RichTextLabel` 自己算出来的
/// 最小尺寸）、`(x, y)` = 士兵的棋盘坐标、`alpha` = 第 3 个 `f64` 实参。
///
/// ```text
/// cx      = w/2 + s·k·x − mw/2                 // 水平居中到士兵上
/// cx'     = max(cx, 0)                          // fcmp/fcsel mi @0x4bf7b4
/// x_pos   = if mw + cx' > w { w − mw } else { cx' }   // 上界，fcmp @0x4bf7d8
///
/// base    = (h/2 − k·y) + k·(−1.5) − mh/2       // 先往上 −1.5k
/// alt     = base + (k·1.75 + mh/2)              // 越界时翻到下面
/// y_pos   = if base < 0.0 { alt } else { base } // fcmp/fcsel mi @0x4bf7ec
/// ```
///
/// 末尾 `CanvasItem::set_visible(true)`（`mov w1,#0x1` @ arm64 `0x4bf840`）。
/// **观测**（算术逐条对得上；"名字压在士兵上方、越顶就翻到下方"是 **推断**）
```

### `L723–L725`

```rust
// ---------------------------------------------------------------------------
// §2.5  死亡淡出
// ---------------------------------------------------------------------------
```

### `L727` — const DEATH_FADE_TICKS: u32 = 60

```rust
/// 死亡淡出持续多少个"刻"：`cmp w8,#0x3c` @ arm64 `0x4bbb38`（`0x3c` = 60）。**观测**
```

### `L730–L734` — const DEATH_FADE_DIVISOR: f64 = -60.0

```rust
/// 淡出的除数 `-60.0`：`mov x8,#-0x3fb2000000000000` ⇒ `0xC04E000000000000` = `-60.0f64`
/// @ arm64 `0x4bb850`，`fdiv d0,d0,d12` @ `0x4bbb44`。**逐位**
///
/// 注意它与 [`SPRITE_SCALE_DIVISOR_NEG`] 的 `-60.0f32`（`0xC2700000`）**不是**同一个常量：
/// 一个是 `f64` 位型、一个是 `f32` 位型，只是数值相等。
```

### `L737–L750` — fn death_alpha(dead_ticks: u32) -> f64

```rust
/// 死亡后第 `dead_ticks` 刻的名字标签不透明度。
///
/// `process` 的死亡分支（arm64 `0x4bbb24..0x4bbb54`）：
///
/// ```text
/// t = current_tick.saturating_sub(death_tick)   // subs + csel lo @0x4bbb30/0x4bbb34
/// if t >= 60 { hide label }                     // b.hs @0x4bbb3c
/// alpha = max(1.0 + t/(−60.0), 0.0)             // ucvtf/div/add/fmaxnm @0x4bbb40..0x4bbb4c
/// if alpha <= 0.0 { skip }                      // fcmp/b.le @0x4bbb50
/// ```
///
/// 本函数对 `t >= 60` 直接返回 `0.0`（原版走的是"藏起来"那条分支，**不**调
/// `update_name_label`；两者对外等价，但分支结构不同——写在这里注明差异）。
/// **观测**
```

### `L763–L765`

```rust
// ---------------------------------------------------------------------------
// §2.6  `draw_offset_triangle` = `draw()` 里那 3 个箭头
// ---------------------------------------------------------------------------
```

### `L767–L782` — fn offset_triangle(center: Vec2, r: f64, theta: f64, color: Color) -> Primitive

```rust
/// `draw_offset_triangle`（x86 `0x4b9a70` / arm64 `0x4bf880`，816 B）画的那一个图元。
///
/// 它就是 [`arrow_head`] 的三个顶点 + **同一个颜色 3 份**，最后
/// `Object::call("draw_polygon", [PackedVector2Array, PackedColorArray])`：
///
/// * 方法名 `"draw_polygon"`（12 字节）：x86 `0x1c2bad`，`mov ecx,0xc` @ `0x4b9d41`；
///   arm64 `0x1a14a9`，`mov w2,#0xc` @ `0x4bfa94`。**观测**
/// * 三次 push 颜色都取同一个源：x86 `movupd xmm0,[r14]` @ `0x4b9c1e/0x4b9c3c/0x4b9c5c`；
///   arm64 `ldr q0,[x20]` @ `0x4bf9c8/0x4bf9e0`。**观测**
/// * 角度常量：`+0.20943951023931953` 槽 x86 `0x19fb68`（`addsd` @ `0x4b9ac0`）、
///   `−0.20943951023931953` 槽 x86 `0x19fc80`（`addsd` @ `0x4b9b74`）——两个**独立**槽，
///   不是同一个值的正负号。**逐位**
/// * `r += 0.5`：槽 x86 `0x19f6d0` = `0.5f64`，`addsd` @ `0x4b9b5c`。**逐位**
///
/// ⇒ 既有 [`arrow_head`] / [`arrow_primitives`] 的几何结论**不需要改**，
/// 本节只是把这个"匿名包装函数 `0x4b9a70`"的**真名**补上。**观测**
```

### `L790–L792`

```rust
// ---------------------------------------------------------------------------
// §2.7  诚实清单
// ---------------------------------------------------------------------------
```

### `L794` — const UNKNOWNS: [&str; 3] = [

```rust
/// 尚缺直接证据的标识。清理条件由 0x444468/0x444658 调位置管理器 0x3c62b0 确定。
```

### `L801–L802` — struct NameLabelContent

```rust
/// Linux 0x4ba771..0x4bac91。只有士兵所属玩家有 NameInfo 时才建立标签。
/// ColorInfo 未命中使用不透明黑色。实际 RichTextLabel 调用见 get_entity_name_label。
```

### `L832–L834`

```rust
// ---------------------------------------------------------------------------
// 活体容器读取接缝（Wave 4 Slice 2：直接消费 PlanePos/Life/Turn/Graphics/Name/Color/Texture）
// ---------------------------------------------------------------------------
```

### `L836` — trait EntityDrawerHost

```rust
/// `EntityDrawerCore` 面向引擎（或测试记录器）的宿主接缝。
```

### `L870` — struct EntityProcessContext<'a>

```rust
/// `EntityDrawerCore::process_live` 的活体管理器上下文。
```

### `L885` — struct EntityDrawContext<'a>

```rust
/// `EntityDrawerCore::draw_live` 的活体管理器上下文。
```

### `L896` — `struct EntityDrawContext<'a>`

```rust
/// GraphwarGameStateManager +0x48。重复 ID 只影响表长。
```

### `L902–L903` — fn rings(
- Scope: `impl EntityDrawContext<'_>`

```rust
/// 0x4b2e10..0x4b35ae。先按位置表更新时钟，再按生命和回合决定画谁。
/// 每次待提交时都删除旧起点。第一次不在名单时写入这一帧的 V。
```

### `L917` — inline: `closing_ticks.remove(&id);`

```rust
// 0x4b321d
```

### `L919` — inline: `closing_ticks.entry(id).or_insert(v);`

```rust
// 0x4b32dd
```

### `L950–L954` — struct EntityDrawerCore

```rust
/// 原版 `EntityDrawer` 的活体纯 Rust 内核。
///
/// 复原了原版 `dirty` 标志、`ready` 六条事件置脏、`process` 的存活精灵与名字标签更新、
/// 死亡 60 tick 名字标签无条件淡出、4 组缓存随位置表 `retain` 清理与 `queue_free`，
/// 以及 `draw` 的回合旋转弧与本地人类专属偏移三角绘制。
```

### `L970` — fn new() -> Self
- Scope: `impl EntityDrawerCore`

```rust
/// 构造默认内核（`dirty = true`）。
```

### `L980` — fn mark_dirty(&mut self)
- Scope: `impl EntityDrawerCore`

```rust
/// 置脏（供 `GraphwarPlane::clear_state`、`GraphwarPlane::update_entities`、`on_resized` 与后端事件闭包调用）。
```

### `L985` — fn on_backend_event(&mut self, event_name: &str) -> bool
- Scope: `impl EntityDrawerCore`

```rust
/// 处理一条后端事件名：若属于 `READY_EVENTS` 六条之一则置脏并返回 `true`。
```

### `L995` — fn sprite_node_count(&self) -> usize
- Scope: `impl EntityDrawerCore`

```rust
/// 当前缓存的 `Sprite2D` 节点数。
```

### `L1000` — fn name_label_count(&self) -> usize
- Scope: `impl EntityDrawerCore`

```rust
/// 当前缓存的 `RichTextLabel` 名字节点数。
```

### `L1005` — fn turn_start_tick(&self, entity_id: u32) -> Option<f64>
- Scope: `impl EntityDrawerCore`

```rust
/// 诊断入口。返回本次离开待提交名单后首次绘制的小数 tick。
```

### `L1030` — fn process_live(&mut self, ctx: &EntityProcessContext<'_>, host: &mut dyn EntityDrawerHost...
- Scope: `impl EntityDrawerCore`

```rust
/// 执行一次活体 `EntityDrawer::process`：同步精灵与名字标签、执行死亡淡出、清理已移除实体并请求重绘。
```

### `L1084` — `impl EntityDrawerCore > fn process_live(&mut self, ctx: &EntityProcessContext<'_>, host: &mut dyn EntityDrawerH...`

```rust
// 0x4b5306..0x4b5373 的死亡路径不再检查活体的 show_names。
```

### `L1122–L1125` — fn draw_live(&mut self, ctx: &EntityDrawContext<'_>, host: &mut dyn EntityDrawerHost) -> u...
- Scope: `impl EntityDrawerCore`

```rust
/// 执行一次活体 `EntityDrawer::draw`：发棋盘变换，为存活且当回合实体绘制 3 段旋转弧，
/// 并为本地人类玩家的实体额外绘制 3 个偏移三角。
///
/// 返回本次发出的弧与多边形原语总数。
```

### `L1176–L1178` — mod node_class

```rust
// ===========================================================================
// 原版方法体：原版 `EntityDrawer` 的 gdext 节点类（`Control` 子类）（T57 从 `src/entity_drawer.rs` 搬回）
// ===========================================================================
```

### `L1324–L1358` — `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 1. 贴图：`GraphwarTextureLoader` 的三张表 + 从 `client/assets/` 加载真贴图
// ---------------------------------------------------------------------------
//
// **原版为什么是"三张 Sprite2D"而不是纯色方块**（证据链，详见 `docs/16-client.md` §51）：
//
// ```text
// GraphwarGraphicsManager::set_{skin,face,hat}_graphics   x86 0x468c70/0x468b60/0x468a50
//   → HashMap<u32 /*实体 id*/, String /*名字*/>          +0x18 / +0x48 / +0x78
//   → 事件 51 / 53 / 55（skin|face|hat_graphics_info_event）
//   → EntityDrawer::ready 订了这三张事件                  x86 0x4b4130
//        ⚠️ 订阅闭包**只置** `self[+0x108] = 1`（x86 0x4b4990），不写任何名字表
//   → EntityDrawer::get_entity_*_sprite **当场**取名字    x86 0x4bb6b0 / 0x4bb0a0 / 0x4b9e70
//        └─ get_module::<GraphwarGraphicsManager>（x86 0x46a8e0）+ 内联 get_*_graphics(实体 id)
//           三张表分别读 ctrl@+0x18/+0x48/+0x78（RcBox 数据从 +0x18 起 ⇒ 指令里是 +0x30/+0x60/+0x90）
//   → GraphwarTextureLoader::get_{skin,face,hat}_texture   arm64 0x40c1cc/0x40c0a4/0x40bf7c
//       表 +0x150 / +0x180 / +0x1b0，键是名字（String）
//   → Sprite2D.set_texture(tex)                          x86 0x4bb6b0 里内联的那段
//
// ⇒ **旧说法"EntityDrawer 有 HashMap<i32,String>（+0x30）"作废**（2026-11-08，任务 42）：
//   名字不落在 EntityDrawer 里，每次取图现查。证据见 `docs/16-client.md` §46.3。
// ```
//
// **名字从哪来**（不是玩家 id、不是队色）：皮肤/脸/帽子三张表都以**字符串**为键
// （`get_*_texture` 里是 hash + `memcmp`，可见 `src/graphwar_texture_loader.rs` §2），
// 初值 = `GraphwarPlayerConfig::new` 的三条字面量 `yellow` / `regular_eyes` / `soldier_helmet`
// （arm64 `0x39152c..0x3915a4`）。真机节点树 dump 也印证了这一点：
// `@Sprite2D@N.texture = res://skins/yellow.svg`、`faces/regular_eyes.svg`、
// `hats/soldier_helmet.svg`（`docs/16-client.md` §2.1.10，**观测**）。
//
// **贴图本体从哪来**：`new` 里 119 条 `res://skins|faces|hats|ranks/*.svg`
// （arm64 `0x40c2f4`，`src/graphwar_texture_loader.rs` §4 全表）。本客户端**不往仓库里放任何图片**
// （`AGENTS.md` 硬规矩 3）：真贴图在 `client/assets/`（使用者自己的 pck 解出来的 `.ctex`），
// 那是 gitignore 的。⇒ 这里按 `res://<dir>/<name>.svg` 换算成 `res://assets/<dir>/<name>.ctex` 去加载，
// **取不到就退回程序生成的纯色**（缺资产 / 名字不在表里 / 没 `load` 权限，全都走这条路）。
```

### `L1360–L1362` — const DEFAULT_TEXTURE_SIZE: i32 = 8
- Scope: `mod node_class`

```rust
/// **兜底**纯色贴图的默认边长（像素）。原版没有这个值——真贴图 512×512（皮肤/脸/帽子），
/// `faces/no_face` 与 `ranks/*` 是 128×128（pck 解出的 `.ctex` 头 `GST2` 里读出来的，**观测**）。
/// 纯色只在"取不到真贴图"时出现，边长是**我方选择**。
```

### `L1365` — const DEFAULT_ASSETS_ROOT: &str = "res://assets"
- Scope: `mod node_class`

```rust
/// 从本地解包的美术目录读取贴图。
```

### `L1368` — const ASSETS_MANIFEST: &str = "MANIFEST.tsv"
- Scope: `mod node_class`

```rust
/// 本地资产清单文件名。
```

### `L1371–L1372` — const TEXTURE_EXTS: [&str; 4] = ["ctex", "png", "webp", "svg"]
- Scope: `mod node_class`

```rust
/// 依次尝试的容器扩展名。`.ctex` = pck 解出来的 `CompressedTexture2D`（`tools/extract_assets.py`
/// 的产物）；后三个给"手上有完整工程、直接放原件"的机器用（与 `GwAssets::TEXTURE_EXTS` 同序）。
```

### `L1375–L1380` — struct EntityLook
- Scope: `mod node_class`

```rust
/// 一个实体的外观：三张贴图的**名字**（`GraphwarTextureLoader` 三张表的键）。
///
/// 原版这三条字符串在 `EntityDrawer` 的 `HashMap<i32, String>`（`+0x30`，键 = 实体 id）里，
/// 由 `ready` 订的三个 graphics 事件写入。本切片还没有事件通道 ⇒ 由调用方用
/// [`EntityDrawer::set_entity_look`] 给；默认值 = `GraphwarPlayerConfig` 的三条默认字面量
/// （[`DEFAULT_SKIN`] / [`DEFAULT_FACE`] / [`DEFAULT_HAT`]，`src/player_showcase.rs` 里记了地址）。
```

### `L1389` — fn default_look() -> Self
- Scope: `mod node_class > impl EntityLook`

```rust
/// `GraphwarPlayerConfig::new` 的三条默认外观名（arm64 `0x39152c..0x3915a4`）。**观测**
```

### `L1398` — fn name_for(&self, kind: EntityChildNode) -> Option<&str>
- Scope: `mod node_class > impl EntityLook`

```rust
/// 这一层该查哪个名字。`None` = 名字标签（没有贴图）。
```

### `L1409` — fn texture_kind(kind: EntityChildNode) -> Option<TextureKind>
- Scope: `mod node_class`

```rust
/// 子节点种类 → `GraphwarTextureLoader` 的哪张表（`+0x150` / `+0x180` / `+0x1b0`）。
```

### `L1419–L1427` — fn asset_candidates(assets_root: &str, res_path: &str) -> Vec<String>
- Scope: `mod node_class`

```rust
/// 原版 loader 表的键 → 本客户端磁盘上的候选路径。
///
/// `res://skins/yellow.svg` → `["res://assets/skins/yellow.ctex", ….png, ….webp, ….svg]`
///
/// 这是**纯字符串换算**（不碰引擎），所以能单测：原版表里那些 `res://<dir>/<name>.svg`
/// 一条都不改，只是末段扩展名按 [`TEXTURE_EXTS`] 逐个试（pck 解出来的是容器格式）。
///
/// ⚠️ 原版那条笔误 `res://hats//no_hat.svg`（双斜杠）**不修**（`src/graphwar_texture_loader.rs`
/// 模块文档 §4）：它进 `has_name` 那条表是第二份 `no_hat`，换算后仍指向同一个文件。
```

### `L1430` — `mod node_class > fn asset_candidates(assets_root: &str, res_path: &str) -> Vec<String>`

```rust
// 表里的路径都以 `.svg` 结尾；换成候选扩展名时只取"目录 + 名字"。
```

### `L1438–L1440` — const DEFAULT_TEAM_COLOR: i64 = 0x0000_00ff
- Scope: `mod node_class`

```rust
/// 默认队伍色：纯红（打包 `u32` 的低字节 = R ⇒ `0x000000ff`）。
///
/// 仅给缺少实体色的探针准备，实机镜像单独读取 team_overview。
```

### `L1443–L1446` — const LAYER_COLORS: [(f32, f32, f32, f32); 3] = [
- Scope: `mod node_class`

```rust
/// 三层贴图**退回纯色**时用的颜色（RGBA，`0..=1`）。**我方选择**：真贴图在 `client/assets/`，
/// 这里只保证"取不到真贴图时也别是黑块"。
///
/// 顺序与 [`entity_drawer::ENTITY_CHILD_NODES`] 的前三项（皮肤 / 脸 / 帽子）一致。
```

### `L1448` — inline: `(0.93, 0.76, 0.62, 1.0),`

```rust
// 皮肤
```

### `L1449` — inline: `(1.00, 1.00, 1.00, 1.0),`

```rust
// 脸
```

### `L1450` — inline: `(0.20, 0.32, 0.62, 1.0),`

```rust
// 帽子
```

### `L1453–L1456` — fn solid_texture(edge: i32, rgba: (f32, f32, f32, f32)) -> Option<Gd<Texture2D>>
- Scope: `mod node_class`

```rust
/// 把 `(r, g, b, a)` 填成 `edge × edge` 的纯色 `ImageTexture`。
///
/// 返回 `Option`：`Image::create_from_data` 与 `ImageTexture::create_from_image` 在引擎侧都可能
/// 返回空（`Image` 长宽非法等），gdext 把这种情况表达成 `Option`，不 panic。
```

### `L1462` — `mod node_class > fn solid_texture(edge: i32, rgba: (f32, f32, f32, f32)) -> Option<Gd<Texture2D>>`

```rust
// 每个像素 4 字节，RGBA8。`Color` 的分量是 f32 的 0..=1，这里乘 255 取整（+0.5 四舍五入）。
```

### `L1484–L1485` — fn layer_color(texture_method: &str) -> (f32, f32, f32, f32)
- Scope: `mod node_class`

```rust
/// 贴图种类 → 纯色。键是**原版 `GraphwarTextureLoader` 上的方法名**（
/// [`EntityChildNode::texture_method`] 的返回值），不是我们自己编的名字。
```

### `L1487–L1488` — `mod node_class > fn layer_color(texture_method: &str) -> (f32, f32, f32, f32)`

```rust
// 三个 sprite 已经按 ENTITY_CHILD_NODES 的顺序排好 ⇒ 用序号取色；
// 万一顺序变了，退化成「第一个颜色」而不是 panic（贴图还在，只是颜色重复）。
```

### `L1500–L1510` — fn load_asset_texture(assets_root: &str, res_path: &str) -> Option<(String, Gd<Texture2D>)...
- Scope: `mod node_class`

```rust
/// 从资产目录里读一张**真贴图**：`res://skins/yellow.svg` → `res://assets/skins/yellow.ctex`。
///
/// 返回 `(实际命中的路径, Gd<Texture2D>)`。下面这些情况都返回 `None`（**都不是错误**，
/// 调用方会退回纯色并记一条"缺什么"）：
///
/// * `assets_root` 空串 ⇒ 这台机器没有 `client/assets/`（`--script` 时常见）；
/// * [`asset_candidates`] 的四个扩展名一个都不在；
/// * `load()` 返回空 / 返回的不是 `Texture2D`（例如同名文件不是纹理）。
///
/// 先 `FileAccess::file_exists` 再 `load`：`load()` 找不到文件时会在引擎里打一条
/// 红字错误，而"没装资产"是**正常状态**（`client/assets/` 是 gitignore 的），不该刷错误。
```

### `L1531–L1533` — `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 3. 实体显示数据
// ---------------------------------------------------------------------------
```

### `L1535` — struct EntityDisplay
- Scope: `mod node_class`

```rust
/// 供无后端的独立绘制检查传入的显示数据。节点句柄分属 EntityDrawer 的四张表。
```

### `L1537` — `mod node_class > struct EntityDisplay`

```rust
/// 活体 ColorInfo 对应的颜色。独立绘制探针可回退到 team_color。
```

### `L1539–L1544` — `mod node_class > struct EntityDisplay`

```rust
/// 这个实体的外观（三张贴图的名字）。
///
/// 原版是 `HashMap<i32, String>`（`+0x30`，键 = 实体 id）：`get_entity_skin_sprite`
/// （x86 `0x4bb6b0`）先按实体 id 从里面取名字，再拿名字去 `GraphwarTextureLoader` 查贴图
/// ——`cmp -0x20(%r8),%r12d` 比 id、`-0x10/-0x8` 取 `(ptr,len)`，然后 `hash(0x170)`+`0x150` 桶
/// 就是皮肤表。**观测**
```

### `L1546` — `mod node_class > struct EntityDisplay`

```rust
/// 棋盘坐标 `(x, y)`。
```

### `L1548` — `mod node_class > struct EntityDisplay`

```rust
/// 名字文本（`RichTextLabel::text`）。
```

### `L1550` — `mod node_class > struct EntityDisplay`

```rust
/// 死亡后过了多少刻；`None` = 还活着。驱动 `entity_drawer::death_alpha`。
```

### `L1554–L1572` — `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 3.5  准备圈（`EntityDrawer::draw`，vaddr `0x4b2890`）
// ---------------------------------------------------------------------------
//
// 计算与证据对应关系
//
//   0x4b2e94..0x4b2ee4  A_i = V/120 + {0, 2π/3, 4π/3}      → entity_drawer::segment_angles
//   0x4b34d3..0x4b35ae  H = min(π/6 + (V−map[i])/60, 61.5°) → entity_drawer::half_angle
//   0x4b35ba/0x4b35be   r = f32(pos_radius) × 1.5f32        → entity_drawer::drawn_radius
//   0x4b9a70            r += 0.5、θ ∓ 12°、3 个顶点          → entity_drawer::arrow_head
//   0x4b366c/…/0x4b378a 3 次 `draw_arc`（10 折点 / 0.3 宽 / 关 AA） → entity_drawer::ring_primitives
//
// `EntityDrawer::draw` 在 `0x4b2af8` 调
//    `draw_set_transform(pos = size×0.5, rotation = 0, scale = (mirror ? -k : k, -k))`、
//    `k = size.x/50`（`0x4b2a80 divss [0x1b9fc8]`），**所有** `draw_arc` / `draw_polygon`
//    的实参都在这条变换之下 ⇒ `[rsp+0xb0]/[rsp+0xa8]` 是 `PosInfo` 的 f64 原值（棋盘单位），
//    半径 = `pos_radius × 1.5` 棋盘单位，线宽 `0.3` 也是棋盘单位。见 [`ring_transform`]。
//    （2026-11-26 本轮由指令定死；旧版这里标的是"未知/推断"，做法是逐条预投影成像素。）
// 颜色取士兵所属玩家的 RGB，未命中为不透明黑色。
```

### `L1574` — const RING_PRIMITIVES_PER_ENTITY: usize = 6
- Scope: `mod node_class`

```rust
/// 本地非电脑士兵一次画三段弧，再回跳绘制三个箭头。其他行动士兵只发三段弧。
```

### `L1577–L1586` — fn ring_center_px(size: BoardVec2, packed: u32, board: BoardVec2) -> BoardVec2
- Scope: `mod node_class`

```rust
/// 棋盘坐标 → **控件像素**：`(size.x/2 + s·k·x, size.y/2 − k·y)`。
///
/// **`draw()` 现在不走这条了**（原版走 `draw_set_transform`，见 [`ring_transform`]）：
/// 本函数是那条变换的**等价形式**，留给单元测试做对拍。
///
/// 直接把 [`entity_drawer::sprite_transform`] 的 `position` 拿来用 ——
/// 这样"环心落在士兵身上"靠的是**同一条**算式，而不是本文件里第二份投影
/// （`tex_width` 只影响 `scale`，不影响 `position`，所以随便传 1）。
///
/// 原版通过 `draw_set_transform` 作用于棋盘坐标。
```

### `L1591–L1594` — fn ring_canvas_scale(size: BoardVec2) -> f64
- Scope: `mod node_class`

```rust
/// 棋盘单位 → 控件像素的比例 `k = size.x / 50`（与 [`ring_center_px`] 里那个 `k` 同一个）。
///
/// **`draw()` 现在不用它了**（改为让引擎的 `draw_set_transform` 乘这个比例，见
/// [`ring_transform`]）；留着是为了给单元测试/别的消费者做"两条路等价"的对拍。
```

### `L1599–L1628` — fn ring_transform(size: Vector2, packed: u32) -> (f32, f32, f32, f32)
- Scope: `mod node_class`

```rust
/// `EntityDrawer::draw` 开头那条 `draw_set_transform` 的四个实参
/// `(pos.x, pos.y, scale.x, scale.y)`。**`rotation` 恒 `0.0`**（`xorps xmm2,xmm2`）。
///
/// 指令（x86 `0x4b2af8` 的调用点，槽 `0x9bc018` = `CanvasItem::draw_set_transform`）：
///
/// ```text
/// 4b2a3d  call   get_size()             ; 槽 0x9bb000 ⇒ Control::get_size（w/xmm0、h/xmm1）
/// 4b2a43  movss  [rsp+0xb8],xmm0        ; w
/// 4b2a4c  movss  [rsp+0x68],xmm1        ; h
/// 4b2a5a  call   0x4be6e0               ; get_team_overview ⇒ 四个布尔字节
/// 4b2a80  divss  xmm1,[0x1b9fc8]        ; k = w / 50.0f           （50.0f 与 update_sprite 同一个槽）
/// 4b2a88  movss  xmm3,[0x1ba128]        ; 0.5f
/// 4b2ac0  movss  xmm0,[rsp+0xb8]        ; pos.x = w * 0.5
/// 4b2ac9  mulss  xmm0,xmm3
/// 4b2acd  movss  xmm1,[rsp+0x68]        ; pos.y = h * 0.5
/// 4b2ad3  mulss  xmm1,xmm3
/// 4b2ad7  movss  [rsp+0x68],xmm1
/// 4b2aea  lea    rdi,[rsp+0x78]
/// 4b2aef  xorps  xmm2,xmm2              ; rotation = 0.0
/// 4b2af2  movss  xmm1,[rsp+0x68]
/// 4b2af8  call   *[0x9bc018]            ; draw_set_transform(pos, rot=0, scale=(xmm3, xmm4))
/// ```
///
/// `scale` 的两个分量：`xmm4 = -k` 恒定；`xmm3` = 镜像判据（`get_team_overview` 的
/// `(c&0x101)==0x100`）选 `-k` 还是 `±k` —— 与 [`entity_drawer::team_mirror`] 同一条判据
/// （`0x4b2a9a`–`0x4b2ae7` 与 `0x4b9892`–`0x4b98c7` 逐条同型）。⇒ **y 永远取负**。
///
/// ⇒ **由此定死一条此前标"未知"的事**：`EntityDrawer::draw` 里 `draw_arc` / `draw_polygon`
/// 收到的坐标**是棋盘单位**（`-25..25` / `PosInfo` 的 f64 原值），不是像素；投影由这条变换做。
/// **观测（逐条指令 + 常量槽）**
```

### `L1636` — fn color_of(c: entity_drawer::Color) -> Color
- Scope: `mod node_class`

```rust
/// 把纯逻辑的 [`entity_drawer::Color`]（RGBA 四个 f32）搬成 Godot 的 `Color`。
```

### `L1641–L1647` — struct PrepRing
- Scope: `mod node_class`

```rust
/// 一具士兵的「准备态」输入 = 原版 `draw` 从两张哈希表里读到的东西。
///
/// 字段与 `docs/140` §2 的栈槽一一对应：`board` = `[rsp+0xb0]/[rsp+0xa8]`、
/// `pos_radius` = `[rsp+0x90] → [rsp+0x60]`、`v` = `0x4b2e10` 的返回值、
/// `base` = `map[i]`（`0x4b3586` 的 `subsd`）。
///
/// **原版是 `HashMap<i32, …>`**；这里用 `BTreeMap`（遍历顺序稳定，断言可复现）。
```

### `L1650` — `mod node_class > struct PrepRing`

```rust
/// 棋盘坐标 `(x, y)`（与 [`EntityDrawer::spawn_entity`] 同口径）。
```

### `L1652` — `mod node_class > struct PrepRing`

```rust
/// `PosInfo` 的第 3 个 f64 —— **未标定的半径量**（乘 1.5 才是画出来的半径）。
```

### `L1654` — `mod node_class > struct PrepRing`

```rust
/// 驱动张开/闭合的时间量 `V`（`0x4b2e10 call 0x519530` 的返回值）。
```

### `L1656` — `mod node_class > struct PrepRing`

```rust
/// 哈希表里该士兵的起始量；`None` ⇒ `H` 恒 `π/6`（`0x4b34e6 je 0x4b35b4`）。
```

### `L1660–L1674` — struct GateManagers
- Scope: `mod node_class`

```rust
/// 门控用的两份真 manager（任务 46）——原版 `draw` 每帧 `get_module` 取回来的那两个。
///
/// ```text
/// 0x4b3199  call 0x454950   ; GraphwarLifeManager::get_alive(id)   ← 门 1
/// 0x4b319e  mov  r14d, eax  ;        状态字节（1 活 / 0 死 / 2 查不到）
/// 0x4b31ac  call 0x462b50   ; GraphwarTurnManager::is_on_turn(id)  ← 门 2
/// 0x4b31b1  mov  ebx, eax   ;        bool
/// 0x4b32e2  test r14b, r14b ; je 跳过   ⇒ 门 1：**整字节非零**才算过（2 也算过）
/// 0x4b34c3  test bl, bl     ; je 跳过   ⇒ 门 2
/// ```
///
/// **我方接线**：原版在 `draw` 里 `[root+0x1668] → backend+0x238 → get_module`（x86
/// `0x46c2c0` Life / `0x46b740` Turn）；本层没有那条对象图，改由 [`EntityDrawer::gate_attach`]
/// 从 `_scaffold::root_wiring::KernelBus` 的容器里**按类型取回**（仍是同一次 `get_module`），
/// 缓存成本字段。**拿不到 ⇒ `None` ⇒ 回落 `prep`**（`docs/16` §48）。
```

### `L1677` — `mod node_class > struct GateManagers`

```rust
/// `GraphwarLifeManager`（⇔ [`LifeState`]）。
```

### `L1679` — `mod node_class > struct GateManagers`

```rust
/// `GraphwarTurnManager`（⇔ [`TurnManager`]）。
```

### `L1684–L1688` — fn passes(&self, entity_id: i64) -> bool
- Scope: `mod node_class > impl GateManagers`

```rust
/// 两个门同时为真才画（原版 `0x4b32e2` 与 `0x4b34c3` 两处 `je` 跳过）。
///
/// 门 1 用 [`is_drawable_alive_byte`]（**整字节非零**，不是 `& 1`）；
/// 门 2 用 [`TurnManager::is_on_turn`]（`0x462b50`）。id 域：位置表的键是 `u32`，
/// 越界（`i64` 负数 / 超过 `u32`）⇒ 两个门都查不到 ⇒ 不画。
```

### `L1700–L1706` — struct ArcRecord
- Scope: `mod node_class`

```rust
/// 一次 `draw_arc` 的实参 —— **已经转成 f32**（= 引擎真正收到的数），留给验收脚本对拍。
///
/// 槽位顺序照 `CanvasItem::draw_arc(center, radius, start_angle, end_angle, point_count,
/// color, width, antialiased)`；这正是 x86 包装 `0x8abca0` 的形参表：
/// `xmm0,xmm1 = center` / `xmm2 = radius` / `xmm3 = start` / `xmm4 = end` /
/// `esi = point_count` / `rdx = &Color` / `xmm5 = width` / `ecx = antialiased`。
/// **观测**（`docs/140` §2.2）
```

### `L1719–L1721` — `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 4. 类本体（注册 + 虚方法 + 属性 + 方法）
// ---------------------------------------------------------------------------
```

### `L1723–L1726` — struct EntityDrawer
- Scope: `mod node_class`

```rust
/// `EntityDrawer`：给每个实体建 3 个 `Sprite2D` + 1 个 `RichTextLabel` 的 `Control`。
///
/// 子节点顺序**直接取** [`entity_drawer::ENTITY_CHILD_NODES`]（皮肤 / 脸 / 帽子 / 名字），
/// 即原版 `process` 里首次取用它们的顺序 —— 这个顺序同时是叠放顺序（`add_child` 的先后）。
```

### `L1732` — `mod node_class > struct EntityDrawer`

```rust
// 0x4b34d3 从 +0x18 的表取长度。值为首次观察到不在 pending_fire 时的时钟。
```

### `L1734` — `mod node_class > struct EntityDrawer`

```rust
// 0x4bb6b0 / 0x4bb0a0 / 0x4b9e70 / 0x4ba4a0 各查一张表。
```

### `L1742–L1744` — `mod node_class > struct EntityDrawer`

```rust
/// 打包队伍色（低字节 = R）。默认 [`DEFAULT_TEAM_COLOR`]。
///
/// 单独预览未绑定实体颜色时使用。
```

### `L1748` — `mod node_class > struct EntityDrawer`

```rust
/// 0x4be6e0 四个布尔字节。镜像与逐实体的 RGB 分别读取。
```

### `L1752` — `mod node_class > struct EntityDrawer`

```rust
/// **兜底**纯色贴图的边长（像素）。
```

### `L1756–L1761` — `mod node_class > struct EntityDrawer`

```rust
/// 资产根目录（`res://`）。默认 [`DEFAULT_ASSETS_ROOT`]。
///
/// **这是我方接线**：原版没有这个属性——贴图由 `GraphwarRootNode` 构造的那一个
/// `GraphwarTextureLoader` 统一加载（`INode::init`，arm64 `0x39a44c`）。
/// 独立预览把根目录设为空串时模拟机器缺少 `client/assets/`，
/// 验收脚本用这一手**在任何机器上**都能断言退化分支。
```

### `L1765` — `mod node_class > struct EntityDrawer`

```rust
/// 独立节点选择从插入的位置表或 prep 中取坐标。
```

### `L1769` — `mod node_class > struct EntityDrawer`

```rust
/// 独立节点选择是否使用 gate_attach 取回的生命与回合管理器。
```

### `L1773` — `mod node_class > struct EntityDrawer`

```rust
/// 独立绘制检查开关。实机从本地玩家表和电脑玩家表判断箭头归属。
```

### `L1777` — `mod node_class > struct EntityDrawer`

```rust
/// 无后端时的显示输入，不持有节点。
```

### `L1780–L1783` — `mod node_class > struct EntityDrawer`

```rust
/// `GraphwarTextureLoader` 的三张表：名字 → `res://skins|faces|hats/*.svg`。
///
/// 纯逻辑（表的内容、getter 的命中/未命中语义）在 `src/graphwar_texture_loader.rs`，
/// 本文件**不复制**那张 119 条的表，只把 getter 查出来的路径交给引擎去 `load`。
```

### `L1786–L1791` — `mod node_class > struct EntityDrawer`

```rust
/// 贴图缓存：`(种类, 名字)` → `Gd<Texture2D>`（**每个类实例一份**）。
///
/// 原版是 loader 里的三张 `HashMap<String, Gd<Texture2D>>`（全二进制共享一份，挂在
/// `GraphwarRootNode +0x16a0` 的 `Rc<RefCell<…>>` 里）。独立预览的键多带一个
/// 「种类」——因为同一个名字（`no_face` / `bot_0` 这种）在 skins 与 faces 两张表里都有，
/// 光用名字会串表。实机直接使用共享加载器。
```

### `L1794` — `mod node_class > struct EntityDrawer`

```rust
/// 从磁盘加载成功的贴图数（观测点：验收脚本拿它区分"真贴图"与"纯色兜底"）。
```

### `L1796` — `mod node_class > struct EntityDrawer`

```rust
/// 退化成纯色的贴图数（观测点）。
```

### `L1798` — `mod node_class > struct EntityDrawer`

```rust
/// 缺哪些资产（`"skins/yellow"` 这种，去重、保序；`push_warning` 也用它）。
```

### `L1801` — `mod node_class > struct EntityDrawer`

```rust
/// 独立节点显式传入的实体坐标和动画时间。
```

### `L1804` — `mod node_class > struct EntityDrawer`

```rust
/// 无后端的独立检查使用自己的位置管理器，实机通过模块容器取当前对局的实例。
```

### `L1807` — `mod node_class > struct EntityDrawer`

```rust
/// 独立节点的生命与回合管理器。
```

### `L1810` — `mod node_class > struct EntityDrawer`

```rust
/// 最近一次 `_draw` 的门数据源：`"managers"`（真查询）或 `"prep"`（近似/代偿）。
```

### `L1812` — `mod node_class > struct EntityDrawer`

```rust
/// 累计"用真查询判过的 id"次数（观测点：证明门真的走了 manager，不是 `prep`）。
```

### `L1815` — `mod node_class > struct EntityDrawer`

```rust
/// 最近一次 `_draw` **实际画出来的实体 id**，按发出顺序（观测点：排序有没有生效）。
```

### `L1818` — `mod node_class > struct EntityDrawer`

```rust
/// `_draw` 被引擎调用过几次（观测点）。
```

### `L1820` — `mod node_class > struct EntityDrawer`

```rust
/// 累计发出的 `draw_arc` 条数（观测点）。
```

### `L1822` — `mod node_class > struct EntityDrawer`

```rust
/// 累计发出的 `draw_polygon` 个数（观测点）。
```

### `L1824–L1825` — `mod node_class > struct EntityDrawer`

```rust
/// 最近一次 `_draw` 发出的弧实参（**引擎真正收到的 f32 值**，单位 = **棋盘单位**
/// —— 因为原版把投影交给 `draw_set_transform`，见 [`ring_transform`]）。
```

### `L1827` — `mod node_class > struct EntityDrawer`

```rust
/// 最近一次 `_draw` 发出的箭头顶点（同样是**棋盘单位**）。
```

### `L1829–L1830` — `mod node_class > struct EntityDrawer`

```rust
/// 最近一次 `_draw` 用的 `draw_set_transform` 实参：`[pos.x, pos.y, scale.x, scale.y]`
/// （`rotation` 恒 0，所以不记）。**引擎真正收到的那四个 f32**。
```

### `L1833` — `mod node_class > struct EntityDrawer`

```rust
/// `_ready` 被调用过几次（观测点）。
```

### `L1835` — `mod node_class > struct EntityDrawer`

```rust
/// `_process` 被调用过几次（观测点）。
```

### `L1837` — `mod node_class > struct EntityDrawer`

```rust
/// `on_resized` 被调用过几次（观测点）。
```

### `L1840–L1841` — `mod node_class > struct EntityDrawer`

```rust
// ---- 内核事件通道（任务 42，§46）----
/// 真的订上去几条（原版 `ready` 里那 6 条；`0` = 还没调 `kernel_subscribe`）。
```

### `L1843` — `mod node_class > struct EntityDrawer`

```rust
/// `kernel_pump()` 被调过几次。
```

### `L1845` — `mod node_class > struct EntityDrawer`

```rust
/// 累计投递给本类的订阅事件条数。
```

### `L1847` — `mod node_class > struct EntityDrawer`

```rust
/// 累计"脏了 → 回表里拉"的次数。
```

### `L1849` — `mod node_class > struct EntityDrawer`

```rust
/// 累计从位置表拉到的条目数。
```

### `L1851` — `mod node_class > struct EntityDrawer`

```rust
/// 累计因为外观表变了而重贴图的实体数。
```

### `L1853` — `mod node_class > struct EntityDrawer`

```rust
/// 最近投递的事件判别值（最多留 64 条）。
```

### `L1860` — `mod node_class > const _: () =`

```rust
// 原版 Base<Control> 24 B。与 EffectDrawer 一样，调试绑定可多 8 B 初始化跟踪。
```

### `L1886` — `mod node_class > impl IControl for EntityDrawer > fn init(base: Base<Control>) -> Self`

```rust
// 原版箭头与弧各有各的门（见字段文档）；默认发箭头 = 与上一轮行为逐字相同。
```

### `L1889` — `mod node_class > impl IControl for EntityDrawer > fn init(base: Base<Control>) -> Self`

```rust
// 独立预览使用。实机共用根节点加载器（arm64 0x39a44c）。
```

### `L1896–L1897` — `mod node_class > impl IControl for EntityDrawer > fn init(base: Base<Control>) -> Self`

```rust
// 位置表：原版从模块容器取回（`0x4b2b28`），本类自己持一份（见字段文档）。
// 事件队列是原版 `new` 的第二个实参（`Rc<RefCell<GraphwarEventQueue>>`）。
```

### `L1901–L1902` — `mod node_class > impl IControl for EntityDrawer > fn init(base: Base<Control>) -> Self`

```rust
// 门控 manager 一开始**拿不到**：原版由节点层 `get_module` 取回（见字段文档），
// 本层要等 `gate_attach()` 从 KernelBus 的容器里取 ⇒ 默认回落 `prep`。
```

### `L1926–L1935` — fn ready(&mut self)
- Scope: `mod node_class > impl IControl for EntityDrawer`

```rust
/// `_ready`：原版在这里连 `resized` 信号（[`entity_drawer::RESIZED_SIGNAL`] →
/// [`entity_drawer::RESIZED_HANDLER`]）并订 6 个后端事件（[`entity_drawer::READY_EVENTS`]）。
///
/// Linux 0x4b41be 先标记待刷新，随后注册六个独立捕获。
///
/// 这里**没有** `set_process(true)`，两条理由：
///
/// * 原版 `ready` 的证据里没有这一句（`entity_drawer::READY_EVENTS` 之后写的是 `+0x108` 那个 bool）；
/// * **实测不需要**——把这一句删掉重编，`process_call_count` 照样是 2（Godot 4.7 对
///   "实现了 `_process` 虚方法"的扩展类会自动开；D 档：**观测**）。
```

### `L1939–L1940` — `mod node_class > impl IControl for EntityDrawer > fn ready(&mut self)`

```rust
// `Callable::from_object_method(self, "on_resized")` 的 gdext 写法：
// 先拿一个 `Gd<Self>`，再造指向自己方法的 Callable。
```

### `L1947` — `mod node_class > impl IControl for EntityDrawer > fn ready(&mut self)`

```rust
// 连不上不是致命错（`resized` 只影响"窗口变大后重摆"，`process` 每帧也会摆）。
```

### `L1956` — `mod node_class > impl IControl for EntityDrawer > fn ready(&mut self)`

```rust
// 0x95e318..0x95e3e0。每份捕获独立，六个 +32 槽都指向 0x4b4990。
```

### `L1965–L1969` — fn process(&mut self, _delta: f64)
- Scope: `mod node_class > impl IControl for EntityDrawer`

```rust
/// 原版 `0x4b4b60` 对脏帧更新三层，死亡标签在非脏帧也要继续淡出。
///
/// 末尾那句 `queue_redraw()` 是**准备圈**要的：`_draw` 只在引擎认为"这块画布脏了"时才来，
/// 而准备圈的驱动量 `V` 每帧都在变（原版 `draw` 也是每帧重算角度）。
/// 子节点（sprite / 标签）不受影响：它们自己有自己的 `NOTIFICATION_DRAW`。
```

### `L1987–L1988` — fn draw(&mut self)
- Scope: `mod node_class > impl IControl for EntityDrawer`

```rust
/// `0x4b2890` 取当前客户端的管理器，三段弧在前，本地非电脑士兵的箭头在后。
/// 无后端时保留 `prep` 供独立节点检查。
```

### `L2008` — `mod node_class > impl IControl for EntityDrawer > fn draw(&mut self)`

```rust
// 独立控件预览与探针保留显式输入。
```

### `L2042` — `mod node_class > impl IControl for EntityDrawer > fn draw(&mut self)`

```rust
// 0x4b366c / 0x4b36fd / 0x4b378a，三个弧之后才查本地玩家与电脑玩家。
```

### `L2082` — `mod node_class > impl IControl for EntityDrawer > fn draw(&mut self)`

```rust
// 0x4b3083，箭头的半径乘法用 f64，弧的乘法用 f32。
```

### `L2099` — `mod node_class > impl EntityDrawer > fn scene_root(&self) -> Option<Gd<GraphwarRootNode>>`

```rust
// 实机平面来自原版场景，独立绘制探针和动态预览保留手动输入。
```

### `L2105–L2106` — fn layout_live_entities(&mut self, client: &GraphwarGameClient, loader: &GodotTextureLoade...
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// Linux 0x4b4f24 / 0x4b5004。从位置管理器的键集逐个读位置。
/// 清理在布局之后，且不受脏标志、死亡状态、外观和士兵归属影响。
```

### `L2133` — `mod node_class > impl EntityDrawer > fn layout_live_entities(&mut self, client: &GraphwarGameClient, loader: &GodotTextureLo...`

```rust
// 0x4b5409 清标志。0x4b5446 再取位置模块，第一次借用仍存活。
```

### `L2143` — fn remove_sprites_from_hashmap(
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 0x4b548c / 0x4b5498 / 0x4b54a7 → 0x444570。见 macos_retain.tsv。
```

### `L2157` — fn remove_labels_from_hashmap(
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 0x4b54b6 → 0x444380。死亡淡出的标签也保留到位置退出。
```

### `L2171` — fn clear_live_nodes(&mut self)
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 根节点断开客户端时，位置管理器也已脱离场景。
```

### `L2236–L2238` — fn update_sprite(&self, sprite: &mut Gd<Sprite2D>, board: BoardVec2)
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// `EntityDrawer::update_sprite`（x86 `0x4b9530` / arm64 `0x4bf418`，632 B）。
///
/// 从绘制控件取尺寸，按原版顺序写回精灵。复活时必须显式恢复可见性。
```

### `L2264–L2276` — fn update_name_label(&self, label: &mut Gd<RichTextLabel>, board: BoardVec2, alpha: f64)
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// `EntityDrawer::update_name_label`（Linux **`0x4b9810`** / arm64 `0x4bf690`，496 B）
///
/// 把名字标签摆到士兵头上（越界就翻到下方）并给不透明度。
///
/// 指令锚（x86-64 Linux，算术部分见 [`entity_drawer::name_label_layout`] 的长注释）：
///  * `0x4b9834 mov rsi,rdi` + `0x4b983c call 0x4b1800` ⇒ `Gd::upcast`（拿 `Control::get_size`）
///  * `0x4b985d call *[0x9bb000] -> 0x8925f0` ⇒ `Control::get_size`（= 本控件的 `size`）
///  * `0x4b987d divss xmm0,[0x1b9fc8]` ⇒ `k = size.x / 50.0f32`（`0x1b9fc8` = `50.0f32`）
///  * `0x4b988d call 0x4be6e0` + `0x4b9892 test eax,0x10000` / `0x4b989a cmp eax,0x1000000`
///    ⇒ 本地阵营和行动状态决定镜像（[`entity_drawer::team_mirror_sign`] 判据）
///  * `0x4b990a call *[0x9bc080] -> 0x891640` ⇒ 标签的 `Control::get_minimum_size`
///  * `0x4b98b0 xorps xmm0,[0x19e880]`（符号位掩膜）⇒ 镜像时 x 取反
///  * 0x4b99fe / 0x4b9a23 / 0x4b9a41 依次写 modulate、position、visible。
```

### `L2296–L2307` — fn draw_offset_triangle(
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// `EntityDrawer::draw_offset_triangle`（Linux **`0x4b9a70`** / arm64 `0x4bf880`，816 B）
///
/// 一次 `draw_polygon` 调用的全部实参：3 个顶点（[`entity_drawer::arrow_head`]）+ **同一个颜色 3 份**。
///
/// 指令锚（x86-64 Linux，几何见 [`entity_drawer::offset_triangle`] 的注释）：
///  * `0x4b9a7d mov r14,rsi` ⇒ 第 2 个整数参 = `&Color`（16 B）
///  * `0x4b9ab2 movaps xmm0,xmm3` + `0x4b9ab5 call *[0x9bbed0]` ⇒ 对**角度**调 sincos
///  * `0x4b9ab8 movsd xmm0,[0x19fb68]` + `0x4b9ac0 addsd xmm0,[rsp+0x68]` ⇒ `θ + 0.20943951023931953`（+12°）
///  * `0x4b9b5c addsd`（槽 `0x19f6d0` = `0.5`）⇒ 外沿 `r + 0.5`
///  * `0x4b9c19/0x4b9c3c/0x4b9c5c movupd xmm0,[r14]` ⇒ 三次 push 同一个颜色
///  * `0x4b9d2f lea rdx,[0x1c2bad]`（'draw_polygon'）+ `0x4b9d41 mov ecx,0xc` ⇒ `Object::call("draw_polygon", …)`
///
```

### `L2326–L2329` — fn relayout(&mut self)
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 手动跑一遍「把每个实体的 4 个子节点摆到该在的地方」。
///
/// 每帧 `process` 已经会跑一次；这个方法是给两种场景用的：
/// 节点还没进树（`process` 不会来）、以及验收脚本要在"刚 spawn 完"的同一帧里断言。
```

### `L2338` — `mod node_class > impl EntityDrawer > fn layout_entities(&mut self, dirty: bool)`

```rust
// 独立检查可经 pos_info 注入位置。实机由 layout_live_entities 读取位置表。
```

### `L2365` — `mod node_class > impl EntityDrawer > fn layout_entity(`

```rust
// 0x4b503b..0x4b52c3。死亡只隐藏已有图层，缓存到实体离开位置表才释放。
```

### `L2395–L2396` — fn rings_for_frame(&mut self) -> Vec<(i64, PrepRing)>
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 独立检查入口。位置表有实体时按 id 顺序走表，未绑定时用 prep。
/// 实机通过 live_rings 读当前客户端的管理器并按位置表散列序迭代。
```

### `L2401` — `mod node_class > impl EntityDrawer > fn rings_for_frame(&mut self) -> Vec<(i64, PrepRing)>`

```rust
// 门的数据源：开关关掉 / 没 attach ⇒ `None`（= 上一轮那条 `prep` 近似）。
```

### `L2405` — `mod node_class > impl EntityDrawer > fn rings_for_frame(&mut self) -> Vec<(i64, PrepRing)>`

```rust
// 真查询那一支的 `V` = `get_fractional_tick`（原版 0x4b2e10）。
```

### `L2415` — `mod node_class > impl EntityDrawer > fn rings_for_frame(&mut self) -> Vec<(i64, PrepRing)>`

```rust
// 近似：`prep` 成员（上一轮的门），`v` 也取 `prep` 的。
```

### `L2427` — `mod node_class > impl EntityDrawer > fn rings_for_frame(&mut self) -> Vec<(i64, PrepRing)>`

```rust
// x/y/radius **来自位置表**（原版三条 movsd）。
```

### `L2431` — `mod node_class > impl EntityDrawer > fn rings_for_frame(&mut self) -> Vec<(i64, PrepRing)>`

```rust
// `map[i]` 仍只由 `prep` 给（独立节点输入）。
```

### `L2439–L2449` — `mod node_class > impl EntityDrawer > fn rings_for_frame(&mut self) -> Vec<(i64, PrepRing)>`

```rust
// 代偿路径（`prep` 自己那套坐标）：`prep` 是 `BTreeMap` ⇒ 天然 id 升序。
//
// **任务 124**：门 2 从此处也生效 —— 原版 `draw` 的两道门
// （`0x4b32e2 test r14b,r14b` 门 1 / `0x4b34c3 test bl,bl` 门 2）判的是
// **实体 id**，与"x/y/radius/V 从哪张表取"无关；原版只有一张表，我方有两条路径，
// 判据必须两条都挂上，否则"换成原版判据"只换了一半（`docs/06-verification.md` (6-169)）。
//
// * 没 attach / 开关关掉 ⇒ `gate_source = "prep"`，**与改前逐字相同**（回退口保留）；
// * attach 且开关打开 ⇒ 按 `get_alive`(`0x454950`) ∧ `is_on_turn`(`0x462b50`) 过滤，
//   数据源记作 `"managers/prep"`（区别于位置表那一支的 `"managers"`：
//   两者的坐标/V 来源不同，验收脚本要能分开断言）。
```

### `L2466–L2469` — fn kernel_clock(&self) -> f64
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 这一帧的时钟 `V`：原版 `draw` 里 `0x4b2e10 call 0x519530`
/// （`GraphwarTickHandler::get_fractional_tick`）的读数，本层经 KernelBus 取。
///
/// 没有通道时返回 `0.0`（与 `KernelBus::fractional_tick` 的 `None` 分支同值）。
```

### `L2477–L2479` — fn on_resized(&mut self)
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// `resized` 信号的接收方法（原版 [`entity_drawer::RESIZED_HANDLER`] 就叫这个名字）。
///
/// 它是 `#[func]` 所以能被 `Callable::from_object_method` 找到，也就意味着**GDScript 也能直接调**。
```

### `L2489–L2491` — `mod node_class > impl EntityDrawer`

```rust
// -----------------------------------------------------------------------
// 贴图（`GraphwarTextureLoader` 三张表的入口，§51）
// -----------------------------------------------------------------------
```

### `L2493–L2495` — fn apply_look(&mut self, id: i64, look: EntityLook) -> bool
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 真正换装的那一半：写 `look` + 三张 `Sprite2D.texture` + 重摆。
///
/// [`Self::set_entity_look`] 与 [`Self::kernel_pump`] 共用这一份预览逻辑。
```

### `L2506–L2514` — `mod node_class > impl EntityDrawer`

```rust
// -----------------------------------------------------------------------
// 四个取子节点的函数（原版 `get_entity_*`，T102 落码）
// -----------------------------------------------------------------------
//
// 原版 `process` 每帧对每个实体调这 4 个（`docs/16` §21.5 的调用序：
// skin → face → hat → label，三次 `?` 早退）。返回值 = 子节点句柄，
// **取不到就不画**（原版是 `Option`，`?` 掉整具实体）。
//
// 三张精灵表各自按实体 id 懒建。共用取贴图和创建 Sprite2D 的代码。
```

### `L2516–L2531` — fn get_entity_skin_sprite(
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 原版 `EntityDrawer::get_entity_skin_sprite` —— **x86 `0x4bb6b0` / arm64 `0x4c1068`**（1236 B）。
///
/// 体（**观测**；本轮逐条读 `0x4bb6b0`，`addr_probe.py dis 0x4bb6b0`）：
///
/// ```text
/// cmp qword ptr [rsi+0x60],0        ; ① skin 名字表空？空 ⇒ 直接返回 None（je 返回路径）
/// call 0x47dec0                     ; ② 用 u32 实体 id 走 hashbrown 的 hash
/// call 0x46a8e0                     ; ③ get_module::<GraphwarGraphicsManager>（docs/16 §46.3）
/// call 0x47dec0 / 0x47daa0          ; ④ 再两次 hash（名字表 / loader 表各一把）
/// call 0x3ed540                     ; ⑤ Sprite2D 的 default_instance（引用串 'Sprite2D'）
/// call *[0x9bc0b8]                  ; ⑥ CanvasItem::set_texture_filter(4)
/// call *[0x9bc0c0]                  ; ⑦ Sprite2D::set_flip_v(true)
/// call *[0x9bb260]                  ; ⑧ Node::add_child
/// ```
///
/// 返回 `Option<Gd<Sprite2D>>`（表未命中 ⇒ `None`；名字表未命中同样 `None`）。
```

### `L2540–L2545` — fn get_entity_face_sprite(
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 原版 `EntityDrawer::get_entity_face_sprite` —— **x86 `0x4bb0a0` / arm64 `0x4c0b94`**（1236 B）。
///
/// 与 skin 那个**逐指令同形**，只有一处结构性差异（**逐位**）：
/// `cmp qword ptr [rsi+0x90],0` / `lea rdi,[r15+0x98]`（= 脸的**名字**表 `+0x78` + `RcBox` 的 `+0x18`）。
/// 两条 FDE 尺寸也**逐字节相同**（都是 `0x60d`，`addr_probe.py fde 0x4bb0a0` / `0x4bb6b0`）
/// ——这是"两个函数是同一段源码的两份实例"的独立旁证。
```

### `L2554–L2559` — fn get_entity_hat_sprite(
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 原版 `EntityDrawer::get_entity_hat_sprite` —— **x86 `0x4b9e70` / arm64 `0x4bfbb0`**（1236 B）。
///
/// 表偏移 `cmp qword ptr [rsi+0xc0],0` / `lea rdi,[r15+0xc8]`（帽子名字表 `+0xa8` + `0x18`）。
/// ⚠️ 它的 x86 FDE 比 face/skin 多 **0x1f B**（`0x62c` vs `0x60d`，`addr_probe.py fde`）：
/// arm64 三份 `st_size` 是**完全相同**的 1236 ⇒ 多出来的是 x86 侧一处展开差异（**未解**，
/// 缺的证据：逐指令 diff 到具体那 31 字节）。**这一条不影响返回值语义**（表/节点/调用序三者一致）。
```

### `L2568–L2571` — fn get_entity_name_label(&mut self, id: i64) -> Option<Gd<RichTextLabel>>
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 原版 `EntityDrawer::get_entity_name_label` —— **x86 `0x4ba4a0` / arm64 `0x4c0084`**（2832 B）。
///
/// 0x4ba581 检查脏标志。只有标签在脏帧要释放旧节点后重建。
/// 0x4baa29 的场景路径为 res://name_label.tscn，文本由原版 append_text 写入。
```

### `L2609` — `mod node_class > impl EntityDrawer > fn get_entity_name_label(&mut self, id: i64) -> Option<Gd<RichTextLabel>>`

```rust
// 0x4bac57、0x4bac74、0x4bac91。实测恰好三个 pop。
```

### `L2614` — `mod node_class > impl EntityDrawer > fn get_entity_name_label(&mut self, id: i64) -> Option<Gd<RichTextLabel>>`

```rust
// 独立节点接口的脚本可以在没有客户端模块时显式指定名字。
```

### `L2634` — `mod node_class > impl EntityDrawer > fn entity_sprite(`

```rust
// 0x4bb7a7..0x4bba59。两次查询都须命中，使用实体本身的 id。
```

### `L2674–L2687` — fn texture_for(&mut self, kind: EntityChildNode, name: &str) -> Option<Gd<Texture2D>>
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 取某一层、某个名字的贴图（懒加载 + 缓存 + 兜底）。
///
/// 三步，顺序就是原版 `get_entity_skin_sprite`（x86 `0x4bb6b0`）那三步：
///
/// ```text
/// ① 名字 → loader 的表 → res://skins|faces|hats/<名>.svg   （原版：HashMap<String, Gd<Texture2D>>
///                                                            的 getter，表 +0x150/+0x180/+0x1b0）
/// ② 路径 → 磁盘上的真贴图（本切片：res://assets/<dir>/<名>.ctex）→ Sprite2D.set_texture
/// ③ 拿不到 ⇒ **纯色兜底**（原版没有这一条：`get_*_texture` 未命中直接返回 None，
///    调用方 `?` 掉；我们的客户端必须能在没有 assets 的机器上跑）
/// ```
///
/// 返回 `Gd<Texture2D>` 的**克隆**：`Gd` 是引用计数智能指针（`ImageTexture` 是 `RefCounted`），
/// 缓存里留一份、给 sprite 挂一份，两份都有效。
```

### `L2695` — `mod node_class > impl EntityDrawer > fn texture_for(&mut self, kind: EntityChildNode, name: &str) -> Option<Gd<Texture2D>>`

```rust
// ① 原版 loader 的三张表（纯逻辑那侧）按名字查路径。
```

### `L2702` — `mod node_class > impl EntityDrawer > fn texture_for(&mut self, kind: EntityChildNode, name: &str) -> Option<Gd<Texture2D>>`

```rust
// ② 名字在表里 ⇒ 去资产目录要真贴图。
```

### `L2710` — `mod node_class > impl EntityDrawer > fn texture_for(&mut self, kind: EntityChildNode, name: &str) -> Option<Gd<Texture2D>>`

```rust
// 名字合法、资产不在（或资产根为空）⇒ 缺的就是这一份。
```

### `L2714` — `mod node_class > impl EntityDrawer > fn texture_for(&mut self, kind: EntityChildNode, name: &str) -> Option<Gd<Texture2D>>`

```rust
// 名字不在原版表里：**不是**资产问题，是我们（或调用方）给了个不存在的名字。
```

### `L2718` — `mod node_class > impl EntityDrawer > fn texture_for(&mut self, kind: EntityChildNode, name: &str) -> Option<Gd<Texture2D>>`

```rust
// ③ 兜底：程序生成的纯色（边长 `texture_size`，颜色按层）。
```

### `L2732–L2734` — fn note_missing(&mut self, res_path: &str)
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 记一条"缺这份资产"，并在**第一次**遇到时打一条警告（不刷屏）。
///
/// `res_path` 是原版表里的 `res://skins/yellow.svg`；日志里写成 `skins/yellow` 更好读。
```

### `L2755` — fn note_missing_unknown(&mut self, kind: TextureKind, name: &str)
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 名字不在 `GraphwarTextureLoader` 的表里时记一条（这类"缺"不是资产问题）。
```

### `L2770–L2796` — `mod node_class > impl EntityDrawer`

```rust
// -----------------------------------------------------------------------
// 内核事件通道（任务 42，`docs/16-client.md` §46）—— **本文件唯一的一处新增接线**
// -----------------------------------------------------------------------
//
// 原版这条链（逐环节地址见 §46）：
//
// ```text
// ready  (x86 0x4b4130 / arm64 0x4bab44)
//   └─ 6 × GraphwarBackend::subscribe_to_event   x86 0x514b40 / arm64 0x406e80
//        pos_info_event / life_info_event / entity_removed_event /
//        skin|face|hat_graphics_info_event     (entity_drawer::READY_EVENTS)
//        ⇒ 六份独立捕获共用一段闭包代码   x86 0x4b4990 / arm64 0x4bb378
//          闭包体只有一句： self[+0x108] = 1   （x86 0x4b4a13 `mov byte [rax+0x108],1`）
// process (x86 0x4b4b60) / draw (x86 0x4b2890)
//   └─ **拉**：PlanePosManager::get_all_positions/get_position（x86 0x3c66a0 / 0x3c62b0）
//             get_entity_*_sprite → GraphicsManager 的三张表（x86 0x46a8e0 + 内联查表）
//   └─ process 末尾 self[+0x108] = 0         （x86 0x4b5409）
// ```
//
// ⇒ **事件不带数据**，它只是"脏"信号；数据是每帧从 manager 的表里拉的。
// 这就是把"按回合状态代填 prep / 按 id 判靶子代填外观"换成真链路的那一步：
// `prep` 与 `EntityLook` 现在由**位置表/外观表**填，不再由调用方猜。
//
// ⚠️ 我方差异（**scaffold**）：原版拿 manager 的路径是
// `节点 → GraphwarRootNode +0x1668 → GraphwarBackend +0x220 → 容器 → get_module`；
// 本层没有那条对象图 ⇒ 走 `_scaffold::root_wiring` 的 thread-local 通道
// （`install_kernel_bus` / `kernel_bus`），两步 `get_module` 仍是原版语义。
```

### `L2798–L2801` — fn is_kernel_event(tag: u16) -> bool
- Scope: `mod node_class > impl EntityDrawer`

```rust
/// 这个类订阅的那 6 条事件（= [`entity_drawer::READY_EVENTS`] 的判别值）。
///
/// `READY_EVENTS` 是**名字**（`.rodata` 原文），这里把它换成 `0x3d38f0` 解出的判别值；
/// 单测 `kernel_events_are_the_six_ready_names` 钉住两边同源。
```

### `L2813–L2819` — mod tests
- Scope: `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 5. 单测（**不碰引擎**：只测「这个类用的是哪份常量/哪份算式」）
// ---------------------------------------------------------------------------
//
// 真正的验收在 `client/tools/entity_drawer_check.gd`（headless，真引擎）。
// 这里只钉住"类里没有第二份算术"这件事——它把 GDScript 侧手算的期望值也提前钉在 Rust 里，
// 两边对不上时至少有一边会红。
```

### `L2825–L2828` — fn default_look_is_the_player_config_triple()
- Scope: `mod node_class > mod tests`

```rust
/// 默认外观 = `GraphwarPlayerConfig::new` 那三条字面量（arm64 `0x39152c..0x3915a4`）。
///
/// 真机节点树 dump 里皮肤正好是 `res://skins/yellow.svg`（`docs/16-client.md` §2.1.10）。
/// 这条测试钉住"我们没换成别的默认值"。
```

### `L2835` — `mod node_class > mod tests > fn default_look_is_the_player_config_triple()`

```rust
// 三个名字**必须**在 `GraphwarTextureLoader` 的三张表里（否则一上手就退化）
```

### `L2841` — fn asset_candidates_only_swap_the_extension()
- Scope: `mod node_class > mod tests`

```rust
/// 资产路径换算：`res://skins/yellow.svg` → `res://assets/skins/yellow.ctex`（+ 三个备选）。
```

### `L2850` — `mod node_class > mod tests > fn asset_candidates_only_swap_the_extension()`

```rust
// 目录与名字一个字不改（原版表的 119 条是证据，换算层不许"顺手修"）
```

### `L2854` — `mod node_class > mod tests > fn asset_candidates_only_swap_the_extension()`

```rust
// 资产根可换（验收脚本用空串模拟"没有 assets 的机器"）
```

### `L2861–L2863` — fn every_table_name_maps_to_candidates()
- Scope: `mod node_class > mod tests`

```rust
/// 三张表里的 **68** 个名字（23 皮肤 + 17 脸 + 28 帽子）都能换算出一组候选路径。
///
/// 名字表在 `src/graphwar_texture_loader.rs`（原版 `.rodata` 逐条抠的），本文件不复制。
```

### `L2883` — fn texture_kind_matches_the_three_loader_tables()
- Scope: `mod node_class > mod tests`

```rust
/// 三张 sprite 各对应 loader 的一张表；名字标签没有表。
```

### `L2890` — `mod node_class > mod tests > fn texture_kind_matches_the_three_loader_tables()`

```rust
// 缓存键要带种类：`bot_0` 在 skins 与 faces 两张表里都有，光用名字会串表。
```

### `L2898` — fn child_node_order_is_three_sprites_then_label()
- Scope: `mod node_class > mod tests`

```rust
/// 子节点顺序：前三个是 sprite，最后一个是名字标签（原版 `ENTITY_CHILD_NODES`）。
```

### `L2916` — fn layer_colors_are_distinct_and_cover_all_sprites()
- Scope: `mod node_class > mod tests`

```rust
/// 三层贴图的颜色**互不相同**（不然验收脚本里"三个 sprite 贴图不同"就没意义）。
```

### `L2923` — `mod node_class > mod tests > fn layer_colors_are_distinct_and_cover_all_sprites()`

```rust
// `color` 是 f32 元组，转成整数键比较。
```

### `L2934–L2942` — fn sprite_transform_matches_the_hand_computed_expectation()
- Scope: `mod node_class > mod tests`

```rust
/// `relayout` 用的算式与 GDScript 侧手算的期望值一致：**这是那个节点验收脚本的 Rust 版**。
///
/// 控件 `500×300`、队伍色 `0x000000ff`（不翻面）、贴图宽 `8`、棋盘 `(5, 5)`：
/// `k = 500/50 = 10`、`unit = 128/8 = 16`
/// ⇒ `position = (250 + 1·10·5, 150 − 10·5) = (300, 100)`
/// ⇒ `scale = ((1·10/60)·16, (10/−60)·16) = (160/60, −160/60) = (2.6667, −2.6667)`、`flip_h = true`。
/// ⚠️ **2026-11-26 更正**：旧期望是 `(16/60, −160/60)` —— x 分量漏了 `k`（复原错误，
/// 见 `src/entity_drawer.rs::sprite_transform` 的"2026-11-26 更正"段与 `docs/06-verification.md` (6-58)）。
/// 本条在 `--features gdext-bindings` 下才编译，所以默认 `cargo test` 抓不到它。
```

### `L2956` — `mod node_class > mod tests > fn sprite_transform_matches_the_hand_computed_expectation()`

```rust
// 同一张贴图等比：两分量绝对值相等（旧公式下二者差 10 倍）
```

### `L2961` — fn default_team_color_does_not_mirror()
- Scope: `mod node_class > mod tests`

```rust
/// 默认队伍色不许翻面（验收脚本靠这一点手算位置）。
```

### `L2969` — `mod node_class > mod tests > fn default_team_color_does_not_mirror()`

```rust
// 绿色队伍（`g` 置位且 `r` 不置位）⇒ 翻面。判据见 `entity_drawer::team_mirror`。
```

### `L2974` — fn death_alpha_three_reference_points()
- Scope: `mod node_class > mod tests`

```rust
/// 死亡淡出：验收脚本要断言的三档（`0 → 1.0`、`30 → 0.5`、`>=60 → 0.0`）。
```

### `L2983` — fn name_label_layout_stays_inside_the_control()
- Scope: `mod node_class > mod tests`

```rust
/// 名字标签布局：直接用原版算式跑一遍，确认不会 panic 且位置在控件内。
```

### `L2987` — inline: `BoardVec2::new(120.0, 20.0),`

```rust
// 标签尺寸
```

### `L2988` — inline: `BoardVec2::new(100.0, 18.0),`

```rust
// 最小尺寸
```

### `L2998–L3001` — fn ring_projection_reuses_the_sprite_projection()
- Scope: `mod node_class > mod tests`

```rust
/// 准备圈的投影就是 sprite 那条投影（本文件**没有第二份**棋盘→像素算式）。
///
/// 控件 `500×300`、不翻面、棋盘 `(5, 5)` ⇒ `k = 10` ⇒ `(250 + 50, 150 − 50) = (300, 100)`，
/// 与 [`sprite_transform_matches_the_hand_computed_expectation`] 那两个数**必须一样**。
```

### `L3011–L3015` — fn ring_issues_three_arcs_then_three_arrows_with_the_immediate_values()
- Scope: `mod node_class > mod tests`

```rust
/// 一具准备态士兵发 **6** 条图元：先 3 段弧（`Arc`）、再 3 个箭头（`Polygon`），
/// 且弧的实参就是 `docs/140` §2 的那几条立即数（10 折点 / 0.3 宽 / 关 AA / `∓H`）。
///
/// 这条测试钉的是"脚手架**没有**偷偷改算术"：它把
/// [`entity_drawer::entity_primitives`] 原样跑一遍，逐条对形参。
```

### `L3028` — inline: `let h = entity_drawer::HALF_ANGLE_MIN_RAD;`

```rust
// base 查不到 ⇒ 恒 π/6
```

### `L3038` — `mod node_class > mod tests > fn ring_issues_three_arcs_then_three_arrows_with_the_immediate_values()`

```rust
// 尖端在 `r` 上、底边两点在 `r + 0.5` 上
```

### `L3057` — inline: `assert_eq!(*point_count, entity_drawer::ARC_POINT_COUNT);`

```rust
// 10
```

### `L3058` — inline: `assert_eq!(*width, entity_drawer::ARC_WIDTH as f64);`

```rust
// 0.3f32 加宽
```

### `L3059` — inline: `assert!(!*antialiased);`

```rust
// 关 AA
```

### `L3060` — inline: `assert_eq!(*r, radius);`

```rust
// f32(pos_radius) × 1.5f32
```

### `L3062` — inline: `assert_eq!(*start_angle, a - h);`

```rust
// subsd @0x4b3620
```

### `L3063` — inline: `assert_eq!(*end_angle, a + h);`

```rust
// addsd @0x4b362c
```

### `L3069` — fn closed_ring_caps_at_the_documented_half_angle()
- Scope: `mod node_class > mod tests`

```rust
/// 闭合态封顶：`V` 再大，`H` 也只到 `1.0733774899765125`（≈61.5°，单段 123°）。
```

### `L3076` — `mod node_class > mod tests > fn closed_ring_caps_at_the_documented_half_angle()`

```rust
// 张开：`V == base` ⇒ H 就是 π/6（单段 60°）
```

### `L3083–L3086` — fn kernel_events_are_the_six_ready_names()
- Scope: `mod node_class > mod tests`

```rust
/// 通道订阅的那 6 条事件 = `ready` 里那 6 个名字（`0x1c2a95..`），判别值逐条对上。
///
/// 这条把**名字**（`.rodata` 原文，`entity_drawer::READY_EVENTS`）与**判别值**
/// （`0x3d38f0` 解出来的 `src/events.rs`）钉在一起——两边任何一边改了这里就红。
```

### `L3101` — `mod node_class > mod tests > fn kernel_events_are_the_six_ready_names()`

```rust
// 反例：`TurnInfo`(43) 不在那 6 条里（原版 `ready` 里也没有它）
```

### `L3105–L3110` — `mod node_class > mod tests`

```rust
// -----------------------------------------------------------------------
// T102：四个 `get_entity_*` 落码时钉住的**反汇编事实**
// -----------------------------------------------------------------------
//
// 期望值**全部来自 `addr_probe.py dis` 的指令**（`docs/06-verification.md` (6-148.4) 附了逐条指令），
// 不是来自我方实现的输出（`AGENTS.md` §0.5）。
```

### `L3112–L3115` — fn getter_name_map_offsets_step_by_hashmap_size()
- Scope: `mod node_class > mod tests`

```rust
/// 三个 sprite getter 的表偏移：**步长恰 0x30**、`cmp` 立即数恰 = 块起点 + 0x18。
///
/// 这两条一起才说明"三个函数是同一段源码的三份实例、只差读哪张表"：
/// 若某个函数读的是**另一类**字段（例如 8 B 的 `Gd` 槽），步长就不会是 0x30。
```

### `L3119` — `mod node_class > mod tests > fn getter_name_map_offsets_step_by_hashmap_size()`

```rust
// 层序与原版调用序一致（skin → face → hat，`docs/16` §21.5）
```

### `L3128` — `mod node_class > mod tests > fn getter_name_map_offsets_step_by_hashmap_size()`

```rust
// `HashMap<u32, String>` = 48 B ⇒ 三张表相邻
```

### `L3131` — `mod node_class > mod tests > fn getter_name_map_offsets_step_by_hashmap_size()`

```rust
// 指令里的 `cmp qword ptr [rsi+imm],0`：imm 恒 = 块起点 + 0x18
```

### `L3135` — `mod node_class > mod tests > fn getter_name_map_offsets_step_by_hashmap_size()`

```rust
// 实测值（逐位，`addr_probe.py dis 0x4bb6b0 / 0x4bb0a0 / 0x4b9e70`）
```

### `L3141–L3143` — fn name_label_map_is_the_fourth_hashmap()
- Scope: `mod node_class > mod tests`

```rust
/// 第 4 张表（名字标签）的块起点 = 帽子那张 + 0x30；`cmp` 立即数 = 起点 + 0x18。
///
/// 逐位：`addr_probe.py dis 0x4ba4a0` 里出现 `[rsi+0xd8]` 与 `[rsi+0xf0]` 两个立即数。
```

### `L3157–L3160` — fn getter_creation_path_is_three_engine_calls()
- Scope: `mod node_class > mod tests`

```rust
/// 建节点的三个引擎调用 + 实参常量：`set_texture_filter(4)` → `set_flip_v(true)` → `add_child`。
///
/// 槽→thunk→(类名,方法名) 三对字面量是**逐位**（`docs/06-verification.md` (6-148.2) 的 C2 自校验）；
/// 实参 `4` / `true` 是 arm64 `0x4bfe10` / `0x4bfe30` 的立即数（**观测**）。
```

### `L3166` — `mod node_class > mod tests > fn getter_creation_path_is_three_engine_calls()`

```rust
// 槽号是 `.got` 里的偏移（逐位）
```

### `L3168` — `mod node_class > mod tests > fn getter_creation_path_is_three_engine_calls()`

```rust
// 实参常量的真值（同一份 `.rodata`/立即数）
```

### `L3173–L3175` — fn sprite_index_mirrors_child_node_order()
- Scope: `mod node_class > mod tests`

```rust
/// 层 → 下标映射与 `ENTITY_CHILD_NODES` 的声明序一致；名字标签不是 sprite。
///
/// 每个 getter 的下标和原版四张表的顺序一致。
```

### `L3188` — `mod node_class > mod tests > fn sprite_index_mirrors_child_node_order()`

```rust
// `texture_method` 与 `sprite_index` 必须同进同退（三层都有贴图方法、标签都没有）
```
