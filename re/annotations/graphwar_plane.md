# Reverse-Engineering Annotations: `src/graphwar_plane.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_plane.rs`)
- **Current location**: `src/graphwar_plane.rs`
- **Migrated comment lines**: 635 full-line comments (297 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L66`

```rust
//! `graphwar_plane.rs` —— 原版棋盘平面 `GraphwarPlane`（**12 个 GDExtension 类里的第 4 个**）的复原。
//!
//! **地址口径**：全文一律 **ELF 虚地址**（`objdump` 口径）；Ghidra/REA 地址 = 本值 + `0x100000`
//! （只加一次）。arm64 地址只用于**定名**（2.0.60 的 Android 构建没 strip），绝不当 x86 用。
//!
//! # 1. 名字从哪来，地址怎么钉的
//!
//! * **名字**：`.rea-work/apk/arm64/.../libgraphwarrust.so` 的 `.symtab`（2.0.60）。
//!   `graphwarrust::graphwar_plane::GraphwarPlane` 下**有源级名字**的 `FUNC` 一共 8 个方法
//!   + 2 个 `ready::{{closure}}` + gdext 入口（`__register_methods` / `__register_constants` /
//!   4 个 `_::__init::__inner_init`）。类名本身来自 `docs/02` §16.2 那三份 12 元清单。
//! * **地址**：Linux x86-64 `2026-08-28/libgraphwarrust.so`（sha256 `9a538115…`，
//!   与上游根目录那份**同一文件**）。
//! * **判据**：**不是**函数大小（`docs/02` §19 已证否）。用的是下面三类指纹，
//!   每一条都能用 `tools/name_bridge.py` 的同一套数据重跑：
//!
//! | # | 指纹 | 谁靠它定死 |
//! |---|---|---|
//! | 1 | **`panic::Location` 键集**：`src/graphwar_plane.rs:(line,col)` 在两侧各有 **19** 个键，**一个不多一个不少**，且按函数分组后完全同构 | `draw` / `ready` / `process` / `obstacle_partial_update_event` / 4 个 gdext 入口 |
//! | 2 | **被调者多重集**：两侧逐个相等 | `ready` 的 3×`subscribe_to_event`；`process` 的 2×`ObstacleDrawer::update` + 1×`get_team_overview` |
//! | 3 | **调用者集合 + 首尾相接**：同一批调用者、相邻函数严丝合缝 | `on_resized` / `clear_state` / `update_entities`（见 [`PLANE_TAIL_CHAIN`]） |
//!
//! ⚠️ 本轮**不采信** `tools/class_probe.py` **v1** 的地址：它把**已经是虚地址**的引用点
//! 又过了一遍 `off2va()`，于是整体偏 `+0x1000`（同一行号 `:274:129` 它给 `0x4b7a70`，
//! 按重定位 + capstone 重扫给 `0x4b5df0`；`:218:129` 它给 `0x4b8bd0`，重扫给 `0x4b7a70`）。
//! **2026-11-07 更正**：真因**不是** pkl 过期（`analysis/xrefs.pkl` 与本版 `.so` 逐条一致，
//! 5301/5301），而是上面那个 `off2va` 平移；`tools/class_probe.py` 已修为 v2，
//! 且新增 `tools/loc_xrefs.py`（只读 `.so`）。详见 `docs/16-client.md` §24.1。
//! 所以本文地址**全部**由本轮重扫得出；`fixtures/name_to_addr.tsv` 里那几行 `唯一锚`
//! 与本轮结论一致，可交叉核对。
//!
//! # 2. 它在游戏里是什么
//!
//! `Control` 子类，棋盘本体：**画棋盘框**、**每帧驱动障碍绘制器**、**给障碍/士兵做脏矩形**、
//! 持有绘制函数曲线的普通 Rust 字段，子节点为 AxisDrawer、EntityDrawer 和 EffectDrawer。
//!
//! 一次 `draw`（`0x4b5df0`）只调 **2 个** `CanvasItem` 图元（穷举见 `docs/16-client.md` §23）：
//!
//! | 图元 | GOT 槽 | 调用点 | 实参 | 档位 |
//! |---|---|---|---|---|
//! | `CanvasItem::draw_set_transform` | `0x9bc018` | `0x4b607d` | 平移 / 旋转 0 / 缩放都取自控件尺寸（与 `AxisDrawer::draw` 同构） | **观测** |
//! | `CanvasItem::draw_rect` | `0x9bc028` | `0x4b61ab` | `Rect2(-25,-15,50,30)`、`Color(0,0,0,1)`、`filled=false`、`width=0.2`、`aa=false` | **逐位** |
//!
//! `draw` 内未直接调用 `draw_line`，曲线由下述绘制器维护。
//!
//! # 2.1 那弹道在哪？（有界穷举的结果，详见 `docs/16-client.md` §23）
//!
//! 全二进制只有 **7 个函数**调用过任何 `CanvasItem` 绘图原语（逐 GOT 槽穷举，含
//! `mov slot,%reg` + `call *%reg` 的寄存器间接形态）：`EntityDrawer::draw`、
//! `GraphwarLongPressAnimation::draw`、`AxisDrawer::draw`、`EffectDrawer::draw`、
//! `PlayerShowcase::draw`、本类的 `draw`、以及 `FunctionDrawer::draw`（`0x4993c0`）。
//! 其中 `draw_line` 共 **10** 个调用点：`AxisDrawer::draw` **8** 个（网格线）、
//! `EffectDrawer::draw` **2** 个（爆炸十字）——**没有一个是曲线**。
//!
//! 曲线（含开火弹道）是 **`Line2D` 子节点**：`Line2D::add_point` 全二进制只有 **1** 个
//! 调用点（`0x498fab`），就在 **`function_drawer::FunctionDrawer::update_function`**
//! （`0x498c70`）里；`Line2D::set_width` 2 个（`0x499050`）、`set_default_color` 2 个
//! （`0x498c70` / `0x4992b0`）。这三个函数**都由 `GraphwarPlane::draw` 调用** ⇒
//! 线由子节点显示，`0x4b6bd8` 再调用 `FunctionDrawer::draw` 绘制彗星头。
//!
//! # 3. 坐标与事件
//!
//! 本模块按 `0x4be3e0` 的 `src/graphwar_plane.rs:174:18` 定位刷新矩形。`plane.rs`
//! 再导出 [`to_pixel`]，障碍掩膜和单点测试属于 `graphwar_obstacle_manager`。
//! `tools/plane_oracle.py` 从原版 `ready` 经后端转发至 `process` 的调用点，
//! `tools/obstacle_drawer_oracle.py` 另核对 LA8 写入。游戏内余下缺口见 [`UNKNOWNS`]。
```

### `L997–L999`

```rust
//! Linux 0x4b7380、Android 0x4bd73c。三个 Control 在 init 挂载。
//! 两个普通字段直接管理 Line2D 和 Sprite2D。初始化与首线的双端对照为
//! tools/plane_init_oracle.py，控件测试的读写入口在 _scaffold/plane_probes.rs。
```

### `L2033–L2041`

```rust
//! `drive_frame` 的**发件箱转发**（`docs/06-verification.md` (6-150) P3-*）。
//!
//! 判据（逐位）：原版 `GraphwarGameClient::process`（x86 **`0x518400`**）每 tick 之后
//! **立刻**泵一次事件（`0x51849f call rbp`，`rbp = [GOT 0x9baef8] = 0x3d3630`，
//! `panic::Location` = `src/graphwar_event_handler.rs:467`）⇒ `tick()` 推进发件箱的
//! `TickEvent`（每 tick）与 `TickRequest`（每 60 tick）**被取走**，不是被丢掉。
//!
//! 这里只验**纯逻辑**（不实例化 Godot 类）：用同一台 `GraphwarTickHandler` + 与
//! `drive_frame` 相同的折法（[`super::ticks_for_frame`]）逐帧走，数 `%60` 那几条。
```

## Item & Inline Reverse-Engineering Comments

### `L68–L70`

```rust
// ---------------------------------------------------------------------------
// 地址表
// ---------------------------------------------------------------------------
```

### `L72`

```rust
/// 类名（`docs/02` §16.2 的三份 12 元清单；`downcast` / `cast` 用的字面量长 **13**）。
```

### `L76` — const CLASS_NAME_SLOT: u64 = 0x1c41b7

```rust
/// 类名列表字面量槽（`.rodata`；`graphwarrust::graphwar_plane::GraphwarPlane` 长 43 的那条在 `0x1c1b89`）。
```

### `L79–L80` — const OBSTACLE_PARTIAL_UPDATE_LOCATION_SLOT: u64 = 0x95e930

```rust
/// `GraphwarPlane::obstacle_partial_update_event` 的 `panic::Location` 槽
/// （`src/graphwar_plane.rs:174:18`，`.data.rel.ro` `0x95e930`；`lea` @ `0x4be510`）。
```

### `L83–L86` — struct FuncAddr

```rust
/// 一个方法的地址记录。
///
/// `x86_span` 是**到下一个 Ghidra 函数起点的距离**（含尾部对齐填充，所以它 ≥ 真实函数体）。
/// 别拿它当"函数大小"做判据 —— `docs/02` §19 已证否。
```

### `L89` — `struct FuncAddr`

```rust
/// 原版源码级名字（arm64 `.symtab`，去掉了 `::h…` 哈希后缀）。
```

### `L91` — `struct FuncAddr`

```rust
/// x86-64 虚地址（`0x4b…`）。Ghidra = 本值 + `0x100000`。
```

### `L93` — `struct FuncAddr`

```rust
/// 到下一个 Ghidra 函数起点的距离（含填充）。
```

### `L95` — `struct FuncAddr`

```rust
/// arm64 2.0.60 的虚地址（**只用于定名**）。
```

### `L97` — `struct FuncAddr`

```rust
/// arm64 侧 `.symtab` 的 `st_size`。
```

### `L99` — `struct FuncAddr`

```rust
/// 证据档位（见模块文档 §1 的三类指纹）。
```

### `L103–L108` — const PLANE_FUNCS: [FuncAddr; 9] = [

```rust
/// 本模块**有源级名字**的 8 个方法 + 1 个 `ready::{{closure}}`（`观测`），按 x86 地址排序。
///
/// （另一个 `ready::{{closure}}`（arm64 `0x4be380`）只做 `RawVec::grow_one`，没有独立指纹，
/// 所以**不列**——它没有一条能钉死 x86 地址的证据，宁可缺也不猜。）
///
/// 两侧相对次序完全一致，这本身也是一条旁证。
```

### `L184–L186` — const PLANE_GDEXT_ENTRIES: [FuncAddr; 6] = [

```rust
/// 〔观测〕`#[derive(GodotClass)]` 和两个 `#[godot_api]` 块生成的入口。
/// 原版 `:68:1` 四项按实际读写配对，见 `fixtures/gdext_registration.tsv`。
/// Linux 的两个初始化函数在 Android 端次序相反。
```

### `L238–L241` — const PLANE_TAIL_CHAIN: [u64; 4] = [0x4bddb0, 0x4bded0, 0x4be270, 0x4be3e0]

```rust
/// `on_resized` → `clear_state` → `update_entities` → `obstacle_partial_update_event`
/// 的**首尾相接链**：两侧都对得上，这是本轮钉死中间三个函数的结构指纹。
///
/// 不变量：`prev.x86 + prev.x86_span == next.x86`（`tests/graphwar_plane.rs` 里有断言）。
```

### `L244–L260`

```rust
// ---------------------------------------------------------------------------
// 坐标变换（`GraphwarPlane::obstacle_partial_update_event`，0x4be3e0）
// ---------------------------------------------------------------------------
//
// 逐指令对应（`objdump -d --start-address=0x4be3e0 --stop-address=0x4be530`）：
//
//   movsd  0x18(%r14),%xmm0        ; size
//   call   *0x4fce63(%rip)         ; 0x9bb288 → 0x930650，ceil
//   mulsd  0x19fbd0(%rip)          ; × 1000.0
//   divsd  0x19faa8(%rip)          ; ÷ 50.0
//   maxsd/minsd/cvttsd2si          ; 饱和截断到 i32（界 = ±2^31，槽 0x19fbc0 / 0x19f7e0）
//   movupd 0x8(%r14),%xmm0         ; x, y
//   mulpd  0x19d420(%rip)          ; × (1000, 1000)
//   divpd  0x19ce00(%rip)          ; ÷ (50, 50)
//   addpd  0x19ee90(%rip)          ; + (500, 300)
//   psubd / paddd × 半径            ; 角点 (px∓r, py∓r)
//   Vec push（cap +0x50 / ptr +0x58 / len +0x60）
```

### `L262` — const CANVAS_W: u32 = crate::plane::CANVAS_W

```rust
/// 画布宽度（像素）：`500` 是中心、满幅 1000。**观测**（`.rodata` `(500,300)` @ `0x19ee90`）
```

### `L265` — const CANVAS_H: u32 = crate::plane::CANVAS_H

```rust
/// 画布高度（像素）：`300` 是中心 ⇒ 600。**观测**
```

### `L268` — const BOARD_W: f64 = crate::plane::BOARD_W

```rust
/// 棋盘在游戏单位下的宽（`x ∈ [-25, 25]`）。**观测**（除数常量 `(50,50)` @ `0x19ce00`）
```

### `L271` — const BOARD_H: f64 = crate::plane::BOARD_H

```rust
/// 棋盘在游戏单位下的高（`y ∈ [-15, 15]`）。
```

### `L274` — const PX_PER_UNIT: f64 = CANVAS_W as f64 / BOARD_W

```rust
/// 每游戏单位对应的像素数：`1000 / 50`。
```

### `L277` — const X_SCALE_MUL: f64 = 1000.0

```rust
/// x 方向比例常量 `1000.0`：`.rodata` 槽 `0x19fbd0`（`mulsd` @ `0x4be425`）。**逐位**
```

### `L279` — const X_SCALE_DIV: f64 = 50.0

```rust
/// 除数常量 `50.0`：槽 `0x19faa8`（`divsd` @ `0x4be42d`）。**逐位**
```

### `L281` — const PIXEL_OFFSET: (f64, f64) = (500.0, 300.0)

```rust
/// 平移向量 `(500.0, 300.0)`：槽 `0x19ee90`（`addpd` @ `0x4be470`，一次加两轴）。**逐位**
```

### `L284–L291` — fn to_pixel(x: f64, y: f64) -> (i32, i32)

```rust
/// 游戏坐标 → 像素坐标（**逐位**，见上面的逐指令表）。
///
/// 先乘 1000 再除 50（不写成 `*20`）：浮点舍入顺序会影响边界点，原版就是这么编译的。
/// `as i32` 在 Rust 里是**饱和**转换且 `NaN → 0`，与原版那串
/// `maxsd/minsd/cvttsd2si + cmovp` 钳位等价（界 ±2^31 分别在槽 `0x19fbc0` / `0x19f7e0`）。
///
/// 这条函数**原来在 `src/plane.rs`**，本轮按归属搬到这里；`plane.rs` 仍以 `pub use`
/// 再导出，所以调用点无需改动。
```

### `L299–L302` — struct PixelRect

```rust
/// 像素空间里的**脏矩形**：`(min_x, min_y, max_x, max_y)`，四个 `i32` 共 16 字节。
///
/// ⚠️ 这**不是** Godot 的 `Rect2i`（那个是 `position + size`）。原版存的是**角点**：
/// `psubd` 得 `(px−r, py−r)`、`paddd` 得 `(px+r, py+r)`，再一次 16 字节存进 `Vec`。
```

### `L312` — fn width(self) -> i32
- Scope: `impl PixelRect`

```rust
/// 宽（像素）。原版不存这个值，纯方便调用方。
```

### `L316` — fn height(self) -> i32
- Scope: `impl PixelRect`

```rust
/// 高（像素）。
```

### `L322` — const ENTITY_TAG_A: u32 = 0x28

```rust
/// 加圆与挖洞的事件号。Linux `0x4b7c9b` 与 `0x4b7d51` 注册到同一闭包。
```

### `L326` — fn is_partial_update_tag(tag: u32) -> bool

```rust
/// tag 是否属于 `obstacle_partial_update_event` 接受的那两种。
```

### `L332`

```rust
/// 兼容原有像素框探针。这里要先按棋盘单位向上取整。
```

### `L335–L342` — fn obstacle_partial_update_event(

```rust
/// `GraphwarPlane::obstacle_partial_update_event`（`0x4be3e0`）的**纯数据**版本：
/// 把实体的像素框推进脏矩形队列。
///
/// 原版行为（**观测**）：
///
/// * tag ∈ {`0x28`, `0x29`} → 算框 + `Vec::push`；
/// * 其它 tag → **panic**（走 `core::panicking::panic`，消息字面量是 `.rodata` `0x1c2bce` 的
///   `"explicit panic"`，即 Rust 的无参 `panic!()`）。**不是**静默跳过。
```

### `L351` — `fn obstacle_partial_update_event(`

```rust
// 与原版同构：无参 panic（`"explicit panic"`）。
```

### `L359` — fn queued_obstacle_rect(event: &crate::graphwar_event::GraphwarEvent) -> PixelRect

```rust
/// 0x4b829b 把整个事件交给 0x4be3e0。其余变体走原版第 174 行的 panic。
```

### `L370–L371` — fn flush_obstacle_updates<T>(

```rust
/// 0x4b843e 空队列跳过取队伍总览。两个调用点分属互斥循环，每个矩形只交付一次。
/// 0x4b8592 无客户端也跳到 0x4b8689 清长度，保留 Vec 的分配。
```

### `L391–L392` — fn reset_partial_updates(rects: &mut Vec<PixelRect>)

```rust
/// Linux `0x4bde90..0x4bdeb7` 清长度、保留容量，追加 `0x19c0e0` 的四个 i32。
/// 初始化、清图闭包和清理状态分别在 `0x4b7932/0x4b80b0/0x4be07f` 读同一常量。
```

### `L398–L414` — const ON_RESIZED_ENGINE_SLOTS: [(&str, &str, u32, u32); 2] = [

```rust
/// `on_resized` 里那 3 次 `Control::set_size` 的**槽链**（本轮把 `docs/16` §23.3 的
/// "`Control::set_*` ×3 方法名未解"解掉的产物）。
///
/// ```text
/// 0x4bddc2  call *[0x9ba680] → 0x89b170    ; gdext base 助手（本个 thunk **没有** (类,方法) 字面量对）
/// 0x4bddd1  …                              ; 取 size 的前半（Vector2 拆两半）
/// 0x4bddfa  call *[0x9bb000] → 0x8925f0    ; thunk 里 ('Control',7) + ('get_size',8)  ⇒ Control::get_size
/// 0x4bde39/0x4bde63/0x4bde8d call *r12     ; r12 = [0x9bc0c8] → 0x8910e0，
///                                          ; thunk 里 ('Control',7) + ('set_size',8)  ⇒ Control::set_size ×3
/// ```
///
/// 三次调用的实参都是 `(size.x, size.y)`（`movss xmm0,[rsp+4]` / `movss xmm1,[rsp]`，与
/// `get_size` 的返回值同址）⇒ **三个子节点被设成平面自己的尺寸**。
///
/// 对象字段：`+0xc8` / `+0xe0` / `+0xf8`（三份 `Gd<Control>`，step 0x18 = `Ragd` 24 B）。
/// 三个子节点见 [`PLANE_CHILD_CLASSES`]。
/// 控件槽 +0xc8 / +0xe0 / +0xf8，见 [`PLANE_CHILD_CLASSES`] 与 plane_frame_truth。
```

### `L416`

```rust
// (类名, 方法名, GOT 槽, thunk)
```

### `L421` — const ON_RESIZED_CHILD_OFFSETS: [u32; 3] = [0xc8, 0xe0, 0xf8]

```rust
/// `on_resized` 里那 3 个被 `set_size` 的子节点字段偏移（step 0x18）。**逐位**（`[rbx+0xc8]/[rbx+0xe0]/[rbx+0xf8]`）
```

### `L424–L426`

```rust
// ---------------------------------------------------------------------------
// `draw`（0x4b5df0）的图元常量
// ---------------------------------------------------------------------------
```

### `L428–L430` — const BOARD_RECT: (f32, f32, f32, f32) = (-25.0, -15.0, 50.0, 30.0)

```rust
/// 棋盘框 `Rect2(-25, -15, 50, 30)`：`.rodata` 16 字节槽 `0x19cc20`（`movaps` @ `0x4b617d`）。
///
/// **逐位**。与 [`crate::axis_drawer::BOARD_RECT`] 是**同一个槽**——两个类画同一个框。
```

### `L433` — const BOARD_COLOR: (f32, f32, f32, f32) = (0.0, 0.0, 0.0, 1.0)

```rust
/// 棋盘框颜色 `Color(0, 0, 0, 1)`（黑）：槽 `0x19cf70`，`lea` @ `0x4b618c`。**逐位**
```

### `L436` — const BOARD_WIDTH: f32 = 0.2

```rust
/// 棋盘框线宽 `0.2f32`：槽 `0x1ba598`（`cd cc 4c 3e`），`movss` @ `0x4b619b`。**逐位**
```

### `L439` — const BOARD_FILLED: bool = false

```rust
/// `filled` = **false**（`xor %ecx,%ecx` @ `0x4b61a6`）⇒ 画的是**空心框**。**观测**
```

### `L442` — const BOARD_ANTIALIASED: bool = false

```rust
/// `antialiased` = **false**（`xor %r8d,%r8d` @ `0x4b61a8`）。**观测**
```

### `L445–L446` — const DRAW_SET_TRANSFORM_SLOT: u64 = 0x9bc018

```rust
/// `draw` 里 `CanvasItem::draw_set_transform` 的 GOT 槽（`.got` `0x9bc018`，
/// `call *(%rip)` @ `0x4b607d`）。**观测**
```

### `L449` — const DRAW_RECT_SLOT: u64 = 0x9bc028

```rust
/// `draw` 里 `CanvasItem::draw_rect` 的 GOT 槽（`.got` `0x9bc028`，`call *(%rip)` @ `0x4b61ab`）。**观测**
```

### `L452–L455` — const DRAW_LINE_SLOT: u64 = 0x9bc228

```rust
/// `CanvasItem::draw_line` 的 GOT 槽（本节只用来做**有界否定**的比对基准）。
///
/// 全 `.text` 只有 **10** 个调用点引用它：`AxisDrawer::draw`（`0x4e05b0`）**8** 个 +
/// `EffectDrawer::draw`（`0x4e1520`）**2** 个。`GraphwarPlane::draw` 里是 **0** 个。
```

### `L458–L460` — const DRAW_LINE_CALLS_IN_PLANE: usize = 0

```rust
/// `GraphwarPlane::draw` 里 `draw_line` 的调用点数 = **0**（有界否定的结论）。
///
/// 详见 `docs/16-client.md` §23。
```

### `L463–L465`

```rust
// ---------------------------------------------------------------------------
// `init` / `ready` / `process` 的意图结构
// ---------------------------------------------------------------------------
```

### `L467` — const OBSTACLE_UPDATE_CALL_SITES: [u32; 2] = [0x4b8649, 0x4b867f]

```rust
/// Linux `0x4b85f8` 与 `0x4b85fd` 选择两条互斥的循环。每条记录只调用一次。
```

### `L470` — const RESIZED_SIGNAL: &str = "resized"

```rust
/// `ready` 里 `Object::connect` 的信号名字面量：`.rodata` `0x1c2a8e`，长 **7**。**观测**
```

### `L472` — const RESIZED_HANDLER: &str = "on_resized"

```rust
/// `resized` 的处理者名（`Callable::from_object_method` 的实参）：`0x1c2a7a`，长 **10**。**观测**
```

### `L475–L478` — const READY_EVENTS: [(&str, u64); 3] = [

```rust
/// `ready` 里按顺序订阅的 3 个后端事件（名字 + `.rodata` 槽）。**观测**
///
/// 三条字面量在 `.rodata` 里**首尾相接**（长 18 / 22 / 21），与 `EntityDrawer::ready`
/// 是同一套写法：`0x4362f0`(from_object_method) + `0x3a0fb0`(connect) + 3× `0x514b40`(subscribe)。
```

### `L485` — const DRAW_GAME_CALLS: [(&str, u64); 16] = [

```rust
/// `draw` 中按调用顺序列出的部分游戏函数与单态化操作。
```

### `L505` — type NodeRef = u64

```rust
/// 纯逻辑层使用数值句柄，实机从 EntityDrawer 的 Godot 实例取得 id。
```

### `L508–L510` — struct PlaneIntent

```rust
/// 本类的**意图结构**：不依赖 Godot 运行时，只描述「原版身上挂着哪些东西」。
///
/// 每组字段都有独立证据（见各自注释）；**字段名都是描述性的**（原版名字未知）。
```

### `L513–L514` — `struct PlaneIntent`

```rust
/// 脏矩形队列（`obstacle_partial_update_event` 往里 push；原版是 `Vec`，
/// 字段在 `+0x50`(cap) / `+0x58`(ptr) / `+0x60`(len) —— rustc 会重排字段序）。
```

### `L516` — `struct PlaneIntent`

```rust
/// `ready` 之后的标志位。**推断**：`ready` 里确有写字段的指令，但偏移与真名未定。
```

### `L518–L519` — `struct PlaneIntent`

```rust
/// 平面持有的 `EntityDrawer`（原版字段 `+0xe0`，**观测**：`update_entities` 用
/// `self + 0xe0` 取到它；字段名 = 推断）。我方只存不透明 id。
```

### `L521` — `struct PlaneIntent`

```rust
/// [`PlaneIntent::update_entities`] 被调过几次（**我方计数**，验收用）。
```

### `L526` — fn new() -> Self
- Scope: `impl PlaneIntent`

```rust
/// 空状态（`init` 之前的形状）。
```

### `L531–L533` — fn ready_plan(&mut self) -> ((&'static str, &'static str), Vec<&'static str>)
- Scope: `impl PlaneIntent`

```rust
/// `ready` 的意图：connect 一个信号 + 按顺序订阅 [`READY_EVENTS`]。
///
/// 返回 `(信号名, 处理者名)` 与事件名清单，由调用方（客户端 / GDExtension）照着接。
```

### `L542` — fn process_plan(&self) -> (usize, bool)
- Scope: `impl PlaneIntent`

```rust
/// 有客户端时的矩形数与是否需要取队伍总览。空队列在 0x4b843e 提前返回。
```

### `L547` — fn on_obstacle_partial_update(&mut self, tag: u32, x: f64, y: f64, size: f64) -> PixelRect
- Scope: `impl PlaneIntent`

```rust
/// 收一个障碍的脏矩形（`obstacle_partial_update_event` 的纯数据入口）。
```

### `L552–L561` — fn update_entities(&mut self) -> Option<NodeRef>
- Scope: `impl PlaneIntent`

```rust
/// `GraphwarPlane::update_entities`（x86 **`0x4be270`** / arm64 `0x4c378c`，332 B，**观测**）。
///
/// 原版函数体（arm64 逐条读过）只做一件事：以可变借用取 `self + 0xe0` 的 `EntityDrawer`，
/// 把它的 `+0x108` 字节写成 `1`（`strb 1,[drawer,#0x108]`）。`EntityDrawer` 那一侧的
/// `+0x108` 是**脏标志**（见 `entity_drawer::READY_FLAG_OFFSET`；`process` 末尾清 0），
/// 所以这个函数的语义 = **"请 `EntityDrawer` 下一帧按当前实体表重建节点"**。
/// 唯一调用者是 `GraphwarRootNode::process_button_pressed`（见 [`PLANE_FUNCS`] 的证据列）。
///
/// 纯逻辑模型：返回**应当被置脏的绘制器 id**（没有绑定则 `None`，调用方什么都不做）；
/// 真正写 `+0x108` 的是持有那个节点的一侧。
```

### `L568–L570`

```rust
// ---------------------------------------------------------------------------
// 未解
// ---------------------------------------------------------------------------
```

### `L572` — const UNKNOWNS: [&str; 2] = [

```rust
/// 另有独立的引擎层验证边界，见 tools/plane_oracle.py。
```

### `L578–L580`

```rust
// ---------------------------------------------------------------------------
// 活体纯 Rust 内核与 PlaneHost（Wave 4 Slice 2：三平台逐位复原）
// ---------------------------------------------------------------------------
```

### `L582–L583` — const FULL_CANVAS_RECT: PixelRect = PixelRect

```rust
/// 满幅画布脏矩形 `(0, 0, 1000, 600)`：`init`、`on_resized`、`clear_state`、
/// `clear_obstacles_event` 均将 `partial_updates` 重置为此单元素队列。
```

### `L591–L592` — const PLANE_CHILD_CLASSES: [&str; 3] = ["AxisDrawer", "EntityDrawer", "EffectDrawer"]

```rust
/// `GraphwarPlane::init` 按精确顺序 `add_child` 的 3 个 `Control` 子节点类名。
/// （`ObstacleDrawer` 与 `FunctionDrawer` 在原版中是普通 Rust 字段结构体，非独立子节点类。）
```

### `L595` — const PLANE_READY_EVENTS: [&str; 3] = [

```rust
/// `GraphwarPlane::ready` 按顺序订阅的 3 个后端障碍事件名。
```

### `L602` — const Z_OFFSET_AXIS: i32 = -1

```rust
/// `AxisDrawer` 相对平面 `z_index` 的偏移（`z - 1`）。
```

### `L604` — const Z_OFFSET_OBSTACLE: i32 = 0

```rust
/// `ObstacleDrawer` 的 `Sprite2D` 相对平面 `z_index` 的偏移（不单独设置，继承 `z`）。
```

### `L606` — const Z_OFFSET_FUNCTION: i32 = 1

```rust
/// `FunctionDrawer` 管理的所有 `Line2D` 相对平面 `z_index` 的偏移（`z + 1`）。
```

### `L608` — const Z_OFFSET_ENTITY: i32 = 2

```rust
/// `EntityDrawer` 相对平面 `z_index` 的偏移（`z + 2`）。
```

### `L610` — const Z_OFFSET_EFFECT: i32 = 3

```rust
/// `EffectDrawer` 相对平面 `z_index` 的偏移（`z + 3`）。
```

### `L613–L614` — fn obstacle_partial_update_rect(x: f64, y: f64, size: f64) -> PixelRect

```rust
/// `GraphwarPlane::obstacle_partial_update_event` 的精确脏矩形公式（三平台逐位复核）：
/// 先对半径执行 `size.ceil()`，再按 `size.ceil() * 1000.0 / 50.0` 饱和截断为像素半径。
```

### `L626` — struct PlaneDrawContext<'a>

```rust
/// `GraphwarPlaneCore::draw` 在已连接游戏客户端时读取的活体管理器集合。
```

### `L635` — trait PlaneHost

```rust
/// `GraphwarPlaneCore` 面向引擎（或测试记录器）的宿主接缝。
```

### `L660–L664` — struct GraphwarPlaneCore

```rust
/// 原版 `GraphwarPlane` 的活体纯 Rust 内核。
///
/// 完整承载原版结构体字段与全部 8 个生命周期/绘制方法：
/// `init`、`ready`、`on_resized`、`clear_state`、`update_entities`、
/// `obstacle_partial_update_event`、`process`、`draw`。
```

### `L678–L679` — fn init(plane_z_index: i32, host: &mut dyn PlaneHost) -> Self
- Scope: `impl GraphwarPlaneCore`

```rust
/// 原版 `GraphwarPlane::init`：按顺序挂载 `AxisDrawer` / `EntityDrawer` / `EffectDrawer`，
/// 开启 `clip_contents = true`，设置相对层序 `z-1 / z+1 / z+2 / z+3`，并预置满幅脏矩形。
```

### `L705–L706` — fn ready(&mut self, size: (f32, f32), host: &mut dyn PlaneHost)
- Scope: `impl GraphwarPlaneCore`

```rust
/// 原版 `GraphwarPlane::ready`：连接 `resized` -> `on_resized`，立即执行一次 `on_resized`，
/// 并按序订阅 3 条后端障碍事件。
```

### `L715` — fn on_resized(&mut self, size: (f32, f32), host: &mut dyn PlaneHost)
- Scope: `impl GraphwarPlaneCore`

```rust
/// 原版 `GraphwarPlane::on_resized`：同步 3 个子控件尺寸并将脏矩形队列重置为满幅 `(0,0,1000,600)`。
```

### `L723–L724` — fn clear_state(&mut self, host: &mut dyn PlaneHost)
- Scope: `impl GraphwarPlaneCore`

```rust
/// 原版 `GraphwarPlane::clear_state`：置脏 `EntityDrawer`、清空 `EffectDrawer` 特效、
/// 清空 `FunctionDrawer` 所有曲线，并将障碍脏矩形重置为满幅 `(0,0,1000,600)`。
```

### `L732` — fn update_entities(&mut self, host: &mut dyn PlaneHost)
- Scope: `impl GraphwarPlaneCore`

```rust
/// 原版 `GraphwarPlane::update_entities`：仅将 `EntityDrawer` 脏标志置真。
```

### `L737–L738` — fn on_obstacle_partial_update_event(
- Scope: `impl GraphwarPlaneCore`

```rust
/// 原版 `GraphwarPlane::obstacle_partial_update_event`：仅接受 `AddObstacle` / `DestroyObstacle`
/// 两个标签（其余触发无参 panic），按 `size.ceil()` 计算像素脏矩形并追加进队列。
```

### `L749` — fn on_clear_obstacles_event(&mut self)
- Scope: `impl GraphwarPlaneCore`

```rust
/// 原版 `clear_obstacles_event` 闭包：将脏矩形队列重置为满幅 `(0, 0, 1000, 600)`。
```

### `L754–L755` — fn process(
- Scope: `impl GraphwarPlaneCore`

```rust
/// 原版 `GraphwarPlane::process`：无条件 `queue_redraw`；若存在待刷脏矩形且客户端在线，
/// 逐个驱动 `ObstacleDrawer::update` 后清空队列。返回本次冲刷的脏矩形条数。
```

### `L773–L779` — fn draw(
- Scope: `impl GraphwarPlaneCore`

```rust
/// 原版 `GraphwarPlane::draw`：
/// 1. 无条件发出 `draw_set_transform` 并调用 `function_drawer.update_transform`；
/// 2. 断线（`live = None`）时清空所有函数曲线并返回；
/// 3. 在线时画空心黑棋盘边框，按 `FunctionManager` 增量更新活跃函数与淡出，
///    调用 `function_drawer.draw` 绘制 5 圆彗星头，并向 `AxisDrawer` 同步 `axis_mode`。
///
/// 返回本帧新追加到 `Line2D` 的点数。
```

### `L829–L831` — mod tests

```rust
// ---------------------------------------------------------------------------
// 回归保护（本模块自己的不变量，**不是**复原证据；见 AGENTS.md §0.2）
// ---------------------------------------------------------------------------
```

### `L851` — `mod tests > fn transform_matches_the_observed_formula()`

```rust
// 向零截断（不是 floor）：-0.05*20+500 = 499.0
```

### `L857` — inline: `let r = obstacle_rect(0.0, 0.0, 1.0);`

```rust
// 半径 = 20 px
```

### `L902` — `mod tests > fn address_table_is_sane()`

```rust
// 两侧相对次序一致（两条独立构建的旁证）
```

### `L910` — `mod tests > fn moved_transform_is_the_same_function()`

```rust
// 搬家后 `plane::to_pixel` 是同一项的再导出 ⇒ 任意点的结果必须相同。
```

### `L927` — inline: `assert_eq!(r.width(), 40);`

```rust
// 0x4be41f 先取 ceil(0.5)
```

### `L933` — `mod tests > fn plane_never_calls_draw_line()`

```rust
// 有界否定：`draw` 的两个图元槽里没有 `draw_line` 的槽。
```

### `L939–L944` — `mod tests`

```rust
// -----------------------------------------------------------------------
// T102 落码：`on_resized`（x86 0x4bddb0）的尾部语义
//
// 期望值来自 `addr_probe.py dis 0x4bddb0` 的 12 条指令（见 `reset_partial_updates` 的文档），
// 不来自我方实现的输出（`AGENTS.md` §0.5）。
// -----------------------------------------------------------------------
```

### `L946–L950` — fn on_resized_tail_resets_partial_updates_to_one_full_canvas_rect()
- Scope: `mod tests`

```rust
/// 尾部 = 「清空 + 压一个覆盖全画布的 16 字节元素」。
///
/// 逐位依据：`0x4bde90 len=0` → `0x4bde98 cmp cap,0` → `0x4bdea3 槽 0x9bbdf0→0x460e50`
/// （RawVec 增长，`min cap 4`）→ `0x4bdead movaps 0x19c0e0 的四个坐标` → `0x4bdeb4 movups [ptr]`
/// → `0x4bdeb7 len=1`。
```

### `L964` — `mod tests > fn on_resized_tail_resets_partial_updates_to_one_full_canvas_rect()`

```rust
// 元素大小必须是 16 B —— 这是"`movups` 写 16 字节 = 一个元素"的前提
```

### `L966` — `mod tests > fn on_resized_tail_resets_partial_updates_to_one_full_canvas_rect()`

```rust
// 幂等：再调一次还是 1 个
```

### `L971–L974` — fn on_resized_slots_resolve_to_control_methods()
- Scope: `mod tests`

```rust
/// `on_resized` 的引擎调用链：`get_size` 1 次 + `set_size` 3 次，都是 `Control` 的方法。
///
/// 槽→thunk→`(类名, 方法名)` 三对字面量是**逐位**（`docs/06-verification.md` (6-148.2) 的 C2 自校验：
/// gdext 助手 thunk 必须解不出名字，引擎方法 thunk 必须解得出来）。
```

### `L983` — `mod tests > fn on_resized_slots_resolve_to_control_methods()`

```rust
// 三个子节点字段 step 0x18（Ragd 24 B），起点 0xc8
```

### `L992–L994` — mod node_class

```rust
// ===========================================================================
// 原版方法体：原版 `GraphwarPlane` 的 gdext 节点类（`Control` 子类）（T57 从 `src/graphwar_plane.rs` 搬回）
// ===========================================================================
```

### `L1021–L1024` — const DEFAULT_BOARD_SCALE: f64 = gp::PX_PER_UNIT
- Scope: `mod node_class`

```rust
/// 默认的棋盘缩放：`PX_PER_UNIT = CANVAS_W / BOARD_W = 1000 / 50 = 20`。
///
/// `PX_PER_UNIT` 本身是**观测**（`to_pixel` 的换算），但把它当 `draw_set_transform` 的
/// `scale` 用是**我方选择**（原版那次变换的实参没读到，见文件头对照表）。
```

### `L1027–L1029` — `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 曲线喂点：常量与调用点（**都带地址**，见 `docs/16-client.md` §41）
// ---------------------------------------------------------------------------
```

### `L1031–L1039` — const ACTIVE_FUNCTIONS_CALL_SITE: u32 = 0x004b_6339
- Scope: `mod node_class`

```rust
/// `GraphwarFunctionManager::get_active_functions_on_tick`（x86 `0x456df0`）在整份 `.text` 里的
/// **唯一**调用点（`scan.py --callers` 扫 0x37b940 起 0x5d36f0 字节的全部 `call rel32`）：
/// `0x4b6339`，落在 `GraphwarPlane::draw`（`0x4b5df0`）体内。
///
/// 它就是任务书里"查 `0x456df0` 到底画什么"的答案：**它不画任何东西**——`0x456df0` 是
/// `GraphwarFunctionManager` 上的一个**取值器**，签名 `fn(&self, tick: u32) -> Vec<u32>`
/// （`rdi` = sret 输出槽、`rsi` = self、`edx` = tick；见 `0x456df8`–`0x456e8f`），
/// 谓词逐条翻在 [`is_active_function`] 里。画曲线的是它返回的那串 id 走进
/// `FunctionDrawer::update_function`（`0x498c70`）。
```

### `L1042–L1046` — const UPDATE_FUNCTION_CALL_SITE: u32 = 0x004b_69ec
- Scope: `mod node_class`

```rust
/// `FunctionDrawer::update_function`（x86 `0x498c70`）的**唯一**调用点：`0x4b69ec`。
///
/// 实参（`0x4b69d4`–`0x4b69e9`）：`rdi` = 绘制器、`esi` = player id、`rdx` = 点数组指针、
/// `rcx` = 点数组长度、`r8` = `new_len`、`r9d` = 打包颜色。
/// ⇒ 原版里**喂点的就是 `GraphwarPlane::draw`**，不是别的模块。
```

### `L1049–L1050` — const REMOVE_FUNCTION_CALL_SITE: u32 = 0x004b_6418
- Scope: `mod node_class`

```rust
/// `FunctionDrawer::remove_function`（x86 `0x498b70`）的**唯一**调用点：`0x4b6418`
/// （同一个 `draw` 里，"不在场了"的那几条要删掉）。
```

### `L1053–L1056` — const UPDATE_TRANSFORM_CALL_SITE: u32 = 0x004b_6147
- Scope: `mod node_class`

```rust
/// `FunctionDrawer::update_transform`（`0x499050`）的**唯一**调用点：`0x4b6147`
/// （在 `GraphwarPlane::draw` 里；`callers 0x499050` = 1，**不在** `ready` `0x4b7a70` 里）。
///
/// 三个实参照 `docs/16-client.md` §48.2；本类由 [`GraphwarPlane::apply_update_transform`] 落地。
```

### `L1059–L1061` — `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 棋盘变换：`update_transform`（0x4b6147）与 `draw_set_transform`（0x4b607d）的实参
// ---------------------------------------------------------------------------
```

### `L1063–L1064` — const BOARD_WIDTH_UNITS: f32 = 50.0
- Scope: `mod node_class`

```rust
/// 棋盘宽（单位）：`draw_rect` 的 `Rect2(-25,-15,50,30)`（`.rodata 0x19cc20`）第 3 个分量，
/// 也是 `divss` 的那个除数（f32 **50.0** = `.rodata 0x1b9fc8`，`0x4b6104` / `0x4e0639`）。
```

### `L1067–L1068` — const BOARD_HEIGHT_UNITS: f32 = 30.0
- Scope: `mod node_class`

```rust
/// 棋盘高（单位）：同一个 `Rect2` 的第 4 个分量（f32 **30.0** = `.rodata 0x1ba12c`，
/// 与 `0.5` 挤在同一个 8 字节池 `0x1ba128` 里）。
```

### `L1071–L1072` — const HALF: f32 = 0.5
- Scope: `mod node_class`

```rust
/// f32 **0.5**（`.rodata 0x1ba128` 的低 4 字节）：`0x4b6031`/`0x4b603f`/`0x4b604f` 的 `mulss`，
/// 也出现在 `AxisDrawer::draw`（`0x4e064b`）——两处都是“半宽半高”。
```

### `L1075–L1086` — fn flip_from_overview_bits(flags: u32) -> bool
- Scope: `mod node_class`

```rust
/// `get_team_overview`（`0x4be6e0`）→ `flip`：**逐位**翻自 `0x4b600d`–`0x4b6029`
/// （`draw_set_transform` 的 x 分量）与 `0x4b610c`–`0x4b6129`（`update_transform` 的 `esi`）——
/// 两处是同一个表达式：
///
/// ```text
/// 4b6012  cmp  ebp,0x1000000 ; setae cl      ; cl = (flags >= 2^24)
/// 4b601b  test ebp,0x10000   ; sete  dl      ; dl = !(flags & 2^16)
/// 4b6024  and  dl,cl                         ; A  = (flags >= 2^24) && !bit16
/// 4b600d  and  eax,0x101                     ; eax = flags & 0x101
/// 4b605c  cmp  eax,0x100                     ; B  = ((flags & 0x101) == 0x100)
/// 4b6129  or   dl,al                         ; flip = A | B
/// ```
```

### `L1093–L1108` — fn board_transform_args(size: Vector2) -> ((f32, f32), f32)
- Scope: `mod node_class`

```rust
/// `update_transform`（`0x4b6147`）/ `draw_set_transform`（`0x4b607d`）的实参：**位置 + 一个标量**。
///
/// ```text
/// 4b60c9  call get_size()            ; xmm0 = w, xmm1 = h（槽 0x9bb000 = Control::get_size）
/// 4b60d4  movss [rsp+8],xmm0         ; w
/// 4b60da  movss [rsp+0x10],xmm1      ; h
/// 4b60f0  movss xmm1,[rsp+0x10] ; 4b60f6 mulss xmm1,0.5   ; y = h*0.5  （arg2）
/// 4b60fa  movss xmm2,[rsp+8]    ; 4b6104 divss xmm2,50.0  ; s = w/50   （arg3，**f32 标量**）
/// 4b6100  mulss xmm0,xmm2(0.5)                          ; x = w*0.5  （arg1）
/// ```
///
/// ⇒ 返回 `((x, y), s)`。**`s` 是标量**：`update_transform` 内部用 `pxor` 与 `.rodata
/// 0x19e880`（四个 `-0.0`）把它的符号位翻出来当 y 分量（`0x499088`/`0x499092` 存两份、
/// `0x499232`–`0x499241` 各取一份喂 `set_scale` 的两个 f32）⇒ `set_scale` 实际收到
/// `flip ? (-s,-s) : (s,-s)`，**不是** `Vector2(w/50, 0)`。旧文（§42.5 第 4 条）说的
/// “自相矛盾”就是把它当成了 `Vector2` 的 y 分量。
```

### `L1115–L1128` — fn board_scale_xy(s: f32, flip: bool, flip_y: bool) -> (f32, f32)
- Scope: `mod node_class`

```rust
/// 由标量 `s`、原版 `flip`、我方 `flip_y` 得到**最终**的两个分量。
///
/// 逐指令（`0x4b6001`–`0x4b6063`）：
///
/// ```text
/// xmm4 = -s                                   ; 0x4b6001 的 pxor，**永远取负**
/// xmm1 = flip ? -s : +s                       ; 0x4b6029 的 test dl（flip = A|B）
/// xmm3 = ((flags&0x101)==0x100) ? -s : xmm1   ; 0x4b6059–0x4b6063
/// ⇒ scale = (xmm3, xmm4) = (flip ? -s : s, **-s**)
/// ```
///
/// ⇒ **x 分量受 `flip` 控制（镜像），y 分量永远取负**（棋盘 y 向上、画布 y 向下）。
/// 原版没有"y 是否取负"的开关；本类的 `flip_y` 是**我方**属性（默认 `true` = 原版行为），
/// 只为让复现工具能关掉它。
```

### `L1135–L1146` — const BOARD_FILL_COLOR: (f32, f32, f32, f32) = (1.0, 1.0, 1.0, 1.0)
- Scope: `mod node_class`

```rust
/// 棋盘内部的白底：**原版在 `AxisDrawer::draw` 里画**（`0x4e069f`–`0x4e06ca`）：
///
/// ```text
/// 4e069f  movaps xmm0,[0x19cc20]   ; Rect2(-25,-15,50,30)
/// 4e06ab  lea    rdx,[0x19ed00]    ; Color(1,1,1,1)
/// 4e06b7  movss  xmm0,[0x1b9d08]   ; width = -1.0f32
/// 4e06c2  mov    ecx,1             ; filled = true
/// 4e06c7  xor    r8d,r8d           ; antialiased = false
/// 4e06ca  call   *0x9bc028         ; CanvasItem::draw_rect
/// ```
///
/// 平面自己**不**画它：`0x4b61ab` 那次是 `filled=false` 的空心黑框（见 `graphwar_plane::BOARD_*`）。
```

### `L1149` — const BOARD_FILL_WIDTH: f32 = -1.0
- Scope: `mod node_class`

```rust
/// `AxisDrawer::draw` 那次 `draw_rect` 的宽度实参：f32 `-1.0`（`.rodata 0x1b9d08`）。
```

### `L1152–L1165` — const REVEAL_POINTS_PER_TICK: f64 = crate::graphwar_function_manager::REVEAL_POINTS_PER_TI...
- Scope: `mod node_class`

```rust
/// 每 tick "露"出多少个点（**逐位**）：`.rodata 0x19ef90` 的 8 字节是
/// `00 00 00 00 00 00 3e 40` = f64 **30.0**，调用点 `0x4b67ba` 的 `mulsd [0x19ef90]`：
///
/// ```text
/// 4b67a0  mov  -0x4(%r12),%eax        ; active_tick（u32，value+0x74）
/// 4b67a8  cvtsi2sd %rax,%xmm0
/// 4b67ad  movsd  0x130(%rsp),%xmm1    ; get_fractional_tick() 的返回值
/// 4b67b6  subsd  %xmm0,%xmm1          ; tick - active_tick
/// 4b67ba  mulsd  0x19ef90,%xmm1       ; × 30.0
/// 4b67c2  cvttsd2si …                 ; 饱和转 u64（负数 → 0）
/// 4b6812  cmp %r13,%r12 / cmovb       ; new_len = min(points.len(), 上面那个数)
/// ```
///
/// ⇒ 曲线是**逐 tick 长出来**的：每 tick 补 30 个点。
```

### `L1168–L1180` — const ACTIVE_TAIL_POINTS: usize = crate::graphwar_function_manager::ACTIVE_TAIL_POINTS as ...
- Scope: `mod node_class`

```rust
/// 一条曲线"还在场"的尾巴（**观测**）：`0x3be60b` 的 `add $0x708,%edi`（= **1800**）加在
/// `points.len()` 上，再与 `30*(tick-active_tick)` 做**无符号**比较（`0x3be611` 的 `jae`）：
///
/// ```text
/// 3be5f6  mov %eax,%edx ; sub -0x4(%rcx),%edx   ; edx = tick - active_tick（u32）
/// 3be5fb  jbe  skip                             ; tick <= active_tick ⇒ 不在场
/// 3be5fd  mov -0x18(%rcx),%rdi                  ; points.len()（bucket+0x60）
/// 3be601  lea (%rdx,%rdx,1),%r8d / shl $5,%edx / sub %r8d,%edx   ; edx = 30*d
/// 3be60b  add $0x708,%edi                       ; points.len() + 1800
/// 3be611  cmp %edi,%edx ; jae skip              ; 30*d >= len+1800 ⇒ 不在场
/// ```
///
/// 1800/30 = 60 tick，见 `0x455a40` 的淡出公式。
```

### `L1183–L1187` — fn revealed_points(fractional_tick: f64, active_tick: i64, total: usize) -> usize
- Scope: `mod node_class`

```rust
/// 本帧该"露"几个点。逐条翻自 `0x4b67a0`–`0x4b6815`（见 [`REVEAL_POINTS_PER_TICK`]）。
///
/// 负数（tick < active_tick）⇒ 0；超过总点数 ⇒ 总点数。
/// 原版是 `cvttsd2si` + 一段饱和处理（`cvttsd2si` 对超界给 `i64::MIN`，随后 `sar`/`and`/`or`
/// 拼回"饱和到 u64::MAX"，再 `cmova` 比 `2^64`）—— Rust 的 `as u64` 正好是同一套语义。
```

### `L1190–L1191` — `mod node_class > fn revealed_points(fractional_tick: f64, active_tick: i64, total: usize) -> usize`

```rust
// `f64 as u64` 正好是原版那套语义：NaN / 负数 ⇒ 0，`+∞` / 超界 ⇒ `u64::MAX`（再被
// `points.len()` 夹住）。**不要**加 `is_finite()` 之类的过滤——那会把 `+∞` 变成 0。
```

### `L1196–L1200` — fn is_active_function(integer_tick: i64, active_tick: i64, total: usize) -> bool
- Scope: `mod node_class`

```rust
/// 本帧这发还在不在场 —— `get_active_functions_on_tick`（`0x456df0`）的谓词，
/// 逐条翻自 `0x3be5e6`–`0x3be611`（那个取值器的过滤逻辑被内联进了 `0x3be540`）。
///
/// 管理器先判 `active_tick.is_some()`、`points.is_some()`（桶 +0x70、+0x50）。
/// 本层只保存已有这两项的条目。Godot 整数超出 u32 范围时不参与绘制。
```

### `L1208–L1215` — fn ticks_for_frame(accum_nanos: u64, delta_seconds: f64, max_catchup: u32) -> (u32, u64)
- Scope: `mod node_class`

```rust
/// 一帧该补几个 tick（[`GraphwarPlane::drive_frame`] 的纯逻辑；定步 16_666_666 ns/tick）。
///
/// 原版 `GraphwarTickHandler::tick`（`0x519840`）每调一次 `accum += 16_666_666 ns`、`tick += 1`，
/// 而"该不该调"由调用者按帧决定（`graphwar_game_client.rs` 每帧一次，见 `drive_frame` 的
/// 调用链注释）。本函数取 `(帧内余数纳秒, 帧间隔秒)`，返回 `(该补几个 tick, 新的余数)`。
///
/// * `delta` 非有限 / 负数 ⇒ 0 个 tick（余数不动）；
/// * 一帧最多补 `max_catchup` 个（防长卡顿后一次追几千个），超了余数清零（不再滚雪球）。
```

### `L1237–L1252` — struct FunctionEntry
- Scope: `mod node_class`

```rust
/// 仅供未挂接后端的单节点探针使用。
///
/// 字段与偏移来自 `GraphwarPlane::draw` 的读者（hashbrown bucket 步长 `0x78`，键在 `+0x00`）：
///
/// ```text
/// 4b6670  add %r12,%rsi                        ; rsi = 本条 bucket 末尾（键在 bucket+0x00）
/// 4b66e9  mov -0x20(%rsi),%rax → 0x140(%rsp)   ; 点数组指针（update_function 的 rdx）
/// 4b66f5  mov -0x18(%rsi),%rax → 0x138(%rsp)   ; 点数组长度（update_function 的 rcx）
/// 4b6794  cmpb $0x0,-0x8(%r12)                 ; 一个 bool（=1 才继续往下喂）
/// 4b67a0  mov -0x4(%r12),%eax                  ; active_tick（u32）
/// ```
///
/// ⇒ 点数组是 **`Vec<(f64, f64)>`**：16 字节/点、`x` 在 `+0`、`y` 在 `+8`
/// （与 `src/function_drawer.rs::POINT_STRIDE` 的逐位结论一致）。
///
/// 独立 Godot 探针的输入。挂载到主场景后，直接读取当前客户端的函数管理器。
```

### `L1255` — `mod node_class > struct FunctionEntry`

```rust
/// 采样点（原版 value 里的 `Vec<(f64,f64)>`：ptr 在 `+0x58`、len 在 `+0x60`）。
```

### `L1257` — `mod node_class > struct FunctionEntry`

```rust
/// 起飞 tick（原版 value+0x74，u32）。
```

### `L1259` — `mod node_class > struct FunctionEntry`

```rust
/// 曲线颜色 `0x00BBGGRR`，与本地队伍视角分开传递。
```

### `L1261–L1262` — `mod node_class > struct FunctionEntry`

```rust
/// 这个 id 的 `active_tick` 被 [`GraphwarPlane::set_function_active_tick`] 改过几次
/// （**我方计数**：验收要证"起飞 tick 真的来自 `FunctionActive` 事件"）。
```

### `L1266–L1269` — fn pixels_of(r: PixelRect) -> PackedInt32Array
- Scope: `mod node_class`

```rust
/// `PixelRect`（**角点**：`min_x/min_y/max_x/max_y`）→ `PackedInt32Array`。
///
/// 不转成 `Rect2i`：原版存的就是角点（`psubd` / `paddd` 那两条），换成
/// `position + size` 的形状就把"原版不是 `Rect2i`"这个事实抹掉了。
```

### `L1279` — struct GraphwarPlane
- Scope: `mod node_class`

```rust
/// 棋盘持有坐标轴、实体、特效三个子控件，以及函数和障碍的绘制状态。
```

### `L1285` — `mod node_class > struct GraphwarPlane`

```rust
/// 棋盘单位 → 像素的缩放（默认 [`DEFAULT_BOARD_SCALE`]）。
```

### `L1289–L1291` — `mod node_class > struct GraphwarPlane`

```rust
/// 是否把 y 轴翻过来（棋盘 y 向上、Godot 画布 y 向下）。
///
/// 原版 y 固定取负。该属性保留给独立绘制探针。
```

### `L1295` — `mod node_class > struct GraphwarPlane`

```rust
/// 实机从 `get_team_overview` 的四个标志取得，见 [`flip_from_overview_bits`]。
```

### `L1299–L1303` — `mod node_class > struct GraphwarPlane`

```rust
/// 打开就照 `AxisDrawer::draw` 的实参把棋盘内部填成**白底**（`0x4e069f`–`0x4e06ca`）。
///
/// **默认关**的理由：原版这块底不是平面画的，而我们别的验收脚本按
/// “每次 `_draw` 发 1 条 `draw_rect`”断言（`draw_classes_check.gd` / `assemble_check.gd`）；
/// 仅用于诊断父节点的 draw_rect 计数。正常对局由子节点 AxisDrawer 绘制白底。
```

### `L1307` — `mod node_class > struct GraphwarPlane`

```rust
/// 独立测试场景的客户端开关。已绑定后端的棋盘直接看后端的 client 槽。
```

### `L1311` — `mod node_class > struct GraphwarPlane`

```rust
/// Vec<PixelRect> 位于原版 +0x50..+0x68。
```

### `L1319` — `mod node_class > struct GraphwarPlane`

```rust
/// `_draw` 被引擎调用过几次。
```

### `L1321` — `mod node_class > struct GraphwarPlane`

```rust
/// 累计发出过几条 `draw_rect`（恒 `draw_calls`，除非 `_draw` 中途返回）。
```

### `L1323` — `mod node_class > struct GraphwarPlane`

```rust
/// `_process` 被引擎调用过几次。
```

### `L1325` — `mod node_class > struct GraphwarPlane`

```rust
/// 累计交给 ObstacleDrawer 的矩形数。
```

### `L1327` — `mod node_class > struct GraphwarPlane`

```rust
/// `ready` 被引擎调用过几次。
```

### `L1329` — `mod node_class > struct GraphwarPlane`

```rust
/// `on_resized` 被调到过几次。
```

### `L1331` — `mod node_class > struct GraphwarPlane`

```rust
/// 累计从脏矩形队列里**冲掉**了几个框。
```

### `L1333` — `mod node_class > struct GraphwarPlane`

```rust
/// 因为脏矩形而请求重画的次数。
```

### `L1336` — `mod node_class > struct GraphwarPlane`

```rust
/// 挂载时只记根节点的弱引用，换局后从当前客户端取得模块。
```

### `L1338–L1339` — `mod node_class > struct GraphwarPlane`

```rust
/// 未挂载的 GDScript 单节点探针用，实机不复制点列到此表。
/// None 表示不替换当前曲线。
```

### `L1342` — `mod node_class > struct GraphwarPlane`

```rust
/// 独立探针时钟。截取原版帧时允许临时指定亚帧，下一次场景同步即失效。
```

### `L1346` — `mod node_class > struct GraphwarPlane`

```rust
/// 本类调过几次 `update_transform`（原版 `0x4b6147`：每次 `_draw` 一次）。
```

### `L1349` — `mod node_class > struct GraphwarPlane`

```rust
/// 上一次 `update_transform` 的实参 `(x, y, s, flip)`（**我方计数**，验收用）。
```

### `L1352` — `mod node_class > struct GraphwarPlane`

```rust
/// 累计调了几次 `FunctionDrawer::update_function`（**我方计数**）。
```

### `L1354` — `mod node_class > struct GraphwarPlane`

```rust
/// 累计调了几次 `FunctionDrawer::update_function_fade`（`0x4b6a0e`；**我方计数**）。
```

### `L1356` — `mod node_class > struct GraphwarPlane`

```rust
/// 上一次交给 `update_function_fade` 的 alpha（`0x455a40` 的返回值）。
```

### `L1358` — `mod node_class > struct GraphwarPlane`

```rust
/// `drive_frame` 攒下的**帧内余数**纳秒（< 一个 tick 的量）。
```

### `L1360` — `mod node_class > struct GraphwarPlane`

```rust
/// 累计调了几次 `drive_frame`（**我方计数**）。
```

### `L1362` — `mod node_class > struct GraphwarPlane`

```rust
/// 累计被 `drive_frame` 推进了几个 tick（**我方计数**）。
```

### `L1364` — `mod node_class > struct GraphwarPlane`

```rust
/// 累计追加了几个点（**我方计数**，与 `FunctionDrawer::add_point_total()` 应当一致）。
```

### `L1366` — `mod node_class > struct GraphwarPlane`

```rust
/// 累计因为"不在场"而 `remove_function` 掉几条（`0x4b6418`）。
```

### `L1368` — `mod node_class > struct GraphwarPlane`

```rust
/// 累计"本帧有曲线正在揭示"⇒ 请求重画的次数。
```

### `L1370–L1376` — `mod node_class > struct GraphwarPlane`

```rust
/// 本帧 tick 产出、**还没被取走**的 `TickRequest` 条数（`take_tick_requests()` 取走）。
///
/// 原版 `GraphwarGameClient::process`（x86 `0x518400`）每 tick 之后**立刻**泵事件
/// （`0x51849f call rbp`，`rbp = [GOT 0x9baef8] = 0x3d3630`，其 `panic::Location` =
/// `src/graphwar_event_handler.rs:467`）⇒ `tick()` 推进发件箱的那两条**被取走**。
/// 我方没有事件队列，改前是 `outbox.clear()` 直接丢（= 与 0x518400 不符）；
/// 现在 drain 成计数，交给联机侧那唯一一台时钟的消费者（`docs/06-verification.md` (6-150) P3-*）。
```

### `L1378` — `mod node_class > struct GraphwarPlane`

```rust
/// 累计发出过几条 `TickRequest`（`current_tick % 60 == 0` 的那些 tick）。
```

### `L1380` — `mod node_class > struct GraphwarPlane`

```rust
/// 累计发件箱里出现过几条 `TickEvent`（每 tick 一条）。
```

### `L1387` — `mod node_class > impl IControl for GraphwarPlane > fn init(base: Base<Control>) -> Self`

```rust
// 在构造阶段只使用基类句柄。三个控件均采用引擎自动名称。
```

### `L1411` — `mod node_class > impl IControl for GraphwarPlane > fn init(base: Base<Control>) -> Self`

```rust
// 闸门默认**开**：与改前逐像素一致（棋盘框照画）；只有播放屏在断线时置 false。
```

### `L1449` — fn ready(&mut self)
- Scope: `mod node_class > impl IControl for GraphwarPlane`

```rust
/// Linux 0x4b7a70。先同步尺寸，再注册三条只捕获棋盘句柄的回调。
```

### `L1464` — `mod node_class > impl IControl for GraphwarPlane > fn ready(&mut self)`

```rust
// 未归属场景的独立绘制探针与动态演示棋盘没有实机后端。
```

### `L1476` — `mod node_class > impl IControl for GraphwarPlane > fn ready(&mut self)`

```rust
// 0x95e558 / 0x95e580 各有一份捕获，两个表的 +32 都是 0x4b8210。
```

### `L1485` — `mod node_class > impl IControl for GraphwarPlane > fn ready(&mut self)`

```rust
// 0x95e5a8 +32 → 0x4b8010。仅重置障碍区域，保留弹道和特效。
```

### `L1492–L1493` — fn process(&mut self, _delta: f64)
- Scope: `mod node_class > impl IControl for GraphwarPlane`

```rust
/// Linux 0x4b83f0。0x4b842b 总是请求重画，0x4b843e 空队列提前返回。
/// 0x4b8649 与 0x4b867f 是两条互斥循环。0x4b8689 只将长度写零。
```

### `L1519–L1522` — fn draw(&mut self)
- Scope: `mod node_class > impl IControl for GraphwarPlane`

```rust
/// `_draw`：原版 `GraphwarPlane::draw`（vaddr `0x4b5df0`）。
///
/// 只有两个图元：`draw_set_transform` ×1（`0x4b607d`，槽 `0x9bc018`）+
/// `draw_rect` ×1（`0x4b61ab`，槽 `0x9bc028`）。`draw_line` **0 次**（有界否定）。
```

### `L1526–L1527` — `mod node_class > impl IControl for GraphwarPlane > fn draw(&mut self)`

```rust
// 原版 `0x4b60c9` 的 `Control::get_size()`（槽 `0x9bb000` = `0x8925f0`），
// 随后 `0x4b60d4`/`0x4b60da` 把两个 f32 落到栈上。见 [`board_transform_args`]。
```

### `L1530–L1531` — `mod node_class > impl IControl for GraphwarPlane > fn draw(&mut self)`

```rust
// **我方兜底**（原版无此分支）：尺寸还没定下来（树外 / 第一次 `_draw` 之前
// `get_size()` 可能是 0）时退回导出属性，否则 `_transform` 会把整条线缩成 0。
```

### `L1533` — `mod node_class > impl IControl for GraphwarPlane > fn draw(&mut self)`

```rust
// 实机路径从 LiveGameClient::team_overview 取镜像位，独立探针可直接设置。
```

### `L1537` — `mod node_class > impl IControl for GraphwarPlane > fn draw(&mut self)`

```rust
// 0x4b5f2c 读 Rc<RefCell<GraphwarBackend>> +0x1f8。只在独立测试时使用导出属性。
```

### `L1546–L1548` — `mod node_class > impl IControl for GraphwarPlane > fn draw(&mut self)`

```rust
// 实参来自原版 `draw_set_transform`（`0x4b607d`，槽 `0x9bc018`）：
// `pos = size × 0.5`、`rotation = 0`、`scale = flip ? (-s,-s) : (s,-s)`，`s = size.x/50`。
// ⚠️ 这条在闸门**之前**（`0x4b607d` < `0x4b614c`）⇒ 无条件发，与原版一致。
```

### `L1555–L1558` — `mod node_class > impl IControl for GraphwarPlane > fn draw(&mut self)`

```rust
// 四个常量全部来自 `graphwar_plane::BOARD_*`（逐位：`.rodata 0x19cc20` / `0x19cf70`
// / `0x1ba598`，两个 `xor` 给的 `false`）——原版 `0x4b61ab` 就画这一条**空心黑框**。
//
// **闸门内**（`0x4b6155..0x4b61ab` 都在 `je 0x4b6a6a` 跳过的那段里）。
```

### `L1577` — `mod node_class > impl IControl for GraphwarPlane > fn draw(&mut self)`

```rust
// 诊断开关。正常对局下父节点只画边框，白底由 AxisDrawer::draw 绘制。
```

### `L1597–L1598` — `mod node_class > impl IControl for GraphwarPlane > fn draw(&mut self)`

```rust
// 闸门关时棋盘框那一条**不发了** ⇒ 计数也要跟着少（`rect_total` 是"发过几条"，
// 既有断言 `rect_total == draw_calls` 只在闸门开时成立，与改前逐值一致）。
```

### `L1606` — `mod node_class > impl IControl for GraphwarPlane > fn draw(&mut self)`

```rust
// 0x4b614f → 0x4b6a6a。对每条线调用 Node::queue_free，然后清空表。
```

### `L1613` — fn obstacle_partial_update_event(&mut self, event: &crate::graphwar_event::GraphwarEvent)
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// Linux 0x4be3e0，0x4b829b 从加圆与挖洞的同一回调传入完整事件。
```

### `L1618` — fn obstacle_manager(&self) -> Option<Rc<RefCell<GraphwarObstacleManager>>>
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// 0x4b843e，空队列不取模块。切换回放后由当前客户端重新取得数据。
```

### `L1631` — fn mount_live_drawers(&mut self) -> bool
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// 控件由 init 挂载，订阅由 ready 建立。这里仅应用播放屏的显示参数。
```

### `L1652` — fn set_axis_mode(&mut self, mode: i64)
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// 切换网格档位并请求重绘。
```

### `L1658` — fn feed_and_sync_transform(&mut self) -> i64
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// 立即喂点、同步当前棋盘几何变换并请求重绘。
```

### `L1672–L1674` — fn begin_live_frame(&mut self, mirror_x: bool)
- Scope: `mod node_class > impl GraphwarPlane`

```rust
// -----------------------------------------------------------------------
// 函数曲线：喂点（原版 `GraphwarPlane::draw` 尾部那段循环，`0x4b6339` → `0x4b69ec`）
// -----------------------------------------------------------------------
```

### `L1681` — fn read_ticks(&self, clock: &GraphwarTickHandler) -> (u32, f64)
- Scope: `mod node_class > impl GraphwarPlane`

```rust
// 0x4b6317、0x4b631a。实机整数和小数时间来自同一个 TickHandler。
```

### `L1695` — fn live_modules(&self) -> Option<Rc<RefCell<GraphwarModuleContainer>>>
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// 原版 0x4b61e5..0x4b62e2。查询当下的客户端，不能让跨局的节点延长旧容器寿命。
```

### `L1716–L1717` — fn retain_lines(&mut self, active: &[i32])
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// Linux 0x4b6354..0x4b64b8。遍历的是抽屉里仍有 Line2D 的键。
/// 即使管理器已经清空，仍需删除那些失去来源的线。
```

### `L1726–L1727` — fn reconcile_replay_seek(&mut self, previous_tick: u32)
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// 分析用跳转可能从同一士兵前一发直接跨到后一发，跳过两者之间的空窗。
/// 按新表在跳转前的时刻检查旧线，只保留贯穿这次跳转的曲线。
```

### `L1732` — fn feed_functions(&mut self) -> i64
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// 0x4b6339..0x4b6a13。先清不在场的键，再逐条借用完整点列，追加和淡出共用同一把锁。
```

### `L1750` — `mod node_class > impl GraphwarPlane > fn feed_functions(&mut self) -> i64`

```rust
// 0x4b6590 lock cmpxchg，0x4b66e9..0x4b66f9 直接取 ptr/len。
```

### `L1768` — `mod node_class > impl GraphwarPlane > fn feed_functions(&mut self) -> i64`

```rust
// 独立探针可在没有客户端的情况下模拟延迟收到 FunctionActive。
```

### `L1790–L1806` — fn on_resized(&mut self)
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// `resized` 信号的处理者（原版名字就是 `on_resized`，`.rodata 0x1c2a7a`）。
///
/// 它是 `#[func]` ⇒ GDScript 也能直接调（验收脚本用它验"树外不会自动触发"）。
///
/// **T102 落码**：原版 `GraphwarPlane::on_resized` = **x86 `0x4bddb0` / arm64 `0x4c3308`**
/// （256 B，`addr_probe.py fde 0x4bddb0` span `0x120`）。调用者复核：
/// `addr_probe.py callers 0x4bddb0` = 3 个 `call rel32`，其中**唯一游戏内**的是
/// `0x4b7b0a`，落在 `ready`（`0x4b7a70`）体内 ⇒ 只有连上 `resized` 才会被调（与
/// `docs/16` §23.3 的"树外 `set_size` 不会触发"一致）。
///
/// 体（**逐位**，见 [`ON_RESIZED_ENGINE_SLOTS`] / [`reset_partial_updates`] 的指令表）：
///
/// ```text
/// size = Control::get_size()                ; 槽 0x9bb000 → thunk 0x8925f0 ('Control','get_size')
/// 3 × child(+0xc8/+0xe0/+0xf8).set_size(size)  ; 槽 0x9bc0c8 → thunk 0x8910e0 ('Control','set_size')
/// partial_updates = vec![FULL_CANVAS_RECT] ; +0x50(cap)/+0x58(ptr)/+0x60(len) 重置
/// ```
```

### `L1818` — impl GraphwarPlane
- Scope: `mod node_class`

```rust
/// 棋盘内部调用，不向 Godot 暴露。
```

### `L1820` — fn update_entities(&mut self)
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// Linux 0x4be270 / arm64 0x4c378c。一次可变借用，只写实体绘制器的 +0x108。
```

### `L1825` — fn clear_state(&mut self)
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// Linux 0x4bded0 / arm64 0x4c3408。借用按顺序释放，随后逐条释放曲线。
```

### `L1827` — `mod node_class > impl GraphwarPlane > fn clear_state(&mut self)`

```rust
// 0x4bdf1d 与 0x4be2a3 是同一操作，前者在原版函数体内展开。
```

### `L1835` — fn apply_update_transform(&mut self, (x, y): (f32, f32), s: f32, flip: bool) -> i64
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// Linux 0x4b6147。对棋盘内的一张表做变换，镜像只改变 x 的符号。
```

### `L1842` — fn sync_live_drawer_sizes(&mut self)
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// Linux 0x4bddb0。严格同步三个 Control。障碍精灵由 update 自行读取棋盘尺寸。
```

### `L1850` — fn has_revealing_function(&self) -> bool
- Scope: `mod node_class > impl GraphwarPlane`

```rust
/// 仅作重绘计数。直接看抽屉的实际游标，最后不足 30 点也应算在内。
```

### `L1870–L1872` — mod tests
- Scope: `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 单测（**不碰引擎**：只钉住「本类用的是哪份常量/算式」）
// ---------------------------------------------------------------------------
```

### `L1886` — fn default_scale_maps_the_board_onto_the_canvas()
- Scope: `mod node_class > mod tests`

```rust
/// 默认缩放取的是 `PX_PER_UNIT`（1000/50 = 20），棋盘框是 50×30 个单位 ⇒ 1000×600 像素。
```

### `L1892` — `mod node_class > mod tests > fn default_scale_maps_the_board_onto_the_canvas()`

```rust
// 棋盘框的角在像素空间里正好是 (0,0) 与 (1000,600)。
```

### `L1902` — fn partial_update_rect_matches_the_hand_computed_pixels()
- Scope: `mod node_class > mod tests`

```rust
/// 脏矩形的换算与手算一致，且**只接受两个 tag**。
```

### `L1905` — `mod node_class > mod tests > fn partial_update_rect_matches_the_hand_computed_pixels()`

```rust
// (5, 5) → (600, 400)；半宽 = ceil(1.5)*20 = 40。
```

### `L1919` — `mod node_class > mod tests > fn partial_update_rect_matches_the_hand_computed_pixels()`

```rust
// 第二个合法 tag 也收。
```

### `L1926` — fn ready_plan_supplies_the_names_the_node_class_uses()
- Scope: `mod node_class > mod tests`

```rust
/// `ready_plan()` 给出的信号名 / 处理者名 / 3 个事件名就是本类用的那几个字符串。
```

### `L1950–L1952` — `mod node_class > mod tests`

```rust
// -----------------------------------------------------------------------
// 曲线喂点：常量与算式（**不碰引擎**）
// -----------------------------------------------------------------------
```

### `L1954` — fn reveal_rate_is_the_bit_exact_rodata_constant()
- Scope: `mod node_class > mod tests`

```rust
/// `30.0` 是从 `.rodata 0x19ef90` 逐位读出来的，不是我方挑的数。
```

### `L1959` — `mod node_class > mod tests > fn reveal_rate_is_the_bit_exact_rodata_constant()`

```rust
// `0x708` = 1800（`0x3be60b` 的 `add $0x708,%edi`）。
```

### `L1964` — fn revealed_points_follows_the_decoded_formula()
- Scope: `mod node_class > mod tests`

```rust
/// `new_len = min(points.len(), trunc(30*(fractional_tick - active_tick)))`（`0x4b67a0`–`0x4b6812`）。
```

### `L1967` — `mod node_class > mod tests > fn revealed_points_follows_the_decoded_formula()`

```rust
// 还没起飞 ⇒ 0（负数走的是 0，不是回绕）。
```

### `L1970` — `mod node_class > mod tests > fn revealed_points_follows_the_decoded_formula()`

```rust
// 起飞 2 个 tick ⇒ 60 点。
```

### `L1972` — `mod node_class > mod tests > fn revealed_points_follows_the_decoded_formula()`

```rust
// 小数部分参与（原版是 f64 乘 30 再截断）。
```

### `L1975` — `mod node_class > mod tests > fn revealed_points_follows_the_decoded_formula()`

```rust
// 满了就封顶（`0x4b6812` 的 `cmovb`）。
```

### `L1977` — `mod node_class > mod tests > fn revealed_points_follows_the_decoded_formula()`

```rust
// NaN / 无穷不 panic。
```

### `L1982` — fn active_predicate_matches_the_decoded_window()
- Scope: `mod node_class > mod tests`

```rust
/// 活跃谓词（`0x3be5f6`–`0x3be611`）：`active_tick < tick` 且 `30*d < len + 1800`。
```

### `L1985` — `mod node_class > mod tests > fn active_predicate_matches_the_decoded_window()`

```rust
// 严格大于：tick == active_tick 不算在场（`jbe`）。
```

### `L1989` — `mod node_class > mod tests > fn active_predicate_matches_the_decoded_window()`

```rust
// 1800 点 = 60 tick 的尾巴：len=100 ⇒ 100+1800=1900 ⇒ d < 1900/30 = 63.33 ⇒ d ≤ 63。
```

### `L1992` — `mod node_class > mod tests > fn active_predicate_matches_the_decoded_window()`

```rust
// 空曲线也有 60 tick 的尾巴（len=0 ⇒ 只留 1800/30 = 60）。
```

### `L1995` — inline: `assert!(is_active_function(143_165_577, 0, 31));`

```rust
// 30*d 回绕为 14
```

### `L2000–L2001` — fn drive_frame_advances_at_the_fixed_60hz_step()
- Scope: `mod node_class > mod tests`

```rust
/// `drive_frame` 的定步逻辑（`0x519840` 的 `add $0xfe502a` = 16_666_666 ns/tick）：
/// 每过一个 tick 周期补 1 个 tick，余数留到下一帧（帧率抖动不会丢/多 tick）。
```

### `L2005` — `mod node_class > mod tests > fn drive_frame_advances_at_the_fixed_60hz_step()`

```rust
// 正好一个周期（用纳秒精确表示，避免 `1.0/60.0` 的 0.67 ns 表示误差）⇒ 1 个 tick、余数 0
```

### `L2008–L2009` — `mod node_class > mod tests > fn drive_frame_advances_at_the_fixed_60hz_step()`

```rust
// 1/60 s 的 f64 表示是 16666666.67 ns ⇒ round **进到** 16666667 ⇒ 余 1 ns
// （原版同样按纳秒记累加器，1 ns 的余数不丢，下一帧会补进去）
```

### `L2011` — `mod node_class > mod tests > fn drive_frame_advances_at_the_fixed_60hz_step()`

```rust
// 一秒 = 1e9 ns ⇒ 60 个 tick（60×16666666 = 999999960）⇒ 余 40 ns
```

### `L2013` — `mod node_class > mod tests > fn drive_frame_advances_at_the_fixed_60hz_step()`

```rust
// 半周期 ⇒ 0 个 tick，余数 = 半个周期
```

### `L2015` — `mod node_class > mod tests > fn drive_frame_advances_at_the_fixed_60hz_step()`

```rust
// 余数跨帧累计：两次半周期 ⇒ 1 个 tick
```

### `L2018` — `mod node_class > mod tests > fn drive_frame_advances_at_the_fixed_60hz_step()`

```rust
// 卡顿保护：一帧最多 600 个，超出把余数清零（不滚雪球）
```

### `L2020` — `mod node_class > mod tests > fn drive_frame_advances_at_the_fixed_60hz_step()`

```rust
// 非有限 / 负数 ⇒ 不动
```

### `L2046` — fn sixty_frames_emit_exactly_one_tick_request()
- Scope: `mod tick_outbox_tests`

```rust
/// 60 帧 1/60 s ⇒ `current_tick` 走到 **60**、且正好一条 `TickRequest`（在 tick=60 那一下）。
```

### `L2059` — `mod tick_outbox_tests > fn sixty_frames_emit_exactly_one_tick_request()`

```rust
// 与 `drive_frame` **同一段 drain**：数完就取走（不再是 `outbox.clear()` 丢弃）。
```

### `L2073–L2077` — fn per_frame_request_sequence_matches_the_old_second_clock()
- Scope: `mod tick_outbox_tests`

```rust
/// 折法**逐位相同**时，`TickRequest` 的**逐帧序列**与改前那台独立时钟（`GwFlowClock` 的
/// `fold_dt_into_ticks`）完全一致 ⇒ 归一成一台时钟**不改变节奏**（P3-3 的判据）。
///
/// 两处折法唯一的差别是"一帧补 tick 的上限"：平面 600（长卡顿保护）、旧实现无上限
/// ⇒ 只在单帧 > 10 s 时分叉；这一条用一帧 100 s 把那个差别也钉住。
```

### `L2083` — `mod tick_outbox_tests > fn per_frame_request_sequence_matches_the_old_second_clock()`

```rust
// 平面那台（改后，唯一一台）
```

### `L2087` — `mod tick_outbox_tests > fn per_frame_request_sequence_matches_the_old_second_clock()`

```rust
// 旧的 `GwFlowClock` 那台（改前）：`fold_dt_into_ticks` 无上限
```
