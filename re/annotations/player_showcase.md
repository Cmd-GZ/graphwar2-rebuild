# Reverse-Engineering Annotations: `src/player_showcase.rs`

- **Baseline source**: `master @ 670cee9f` (`src/player_showcase.rs`)
- **Current location**: `src/player_showcase.rs`
- **Migrated comment lines**: 682 full-line comments (286 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L117`

```rust
//! `player_showcase.rs` —— **玩家名片预览**（原版 `PlayerShowcase`）。
//!
//! # 这个模块是什么
//!
//! 一个 `Control` 派生类，做三件事，每件都能指到指令：
//!
//! | 方法 | 干什么 | 档位 |
//! |---|---|---|
//! | `ready` | 把玩家档案里的**名字**灌进 `PlayerNameLineEdit`，再把该控件的 `text_changed` 连到自己的 `on_text_change` | **观测** |
//! | `on_text_change` | 名字改回来：`name = 新文本` → `save()` → **变更计数器 +1** | **观测** |
//! | `process` | 可见性闸门 + **变更计数器轮询**：变了才 `queue_redraw()` | **观测** |
//! | `draw` | 依次画 **皮肤 → 脸 → 帽子** 三层贴图，铺满自身矩形 | **观测** |
//!
//! 所以它是**角色外观预览**：显示本地玩家的名字与三层外观。
//! 它画的是三张 `Texture2D`——不是多边形、不是 `draw_circle`、不是 `draw_rect`；
//! 三次调用全是 `CanvasItem::draw_texture_rect_full`，`modulate` 恒为 `Color(1,1,1,1)`。
//!
//! # 它跟 `graphwar_color_manager` 没关系（有边界的否定）
//!
//! 任务是"查它跟 `GraphwarColor` / 两张 6 色队色表的关系"。答案：**没有关系**。
//! 本模块 10 个函数（= 引用了 `src/player_showcase.rs` 这个 Location 文件的**全部**函数，
//! 见 [`LOCATIONS`] 的 21 条指令级引用点）的具名被调者**穷举**在 [`CALLEES`] 里，
//! 其中没有任何 `GraphwarColor` / 颜色表 / 队色 / 段位函数；三次绘制的 `modulate`
//! 是 `.rodata 0x19ed00` 的**纯白**常量。
//! 玩家颜色与段位在这条链上的落点是别的模块（`graphwar_player_screen_control` 等），
//! **不在** `player_showcase` 里。
//!
//! # 地址约定
//!
//! * 本文件所有地址是 **ELF 虚地址（vaddr，`objdump` 口径）**；
//! * Ghidra / REA 地址 = 本值 + `0x100000`（**只加一次**，见 [`ghidra`]）；
//! * **arm64** 地址只用于**定名**（2.0.60 的 Android 构建没 strip），绝不当地址用；
//! * `.rodata` 的 vaddr == 文件偏移（本文件用到的两个构建都是），所以字面量可直接按偏移读。
//!
//! # 名字与地址：`name_to_addr.tsv` 的 7 行
//!
//! ```text
//! awk -F'\t' '$1=="player_showcase"' fixtures/name_to_addr.tsv
//! ```
//!
//! | 方法 | x86 | TSV 判定 | 本节处理 |
//! |---|---|---|---|
//! | `draw` | `0x4e5400` | 唯一锚（7 个双向唯一 Location） | **采用**（[`FUNCTIONS`]） |
//! | `ready` | `0x4e6480` | 唯一锚（4 个） | **采用** |
//! | `process` | `0x4e68f0` | 唯一锚（2 个） | **采用** |
//! | `on_text_change` | `0x4efd70` | 唯一锚（2 个） | **采用** |
//! | `__register_constants` | 4 候选 | 歧义 | 定到 `0x4e12e0`，见 [`NAME_BRIDGE_CONFLICTS`]（**推断**：两个 `__register_*` 大小相同，只能按 arm64 符号表顺序对应） |
//! | `__default_virtual_call` | — | 未知 | **不落地**（无 Location ⇒ 无锚） |
//! | `class_id` | — | 未知 | **不落地**，同上 |
//!
//! 那 4 条"唯一锚"是硬的：`src/player_showcase.rs` 一共有 **18 个** `panic::Location`，
//! 两个架构**逐条相同**（[`LOCATIONS`]；`only-arm` / `only-x86` 都为空），
//! 共被 **21 条指令**引用、归属到 **10 个函数**（[`FUNCTIONS`]）——
//! 正好等于 `fixtures/module_map.tsv` 给本模块的 `functions=10 / refs=21`。
//! 两架构的函数集合因此是**双射**，不是"函数大小相近"猜的。
//!
//! ⚠️ 反过来说：**不要**用"大小比"当判据。本模块 `draw` 的 x86/arm64 比值是 1.59，
//! 远高于别处记的 1.03–1.07——原因是 **x86 把三个取贴图函数内联进了 draw**
//! （能直接看到三段 inlined SwissTable 查表），arm64 则保留成 `bl`。
//! 这正好说明"大小相近"既不是必要条件也不是充分条件。
//!
//! # 本章最强的一条证据：`(line, col)` 就是源码结构
//!
//! `Location` 是编译期常量（`{file, line: u32, col: u32}`，24 字节），与指令集无关。
//! 每个 `(line, col)` 通向一个**具体的 panic 出口**，而 panic 的种类能直接从被调符号
//! 读出来（`core::option::unwrap_failed` / `core::cell::panic_already_borrowed` /
//! `core::cell::panic_already_mutably_borrowed` / `core::result::unwrap_failed`）。
//! 于是 `(line, col)` → "这一行在干什么" 是**可证**的：
//!
//! ```text
//!  9:10    #[derive(GodotClass)]（col 10 = `GodotClass` 的 G）
//! 18:129   ready：取 "GraphwarRootNode" 的 Option unwrap
//! 21:132   ready：取 "PlayerNameLineEdit" 的 Option unwrap
//! 22:47    ready：**共享**借用（panic_already_mutably_borrowed）
//! 27:1     #[godot_api] 块 A（__register_methods + __register_constants + 2×__inner_init）
//! 31:129   on_text_change：取 root 的 Option unwrap
//! 33:23    on_text_change：**独占**借用（panic_already_borrowed，计数被置 -1）
//! 37:1     #[godot_api] 块 B（1×__inner_init）
//! 52:132   ready：**第二次**取 "PlayerNameLineEdit" 的 Option unwrap（连线用）
//! 59:133   process：取 root 的 Option unwrap（比另外三处多 4 列 ⇒ 同形语句的另一种前缀）
//! 62:41    process：共享借用
//! 72:129   draw：取 root 的 Option unwrap
//! 76:38 / 77:38 / 78:37   draw：三个共享借用（皮肤 / 脸 / 帽子）
//! 80:39 / 81:39 / 82:38   draw：三个共享借用（三个取贴图调用）
//! ```
//!
//! **76/77/78 与 80/81/82 里"第三行比同组少 1 列"是可证的标识符长度差**：
//! `hat` 比 `skin`/`face` 少一个字符，`get_hat_texture` 比
//! `get_skin_texture`/`get_face_texture` 也少一个字符。
//! 这条判别式被显式编码成 [`borrow_column_signature`] / [`group_column_shortfall`]，
//! `tests/player_showcase.rs` 逐条对拍 —— 于是"78 行是帽子、82 行是取帽子贴图"
//! **不是猜的**。
//!
//! # 10 个函数怎么分
//!
//! 4 个**有真名的方法体**（arm64 `.symtab` 直接给名字与边界，见 [`ARM64_SYMS`]）
//! + 6 个 **gdext 惰性注册驱动**（`#[derive]` / `#[godot_api]` 生成物）。
//! 后者**不实现**：它们不在游戏逻辑里，逐条归属已足够（[`Role`]）。
//!
//! # 落码清单
//!
//! | 原版 | 落在 | 档位 |
//! |---|---|---|
//! | 10 个函数的名 + 地址 + 跨度 | [`OrigFn`] / [`FUNCTIONS`] / [`function_at`] / [`total_anchor_sites`] | 观测 |
//! | arm64 真名与真边界 | [`ARM64_SYMS`] / [`arm_sym`] / [`arm_size_of`] / [`arm_of`] | 观测 |
//! | 18 个 `(line,col)` → panic 种类 | [`LocAnchor`] / [`LOCATIONS`] / [`locations_of`] / [`borrow_sites_of`] | 观测 |
//! | 节点名 / 方法名 / 信号名 | [`NODE_ROOT`] … [`SIGNAL_TEXT_CHANGED_LEN`] + [`literal_pair_ok`] | 观测（`(ptr,len)` 自校验） |
//! | 根节点的两个持有单元 | [`ROOT_PLAYER_CONFIG`] / [`ROOT_TEXTURE_LOADER`] / [`root_unit_writer`] | 观测（写者唯一） |
//! | 玩家档案布局 | [`CFG_NAME`] / [`CFG_SKIN`] / [`CFG_FACE`] / [`CFG_HAT`] / [`CFG_CHANGE_COUNTER`] | 观测（**字段名是推断**） |
//! | `String` 三字布局 | [`StringLayout`] | 观测（`__rust_dealloc` 实参序 + `set_text` 实参序） |
//! | 三次绘制 | [`DrawCall`] / [`draw_plan`] / [`DRAW_ORDER`] / [`DRAW_COLOR_RODATA`] | 观测 |
//! | 变更计数器两条链 | [`Showcase`] / [`ProcessOutcome`] / [`on_text_change_effect`] | 观测 |
//! | 与颜色表无关 | [`CALLEES`] / [`touches_color_manager`] | 观测（有界否定） |
//! | 未解出的 | [`UNKNOWNS`] | 未知 |
//!
//! Godot 运行时调用一律**只写意图结构**：本模块不 `use` 任何 `godot_*` crate，
//! 也不在 Rust 里调引擎 API（`client/` 下那份 `player_showcase.gd` 是**改写**，不是原版源码）。
```

### `L1406–L1518`

```rust
//! [T57 已搬回原版模块] 这里是**原版 原版 `PlayerShowcase` 的 gdext 节点类（`Control` 子类）** 的方法体。
//!
//! 2026-11-27 从 `src/player_showcase.rs` 搬进 `src/player_showcase.rs`：原版把 `#[derive(GodotClass)]`
//! 的 struct 与方法体**写在同一个 `player_showcase.rs` 里**，证据：
//! `panic::Location` 证据：`ready 0x4e6480` → `src/player_showcase.rs:18:129`、`process 0x4e68f0` → `:59:133`、`draw 0x4e5400` → `:77:38`、`on_text_change 0x4efd70` → `:31:129`（`fixtures/name_to_addr_v2.tsv`）。
//!
//! **本仓唯一的结构差异**：原版整个 crate 都是 gdext 扩展（不需要 `cfg`）；本仓 `cargo test`
//! （不带 `gdext-bindings`）必须能编，所以这一层挂在
//! `#[cfg(feature = "gdext-bindings")] mod node_class` 下，由 `pub use node_class::*;` 把对外路径
//! 抬平 ⇒ `crate::player_showcase::<类名>` 这类路径与原版一致。
//!
//! ---
//! 以下是搬运前的原始说明（保留：里面逐条写着与原版的差别与证据档）。
//!
//!
//! # 为什么会有这一份
//!
//! 原版的 `PlayerShowcase` 是**玩家名片预览**（`docs/16-client.md` §22）：四个方法
//! `ready` / `on_text_change` / `process` / `draw`，每件都能指到指令：
//!
//! | 方法 | 原版干什么 | 档位 |
//! |---|---|---|
//! | `ready` | 取 `GraphwarRootNode` → 从 `GraphwarPlayerConfig`（根节点 `+0x16a8`）读**名字** → 灌进 `PlayerNameLineEdit` → **再取一次同一个控件** → `text_changed` 连到自己的 `on_text_change` | **观测**（6 步、两次 `get_node_by_name`） |
//! | `on_text_change` | 名字改回档案（`String::from`）→ `save()` → 变更计数器 **+1** | **观测** |
//! | `process` | `is_visible_in_tree()` 闸门 → 读 `+0xa8` 计数器 → 变了才 `queue_redraw()` | **观测** |
//! | `draw` | 依次画 **皮肤 → 脸 → 帽子** 三层贴图，`draw_texture_rect_full` ×3、`modulate` 恒纯白 | **观测** |
//!
//! `src/player_showcase.rs` 已经把这些复原成纯逻辑（`Showcase::tick` / `draw_plan` /
//! `on_text_change_effect` / `READY_PLAN` / `CFG_*`），但按约定**不碰引擎**。本文件是那层壳：
//!
//! ```text
//! src/player_showcase.rs               纯逻辑：档案字段偏移 / 6 步 ready / 闸门 / 三次绘制
//! src/graphwar_player_config.rs        纯逻辑：GraphwarPlayerConfig（名字 + 三个外观名 + 计数）
//! src/player_showcase.rs ← 本文件：持档案、建控件、真的 draw_texture_rect
//! ```
//!
//! # ⚠️ 一处与任务书不同的地方（按证据改，并说明改了什么）
//!
//! 任务书要求「读配置 + 建 **3 个 `Sprite2D` + 1 个标签**」。按 `docs/16` §22 与
//! `src/player_showcase.rs` 的观测，**原版没有这三个 `Sprite2D`**：它的 `draw` 是
//! `draw_texture_rect_full` ×3 画在**自己**身上（`0x4402b0` / `0x44037c` / `0x440444`），
//! 子节点只有 `ready` 里**取**（不是建）的那个 `PlayerNameLineEdit`。
//! 「三个 `Sprite2D` + 一个名字标签」是**兄弟类 `EntityDrawer`** 的形状（§24），两者被记混了。
//!
//! ⇒ 本类的做法：
//!
//! * **默认路径 = 证据**：`_draw` 里三次 `draw_texture_rect`（`draw_plan` 给的顺序与实参）；
//! * 任务书要的 3 个 `Sprite2D` + 1 个标签**仍然提供**，但作为**显式 opt-in 的演示口**
//!   [`PlayerShowcase::build_demo_children`]（默认不建），并在文件与文档里标明**非原版**。
//!   这样"默认跑起来 == 原版形状"，而"任务书要的那个形状"也有一个可断言的方法。
//!
//! # 与原版的差别（逐条，别当成"已复原"）
//!
//! | 项 | 原版 | 本文件 | 档位 |
//! |---|---|---|---|
//! | 三层贴图 | `GraphwarTextureLoader`（根节点 `+0x16a0`）的三张 `HashMap`，按**外观名**取 | **程序生成的 8×8 纯色 `ImageTexture`**，颜色按层固定（我方选择）；名字**只**决定"这一层有没有"（空名 ⇒ 无贴图 ⇒ 不画，与 `draw_plan` 的 `if let Some(t)` 同构） | 原版**观测**；纯色是**我方选择** |
//! | 档案从哪来 | 根节点 `+0x16a8` 的 `Rc<RefCell<GraphwarPlayerConfig>>`（`INode::init` 建） | 本类直接持一个 [`GraphwarPlayerConfig`] 值（没有 `GraphwarRootNode` 这个节点类） | 原版**观测**；本类**化简** |
//! | `ready` 第 1 步 | `get_node_by_name::<RootNode>("GraphwarRootNode")` + `.expect()` | 真的 `get_node_or_null("GraphwarRootNode")` ⇒ **拿不到**（没有那个节点），记到 `root_lookup_failures` | 原版**观测**；本类**照形状失败** |
//! | `ready` 第 3/5 步 | 两次 `get_node_by_name::<LineEdit>("PlayerNameLineEdit")` + `.expect()`（**为什么两次未知**，`UNKNOWNS`） | 真的查两次；控件由本类在 `ready` 开头**自己建**（场景本来该提供它） | 两次查找**观测**；"自己建"是**我方选择** |
//! | `ready` 第 6 步 | `text_changed` → `on_text_change` | 真连（`TEXT_CHANGED_LINK` 那对名字） | **观测** |
//! | `on_text_change` 的 `save()` | 真写盘（`FileAccess::open` + `store_string` + `close`） | **不写盘**（headless 验收不该有副作用）；只更新内存里的档案 + 计数 | 原版**逐位**；本类**故意省略** |
//! | `process` 闸门 | `is_visible_in_tree()` 为假 ⇒ 直接返回，**连档案都不碰** | 同（闸门在 `Showcase::tick` 里） | **观测** |
//! | 是否读段位 / 队色 | **不读**（有界否定：10 个函数的具名被调者穷举在 `CALLEES`，无颜色表、无段位） | 同（本类**没有**任何段位 / 队色 / 颜色表的东西），见 [`PlayerShowcase::touches_rank`] | **观测**（有界否定） |
//! | 那 3 个 `Sprite2D` + 1 个标签 | **不存在** | 只在 [`PlayerShowcase::build_demo_children`] 里建，**默认不建** | **非原版**（演示） |
//!
//! ⇒ 这个类证明的是「**档案 → 三层贴图 + 计数器闸门**这条链能真的跑起来」，
//! **不是**"名片外观已复原"（贴图是纯色、档案没有磁盘后端、根节点不存在）。
//!
//! # 怎么打开
//!
//! ```text
//! cargo build --release --features gdext-bindings
//! cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
//! godot --headless --path client --import
//! godot --headless --path client --script res://tools/draw_classes_check.gd
//! ```
//!
//! 默认**关闭**：不打开 `gdext-bindings` 时本文件整个不参与编译，crate 仍然零依赖。
//!
//! # 暴露给 GDScript 的契约
//!
//! ```text
//! PlayerShowcase : Control
//!   @export texture_size : int = 8        # 程序生成贴图的边长
//!
//!   player_name() -> String               # 档案 +0x00
//!   skin() / face() / hat() -> String     # 档案 +0x60 / +0x78 / +0x90
//!   change_counter() -> int               # 档案 +0xa8
//!   ready_steps() -> PackedStringArray     # 原版 ready 的 6 步（READY_PLAN，观测）
//!   name_edit_path() -> String             # "PlayerNameLineEdit"（原版字面量）
//!   on_text_change(text: String) -> int    # 对应原版；返回新的 change_counter
//!   set_player_name(text: String) -> int   # 只改档案（不经过控件、不算 on_text_change）
//!   layer_count() -> int                   # 这一帧 draw_plan 会画几层（0..=3）
//!   available_layers() -> PackedInt32Array # 哪几层有贴图（0/1 各一项）
//!   build_demo_children() -> int           # **非原版**：3 个 Sprite2D + 1 个 Label，返回 4
//!   demo_child_count() -> int
//!   touches_rank() -> bool                 # 恒 false（有界否定）
//!   draw_call_count() / drawn_texture_rect_total() / redraw_request_count() -> int
//!   process_call_count() / ready_call_count() / root_lookup_failures() -> int
//! ```
//!
//! # 写这种类必须知道的几条（`docs/16-client.md` §34.4 实测过，这里只记与本类有关的）
//!
//! 1. **`Gd<Node>` 不保活**：`LineEdit` 子节点归**父节点**所有。本类在 `ready` 里建完就
//!    先 `add_child`、再在同一个 `ready` 里**重新查找**（这也是原版第 5 步的形状），
//!    句柄与节点同生共死。
//! 2. **`base_mut()` 是独占借用** ⇒ `_draw` 里画东西那段不能同时写 `self.rect_total`
//!    （`E0499`）；本类在 `base` 的作用域**之后**累加。
//! 3. **`resized` 之类只在 `ready` 里连**（本类不连信号，但 `text_changed` 是 `ready` 里连的）
//!    ⇒ 树外 `set_text` 也会触发（信号连上就行，不要求进树）；这一点验收脚本会区分。
//! 4. **不用写 `set_process(true)`**：实现了 `_process` 的扩展类由 Godot 4.7 自己开。
//! 5. **`draw_*` 只能在 `NOTIFICATION_DRAW` 里调**（引擎侧 `ERR_DRAW_GUARD`）⇒ 改档案之后
//!    只 `queue_redraw()`。
```

## Item & Inline Reverse-Engineering Comments

### `L119–L121`

```rust
// ---------------------------------------------------------------------------
// 0. 文件级常量
// ---------------------------------------------------------------------------
```

### `L123` — const SOURCE_FILE: &str = "src/player_showcase.rs"

```rust
/// 原版源文件名（`panic::Location` 的 `file` 段）。档位：**观测**。
```

### `L126–L128` — const CLASS_NAME: &str = "PlayerShowcase"

```rust
/// 类名（arm64 `.symtab` 的模块路径 `<graphwarrust::player_showcase::PlayerShowcase …>`）。
///
/// 档位：**观测**。⚠️ 类名**字面量**在 `.rodata` 的地址**未解**（见 [`UNKNOWNS`]）。
```

### `L131` — const X86_TARGET: &str = ".reference/steam/2026-08-28/libgraphwarrust.so"

```rust
/// x86 构建（Steam 2026-08-28，sha256 `9a538115…`）。档位：**观测**。
```

### `L134` — const ARM64_TARGET: &str = ".rea-work/apk/arm64/lib/arm64-v8a/libgraphwarrust.so"

```rust
/// arm64 构建（Android 2.0.60，**未 strip**，只用于定名）。档位：**观测**。
```

### `L137` — const GHIDRA_BIAS: u64 = 0x10_0000

```rust
/// Ghidra / REA 地址与 ELF 虚地址的固定差。档位：**观测**（`AGENTS.md` Hard facts）。
```

### `L140` — fn ghidra(vaddr: u64) -> u64

```rust
/// ELF 虚地址 → Ghidra / REA 地址。
```

### `L145–L147`

```rust
// ---------------------------------------------------------------------------
// 1. 函数表：10 个函数（= 引用本文件 Location 的全部函数）
// ---------------------------------------------------------------------------
```

### `L149` — enum Role

```rust
/// 一个函数在**本模块**里的角色。
```

### `L152` — `enum Role`

```rust
/// `IControl::draw` —— 画三层贴图。
```

### `L154` — `enum Role`

```rust
/// `IControl::ready` —— 灌名字 + 连信号。
```

### `L156` — `enum Role`

```rust
/// `IControl::process` —— 可见性闸门 + 计数器轮询。
```

### `L158` — `enum Role`

```rust
/// `PlayerShowcase::on_text_change` —— `#[func]`，写回名字。
```

### `L160` — `enum Role`

```rust
/// `#[derive(GodotClass)]` 生成的类注册闭包（Location `9:10`）。
```

### `L162` — `enum Role`

```rust
/// `#[godot_api]` 生成的 `__register_methods` / `__register_constants`（Location `27:1`）。
```

### `L164` — `enum Role`

```rust
/// `#[godot_api]` 生成的 `__inner_init`（每个注册项一个）。
```

### `L169` — fn label(self) -> &'static str
- Scope: `impl Role`

```rust
/// 中文短名（文档/测试用）。
```

### `L182` — fn is_game_logic(self) -> bool
- Scope: `impl Role`

```rust
/// 是不是游戏逻辑（只有这 4 个有方法体可读；其余是 gdext 样板）。
```

### `L191–L196` — struct OrigFn

```rust
/// 一条函数记录。
///
/// * `x86` / `span` —— Linux 2.0.60 的 vaddr 与"下一个 Ghidra 起点 − 本起点"
///   （起点表是 `analysis/funcstarts_ghidra_va.pkl`，**不是**那份错的 `.eh_frame`）；
/// * `arm64` / `arm_size` —— Android 2.0.60 `.symtab` 给的真边界，**只用于定名与比对**；
/// * `body` —— 真实机器码字节数（能指到收尾 `ret` 时才有值；`None` = 未逐指令定界）。
```

### `L199` — `struct OrigFn`

```rust
/// 原版真名（arm64 `.symtab` 的去 hash 短名；样板函数带 `_` 前缀）。
```

### `L201` — `struct OrigFn`

```rust
/// ELF 虚地址。
```

### `L203` — `struct OrigFn`

```rust
/// Ghidra 起点表跨度（`下一个起点 − 本起点`）。
```

### `L205` — `struct OrigFn`

```rust
/// 真实机器码字节数（`None` = 未逐指令定界）。
```

### `L207` — `struct OrigFn`

```rust
/// arm64 地址（只用于定名）。
```

### `L209` — `struct OrigFn`

```rust
/// arm64 `.symtab` 的 `st_size`。
```

### `L211` — `struct OrigFn`

```rust
/// 本模块里的角色。
```

### `L213` — `struct OrigFn`

```rust
/// 它引用的 `(line, col)`（穷举；来自 `.data.rel.ro` 的 Location 结构体）。
```

### `L218` — fn effective_len(&self) -> u32
- Scope: `impl OrigFn`

```rust
/// 真实字节数：优先 [`OrigFn::body`]，否则退回 Ghidra 跨度。
```

### `L226` — fn anchor_count(&self) -> usize
- Scope: `impl OrigFn`

```rust
/// 引用了几条 Location 指令级引用点。
```

### `L231–L234` — fn size_ratio(&self) -> f64
- Scope: `impl OrigFn`

```rust
/// x86 与 arm64 的字节数比。
///
/// **不是判据**，只作记录：本模块 `draw` 的比值偏大，原因是 x86 把三个
/// 取贴图函数**内联**了（能直接看到三段 inlined SwissTable 查表）。
```

### `L240–L242` — const FUNCTIONS: [OrigFn; 10] = [

```rust
/// **10 个函数**，按 x86 地址升序（= `fixtures/module_map.tsv` 的 `functions=10`）。
///
/// 档位：**观测**（地址由 21 条 Location 引用点归属；arm64 名与边界来自 `.symtab`）。
```

### `L268–L270`

```rust
// 收尾 `ret` 在 `0x4e60be`；`0x4e60bf..0x4e6476` 是**外置冷路径**
// （`lea "Upcast failed…"(47)` + `core::result::unwrap_failed` 等），
// Ghidra 因为没有新起点把它并进了 draw 的跨度。
```

### `L357` — fn function_at(vaddr: u64) -> Option<&'static OrigFn>

```rust
/// 按 vaddr 查记录。档位：**观测**。
```

### `L362` — fn by_role(role: Role) -> Option<&'static OrigFn>

```rust
/// 按角色查记录（`RegisterFns`/`InnerInit` 有多条，返回第一条）。
```

### `L367` — fn method_bodies() -> impl Iterator<Item = &'static OrigFn>

```rust
/// 游戏逻辑的 4 个函数（顺序 = [`FUNCTIONS`] 里出现顺序）。
```

### `L372–L374` — fn total_anchor_sites() -> usize

```rust
/// 21 条 Location 指令级引用点 = 10 个函数 `anchors` 的总长。
///
/// 对拍口径：`fixtures/module_map.tsv` 给本模块 `refs=21`。
```

### `L385–L387`

```rust
// ---------------------------------------------------------------------------
// 2. arm64 真名（2.0.60 的 Android 构建没 strip）
// ---------------------------------------------------------------------------
```

### `L389–L391` — const ARM64_SYMS: [(u64, &str); 12] = [

```rust
/// arm64 `.symtab` 里属于本模块的条目（`(地址, 去 hash 名)`）。
///
/// 档位：**观测**（`readelf -sW … | c++filt | grep player_showcase`）。
```

### `L422–L423` — const ARM64_CLASS_ID: u64 = 0x438088

```rust
/// `class_id` 的 arm64 符号地址（**不在** [`ARM64_SYMS`] 里：56 字节、无 Location）。
/// 档位：**观测**（`.symtab`）；x86 地址**未知**（见 [`UNKNOWNS`]）。
```

### `L426` — const ARM64_CLASS_ID_SLOT: u64 = 0x8b40b0

```rust
/// `class_id` 的缓存槽（`.data.rel.ro`，8 字节 `CLASS_ID`）。档位：**观测**。
```

### `L429` — const ARM64_REGISTRATION_STORAGE: u64 = 0x8b4178

```rust
/// `__registration_storage::STORAGE`（arm64，56 字节对象）。档位：**观测**。
```

### `L432` — fn arm_sym(addr: u64) -> Option<&'static str>

```rust
/// arm64 地址 → 去 hash 名。档位：**观测**。
```

### `L440` — fn arm_size_of(addr: u64) -> Option<u32>

```rust
/// arm64 地址 → `.symtab` 的 `st_size`（从 [`FUNCTIONS`] 的配对里取）。档位：**观测**。
```

### `L448–L449` — fn arm_of(x86: u64) -> Option<u64>

```rust
/// x86 地址 → arm64 地址。档位：**观测**（`RegisterFns` 那一对的左右顺序是**推断**，
/// 见 [`NAME_BRIDGE_CONFLICTS`]）。
```

### `L454–L457` — const ARM64_VIRTUAL_FN: [u64; 3] = [0x43f988, 0x43fa24, 0x43fac0]

```rust
/// arm64 三个 `__virtual_call::virtual_fn` 薄壳（每个虚函数一个）。
///
/// 档位：**观测**（`.symtab` 三个 156 字节函数，且**都不引用任何 Location**）。
/// ⇒ "虚函数 3 个" 与 [`FUNCTIONS`] 里 `ready`/`process`/`draw` 三条**互相独立印证**。
```

### `L460–L462`

```rust
// ---------------------------------------------------------------------------
// 3. 18 个 Location：`(line, col)` → panic 种类
// ---------------------------------------------------------------------------
```

### `L464` — enum PanicKind

```rust
/// panic 出口的种类 —— **直接从被调符号读出来**。
```

### `L467` — `enum PanicKind`

```rust
/// `core::option::unwrap_failed`（arm64 `0x836d74`；x86 `[0x9ba870]`）。
```

### `L469–L470` — `enum PanicKind`

```rust
/// `core::result::unwrap_failed`，消息 47 字节 =
/// `"Upcast failed. This is a bug; please report it."`（gdext `check_rtti`）。
```

### `L472` — `enum PanicKind`

```rust
/// `core::cell::panic_already_mutably_borrowed`（**共享**借用撞上独占借用）。
```

### `L474` — `enum PanicKind`

```rust
/// `core::cell::panic_already_borrowed`（**独占**借用撞上任何借用）。
```

### `L476` — `enum PanicKind`

```rust
/// gdext 样板：`#[derive]`/`#[godot_api]` 生成物自带的 `.unwrap()`。
```

### `L481` — fn label(self) -> &'static str
- Scope: `impl PanicKind`

```rust
/// 中文短名。
```

### `L492` — fn is_borrow(self) -> bool
- Scope: `impl PanicKind`

```rust
/// 是不是借用冲突（⇒ 这一行在借东西，而不是在取节点）。
```

### `L501` — struct LocAnchor

```rust
/// 一条 Location 记录：两个架构**逐字段相同**的编译期常量 + 它的 x86 引用点。
```

### `L504` — `struct LocAnchor`

```rust
/// `Location.line`。
```

### `L506` — `struct LocAnchor`

```rust
/// `Location.col`。
```

### `L508` — `struct LocAnchor`

```rust
/// 引用它的 x86 指令（装载 Location 指针那条）。
```

### `L510` — `struct LocAnchor`

```rust
/// 该指令所属函数的 x86 vaddr。
```

### `L512` — `struct LocAnchor`

```rust
/// 该 Location 通向的 panic 种类。
```

### `L516–L519` — const LOCATIONS: [LocAnchor; 21] = [

```rust
/// **21 条指令级引用点**（去重后是 **18 个** `(line, col)`；`27:1` 被 4 个注册闭包
/// 各引用一次），按 `(line, col)` 升序。
///
/// 档位：**观测**（两侧 `(file,line,col)` 集合完全相同，`only-arm`/`only-x86` 皆空）。
```

### `L670–L673` — fn locations_of(owner: u64) -> impl Iterator<Item = &'static LocAnchor>

```rust
/// 某函数引用的全部 Location。档位：**观测**。
///
/// ⚠️ 这是**指令级**列表：`27:1` 出现 4 次（4 个注册闭包各一条），
/// 所以条数和是 21，**不等于**去重后的 Location 个数 18。
```

### `L678` — fn distinct_location_count() -> usize

```rust
/// 去重后的 `(line, col)` 个数 = **18**。
```

### `L692` — fn borrow_sites_of(owner: u64) -> impl Iterator<Item = &'static LocAnchor>

```rust
/// 某函数里**借用冲突**的 Location（= 该函数在借什么东西）。
```

### `L697–L703` — fn borrow_column_signature() -> [(u32, u32); 6]

```rust
/// `draw` 里 6 个借用点的列号签名 `(76, 77, 78, 80, 81, 82) → (38, 38, 37, 39, 39, 38)`。
///
/// **本节最漂亮的一条判别式**：每组第三行比同组另两行**少 1 列** ——
/// 因为 `hat` 比 `skin`/`face` 少一个字符、`get_hat_texture` 比
/// `get_skin_texture`/`get_face_texture` 少一个字符。
/// ⇒ "78 行 = 帽子、82 行 = 取帽子贴图" 是**推出来的**，不是猜的。
/// 档位：**观测**（列号来自 `.data.rel.ro` 的 `Location.col`）。
```

### `L708` — fn group_column_shortfall() -> (u32, u32)

```rust
/// 两组"第三行少几列"；正常应为 `(1, 1)`。
```

### `L714–L716`

```rust
// ---------------------------------------------------------------------------
// 4. `.rodata` 字面量：节点名 / 方法名 / 信号名
// ---------------------------------------------------------------------------
```

### `L718–L721` — const NODE_ROOT: &str = "GraphwarRootNode"

```rust
/// 根节点名。`.rodata 0x19e490`（x86）/ `0x198660`（arm64）。档位：**观测**。
///
/// 四个方法**全都**用它取同一个节点：`draw`（`0x4e5488`）、`ready`（`0x4e64f6`）、
/// `process`（`0x4e69ac`）、`on_text_change`（`0x4efdf1`）。
```

### `L723` — const NODE_ROOT_LEN: u32 = 16

```rust
/// 上面的长度（指令立即数 `mov w3,#0x10` / `mov edx,0x10`）。档位：**观测**。
```

### `L726` — const NODE_NAME_EDIT: &str = "PlayerNameLineEdit"

```rust
/// 名字输入框节点名。`.rodata 0x1c42ed`（x86）/ `0x19dc5a`（arm64）。档位：**观测**。
```

### `L728` — const NODE_NAME_EDIT_LEN: u32 = 18

```rust
/// 上面的长度。档位：**观测**。
```

### `L731` — const METHOD_ON_TEXT_CHANGE: &str = "on_text_change"

```rust
/// 连到自己的方法名。`.rodata 0x1c42ff`（紧接上一个字面量）。档位：**观测**。
```

### `L733` — const METHOD_ON_TEXT_CHANGE_LEN: u32 = 14

```rust
/// 上面的长度。档位：**观测**。
```

### `L736` — const SIGNAL_TEXT_CHANGED: &str = "text_changed"

```rust
/// 信号名。`.rodata 0x1c430d`（紧接上一个）。档位：**观测**。
```

### `L738` — const SIGNAL_TEXT_CHANGED_LEN: u32 = 12

```rust
/// 上面的长度。档位：**观测**。
```

### `L741–L743` — const LITERAL_RUN: [(u64, &str); 3] = [

```rust
/// 三条字面量在 `.rodata` 里**首尾相接**：`0x1c42ed` → `0x1c42ff` → `0x1c430d`。
///
/// 档位：**观测**（三处 `lea` 的地址差恰好等于前一条的长度：18 / 14）。
```

### `L750` — fn str_len(s: &str) -> u32

```rust
/// `str` 的字节长度（= `.rodata` 那个 `len` 立即数）。
```

### `L755` — fn literal_pair_ok(addr: u64, len: u32, s: &str) -> bool

```rust
/// 一条 `(地址, 长度)` 立即数对能不能自洽：长度对上，且地址对得上 [`LITERAL_RUN`]。
```

### `L760–L762` — fn node_name_ok() -> bool

```rust
/// 本模块四个 `(ptr,len)` 立即数对**全部自校验通过**（`node_name_ok()` 必须为 `true`）。
///
/// 这是名字类结论唯一的硬约束：Godot 侧按 `(类名, 方法名)` 分派，长度错一位就找不到。
```

### `L770–L772`

```rust
// ---------------------------------------------------------------------------
// 5. 它读谁：根节点的两个"持有单元"
// ---------------------------------------------------------------------------
```

### `L774–L783` — const ROOT_PLAYER_CONFIG: usize = 0x16a8

```rust
/// 根节点 `+0x16a8` = `Rc<RefCell<GraphwarPlayerConfig>>`（玩家档案）。档位：**观测**。
///
/// 三条互相独立的判据：
/// 1. 全 `.text` 里 `str [+0x16a8]` **只有一条**（arm64 `0x39a450`），
///    在 `<GraphwarRootNode as INode>::init`（`0x399dd0`）里；写者唯一 ⇒ 这个槽由根节点拥有；
/// 2. 单元形状 = `[0]` 强引用计数（用到前 `+1`）、`[+0x10]` 借用计数
///    （共享借用 `+1`、独占借用被置 `-1`）、`[+0x18]` 载荷 —— 正是
///    `RcInner { strong, weak, RefCell { borrow, value } }`；
/// 3. 载荷上的 `save()` / `set_skin()` / `lock()` 都是
///    `graphwarrust::graphwar_player_config::GraphwarPlayerConfig` 的方法（arm64 `.symtab`）。
```

### `L786–L792` — const ROOT_TEXTURE_LOADER: usize = 0x16a0

```rust
/// 根节点 `+0x16a0` = `Rc<RefCell<GraphwarTextureLoader>>`（贴图缓存）。档位：**观测**。
///
/// 判据：`str [+0x16a0]` 全 `.text` 也只有一条（arm64 `0x39a44c`，同一个 `INode::init`）；
/// 本模块 `draw` 从它取出 `GraphwarTextureLoader` 并调三个 `get_*_texture`；
/// 另外 `EntityDrawer::draw`、`GraphwarSetupControl`、`GraphwarFunctionInput`、
/// `GraphwarLanVBox`、`GraphwarPlayerScreenControl::skin_button_pressed` 也读它
/// ⇒ 它是几个绘制类**共享**的贴图缓存（不是本模块私有）。
```

### `L795–L803` — const ROOT_UNIT_WRITERS: [(u64, &str, u64); 2] = [

```rust
/// 根节点这两个单元的**唯一写入者**。
///
/// 档位：**观测**（全 `.text` 扫 `mem.disp ∈ {0x16a0,0x16a8}` 的写指令，各 1 条；
/// 两条都属于 arm64 `0x399dd0` = `<GraphwarRootNode as INode>::init`）。
///
/// ⚠️ 一条**就地更正**：本模块第一版把这两条 `str` 记成 `GraphwarRootNode::ready`
/// ——那是因为扫描脚本把过长的 trait impl 符号名截断到 95 字符，`…::re_expor` 后面
/// 看不见了。按符号边界复核后是 **`INode::init`**（构造函数里建两个 `Rc<RefCell<…>>`），
/// 语义更合理：两个单元在节点构造时就存在，`ready` 不该是唯一写者。
```

### `L817` — fn root_unit_writer(off: usize) -> Option<&'static str>

```rust
/// 偏移 → 单元写入者名（`None` = 不是这两个单元）。
```

### `L825–L826` — const CFG_NAME: usize = 0x00

```rust
/// 玩家档案里**名字** `String` 的偏移。档位：**观测**
/// （`on_text_change` 覆盖 `载荷+0x00..0x18`；`ready` 把 `载荷+0x08`/`+0x10` 当 `(ptr,len)` 用）。
```

### `L828–L829` — const CFG_SKIN: usize = 0x60

```rust
/// 皮肤 `String`。`set_skin` 在 arm64 `0x392c54` 用 `ldr x1,[x21,#0x60]!` 取旧值的
/// `cap`、`str q0,[x21]` 写新值 ⇒ 这个偏移上的字段就是 `set_skin` 写的那个。档位：**观测**。
```

### `L831` — const CFG_FACE: usize = 0x78

```rust
/// 脸 `String`（= `CFG_SKIN + 0x18`）。档位：**观测**（`draw` 第二个 `(ptr,len)` 对）。
```

### `L833` — const CFG_HAT: usize = 0x90

```rust
/// 帽子 `String`（= `CFG_FACE + 0x18`）。档位：**观测**（`draw` 第三个 `(ptr,len)` 对）。
```

### `L835–L839` — const CFG_CHANGE_COUNTER: usize = 0xa8

```rust
/// 变更计数器（`u32`）：`on_text_change` 里 `+1`，`process` 里轮询它。档位：**观测**。
///
/// 真值：arm64 `0x448e40..0x448e54` `ldr w8,[cell+0xc0]`（= 载荷 `+0xa8`）
/// → `add w8,w8,#1` → `str`；`new` 里 `str wzr,[sp,#0xa8]` 清 0；
/// `set_skin`/`set_face`/`set_hat` 三个方法也都 `+1`。
```

### `L841–L842` — const CFG_LOCK_FLAG: usize = 0xac

```rust
/// 锁定位（`bool`，单字节）：`lock()` 写 `0`，`set_skin` 读它决定要不要把新值
/// 同时写进"原始"槽。**本模块不读它**。档位：**观测**。
```

### `L845–L848` — const UNIT_PAYLOAD: usize = 0x18

```rust
/// 单元头 → 载荷的固定偏移（`RcInner` 的 `strong`/`weak` + `RefCell` 的 `borrow`）。
///
/// 于是"单元 + 偏移"与"载荷 + 偏移"差 `0x18`：`draw` 读 `cell+0x80` 就是
/// `CFG_SKIN` 的 `ptr` 位（`0x60 + 0x08 + 0x18 = 0x80`）。
```

### `L850` — const UNIT_BORROW: usize = 0x10

```rust
/// 单元内的借用计数偏移（共享 `+1` / 独占 `-1`）。档位：**观测**。
```

### `L852` — const EXCLUSIVE_BORROW_MARK: i64 = -1

```rust
/// `bind_mut()` 把借用计数写成这个值（`-1`）。档位：**观测**（arm64 `0x448dfc` `mov x8,#-1`）。
```

### `L855–L858` — const DEFAULT_SKIN: &str = "yellow"

```rust
/// 档案的三个默认外观名（`GraphwarPlayerConfig::new` 写进去的字面量）。
///
/// 档位：**观测**（arm64 `0x39152c..0x3915a4`：6 字节 `yellow`、
/// 12 字节 `regular_eyes`、14 字节 `soldier_helmet`；两组 ⇒ "原始"三槽 + "当前"三槽）。
```

### `L860` — const DEFAULT_FACE: &str = "regular_eyes"

```rust
/// 默认脸。见 [`DEFAULT_SKIN`]。
```

### `L862` — const DEFAULT_HAT: &str = "soldier_helmet"

```rust
/// 默认帽。见 [`DEFAULT_SKIN`]。
```

### `L865` — const DEFAULT_LENS: (u32, u32, u32) = (

```rust
/// 三个默认值的长度（`new` 里的 `mov w0,#0x6 / #0xc / #0xe`）。档位：**观测**。
```

### `L872–L883` — struct StringLayout

```rust
/// Rust `String` 在本二进制里的三字布局：**(cap, ptr, len)**，24 字节。
///
/// 档位：**观测**，两条独立判据：
/// * **释放序**：`on_text_change` 的 `0x448e14`–`0x448e24` 先
///   `ldr x1,[x19,#0x18]!`（非零才释放）再 `ldr x0,[x20,#0x20]`，然后
///   `__rust_dealloc(x0, x1, 1)` ⇒ `x1` 是 **size/cap**、`x0` 是 **ptr**；
/// * **使用序**：`ready` 把 `[cell+0x20]`,`[cell+0x28]`（= 载荷 `+0x08`/`+0x10`）
///   当 `(&str)` 的 `(ptr, len)` 传给 `LineEdit::set_text`。
///
/// ⇒ 载荷 `+0x00` = cap、`+0x08` = ptr、`+0x10` = len。
/// ⚠️ `Vec`/`String` 的字段序在 `repr(Rust)` 下**不保证**；若照搬常见的
/// "ptr, cap, len" 会把 `len` 读成 `cap`（这个二进制的 `cap` 恰好在前）。
```

### `L888` — const CAP: usize = 0x00
- Scope: `impl StringLayout`

```rust
/// `cap` 在字段内的偏移。
```

### `L890` — const PTR: usize = 0x08
- Scope: `impl StringLayout`

```rust
/// `ptr` 在字段内的偏移。
```

### `L892` — const LEN: usize = 0x10
- Scope: `impl StringLayout`

```rust
/// `len` 在字段内的偏移。
```

### `L894` — const SIZE: usize = 0x18
- Scope: `impl StringLayout`

```rust
/// 一个 `String` 占几个字节。
```

### `L897` — fn slots(base: usize) -> (usize, usize, usize)
- Scope: `impl StringLayout`

```rust
/// 从载荷基点 `base` 起，一个 `String` 三字的位置。
```

### `L902` — fn ptr_len(base: usize) -> (usize, usize)
- Scope: `impl StringLayout`

```rust
/// 当这个字段被当 `&str` 用时，`(ptr, len)` 的实际偏移。
```

### `L908–L910`

```rust
// ---------------------------------------------------------------------------
// 6. 贴图加载器：三张表（皮肤 / 脸 / 帽子各一张）
// ---------------------------------------------------------------------------
```

### `L912` — enum TextureKind

```rust
/// 一张贴图表属于哪一类外观。
```

### `L915` — `enum TextureKind`

```rust
/// 皮肤。
```

### `L917` — `enum TextureKind`

```rust
/// 脸。
```

### `L919` — `enum TextureKind`

```rust
/// 帽子。
```

### `L924` — fn getter(self) -> &'static str
- Scope: `impl TextureKind`

```rust
/// 取图方法名（**原版真名**，arm64 `.symtab`）。档位：**观测**。
```

### `L933` — fn arm_getter(self) -> u64
- Scope: `impl TextureKind`

```rust
/// getter 的 arm64 地址。档位：**观测**。
```

### `L942–L943` — fn map_ctrl(self) -> usize
- Scope: `impl TextureKind`

```rust
/// Linux draw 从 Rc 起点读 ctrl，含 0x18 的引用计数与借用字段。
/// Android getter 从加载器本体读表内 +0x18 的 items，数值相同，含义不同。
```

### `L952` — fn map_hasher(self) -> usize
- Scope: `impl TextureKind`

```rust
/// 从加载器本体起算的 hasher 字段偏移（Android 三个 getter）。
```

### `L961` — fn map_buckets(self) -> usize
- Scope: `impl TextureKind`

```rust
/// 从加载器本体起算的 ctrl 指针偏移，mask 紧跟在 +8。
```

### `L970` — fn label(self) -> &'static str
- Scope: `impl TextureKind`

```rust
/// 中文名。
```

### `L980` — const TEXTURE_KINDS: [TextureKind; 3] = [

```rust
/// 三张表按绘制分层顺序的排列。
```

### `L987` — fn texture_kind_of_map(off: usize) -> Option<TextureKind>

```rust
/// Linux draw 中从 Rc 起算的 ctrl 槽偏移 → 贴图种类。
```

### `L995–L997`

```rust
// ---------------------------------------------------------------------------
// 7. `ready`：两取节点 + 一灌名字 + 一连接
// ---------------------------------------------------------------------------
```

### `L999` — enum ReadyStep

```rust
/// `ready` 的一步。
```

### `L1002` — `enum ReadyStep`

```rust
/// `GraphwarNodes::get_node_by_name(self, "GraphwarRootNode")` + `.expect()`（`18:129`）。
```

### `L1004` — `enum ReadyStep`

```rust
/// 从根节点 `+0x16a8` 的载荷上取名字（共享借用，`22:47`）。
```

### `L1006` — `enum ReadyStep`

```rust
/// `get_node_by_name::<LineEdit>(self, "PlayerNameLineEdit")` + `.expect()`（`21:132`）。
```

### `L1008` — `enum ReadyStep`

```rust
/// `LineEdit::set_text(名字)`。
```

### `L1010` — `enum ReadyStep`

```rust
/// **再**取一次 `PlayerNameLineEdit` + `.expect()`（`52:132`）。
```

### `L1012` — `enum ReadyStep`

```rust
/// `Callable::from_object_method(self, "on_text_change")` → `connect("text_changed", …)`。
```

### `L1016–L1020` — const READY_PLAN: [ReadyStep; 6] = [

```rust
/// `ready` 的意图结构（**观测**：每一步都对应 arm64 `0x4408d8..0x440ba8` 的一段）。
///
/// 两次取同一个 `PlayerNameLineEdit` 是**事实**（两个不同的
/// `get_node_by_name::<LineEdit>` 调用 + 两个不同的 Option unwrap：`21:132` / `52:132`），
/// 不是抄错。**为什么**取两次未知（见 [`UNKNOWNS`]）。
```

### `L1030–L1033` — const TEXT_CHANGED_LINK: (&str, &str) = (SIGNAL_TEXT_CHANGED, METHOD_ON_TEXT_CHANGE)

```rust
/// 连线的三元组：`edit.connect("text_changed", Callable::from_object_method(self, "on_text_change"))`。
///
/// 档位：**观测**（arm64 `0x440b2c` 取 `"on_text_change"`(14) →
/// `Callable::from_object_method` → `0x440b58` 取 `"text_changed"`(12) → `Object::connect`）。
```

### `L1036` — fn ready_step_label(step: ReadyStep) -> &'static str

```rust
/// 一步的中文说明（文档/测试用）。
```

### `L1048–L1050`

```rust
// ---------------------------------------------------------------------------
// 8. `process`：可见性闸门 + 变更计数器
// ---------------------------------------------------------------------------
```

### `L1052–L1056` — struct Showcase

```rust
/// 本类的状态：**只有一个 `u32`** —— 上一次看到的变更计数器，偏移 `+0x18`。
///
/// 档位：**观测**（`process` 里 `ldr w8,[x19,#0x18]` 与 `str w21,[x19,#0x18]`；
/// 初值 `0` 与 `GraphwarPlayerConfig` 的 `+0xa8 = 0` 一致 ⇒ "刚进场景不重画"）。
/// 字段名 `last_counter` 是**推断**（代码里只能看到"存这里再比"）。
```

### `L1059` — `struct Showcase`

```rust
/// 上一次触发重画的计数器值。
```

### `L1064` — const LAST_COUNTER_OFFSET: usize = 0x18
- Scope: `impl Showcase`

```rust
/// 实例里这个字段的偏移。档位：**观测**。
```

### `L1067` — fn new() -> Self
- Scope: `impl Showcase`

```rust
/// 初值 `0`（= gdext 的零初始化）。
```

### `L1072–L1076` — fn gate(visible_in_tree: bool) -> bool
- Scope: `impl Showcase`

```rust
/// `process` 的第一道闸门：`CanvasItem::is_visible_in_tree()`。
///
/// 档位：**观测**（arm64 `0x440d6c` `bl …::is_visible_in_tree` + `cbz w0,<ret>`；
/// x86 `0x4e692f` `call [0x9bc168]` + `test al,al` + `je <ret>`）。
/// ⇒ **不可见时 `process` 直接返回**，连档案都不碰。
```

### `L1081–L1082` — fn should_redraw(&self, counter: u32) -> bool
- Scope: `impl Showcase`

```rust
/// 计数器变了要不要重画。档位：**观测**（arm64 `0x440e48`：`ldr w21,[cell+0xc0]`
/// = 载荷 `+0xa8`；`ldr w8,[x19,#0x18]`；`cmp`；`b.eq <跳过重画>`）。
```

### `L1087–L1090` — fn note_redrawn(&mut self, counter: u32)
- Scope: `impl Showcase`

```rust
/// 重画之后把计数器记下来。
///
/// **顺序是观测的**：`base_mut()` + `queue_redraw()` 在前，
/// `str w21,[x19+0x18]` 在 `0x440e8c` 之后。
```

### `L1095–L1098` — fn tick(&mut self, visible_in_tree: bool, counter: u32) -> ProcessOutcome
- Scope: `impl Showcase`

```rust
/// `process` 一帧的完整意图：可见性 → 读计数器 → 变了就要求 `queue_redraw`。
///
/// `counter` 由调用方从档案里读出（[`CFG_CHANGE_COUNTER`]）；
/// 真正的 `queue_redraw()` 属于 Godot 运行时，本模块只返回 [`ProcessOutcome`]。
```

### `L1111` — enum ProcessOutcome

```rust
/// `process` 一帧的三种结局。
```

### `L1114` — `enum ProcessOutcome`

```rust
/// 不在树上可见 ⇒ 直接返回（不读档案）。
```

### `L1116` — `enum ProcessOutcome`

```rust
/// 计数器没变 ⇒ 什么都不做。
```

### `L1118` — `enum ProcessOutcome`

```rust
/// 计数器变了 ⇒ `queue_redraw()`。
```

### `L1122–L1124`

```rust
// ---------------------------------------------------------------------------
// 9. `draw`：三层贴图
// ---------------------------------------------------------------------------
```

### `L1126` — struct Rect2

```rust
/// 一个矩形（Godot `Rect2`，4 个 `f32`）。
```

### `L1129` — `struct Rect2`

```rust
/// 左上角 x。
```

### `L1131` — `struct Rect2`

```rust
/// 左上角 y。
```

### `L1133` — `struct Rect2`

```rust
/// 宽。
```

### `L1135` — `struct Rect2`

```rust
/// 高。
```

### `L1140–L1144` — fn from_size(w: f32, h: f32) -> Self
- Scope: `impl Rect2`

```rust
/// 从控件尺寸造矩形：**原点恒为 `(0,0)`**，尺寸就是 `Control::get_size()`。
///
/// 档位：**观测**（x86 `0x4e5cc3` `mov QWORD [rsp+0x108],0x0` = 原点清零；
/// `0x4e5ccf`/`0x4e5cd8` 把 `get_size()` 的 `xmm0`/`xmm1` 存到 `+0x110`/`+0x114`
/// = `size.x`/`size.y`；arm64 `0x440248` 同形）。
```

### `L1155` — type Color = [f32; 4]

```rust
/// 绘制用的颜色（Godot `Color`，RGBA 四个 `f32`）。本模块只用**纯白**。
```

### `L1158–L1162` — const DRAW_COLOR_RODATA: u64 = 0x19ed00

```rust
/// 纯白：`.rodata 0x19ed00`。档位：**观测**（x86 `0x4e5d2d`
/// `movdqa xmm0,[rip…] # 19ed00`；arm64 `0x440284` `fmov v0.4s,#1.0`）。
///
/// ⚠️ 与 `docs/16-client.md` §19.7 里 `GraphwarLongPressAnimation::draw` 第 2 次绘制
/// **同一个地址**（`0x19ed00`）—— 两个模块共用一个"白"。
```

### `L1165` — const WHITE: Color = [1.0, 1.0, 1.0, 1.0]

```rust
/// 纯白颜色值。见 [`DRAW_COLOR_RODATA`]。
```

### `L1168–L1178` — struct DrawCall

```rust
/// 一次 `CanvasItem::draw_texture_rect_full`。
///
/// 档位：**观测**。五个实参逐个可指：
///
/// | 实参 | 值 | 证据 |
/// |---|---|---|
/// | `texture` | `Some(t)` 才画 | `Option` 判别（arm64 `cmp x24,#1`） |
/// | `rect` | [`Rect2::from_size`] | `get_size()` 的两个 `f32` |
/// | `tile` | `false` | `mov w3,wzr` / `xor ecx,ecx` |
/// | `modulate` | [`WHITE`] | `.rodata 0x19ed00` / `fmov 1.0` |
/// | `transpose` | `false` | `mov w5,wzr` / `xor r9d,r9d` |
```

### `L1181` — `struct DrawCall`

```rust
/// 画哪一层。
```

### `L1183` — `struct DrawCall`

```rust
/// 铺开的矩形。
```

### `L1185` — `struct DrawCall`

```rust
/// Godot 的 `tile` 实参（恒 `false`）。
```

### `L1187` — `struct DrawCall`

```rust
/// Godot 的 `modulate` 实参（恒 [`WHITE`]）。
```

### `L1189` — `struct DrawCall`

```rust
/// Godot 的 `transpose` 实参（恒 `false`）。
```

### `L1193–L1198` — const DRAW_ORDER: [TextureKind; 3] = [

```rust
/// 三层的绘制顺序：**皮肤 → 脸 → 帽子**（后画的盖住先画的）。档位：**观测**。
///
/// 判据：arm64 三次 `bl draw_texture_rect_full` 在 `0x4402b0`/`0x44037c`/`0x440444`，
/// 与之配对的取图调用分别是 `get_skin_texture`(`0x440174`) /
/// `get_face_texture`(`0x4401b0`) / `get_hat_texture`(`0x4401ec`)。
/// x86 侧同序（`0x4e5d77` / `0x4e5e91` / `0x4e5f97` 三个 GOT 绘制调用）。
```

### `L1205–L1209` — fn draw_plan(w: f32, h: f32, available: [bool; 3]) -> Vec<DrawCall>

```rust
/// 给定控件尺寸与"哪几层有贴图"，算出这一帧要发的绘制调用。
///
/// `available[i]` 对应 [`DRAW_ORDER`][i]；`false` 的层**不画**（`if let Some(t)`）。
/// 没有贴图时返回空表：**本模块不画任何"缺省占位"**——`draw` 里没有
/// `draw_rect`/`draw_circle`/`draw_string`，见 [`CALLEES`]。
```

### `L1229–L1231` — fn touches_color_manager() -> bool

```rust
/// 本模块**没有**读玩家颜色 / 段位 / 队色：绘制只有三次贴图 + 一个白 modulate。
///
/// 档位：**观测**（有界否定：10 个函数的具名被调者穷举在 [`CALLEES`] 里）。
```

### `L1236–L1238`

```rust
// ---------------------------------------------------------------------------
// 10. `on_text_change`：写回 + 存档 + 计数 +1
// ---------------------------------------------------------------------------
```

### `L1240` — struct TextChangeEffect

```rust
/// `on_text_change(new_text)` 造成的效果。
```

### `L1243` — `struct TextChangeEffect`

```rust
/// 写进档案的名字（`String::from(GString)`，覆盖 [`CFG_NAME`] 那 24 字节）。
```

### `L1245` — `struct TextChangeEffect`

```rust
/// 是否调了 `GraphwarPlayerConfig::save()`（**是**）。
```

### `L1247` — `struct TextChangeEffect`

```rust
/// 变更计数器的增量（**+1**）。
```

### `L1251–L1259` — fn on_text_change_effect(new_text: &str) -> TextChangeEffect

```rust
/// `on_text_change` 的语义：`name = 新文本` → `save()` → `counter += 1`。
///
/// 档位：**观测**（arm64 `0x448e04` `String::from(GString)` →
/// `0x448e28..0x448e34` 覆盖载荷 `+0x00..0x18` →
/// `0x448e3c` `GraphwarPlayerConfig::save(&载荷.名字)` →
/// `0x448e40..0x448e54` `[载荷+0xa8] += 1`）。
///
/// ⚠️ 顺序是"**先存档、再加计数**"：`save()` 拿到的已经是新名字，
/// 但计数器在**返回之后**才变 ⇒ 同一帧里 `process` 还看不到变化。
```

### `L1268–L1270`

```rust
// ---------------------------------------------------------------------------
// 11. 具名被调者（有界否定用）
// ---------------------------------------------------------------------------
```

### `L1272–L1275` — const CALLEES: [&str; 12] = [

```rust
/// 本模块 10 个函数**全部**具名被调者（arm64 `.symtab` 逐条给出）。
///
/// 档位：**观测**。这张表就是"它跟颜色表无关"的边界：
/// 没有任何 `graphwar_color_manager` 条目，也没有"段位 / 队色"函数。
```

### `L1291` — const TEXTURE_GETTERS_USED: [&str; 3] = [

```rust
/// 本模块用到的三个取图方法（`GraphwarTextureLoader` 另外三个方法不在本模块）。
```

### `L1298–L1300`

```rust
// ---------------------------------------------------------------------------
// 12. `name_to_addr.tsv` 的冲突登记
// ---------------------------------------------------------------------------
```

### `L1302–L1304` — const NAME_BRIDGE_CONFLICTS: [(&str, &str, &str); 3] = [

```rust
/// `fixtures/name_to_addr.tsv` 三条"非唯一锚"的处置。
///
/// 档位：**观测（前两条）/ 推断（第三条的左右顺序）**。
```

### `L1332` — fn conflict(name: &str) -> Option<&'static (&'static str, &'static str, &'static str)>

```rust
/// 按方法名查冲突登记。
```

### `L1337–L1339`

```rust
// ---------------------------------------------------------------------------
// 13. 未解出的（照实写）
// ---------------------------------------------------------------------------
```

### `L1341` — const UNKNOWNS: [&str; 6] = [

```rust
/// 本节**没有**解出来的东西。档位：**未知**（每条都写清缺哪份证据）。
```

### `L1363` — const DOC_SECTIONS: [&str; 3] = [

```rust
/// 本模块依赖的文档小节（**不要另抄一份**）。
```

### `L1370–L1372`

```rust
// ---------------------------------------------------------------------------
// 14. 复现（不依赖本节结论，任何人可重跑）
// ---------------------------------------------------------------------------
```

### `L1374–L1395` — const REPRO: &str = "readelf -sW $ARM | c++filt | grep player_showcase; \

```rust
/// 复现命令（写成常量，避免 `docs` 与代码各写一份而走样）。
///
/// 档位：**观测**（`readelf`/`objdump`/`llvm-objdump` 都是只读工具）。
///
/// ```text
/// SO=.reference/steam/2026-08-28/libgraphwarrust.so
/// ARM=.rea-work/apk/arm64/lib/arm64-v8a/libgraphwarrust.so
///
/// # 1) 真名与真边界（x86 被 strip，arm64 没有）
/// readelf -sW $ARM | c++filt | grep player_showcase
///
/// # 2) 10 个函数 + 18 个 Location（工具会做两侧双射）
/// ../.venv/bin/python tools/name_bridge.py module player_showcase
///
/// # 3) 四个方法体逐条（x86 用 objdump；arm64 要 llvm-objdump 才有符号名）
/// objdump -d -M intel --start-address=0x4e5400 --stop-address=0x4e60bf $SO
/// llvm-objdump -d --no-show-raw-insn --demangle \
///   --start-address=0x43fe7c --stop-address=0x4408d8 $ARM
///
/// # 4) 「写者唯一」：扫 .text 里 disp == 0x16a0 / 0x16a8 的写指令
/// #    → 各 1 条，都在 GraphwarRootNode::ready（arm64 0x39a44c / 0x39a450）
/// ```
```

### `L1401–L1403` — mod node_class

```rust
// ===========================================================================
// 原版方法体：原版 `PlayerShowcase` 的 gdext 节点类（`Control` 子类）（T57 从 `src/player_showcase.rs` 搬回）
// ===========================================================================
```

### `L1536` — const DEFAULT_TEXTURE_SIZE: i32 = 8
- Scope: `mod node_class`

```rust
/// 程序生成贴图的默认边长（像素）。**我方选择**（原版贴图在 pck 里）。
```

### `L1539–L1541` — const LAYER_COLORS: [(f32, f32, f32, f32); 3] = [
- Scope: `mod node_class`

```rust
/// 三层贴图的纯色（RGBA，`0..=1`）。**我方选择**：原版是 `GraphwarTextureLoader` 里的真贴图。
///
/// 顺序与 [`ps::DRAW_ORDER`]（皮肤 → 脸 → 帽子）一致。
```

### `L1543` — inline: `(0.93, 0.76, 0.62, 1.0),`

```rust
// 皮肤
```

### `L1544` — inline: `(1.00, 1.00, 1.00, 1.0),`

```rust
// 脸
```

### `L1545` — inline: `(0.20, 0.32, 0.62, 1.0),`

```rust
// 帽子
```

### `L1548–L1551` — fn solid_texture(edge: i32, rgba: (f32, f32, f32, f32)) -> Option<Gd<Texture2D>>
- Scope: `mod node_class`

```rust
/// 把 `(r, g, b, a)` 填成 `edge × edge` 的纯色 `ImageTexture`。
///
/// 与 `entity_drawer.rs::solid_texture` 是同一个做法（没有抽公共函数：
/// 那个文件不在本批的可改清单里，抽出去就得动它）。
```

### `L1578` — fn layer_index(kind: TextureKind) -> usize
- Scope: `mod node_class`

```rust
/// `TextureKind` → [`LAYER_COLORS`] 的下标（按 [`ps::DRAW_ORDER`] 的位置，不按判别值）。
```

### `L1586` — fn appearance_name(config: &GraphwarPlayerConfig, kind: TextureKind) -> &str
- Scope: `mod node_class`

```rust
/// 档案里的某个外观名（皮肤 / 脸 / 帽子）。
```

### `L1595` — struct PlayerShowcase
- Scope: `mod node_class`

```rust
/// `PlayerShowcase`：玩家名片预览（`Control` 子类）。
```

### `L1601` — `mod node_class > struct PlayerShowcase`

```rust
/// 程序生成贴图的边长（像素）。
```

### `L1605–L1608` — `mod node_class > struct PlayerShowcase`

```rust
/// 玩家外观档案（独立模式回退用；真场景模式下优先使用 `live_config`）。
///
/// 默认值 = [`ps::DEFAULT_SKIN`] / [`ps::DEFAULT_FACE`] / [`ps::DEFAULT_HAT`]
/// （`GraphwarPlayerConfig::new` 写进去的三条字面量，**观测**），名字留空。
```

### `L1611` — `mod node_class > struct PlayerShowcase`

```rust
/// 真场景模式下从 `GraphwarRootNode` 借来的共享玩家档案句柄。
```

### `L1614` — `mod node_class > struct PlayerShowcase`

```rust
/// 真场景模式下从 `GraphwarRootNode` 借来的共享贴图加载器句柄。
```

### `L1617` — `mod node_class > struct PlayerShowcase`

```rust
/// `process` 的闸门状态：只有**一个** `u32`（原版 `+0x18`）。
```

### `L1620` — `mod node_class > struct PlayerShowcase`

```rust
/// 本次实例有没有已经建过 `PlayerNameLineEdit`（`ready` 幂等）。
```

### `L1623` — `mod node_class > struct PlayerShowcase`

```rust
/// `_draw` 被引擎调用过几次。
```

### `L1625` — `mod node_class > struct PlayerShowcase`

```rust
/// 累计发出过几条 `draw_texture_rect`。
```

### `L1627` — `mod node_class > struct PlayerShowcase`

```rust
/// `_process` 被引擎调用过几次。
```

### `L1629` — `mod node_class > struct PlayerShowcase`

```rust
/// `_ready` 被引擎调用过几次。
```

### `L1631` — `mod node_class > struct PlayerShowcase`

```rust
/// 计数器变了 ⇒ `queue_redraw()` 的次数。
```

### `L1633` — `mod node_class > struct PlayerShowcase`

```rust
/// `ready` 第 1 步（找 `GraphwarRootNode`）失败过几次——本类**一定**失败（没有那个节点）。
```

### `L1635` — `mod node_class > struct PlayerShowcase`

```rust
/// `build_demo_children` 建了几个（0 = 没建）。
```

### `L1642` — `mod node_class > impl IControl for PlayerShowcase > fn init(base: Base<Control>) -> Self`

```rust
// 档案默认值 = `GraphwarPlayerConfig::new(load())` 的兜底形状：三个默认外观名 + 计数 0。
```

### `L1669–L1675` — fn ready(&mut self)
- Scope: `mod node_class > impl IControl for PlayerShowcase`

```rust
/// `_ready`：照 [`ps::READY_PLAN`] 的 6 步走（顺序**观测**）。
///
/// * 真场景模式（树内存在 `GraphwarRootNode`）：直接借用根节点的共享 `GraphwarPlayerConfig`
///   与 `GodotTextureLoader`，通过 `GraphwarNodes::get_node_by_name` 查找真实的
///   `PlayerNameLineEdit`，写入初始名并连接 `text_changed` → `on_text_change`；
/// * 独立测试模式（无 `GraphwarRootNode`，例如 `draw_classes_check.gd`）：保留回退行为
///   （`root_lookup_failures += 1`、自建本地 `PlayerNameLineEdit`、纯色贴图、不写盘）。
```

### `L1711` — `mod node_class > impl IControl for PlayerShowcase > fn ready(&mut self)`

```rust
// 独立模式回退：场景树中无 `GraphwarRootNode`（例如 `draw_classes_check.gd`）。
```

### `L1735–L1738` — fn process(&mut self, _delta: f64)
- Scope: `mod node_class > impl IControl for PlayerShowcase`

```rust
/// `_process`：原版 `PlayerShowcase::process`。
///
/// 闸门 + 计数器轮询整个在 [`ps::Showcase::tick`] 里（不可见 ⇒ `NotVisible`，
/// 计数器没变 ⇒ `Unchanged`，变了 ⇒ `QueueRedraw`）。
```

### `L1754–L1757` — fn draw(&mut self)
- Scope: `mod node_class > impl IControl for PlayerShowcase`

```rust
/// `_draw`：原版 `PlayerShowcase::draw` —— 皮肤 → 脸 → 帽子**三层贴图**。
///
/// 真场景模式下从 `GraphwarRootNode` 的 `GodotTextureLoader` 查真 `Texture2D`；
/// 独立测试模式下回退为纯色程序生成贴图。没有贴图的层**不画**。
```

### `L1814–L1816` — fn ensure_name_edit(&mut self)
- Scope: `mod node_class > impl PlayerShowcase`

```rust
/// 建 / 复用名字输入框 `PlayerNameLineEdit`（原版是场景提供的，本类自己建）。
///
/// 名字**取原版字面量** [`ps::NODE_NAME_EDIT`]，长度也是原版记的 18。
```

### `L1829` — fn lookup_name_edit(&self) -> Option<Gd<LineEdit>>
- Scope: `mod node_class > impl PlayerShowcase`

```rust
/// 按名字查一次 `PlayerNameLineEdit`（原版 `get_node_by_name::<LineEdit>`）。
```

### `L1837` — fn available_flags(&self) -> [bool; 3]
- Scope: `mod node_class > impl PlayerShowcase`

```rust
/// 三层里哪几层有贴图（空外观名 ⇒ 没贴图 ⇒ `draw_plan` 不画那一层）。
```

### `L1846` — fn texture_for(&self, kind: TextureKind) -> Option<Gd<Texture2D>>
- Scope: `mod node_class > impl PlayerShowcase`

```rust
/// 懒建某一层的程序生成贴图（`None` = 没有贴图，那一层不画）。
```

### `L1855–L1856` — fn on_text_change(&mut self, text: GString)
- Scope: `mod node_class > impl PlayerShowcase`

```rust
/// Linux 0x448e40。共享档案先更新名字和存档，再递增计数。
/// Godot 调用不返回计数。独立检查节点只模拟档案变更。
```

### `L1867–L1868` — `mod node_class > impl PlayerShowcase > fn on_text_change(&mut self, text: GString)`

```rust
// 原版更新 `name` → `save()` → 回绕递增 `change_counter`，不直接调 `queue_redraw()`
// （重画由 `process` 轮询 `change_counter` 变化触发）。
```

### `L1879–L1881` — mod tests
- Scope: `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 单测（**不碰引擎**：只钉住「本类用的是哪份常量/算式」）
// ---------------------------------------------------------------------------
```

### `L1887` — fn draw_order_is_skin_face_hat_and_colors_are_distinct()
- Scope: `mod node_class > mod tests`

```rust
/// 绘制顺序是**皮肤 → 脸 → 帽子**（后画的盖住先画的），三层颜色互不相同。
```

### `L1902` — fn draw_plan_is_three_white_rects_filling_the_control()
- Scope: `mod node_class > mod tests`

```rust
/// 三次绘制铺满自身矩形、`tile` / `transpose` 恒 false、`modulate` 恒纯白（`0x19ed00`）。
```

### `L1915` — `mod node_class > mod tests > fn draw_plan_is_three_white_rects_filling_the_control()`

```rust
// 缺一层就不画那一层（`if let Some(t)`）。
```

### `L1922` — fn process_outcome_follows_the_visibility_gate_and_counter()
- Scope: `mod node_class > mod tests`

```rust
/// `process` 的三道闸门：不可见 ⇒ 不碰档案；没变 ⇒ 不动；变了 ⇒ 要重画。
```

### `L1934` — fn text_change_updates_name_saves_and_increments()
- Scope: `mod node_class > mod tests`

```rust
/// `on_text_change` 的语义：名字改了、存档**真的**发生、计数器 +1（顺序：先存档再加计数）。
```

### `L1941` — `mod node_class > mod tests > fn text_change_updates_name_saves_and_increments()`

```rust
// 本类用回绕加法（原版 `add w8,w8,#1`）。
```

### `L1945` — fn default_appearance_names_come_from_the_pure_module()
- Scope: `mod node_class > mod tests`

```rust
/// 档案三个默认外观名就是 `GraphwarPlayerConfig::new` 写进去的那三条字面量。
```

### `L1961` — fn the_module_never_touches_rank_or_team_colors()
- Scope: `mod node_class > mod tests`

```rust
/// 有界否定：本模块**不读**段位 / 队色。本类的 `touches_rank()` 就是这一条的直接映射。
```

### `L1969` — fn ready_plan_and_node_names_are_the_original_literals()
- Scope: `mod node_class > mod tests`

```rust
/// `ready` 的 6 步与两个节点名都是原版字面量（长度也照原版记的）。
```
