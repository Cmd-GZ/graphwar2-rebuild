# Reverse-Engineering Annotations: `src/graphwar_player_screen_control.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_player_screen_control.rs`)
- **Current location**: `src/graphwar_player_screen_control.rs`
- **Migrated comment lines**: 372 full-line comments (197 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L82`

```rust
//! `graphwar_player_screen_control.rs` —— **玩家页（自定义名字 / 皮肤 / 脸 / 帽子）控制器**
//! Linux 8 个带行号入口和 2 个无项目行号的容器助手。原版执行见
//! `tools/player_grid_oracle.py` 和 `fixtures/player_grid_truth.jsonl`。
//!
//! # 一页结论
//!
//! 1. **它就是写 `GraphwarPlayerConfig` 的地方。** 三个按钮回调分别调
//!    `GraphwarPlayerConfig::set_skin` / `set_face` / `set_hat`（arm64 `.symtab`
//!    具名 `bl`，一一对应，见 [`BUTTON_ACTIONS`]）。这直接回答了"玩家页改外观时谁改档案"。
//! 2. 另三个函数 `lock()` / `pending()` / `unlock()` 只做**可见性**：
//!    取 `SkinBlock` 与 `PendingBlock` 两个节点、各调一次 `CanvasItem::set_visible`。
//! 3. `load_items()` 为 15 个皮肤分配裸按钮，为 15 张脸与 27 顶帽子各调用一次
//!    `load` 和 `instantiate_as`（两处调用点共执行 42 次），再设置图标与
//!    `set_expand_icon` / `Control::set_mouse_filter` / `set_force_pass_scroll_events`。
//!    它把 `load_skins` / `load_faces` / `load_hats` **全部内联**进来
//!    （arm64 侧只剩三个 `::{{closure}}` 符号，见 [`INLINED_LOADERS`]）。
//! 4. `update_buttons_background()` 取 `FacesVbox` / `HatsVbox`，
//!    再用 `GraphwarTextureLoader::get_skin_texture` 给每个按钮刷底色
//!    —— 这就是 `docs/16` §7.5 "Faces / Hats 的底色 = 当前皮肤"的**实现位置**。
//!
//! # 函数体（T45 落码：**8/8**，见本文件 §7）
//!
//! 下面 8 个原版函数**此前只有登记（`fixtures/function_coverage.tsv` 判 `F3 register-only`）**，
//! T45 按地址逐个读反汇编后落码，每个函数体第一行给 vaddr、正文里逐步给指令地址：
//!
//! | 函数 | vaddr | 落码后能指到的东西 |
//! |---|---|---|
//! | [`GraphwarPlayerScreenControl::load_items`] | `0x4f57d0` | 场景 `res://shop_button_entry.tscn`（`esi=0x1c`）、子节点 `Button`（`r8d=6`）、三个容器名与长度、三条 `call 0x4f7bb0`、收尾 `call 0x4f8050` |
//! | [`GraphwarPlayerScreenControl::hat_button_pressed`] | `0x4f77a0` | `call *[0x9bb6e0] → 0x417c70`（`set_hat`） |
//! | [`GraphwarPlayerScreenControl::face_button_pressed`] | `0x4f7870` | `call *[0x9bb6e8] → 0x417d50`（`set_face`） |
//! | [`GraphwarPlayerScreenControl::skin_button_pressed`] | `0x4f7940` | `→0x417e20`（`set_skin`）、取 `GraphwarRootNode`（`r8d=0x10`）、再 `call 0x4f8050` |
//! | [`GraphwarPlayerScreenControl::update_buttons_background`] | `0x4f8050` | 贴图表空则早退（`cmp qword [rcx+0x168],0`）、`FacesVbox`→`HatsVbox` 两条 `call 0x4f8330` |
//! | [`GraphwarPlayerScreenControl::lock`] | `0x4f8850` | `SkinBlock`=`1`（`0x4f88da`）、`PendingBlock`=`0`（`0x4f8955`） |
//! | [`GraphwarPlayerScreenControl::pending`] | `0x4f8ad0` | `SkinBlock`=`0`（`0x4f8b62`）、`PendingBlock`=`1`（`0x4f8bdd`） |
//! | [`GraphwarPlayerScreenControl::unlock`] | `0x4f8990` | 两个块都 `0`（`0x4f8a22` / `0x4f8a9d`） |
//!
//! 可见性、节点名和调用顺序为观测。静态表逐位比较范围见 [`VBOXES`]。
//! 使用同一控制器处理离线测试和实机操作，Godot 接口位于 `_scaffold/player_screen_host.rs`。
//!
//! # 8 个可归属函数（`fixtures/name_to_addr.tsv` 的 8 条 `唯一锚`）
//!
//! 每条的 join 都是**双向唯一**的 `(file, line, col)` 锚，所以"名字 ↔ x86 地址"这一跳可信。
//!
//! | # | 函数 | x86 vaddr | size | 锚（`src/graphwar_player_screen_control.rs:line:col`） |
//! |---|---|---|---|---|
//! | 1 | `load_items` | `0x4f57d0` | `0x1fa0` | `113:39` + 8 条内联锚（135/139/156/159/165/183/186/192） |
//! | 2 | `skin_button_pressed` | `0x4f7940` | `0x270` | `118:28`、`120:118`、`123:68` |
//! | 3 | `face_button_pressed` | `0x4f7870` | `0xd0` | `127:28` |
//! | 4 | `hat_button_pressed` | `0x4f77a0` | `0xd0` | `131:28` |
//! | 5 | `update_buttons_background` | `0x4f8050` | `0x2e0` | `230:113`、`233:111` |
//! | 6 | `lock` | `0x4f8850` | `0x140` | `252:107`、`255:113` |
//! | 7 | `pending` | `0x4f8ad0` | `0x140` | `260:107`、`263:113` |
//! | 8 | `unlock` | `0x4f8990` | `0x140` | `268:107`、`271:113` |
//!
//! Android 的 `insert_button_in_vbox`（0x44fa48）对应 Linux 0x4f7bb0，
//! `update_buttons_background_in_vbox`（0x450020）对应 0x4f8330。
//! 加载三个分组的闭包由真实按钮订阅记录交叉核对。
//!
//! # 结构体（偏移 = 观测，字段名 = 推断）
//!
//! 8 个带行号函数的第一个实参 `%rdi` 指向控制器：
//!
//! | 偏移 | 内容 | 判据 |
//! |---|---|---|
//! | `+0x00` | `Rc<RefCell<GraphwarPlayerConfig>>` | `mov rbp,[rdi]` → `[rbp+0x10]` 借用计数检查 / `[rbp+0x18]` 载荷；三个 `set_*` 通过它写档案 |
//! | `+0x08` | `Weak<RefCell<Self>>` | `0x4f58fc` 读出，订阅闭包持有，`0x4f7770` 等交给 `0x3d10e0` |
//! | `+0x10` / `+0x18` | 一个**两字宽**句柄，两半各自做非零检查，作为 `get_node_by_name` 的查找起点 | `lock`/`unlock`/`pending` 只读这两处；`skin_button_pressed` 用它找 `GraphwarRootNode` |
//!
//! ⇒ 与 `docs/16` §22.9 的根节点字段表**不冲突**：根节点 `+0x16a8` 持有**同一个** `Rc` 的
//! 一份克隆，而本模块把这个 `Rc` 克隆**缓存在自己身上**（`+0x00`）。所以"写档案"这一步
//! 既有 `.text` 里唯一的 `str [+0x16a8]`（在 `GraphwarRootNode::INode::init`），
//! 也有本模块 `+0x00` 这条读路径。
//!
//! # 地址约定
//!
//! 本文件一律用 **ELF 虚地址（vaddr）**；Ghidra / REA 地址 = 本文件地址 + `0x100000`。
//! arm64 侧的地址（`0x44xxxx`）来自 2.0.60 arm64 的 `.symtab`，**与 x86 地址不是同一空间**。
//!
//! # 证据档位
//!
//! `观测` = 能指到具体指令 / 具体符号；`推断` = 有依据但没证；`未知` = 没解出来。
//! 末尾 [`unknowns`] 照实列出没解出来的部分。
```

## Item & Inline Reverse-Engineering Comments

### `L84–L86`

```rust
// ---------------------------------------------------------------------------
// 1. 8 个可归属函数
// ---------------------------------------------------------------------------
```

### `L88` — const MODULE_PATH: &str = "src/graphwar_player_screen_control.rs"

```rust
/// 本模块的源文件名（与原版 `panic::Location` 的 `file` 字段逐字节相同）。
```

### `L91` — const FN_LOAD_ITEMS: u64 = 0x4f_57d0

```rust
/// `load_items`：**造按钮**的主函数。`0x1fa0` 字节，内联了三个 `load_*`。**观测**。
```

### `L94` — const FN_HAT_BUTTON_PRESSED: u64 = 0x4f_77a0

```rust
/// `hat_button_pressed`：帽子按钮回调。**观测**（锚 `131:28`）。
```

### `L97` — const FN_FACE_BUTTON_PRESSED: u64 = 0x4f_7870

```rust
/// `face_button_pressed`：脸按钮回调。**观测**（锚 `127:28`）。
```

### `L100` — const FN_SKIN_BUTTON_PRESSED: u64 = 0x4f_7940

```rust
/// `skin_button_pressed`：皮肤按钮回调。**观测**（锚 `118:28`）。
```

### `L103` — const FN_UPDATE_BUTTONS_BACKGROUND: u64 = 0x4f_8050

```rust
/// `update_buttons_background`：按当前皮肤刷按钮底色。**观测**（锚 `230:113`）。
```

### `L106` — const FN_LOCK: u64 = 0x4f_8850

```rust
/// `lock`：锁住外观（`SkinBlock` 显示、`PendingBlock` 隐藏）。**观测**（锚 `252:107`）。
```

### `L109` — const FN_UNLOCK: u64 = 0x4f_8990

```rust
/// `unlock`：解锁外观（两个块都隐藏）。**观测**（锚 `268:107`）。
```

### `L112` — const FN_PENDING: u64 = 0x4f_8ad0

```rust
/// `pending`：内购挂起（`SkinBlock` 隐藏、`PendingBlock` 显示）。**观测**（锚 `260:107`）。
```

### `L115` — const BUTTONS_PER_ROW: usize = 3

```rust
/// 一行最多几个按钮：`insert_button_in_vbox` 里 `cmp x0,#3 / b.lo`（arm64 `0x44fb28`）。**观测**。
```

### `L118` — const ATTRIBUTED: [(&str, u64, u32); 8] = [

```rust
/// 8 个可归属函数的 `(名字, x86 vaddr, size)`，**按 x86 地址升序**。
```

### `L130` — const ATTRIBUTED_FUNCS: usize = 8

```rust
/// 归属本模块的函数数（= `coverage_matrix` 的 `orig_funcs`）。**观测**。
```

### `L133–L137` — const ANCHOR_LINES: [(u32, u32); 22] = [

```rust
/// 本模块 22 个 `panic::Location` 结构体覆盖的源码行列（去重、升序）。
///
/// 档位：**观测**（`tools/loc_xrefs.py` 从 `.rela.dyn` 的 addend 解出，逐条可复算）。
/// 这些行列是**同一份源文件内的行号**，因此可以用来反推源文件的分节：
/// 113 → 118 → 120 → 123 → 127 → 131 → 135…192 → 230/233 → 252/255 → 260/263 → 268/271。
```

### `L163–L168` — fn lines_of(col: u32) -> Vec<u32>

```rust
/// 某一行出现的次数（用来判断"哪几行是同一段内联代码在各调用点的重复实例"）。
///
/// 例：`118:28` / `120:118` / `123:68` 是 `skin_button_pressed` 里
/// `borrow_mut()` / `unwrap()` / 借用计数溢出检查三处 panic；`135/139`、`156/159`、
/// `183/186` 三对则分别是 `load_skins` / `load_faces` / `load_hats` 的对应三处，
/// 被内联进 `load_items` 后各留一份 ⇒ `load_items` 的锚点最多（9 条）。
```

### `L177–L179`

```rust
// ---------------------------------------------------------------------------
// 2. 三个按钮回调 → 三个 `GraphwarPlayerConfig` setter（本节最强的一条证据）
// ---------------------------------------------------------------------------
```

### `L181–L193` — enum ConfigField

```rust
/// 三个按钮回调各自改档案里的哪个字段。
///
/// 档位：**观测**。判据有两条，互相独立：
///
/// * **arm64 具名被调者**（`bl` 解析到符号名）：`skin_button_pressed` 的唯一业务调用是
///   `graphwarrust::graphwar_player_config::GraphwarPlayerConfig::set_skin`，
///   `face_button_pressed` → `set_face`，`hat_button_pressed` → `set_hat`；
/// * **x86 调用点**（三处都是 `call *[.data.rel.ro 槽]`，槽的 `R_X86_64_RELATIVE`
///   addend 解出真实入口）：
///   `0x9bb6e0 → 0x417c70`、`0x9bb6e8 → 0x417d50`、`0x9bb6f0 → 0x417e20`，
///   三个函数体内分别写 `+0x90`（帽）/ `+0x78`（脸）/ `+0x60`（皮肤）并
///   `inc dword [rbx+0xa8]`（变更计数器 +1）—— 与 `docs/16` §22.9 的
///   `GraphwarPlayerConfig` 字段表**逐字段吻合**。
```

### `L196` — `enum ConfigField`

```rust
/// 皮肤（`+0x60`，默认 `yellow`）。
```

### `L198` — `enum ConfigField`

```rust
/// 脸（`+0x78`，默认 `regular_eyes`）。
```

### `L200` — `enum ConfigField`

```rust
/// 帽子（`+0x90`，默认 `soldier_helmet`）。
```

### `L205` — fn offset(self) -> u32
- Scope: `impl ConfigField`

```rust
/// 该字段在 `GraphwarPlayerConfig` 里的字节偏移（**观测**，见 `docs/16` §22.9）。
```

### `L214` — fn default_value(self) -> &'static str
- Scope: `impl ConfigField`

```rust
/// 该字段的默认值（`GraphwarPlayerConfig::new` 写的字面量）。**观测**。
```

### `L223` — fn setter(self) -> &'static str
- Scope: `impl ConfigField`

```rust
/// 对应的 setter 名（arm64 符号名最后一段）。**观测**。
```

### `L233` — struct ButtonAction

```rust
/// 一次"点按钮 → 改档案"的入口。
```

### `L236` — `struct ButtonAction`

```rust
/// 回调函数名。
```

### `L238` — `struct ButtonAction`

```rust
/// 回调的 x86 vaddr。
```

### `L240` — `struct ButtonAction`

```rust
/// 它写的档案字段。
```

### `L242` — `struct ButtonAction`

```rust
/// x86 侧那三个 setter 的入口（`.data.rel.ro` 槽的 addend）。
```

### `L244` — `struct ButtonAction`

```rust
/// 承载 setter 地址的 `.data.rel.ro` 槽。
```

### `L248–L252` — const BUTTON_ACTIONS: [ButtonAction; 3] = [

```rust
/// 三个按钮回调 → 三个 setter。见 [`ButtonAction`] 的档位说明。
///
/// ⚠️ **推断**（不是观测）：x86 侧这三个 setter 是**经槽间接调用**的，不是 `call rel32`。
/// 槽被 `R_X86_64_RELATIVE` 静态写入，所以 addend 就是真实入口——这一步是观测；
/// 但"为什么走间接调用"（`#[godot_api]` 方法表？`OnceLock` 初始化？）**未知**。
```

### `L277` — fn field_of_callback(fn_addr: u64) -> Option<ConfigField>

```rust
/// 按回调地址查它改哪个字段。
```

### `L285` — fn field_of_setter(setter_addr: u64) -> Option<ConfigField>

```rust
/// 按 setter 入口反查字段。
```

### `L293–L295`

```rust
// ---------------------------------------------------------------------------
// 3. lock / pending / unlock：只动可见性
// ---------------------------------------------------------------------------
```

### `L297–L300` — const BLOCKS: [&str; 2] = ["SkinBlock", "PendingBlock"]

```rust
/// 玩家页右列下半屏的两个"块"（`docs/16` §2.1 的 `.tscn` 台账里已登记）。
///
/// `SkinBlock` = "Support the game / Unlocking skins also removes all ads / Unlock"；
/// `PendingBlock` = "Pending…"。原版**桌面端两个都不显示**（真帧那一格是纯底色）。
```

### `L303–L312` — enum BlockState

```rust
/// 三个状态函数各自把两个块置成什么可见性。
///
/// 档位：**观测**。判据是 x86 里那 6 条 `call *0x9ba978`，其 `%esi` 取自
/// `xor %esi,%esi`（= 0）或 `mov $0x1,%esi`（= 1）：
///
/// | 函数 | `SkinBlock` | `PendingBlock` | 指令地址（`%esi` 的来源） |
/// |---|---|---|---|
/// | `lock` `0x4f8850` | `1` | `0` | `0x4f88da` / `0x4f8955`（`xor`） |
/// | `pending` `0x4f8ad0` | `0`（`xor`） | `1` | `0x4f8b62` / `0x4f8bdd` |
/// | `unlock` `0x4f8990` | `0`（`xor`） | `0`（`xor`） | `0x4f8a22` / `0x4f8a9d` |
```

### `L315` — `enum BlockState`

```rust
/// 未解锁：显示"买断"块，隐藏"挂起"块。
```

### `L317` — `enum BlockState`

```rust
/// 内购挂起：隐藏"买断"块，显示"挂起"块。
```

### `L319` — `enum BlockState`

```rust
/// 已解锁：两个块都隐藏。
```

### `L324` — fn visibility(self) -> [bool; 2]
- Scope: `impl BlockState`

```rust
/// 该状态下两个块的可见性，**顺序与二进制里的调用顺序一致**（先 `SkinBlock` 后 `PendingBlock`）。
```

### `L327` — `impl BlockState > fn visibility(self) -> [bool; 2]`

```rust
// 0x4f8850: SkinBlock=1, PendingBlock=0
```

### `L329` — `impl BlockState > fn visibility(self) -> [bool; 2]`

```rust
// 0x4f8ad0: SkinBlock=0, PendingBlock=1
```

### `L331` — `impl BlockState > fn visibility(self) -> [bool; 2]`

```rust
// 0x4f8990: SkinBlock=0, PendingBlock=0
```

### `L336` — fn blocks(self) -> [(&'static str, bool); 2]
- Scope: `impl BlockState`

```rust
/// `(块名, 可见)` 对，便于直接对拍。
```

### `L342` — fn fn_addr(self) -> u64
- Scope: `impl BlockState`

```rust
/// 该状态对应的函数地址。
```

### `L351` — fn from_fn_addr(addr: u64) -> Option<BlockState>
- Scope: `impl BlockState`

```rust
/// 由函数地址反查状态。
```

### `L360–L372` — const SET_VISIBLE_SLOT: u64 = 0x9b_a978

```rust
/// `call *0x9ba978(node, bool)` 里那个 GOT 槽。**观测（地址）+ 推断（语义）**。
///
/// **就地更正一条旧结论**：`docs/14-turn.md` §9.3 / `docs/16-client.md` §15.9 曾把
/// `0x9ba978`、`0x9baa10` 登记为"引擎侧成员名未知，需要运行时读 GOT"。
/// 本轮不需要运行时了——
///
/// * 槽的 `R_X86_64_RELATIVE` addend = `0x8ab200`（一个 gdext 生成的方法包装，
///   与 `draw_arc` 的包装 `0x8abca0` 同一段），**观测**；
/// * 本模块 `lock`/`unlock`/`pending` 是**唯一**一类"取 2 个节点 + 各调一次
///   `0x9ba978` + 只传 bool"的函数；同一批函数在 arm64 侧具名 `bl` 全部是
///   `CanvasItem::set_visible`（×2，逐条解出）⇒ `0x9ba978` = `CanvasItem::set_visible`
///   的 GOT 槽。**推断（强）**，缺的证据：`0x8ab200` 体内那条
///   `GDExtensionInterfaceObjectMethodBindPtrcall` 的 method bind 名字。
```

### `L375` — const SET_VISIBLE_WRAPPER: u64 = 0x8a_b200

```rust
/// `0x9ba978` 槽指向的包装函数地址（`R_X86_64_RELATIVE` addend）。**观测**。
```

### `L378–L380`

```rust
// ---------------------------------------------------------------------------
// 4. 节点名（观测：`.rodata` 字面量 + 长度立即数）
// ---------------------------------------------------------------------------
```

### `L382–L386` — const NODE_NAMES: [(&str, usize); 6] = [

```rust
/// 本模块 8 个函数里 `get_node_by_name` 用过的节点名与长度。
///
/// 档位：**观测**（`lea rcx` + 紧随的 `mov r8d,<len>`）。
/// 全部经 `graphwar_nodes` 的 `get_node_by_name::<T>` 取得——见 `src/graphwar_nodes.rs`
/// 的 `NAMES_BY_ACCESSOR`（这里只重复本模块真正用到的那几条，便于自校验）。
```

### `L396` — const NODES_BY_FUNC: [(&str, &[&str]); 6] = [

```rust
/// 某个函数用到的节点名（**观测**）。
```

### `L406–L411` — const NODE_ACCESSORS_USED: [u64; 3] = [0x3a_afa0, 0x3a_b190, 0x3a_b590]

```rust
/// 本模块用的 `graphwar_nodes` 单态化（x86 vaddr）。
///
/// 档位：**观测**（`call rel32`）。三个不同的 `T`：
/// `0x3a_afa0`（容器类，实参全是 `*Vbox` + 容器）、`0x3a_b190`（控件类，实参是
/// `*Grid`/`*Block`/`FireContainer`）、`0x3a_b590`（`GraphwarRootNode`）。
/// ⚠️ `T` 的确切类型**未知**（见 `src/graphwar_nodes.rs` 的 unknowns 第 1 条）。
```

### `L414–L416`

```rust
// ---------------------------------------------------------------------------
// 5. 被内联的三个 loader + 两个无锚函数
// ---------------------------------------------------------------------------
```

### `L418–L424` — const INLINED_LOADERS: [(&str, u64, u32); 3] = [

```rust
/// 三个 `load_*` 只剩 `::{{closure}}` 符号 ⇒ 外层已被内联进 [`FN_LOAD_ITEMS`]。
///
/// 档位：**观测**。arm64 `.symtab` 里 `GraphwarPlayerScreenControl` 的 14 个符号中，
/// `load_skins` / `load_faces` / `load_hats` 只有 `28_$u7b$$u7b$closure$u7d$$u7d$`
/// （即 `::{{closure}}`）各一份、都 52 字节。这也解释了为什么
/// `fixtures/name_to_addr.tsv` 给它们标"未知 — 该函数不引用任何 panic::Location"：
/// **它们没有独立函数体了**。
```

### `L431–L432` — const LOADER_LINES: [(&str, u32); 3] = [

```rust
/// 观测。逐个移除三个容器，Linux 原版依次报告 135:103、156:103、183:102。
/// 缺商品贴图另报 139:74、159:74、186:73。缺条目内的 Button 报 165:64、192:64。
```

### `L439–L440` — const UNANCHORED_ARM64: [(&str, u64, u32); 3] = [

```rust
/// `name_to_addr.tsv` 曾登记歧义的 Android 符号。执行证据见
/// `tools/player_grid_oracle.py`，Linux 分别为 0x4f7bb0、0x4f8330、0x4f57d0。
```

### `L447–L449`

```rust
// ---------------------------------------------------------------------------
// 6. 具名被调者（arm64 `.symtab`，逐条解出）
// ---------------------------------------------------------------------------
```

### `L451–L454` — const GAME_CALLEES: [(&str, &[&str]); 6] = [

```rust
/// 某个函数调用过的**游戏内**函数（arm64 `bl` 解析到 `graphwarrust::…` 符号）。
///
/// 档位：**观测**。godot/gdext/alloc/panic 那些基础被调者已滤掉（它们只说明"形状"，
/// 不说明业务）。完整清单见 `docs/16-client.md` §26.3。
```

### `L495–L497` — const LOAD_ITEMS_GODOT_CALLS: [&str; 8] = [

```rust
/// `load_items` 用到的 gdext 侧"造控件"调用（**观测**，说明它是**造按钮**的那一个）。
///
/// 这些不是游戏自己的模块，但决定了这个函数在源码里的角色，所以单列。
```

### `L509–L517`

```rust
// ---------------------------------------------------------------------------
// 7. 函数体（T45 落码：8/8）
//
// 每个函数第一行注释 = **x86 vaddr + 档位**。落码口径：
// 控制流 / 节点名 / 长度立即数 / 可见性实参 / 调用顺序全部照反汇编；
// **Godot 侧的动作**（`get_node` / `set_visible` / `set_button_icon`）经
// [`PlayerScreenHost`] 交给宿主，原版那些调用点都写在各方法注释里。
// 本文件不模拟 Godot，也不复制 `client/` 的仿制品逻辑（`AGENTS.md` §0 第 4 条）。
// ---------------------------------------------------------------------------
```

### `L519–L520` — const SHOP_BUTTON_ENTRY_SCENE: &str = "res://shop_button_entry.tscn"

```rust
/// `load_items` 里 `godot_core::tools::save_load::load` 的实参。**观测**：
/// `0x4f5fe9 mov esi,0x1c`（= 28 = 本串字节数）+ `0x4f5fee lea rdi,[0x1c4545]` → `0x4de050`。
```

### `L523–L524` — const BUTTON_CHILD: &str = "Button"

```rust
/// 每个条目里取子节点 `Button`。**观测**：`0x4f60e1 lea rcx,[0x1c4561]` + `0x4f60d6 mov r8d,6`
/// → `0x3ad570`（`Node::get_node` 一类的单态化）。
```

### `L527` — const SKINS_VBOX: &str = "SkinsVbox"

```rust
/// `SkinsVbox`：`load_items` 第一个容器。**观测**（`0x1c4567` + `mov r8d,9`）。
```

### `L529` — const FACES_VBOX: &str = "FacesVbox"

```rust
/// `FacesVbox`：`load_items` 第二个容器、`update_buttons_background` 第一个。**观测**（`0x1c44bb` + `mov r8d,9`）。
```

### `L531` — const HATS_VBOX: &str = "HatsVbox"

```rust
/// `HatsVbox`：第三 / 第二个容器。**观测**（`0x19f0b0` + `mov r8d,8`）。
```

### `L534–L540` — const VBOXES: [VboxSpec; 3] = [

```rust
/// 三张表落进哪个容器 + 容器名的长度立即数 + 条目名表。
///
/// * 容器名与长度：**观测**（上面三个常量各自的 `lea` + `mov r8d,<len>`）；
/// * **顺序**（Skins → Faces → Hats）：**观测** —— `load_items` 里三次
///   `get_node_by_name` 的地址升序跟三次 `0x4f7bb0` 调用点（`0x4f5d1b` / `0x4f6359` / `0x4f6a20`）同序；
/// * 条目名表：**逐位** —— 跨 Linux / Android arm64 / Windows 三份 2.0.60 二进制 `.data.rel.ro`/`.rdata`
///   静态 `&[&str]` 表逐字节一致（Skins 15、Faces 15、Hats 27）。
```

### `L547` — struct VboxSpec

```rust
/// 一个"容器 + 它的条目表"。
```

### `L550` — `struct VboxSpec`

```rust
/// 容器节点名。
```

### `L552` — `struct VboxSpec`

```rust
/// 该名字的字节数（原版是 `mov r8d,<len>` 立即数）。
```

### `L554` — `struct VboxSpec`

```rust
/// 要造按钮的条目名（原版静态 `&[&str]` 表，见 [`VBOXES`]）。
```

### `L558` — const SKIN_ITEMS: &[&str] = &[

```rust
/// 皮肤条目表（15 项，逐位：三份 2.0.60 二进制静态表逐项一致）。
```

### `L564` — const FACE_ITEMS: &[&str] = &[

```rust
/// 脸条目表（15 项，逐位：三份 2.0.60 二进制静态表逐项一致）。
```

### `L571` — const HAT_ITEMS: &[&str] = &[

```rust
/// 帽子条目表（27 项，逐位：三份 2.0.60 二进制静态表逐项一致）。
```

### `L585–L586` — struct GraphwarPlayerScreenControl

```rust
/// 控制器持有共享档案、按钮订阅用的弱自引用和查找场景树的 Node。
/// 无引擎的宿主直接提供场景操作，计数仅作为 load_items 返回值。
```

### `L617` — fn config(&self) -> std::cell::Ref<'_, crate::graphwar_player_config::GraphwarPlayerConfig...
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// 当前共享档案的只读借用。
```

### `L622–L627` — fn hat_button_pressed<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H, value: &str)
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// `hat_button_pressed` —— **`0x4f77a0`**（`0xd0` 字节）。
///
/// **观测**：`0x4f782d` 组 24 字节实参 → `0x4f7833 call *[0x9bb6e0]` → `0x417c70`
/// （= `GraphwarPlayerConfig` 的 `set_hat`，写 `+0x90` 并 `inc dword [+0xa8]`）。
/// 体内**没有**第二次调用 ⇒ 帽子按钮不改按钮底色（`update_buttons_background` 只被
/// `skin_button_pressed` 与 `load_items` 调用：全 `.text` 仅 `0x4f7ac0` / `0x4f6fc7` 两处 `call`）。
```

### `L632–L634` — fn face_button_pressed<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H, value: &str)
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// `face_button_pressed` —— **`0x4f7870`**（`0xd0` 字节）。
///
/// **观测**：`0x4f7903 call *[0x9bb6e8]` → `0x417d50`（`set_face`，写 `+0x78` + 计数）。
```

### `L639–L647` — fn skin_button_pressed<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H, value: &str)
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// `skin_button_pressed` —— **`0x4f7940`**（`0x270` 字节，三个回调里最长的那个）。
///
/// **观测**，三步：
/// 1. `0x4f79e1 call *[0x9bb6f0]` → `0x417e20`（`set_skin`，写 `+0x60` + 计数；解锁态先保存）；
/// 2. `0x4f7a1a..0x4f7a32`：取节点 `GraphwarRootNode`（`0x19e490`，`r8d=0x10`）→
///    `0x3a_b590`；再从 `[root+0x16a0]` 取 **`Rc<RefCell<GraphwarTextureLoader>>`** 克隆并释放
///    根节点的 `GdRef` 借用（GOT 槽即 `BorrowState::decrement_shared`）；
/// 3. `0x4f7ac0 call 0x4f8050` = [`Self::update_buttons_background`] ——
///    把点击到的皮肤名对应的贴图刷到 Faces/Hats 所有 `SkinBackgroundButton` 上。
```

### `L649` — inline: `self.config.borrow_mut().set_skin(value, host);`

```rust
// ① 0x417e20
```

### `L654–L658` — fn lock<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H)
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// `lock` —— **`0x4f8850`**（`0x133` 字节）。
///
/// **观测**（指令地址 → 可见性实参）：
/// `SkinBlock`（`0x1c45e6`，`r8d=9`）→ `0x4f88da mov esi,1` → `call *0x9ba978`；
/// `PendingBlock`（`0x1c45ef`，`r8d=0xc`）→ `0x4f8955 xor esi,esi`。
```

### `L665–L666` — fn pending<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H)
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// `pending` —— **`0x4f8ad0`**（`0x140` 字节）：`SkinBlock` 隐藏（`0x4f8b62 xor esi,esi`）、
/// `PendingBlock` 显示（`0x4f8bdd mov esi,1`）。
```

### `L673–L674` — fn unlock<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H)
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// `unlock` —— **`0x4f8990`**（`0x13d` 字节）：两个块都隐藏
/// （`0x4f8a22` / `0x4f8a9d` 各一条 `xor esi,esi`）。
```

### `L681–L691` — fn update_buttons_background<H: PlayerScreenHost + ?Sized>(
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// `update_buttons_background` —— **`0x4f8050`**（`0x2e0` 字节）。
///
/// 实参：`(self, 皮肤名指针, 长度, 贴图表)`。**观测**：
/// * `0x4f805e cmp qword [rcx+0x168],0 / je 0x4f82dd` —— 贴图表为空就**整体早退**（什么都不写）；
/// * `0x4f8077 lea rdi,[rcx+0x170]` + `0x4f8081 call 0x47daa0` = 用 `rdx`（皮肤名）查表；
/// * 命中后 `0x41ce80` 取贴图，然后 `FacesVbox`（`0x1c44bb`，`r8d=9`，`0x3a_afa0`）
///   → `0x4f820f call 0x4f8330`；`HatsVbox`（`0x19f0b0`，`r8d=8`）→ `0x4f8287 call 0x4f8330`；
/// * 之后收尾段是 `Drop for Gd<Texture2D>`（`check_rtti` + `RefCounted::unreference` + `object_destroy`），
///   而非额外的脏标记或重绘请求（已由三平台反汇编确认）。
///
/// 返回 `false` = 贴图表里没有这个皮肤（原版早退），`true` = 刷了两个容器。
```

### `L698` — inline: `return false;`

```rust
// 0x4f805e：表项数 0 ⇒ 早退
```

### `L707–L708` — fn insert_button_in_vbox<T>(rows: &mut impl ButtonRows<T>, button: T) -> usize
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// 观测。Linux 0x4f7bb0、Android 0x44fa48。首个少于三个子节点的行优先。
/// 新的 HBox 先添加控件，再挂到 VBox。行下标供离线检查。
```

### `L722–L723` — fn update_buttons_background_in_vbox<S: ButtonIconSink + ?Sized>(
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// 观测。0x4f8330 / Android 0x450020。每个条目至多修改一个**后代**。
/// 同名且类型不符时，0x3ad570 仍会递归进入该节点。条目自身不参与匹配。
```

### `L741–L742` — fn load_items<H: PlayerScreenHost + ?Sized>(&mut self, host: &mut H) -> LoadItemsReport
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// 0x4f57d0。三个内联块的订阅闭包分别在 0x4f7770、0x4f57a0、0x4f8c10。
/// 收尾 0x4f6d3b 读取档案 +0x18 的保存态皮肤，0x4f6fc7 刷新底图。
```

### `L754` — fn load_skins<H: PlayerScreenHost + ?Sized>(&self, host: &mut H) -> usize
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// 0x4f5844..0x4f5d1b。先分配按钮，再查贴图。这里不加载条目场景。
```

### `L769` — fn load_faces<H: PlayerScreenHost + ?Sized>(&self, host: &mut H) -> usize
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// 0x4f5def..0x4f6359。查到脸贴图后才执行循环内的 load（0x4f5ff5）。
```

### `L785` — fn load_hats<H: PlayerScreenHost + ?Sized>(&self, host: &mut H) -> usize
- Scope: `impl GraphwarPlayerScreenControl`

```rust
/// 0x4f64a7..0x4f6a20。帽子也在循环内加载（0x4f66bb），缺必需贴图或 Button 会中止。
```

### `L802–L803` — const ROOT_NODE: &str = "GraphwarRootNode"

```rust
/// `skin_button_pressed` 里 `get_node_by_name` 的根节点名。**观测**：
/// `0x4f7a1a lea rcx,[0x19e490]` + `0x4f7a26 mov r8d,0x10`（16 字节）→ `0x3a_b590`。
```

### `L806` — struct LoadItemsReport

```rust
/// `load_items` 的产出（便于对拍"三个容器各造了几个"）。
```

### `L809` — `struct LoadItemsReport`

```rust
/// 三个容器（Skins / Faces / Hats，顺序同 [`VBOXES`]）各成功插入几个按钮。
```

### `L811` — `struct LoadItemsReport`

```rust
/// 收尾那次 `0x4f8050` 是否真的刷了（贴图表里有没有当前皮肤）。
```

### `L815–L817`

```rust
// ---------------------------------------------------------------------------
// 8. 诚实清单
// ---------------------------------------------------------------------------
```

### `L819` — fn unknowns() -> &'static [&'static str]

```rust
/// 可在 0x4f79e1 等位置观测到 GOT 调用，编译器选择这种形式的原因未知。
```

### `L822–L827` — `fn unknowns() -> &'static [&'static str]`

```rust
// 以下 5 项已由三平台 2.0.60 反汇编关闭（观测/逐位）：
// - insert_button_in_vbox 3 条 add_child 路径（现有行 <3 / 新建 HBox / 追加到 vbox）
// - +0x10/+0x18 两字宽句柄 = Gd<Node>（16 B RawGd，传入 GraphwarRootNode）
// - 0x9bb7c0 = godot_cell::borrow_state::BorrowState::decrement_shared
// - save() 5 处穷举调用点（set_skin/set_face/set_hat/set_name/set_muted）
// - 3 组内联块顺序与 15/15/27 静态条目表逐项一致
```

### `L832–L834` — const NAME_ROWS: usize = 13

```rust
/// 本模块 x86 侧的函数数（`fixtures/name_to_addr.tsv` 里 13 行去重后的名字数）。
///
/// 11 个有名字（8 唯一锚 + 2 歧义 + 1 未知），其中 8 个可归属。
```

### `L857` — `mod tests > fn insert_button_in_vbox_fills_the_first_non_full_row()`

```rust
// 满了才开新行
```

### `L864` — fn eight_functions_are_sorted_and_distinct()
- Scope: `mod tests`

```rust
/// 8 个可归属函数地址升序、互不相同，且 `ATTRIBUTED_FUNCS` 对得上。
```

### `L874` — `mod tests > fn eight_functions_are_sorted_and_distinct()`

```rust
// lock / pending / unlock 三个大小完全相同（324 / 0x144 附近），形状一致。
```

### `L878` — fn buttons_write_three_distinct_config_fields()
- Scope: `mod tests`

```rust
/// 三个按钮回调各改一个**不同**的字段，且字段偏移与 `docs/16` §22.9 一致。
```

### `L905–L906` — fn block_states_are_exact()
- Scope: `mod tests`

```rust
/// 三个可见性状态互不相同，且 `SkinBlock` / `PendingBlock` 永远至少有一个是隐藏的
/// （`unlock` 两个都隐藏）—— `lock` 与 `pending` 恰好互补。
```

### `L930` — fn node_names_are_self_consistent()
- Scope: `mod tests`

```rust
/// 节点名表自洽（长度 = 字节数、不重复），且每个名字都被某个函数用到。
```

### `L946–L947` — fn anchor_lines_partition_as_expected()
- Scope: `mod tests`

```rust
/// 22 条锚点的行号集合与 8 个函数的划分对得上：
/// `load_items` 那一堆行号最多，`lock`/`pending`/`unlock` 各 2 条。
```

### `L954` — `mod tests > fn anchor_lines_partition_as_expected()`

```rust
// load_items 的 9 条：113 自己 + 4 组内联锚点。
```

### `L969` — fn set_visible_slot_is_consistent()
- Scope: `mod tests`

```rust
/// `set_visible` 槽的结论：槽 / 包装 / 用它的函数必须对得上。
```

### `L974` — `mod tests > fn set_visible_slot_is_consistent()`

```rust
// 只有 lock / pending / unlock 用它（每函数 2 次 = 2 个块）。
```

### `L978` — `mod tests > fn set_visible_slot_is_consistent()`

```rust
// 六个字面量块名里只有两个是块。
```

### `L983` — fn game_callees_use_real_namespaces()
- Scope: `mod tests`

```rust
/// 被调者表里的每个游戏函数名都得能在 arm64 符号清单里找到（这里只查命名空间前缀）。
```

### `L995` — `mod tests > fn game_callees_use_real_namespaces()`

```rust
// load_items 是唯一"造"东西的那个（有 instantiate + add_child）。
```

### `L1003` — fn unknowns_are_listed()
- Scope: `mod tests`

```rust
/// 诚实清单只保留尚未解释的 1 项（`AGENTS.md` §0.3）。
```

### `L1009` — fn item_tables_match_binary_counts_and_order()
- Scope: `mod tests`

```rust
/// 静态条目表精确计数与顺序（逐位：跨三平台 2.0.60 一致）。
```

### `L1026` — fn item_tables_are_sane()
- Scope: `mod tests`

```rust
/// 条目表本身要自洽（不重复、都非空），避免出现空串。
```

### `L1037` — `mod tests > fn item_tables_are_sane()`

```rust
// 原版默认三件套必须在表里（`docs/16` §22.9）
```

### `L1044–L1046`

```rust
// ---------------------------------------------------------------------------
// 9. 两条 `*_in_vbox`（2026-11-28 T113）
// ---------------------------------------------------------------------------
```

### `L1048–L1053` — const SKIN_BACKGROUND_BUTTON: &str = "SkinBackgroundButton"

```rust
/// 被刷图标的节点名：**`"SkinBackgroundButton"`**（20 字节）。
///
/// 档位：**观测**。arm64 槽 **`0x19df3f`**（`0x450090 adrp 0x19d000` + `0x450094 add #0xf3f`，
/// 长度在 `0x4501dc mov w3,#0x14` = 20）；x86 槽 **`0x1c45d2`**（`0x4f8549 lea rcx,...`）。
/// 同池后面紧跟 `SkinBlock` / `PendingBlock` / `no_hat` / `soldier_helmet` / `mohawk` / `cowboy`
/// —— 那些属于 `load_items` 等其他函数，**不在**本条函数体里。
```

### `L1056–L1062` — const INSERT_ROW_CLASS: &str = "HBoxContainer"

```rust
/// `insert_button_in_vbox` 新建节点的类：**`HBoxContainer`**（一行按钮的容器）。
///
/// 档位：**观测**，证据链是三级的：
/// 1. `0x44fb70 bl godot_core::classes::class_runtime::construct_engine_object::hda9be1bf82a23c18`；
/// 2. 该单态化函数体里 `0x4b89b8 bl <HBoxContainer as GodotClass>::class_id`（符号名直接写着类）；
/// 3. 之后 `0x7ef13c bl godot_ffi::classdb_construct_object` 用这个 `ClassId` 造对象。
/// ⇒ 新建的是 **HBoxContainer**，不是 Button/TextureButton。
```

### `L1065–L1069` — const INSERT_ROW_CAPACITY: usize = BUTTONS_PER_ROW

```rust
/// `insert_button_in_vbox` 里"这一行还能再放一个"的判据：现有子节点数 **< 3**。
///
/// 档位：**观测**（`0x44fb20 bl AnyArray::len` + `0x44fb24 cmp x0,#3` + `0x44fb28 b.lo 0x44fc34`）。
///
/// Linux 入口按顺序跳过满行。仅当没有空位才先向新行添加按钮，再挂行。
```

### `L1072–L1077` — const INSERT_ADD_CHILD_SITES: [u64; 3] = [0x44_fbf4, 0x44_fcd0, 0x44_fd48]

```rust
/// `insert_button_in_vbox` 里 3 条 `Node::add_child_full` 的调用点。
///
/// 档位：**观测**（`0x44fbf4` / `0x44fcd0` / `0x44fd48`，都带 `mov w2,wzr` + `mov w3,wzr`）。
///
/// ⇒ `add_child(node, force_readable_name=false, internal=0)` = **追加到末尾**，
/// **不存在"插入下标"这个东西**（T109 记的"插在哪个下标"是前提错误）。
```

### `L1080–L1082` — const INSERT_ADD_CHILD_FLAGS: (bool, u8) = (false, 0)

```rust
/// `add_child` 的两个附加实参：`force_readable_name` / `internal`，两侧都是 0。
///
/// 档位：**观测**（3 个调用点前的 `mov w2,wzr` / `mov w3,wzr`）。
```

### `L1089` — fn constants_are_the_binary_ones()
- Scope: `mod vbox_tests`

```rust
/// 名字、容量、类名与 `.rodata`/立即数读出来的一致。
```

### `L1093` — inline: `assert_eq!(SKIN_BACKGROUND_BUTTON.len(), 20);`

```rust
// 0x4501dc mov w3,#0x14
```

### `L1095` — inline: `assert_eq!(INSERT_ROW_CAPACITY, 3);`

```rust
// 0x44fb24 cmp x0,#3
```

### `L1096` — inline: `assert_eq!(INSERT_ADD_CHILD_SITES.len(), 3);`

```rust
// 3 条 bl add_child_full
```

### `L1097` — inline: `assert_eq!(INSERT_ADD_CHILD_FLAGS, (false, 0));`

```rust
// mov w2,wzr / mov w3,wzr
```

### `L1103` — fn caller_vbox_names_and_lengths()
- Scope: `mod vbox_tests`

```rust
/// 调用方 `update_buttons_background` 的两个 vbox 名与长度（9 / 8）。
```
