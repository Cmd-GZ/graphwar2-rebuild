# Reverse-Engineering Annotations: `src/graphwar_setup_control.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_setup_control.rs`)
- **Current location**: `src/graphwar_setup_control.rs`
- **Migrated comment lines**: 1262 full-line comments (615 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L64`

```rust
//! `graphwar_setup_control` —— 原版同名模块的还原（Godot 类 `GraphwarSetupControl`，
//! 即 `GameSetup`「对局设置」这一屏的 Rust 控件根）。
//!
//! 目标是**还原源码**（`AGENTS.md` §0），不是"写得像"。下面每一条都标
//! **逐位 / 观测 / 推断 / 未知**，并且能指到反汇编地址或 `.rodata` 字节。
//!
//! # 0. 这个模块在原版里做什么
//!
//! 它**不画界面**（界面在 `.tscn` + `.gd` 里），做四件事（全部有地址）：
//!
//! 1. **接线**：`_ready` 级的一次性装配 —— 取 4 个模式按钮 / 房间名输入框 / 锁 / 聊天按钮，
//!    把 `text_changed`、`visibility_changed`、`text_submitted` 连到 Rust 方法，
//!    并订阅 `game_state_info_event` / `chat_message_event`（[`FN_SETUP_WIRING`]）。
//! 2. **重建玩家列表**：Team1 / Team2 / PlayerList 三个容器 + `GameIpLabel`
//!    （[`FN_TEAM_LIST_REBUILD`]），逐行调用下面 4 个"行构件"。
//! 3. **行构件**：名字标签（[`FN_PLAYER_NAME`]）、段位图标（[`FN_RANK_ICON`]）、
//!    士兵图标槽（[`FN_SOLDIER_ICONS`]）、四个按钮（[`FN_PLAYER_ROW`]）。
//! 4. **房主判定**。命令总线与列表重建共用 [`FN_IS_LEADER_LOCAL`]。
//!
//! # 1. 函数分类：37 个 Location 锚函数 / 21 个"可归属"
//!
//! `fixtures/module_funcs.tsv` 给本模块 **37** 个带 `core::panic::Location` 锚的函数入口，
//! 对应 **70** 个 `src/graphwar_setup_control.rs` 的 `Location` 结构体
//! （= `docs/coverage-matrix.tsv` 的 `anchors` 列）。
//! 矩阵里 `orig_funcs` 记的是 **21** —— 那是把"同一函数引用两个模块 Location"的跨模块函数
//! （`contested`，8 个）**压平**后的口径；**37 是本模块自己的分母**。
//!
//! 37 这个数是**逐位复核过**的：70 个 Location 的 `(file.ptr, file.len)` 全部通过长度自校验，
//! 引用它们的指令落在 37 个 Ghidra 函数入口里，与 `fixtures/module_funcs.tsv` 的 37 条
//! **逐条相同**（见 [`MODULE_FUNCS`]）。
//!
//! ⚠️ **工具坑（本轮实测）**：`tools/class_probe.py module <x>` 打印的 `funcs:` 列表
//! **不是**真实函数入口 —— 它把 `xrefs.pkl` 里的**指令虚地址**又过了一次 `off2va()`
//! （`.text` 的 `Address = Offset + 0x1000`），于是归属整体偏高 `0x1000`，
//! 拿它去反查会得到"17 个不在 fixture 里、fixture 里 31 个不在它里面"的假象。
//! `fixtures/module_funcs.tsv`（`tools/module_map.py`，直接 `bisect` 虚地址）是对的。
//!
//! 分类结果（`0x…` 全是 **ELF 虚拟地址**；REA/Ghidra 地址 = +`0x100000`，**只加一次**）：
//!
//! | 类 | 函数 | 判据（档位） |
//! |---|---|---|
//! | **本模块逻辑主干** | [`FN_SETUP_WIRING`] `0x4cf670` | 体内 11 个 `get_node` 实参 = 模式按钮 / 房间名 / 锁 / 聊天（**观测**） |
//! | | [`FN_TEAM_LIST_REBUILD`] `0x4d3180` | `Team1Container`/`Team2Container`/`PlayerListContainer`/`GameIpLabel` + `user://local_ip.config`（**观测**） |
//! | | [`FN_PLAYER_ROW`] `0x4c4c20` | `ChangeTeamButton`/`RemovePlayerButton`/`AddSoldierButton`/`RemoveSoldierButton`（**观测**） |
//! | | [`FN_SOLDIER_ICONS`] `0x4c2ef0` | `SoldierIconContainer` → `SkinIcon`/`FaceIcon`/`HatIcon`/`EmptyIcon` + `set_texture`（**观测**） |
//! | | [`FN_PLAYER_NAME`] `0x4c1e40` | `PlayerNameLabel`（**观测**） |
//! | | [`FN_RANK_ICON`] `0x4c2140` | `RankIcon` + `set_texture`（**观测**） |
//! | | [`FN_IS_LEADER_LOCAL`] `0x4c2b90` | 查询本地是否为房主（**观测**） |
//! | **事件回调** | [`FN_EVENT_CALLBACKS`] | `on_text_change`、`on_chat_submitted` 和 `force_title_update`（**观测**） |
//! | **按钮回调** | 0x4d1e60 / 0x4d2550 / 0x4d1d50 / 0x4d1ca0 / 0x4d1e00 | 依次为坐标轴、函数、回合、限时与锁，捕获各 8 B。**观测**，原版 `ready` 写入 5 个 `GraphwarButton.callbacks` 的 vtable |
//! | **聊天与房间状态** | 0x4d1f10 / 0x4d2600 / 0x4d2f70 | 两枚聊天按钮共用切换回调，另两处订阅 `ChatMessage` / `GameStateInfo`。**观测**，见 `tools/setup_control_oracle.py` 和 docs/06 §36 |
//! | **玩家行与消费入口** | `0x4c4c20` 下四个按钮各有一个闭包。普通调用与 FnOnce 入口逐项见 `fixtures/button_callbacks.tsv`，包括 `0x4d88b0`（锁按钮的消费入口）。〔观测〕 |
//! | **Godot 虚方法 / 属性胶水（语义未知）** | 0x4b88d0 / 0x4b8a50 / 0x4bcc60 / 0x4bce80 / 0x4bd030 / 0x4bd280 | 体内唯一的字面量是 `called `Result::unwrap()` on an `Err` value`；只调 gdext 胶水 `0x4da1e0`/`0x4da330`/`0x4da440`/`0x4db030`/`0x4ffaea`；**六个入口地址全都出现在 `.data.rel.ro` 的函数指针槽里**（`0x9bb670`/`0x9bb678` 两个相邻槽，`0x9ba278`/`0x9ba288`/`0x9ba280`/`0x9ba290` 四个）⇒ **观测**：是函数指针表（虚方法/回调）里的实现。**推断**：`Virtual` 方法（`_ready`/`_process`/`_draw`/`_notification`…）之一，**具体哪个未定**（缺 vtable 槽序与 gdext 版本的对齐） |
//!
//! # 2. 待核实项
//!
//! * **`TimeMode` 判别值 == 图标 id**：图标表（[`TIME_MODE_ICONS`]）的 id 是**逐位**的；
//!   "id 就是判别值"这一步是**推断**，两条同向证据：`AxisMode` 的 4 个 id 与
//!   `AxisModeInfo` 名字序列 4/4 一致；`TimeMode` 6 个名字的数组序 = 6 个图标 id 序。
//! * **`TimerInf` 时计时器标签显示什么**：只观测到有限档的 `mm:ss`（`02:59`/`01:59`/
//!   `00:04`/`00:00`）。无限档**未观测**，所以 [`TimeMode::timer_label`] 返回 `None`。
//! * **LAN 局新玩家的初始士兵数**：**未观测**（战役局走 [`campaign_soldier_count`]，
//!   那是逐位）。`docs/143` 附 1 的教训是"别把 1 当成默认值"。
//! * **`user://local_ip.config` 里那个 `1`**（`0x4d3180` 读它）：`docs/10` §7 第 11 条仍未解。
```

### `L2824–L2876`

```rust
//! # 场景与独立测试
//!
//! 真场景由 `game_setup.tscn`、`play_screen.tscn` 和 `chat_pop_up.tscn` 提供节点。
//! 节点 `ready` 取得根节点后端，连接两个输入框和自身的信号、7 个按钮和 2 个后端事件。
//! 场景适配器和信号均通过当前节点操作同一份状态，见 `docs/06-verification.md` §36、§66。
//!
//! `build_stub_children` 与额外的四个信号只用于独立测试。实机玩家行由
//! `SetupControlCore::process` 通过 `LiveSetupAdapter` 创建并更新。
//!
//! # 怎么打开 / 契约
//!
//! ```text
//! cargo build --release --features gdext-bindings
//! cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
//! godot --headless --path client --import
//! godot --headless --path client --script res://tools/signal_classes_check.gd
//! ```
//!
//! ```text
//! GraphwarSetupControl : Control
//!   signal options_changed(axis: int, function: int, turns: int, time: int)
//!   signal start_requested()
//!   signal exit_requested()
//!   signal chat_message(text: String)
//!
//!   build_stub_children() -> int        # 建 3 个替身子节点，返回建了几个
//!   wired_count() -> int                # ready 里真连上了几条（期望 3）
//!   on_text_change(name) / on_visibility_change() / on_chat_submitted(text) / force_title_update()
//!   cycle_axis_mode() / cycle_function_mode() / cycle_turns_mode() / cycle_time_mode() -> int
//!   axis_mode() / function_mode() / turns_mode() / time_mode() -> int
//!   options_names() -> String           # 四格的线上名字（`|` 分隔）
//!   options_icons() -> String           # 四格的图标路径（`|` 分隔）
//!   timer_label() -> String             # 无限档返回 "inf"
//!   has_turn_clock() -> bool
//!   room_name() / title_text() / chat_log() -> String
//!   add_human(name, team, soldiers) / add_bot(level, name, team, soldiers) -> int
//!   add_soldier(i) / remove_soldier(i) / change_team(i) -> bool
//!   entry_count() -> int
//!   entries_text() -> String            # `name:team:soldiers[:bot]`，`|` 分隔
//!   start() -> bool                     # 真开始返回 true；静默无操作返回 false（原版是纯静默）
//!   exit() -> bool
//!   ready_call_count() / text_change_count() / visibility_change_count() -> int
//!   chat_submitted_count() / title_update_count() / options_changed_count() -> int
//! ```
//!
//! # 三条要注意的
//!
//! 1. 两个输入框和自身各接一条信号。输入框先 `find_child` 再 `connect`，
//!    找不到就**不 panic**（原版 `get_node` 找不到会报错，但那是场景缺节点的错）。
//! 2. **`set_text` 不会发 `text_changed`**（Godot 4 只在用户编辑时发）⇒ 验收脚本用
//!    `emit_signal` 充当引擎那一侧；这不影响"信号真的连上了"这条结论。
//! 3. **`SetupAction::SilentNoOp` 是原版**：没对手时 Start **什么都不做、也不提示**
//!    （`docs/16` §2.1.5 观测）。本类的 `start()` 就返回 `false` 且**不**发信号。
```

## Item & Inline Reverse-Engineering Comments

### `L69–L71`

```rust
// ===========================================================================
// 1. 原版函数清单与地址
// ===========================================================================
```

### `L73–L79` — const MODULE_FUNCS: [u64; 37] = [

```rust
/// 本模块在 `fixtures/module_funcs.tsv` 里的 37 个函数入口（ELF 虚地址，升序）。
///
/// 判据：**70** 个 `src/graphwar_setup_control.rs` 的 `panic::Location` 结构体，
/// 引用其 `file.ptr` 槽的指令所在的 Ghidra 函数入口。
///
/// 档位：**逐位**（`slot+8` 的长度字段逐条等于文件名字面量长度；37 条与 fixture 逐条相同）。
/// Ghidra/REA 地址 = 本值 + `0x100000`。
```

### `L81`

```rust
// 95:1 / 46:10 / 608:1 —— 薄壳 + 内联体
```

### `L83`

```rust
// 178…496 —— 行构件与事件回调
```

### `L85`

```rust
// 263/270/277/284 —— 成对的 impl 薄壳
```

### `L87`

```rust
// 652…831 —— 接线、列表重建、回调
```

### `L93–L96` — const LOCATION_ANCHOR_COUNT: usize = 70

```rust
/// 本模块的 `panic::Location` 锚点数（= `docs/coverage-matrix.tsv` 的 `anchors` 列）。
///
/// 档位：**逐位**。复算：把 `src/graphwar_setup_control.rs` 字面量的每个 `(ptr,len)` 槽
/// 当成 Location 的 `file` 槽，并要求 `slot+8 == len`。
```

### `L99–L102` — const ATTRIBUTED_FUNCS_AFTER_FLATTENING: usize = 21

```rust
/// 压平跨模块函数后"可归属本模块"的函数数（矩阵的 `orig_funcs`）。
///
/// 档位：**观测**（`tools/coverage_matrix.py` 的口径：一个函数引用两个模块的 Location 时，
/// 只算给贡献锚点最多的那个；并列取字典序最小）。本模块 37 个里有 8 个 `contested`。
```

### `L105–L114` — const FN_SETUP_WIRING: u64 = 0x4c_f670

```rust
/// `0x4cf670`（0x2630 字节）：设置界面的**接线**函数。
///
/// 档位：**观测**。`get_node` 实参（`.rodata` 地址 + 长度立即数）逐条：
/// `RoomNameLineEdit`(`0x19ea20`,16)、`AxisModeButton`(`0x1c2eb2`,14)、
/// `FunctionModeButton`(`0x1c2ec0`,18)、`TurnModeButton`(`0x1c2ed2`,14)、
/// `TurnTimeButton`(`0x1c39b9`,14)、`LockButton`(`0x1c39c7`,10)、
/// `ChatButtonSetup`(`0x1c39d1`,15)、`ChatButtonPlay`(`0x1c39e0`,14)、
/// `ChatPopUp`(`0x1c39ee`,9)、`ChatBox`(`0x1c39f7`,7)、`ChatLineEdit`(`0x1c39fe`,12)。
/// 连信号：`on_text_change`←`text_changed`、`on_visibility_change`←`visibility_changed`、
/// `on_chat_submitted`←`text_submitted`。事件名：`game_state_info_event`、`chat_message_event`。
```

### `L117–L122` — const FN_TEAM_LIST_REBUILD: u64 = 0x4d_3180

```rust
/// `0x4d3180`（0x3e40 字节）：**玩家/队伍列表重建**。
///
/// 档位：**观测**（`get_node` 到 `Team1Container`/`Team2Container`/`PlayerListContainer`/
/// `GameIpLabel`；读 `user://local_ip.config`；调 4 个行构件各 2–4 次）。
/// ⚠️ 矩阵把它的 21 个 Location 记在 `graphwar_texture_loader.rs`（`contested`）——
/// 归属**有歧义**；本文件只把它当"这一屏的重建体"使用，**不**声称它属于本模块。
```

### `L125–L127` — const FN_PLAYER_ROW: u64 = 0x4c_4c20

```rust
/// `0x4c4c20`（0xf30 字节）：**一行玩家**的四个按钮
/// （`ChangeTeamButton` / `RemovePlayerButton` / `AddSoldierButton` / `RemoveSoldierButton`）。
/// 档位：**观测**（4 个 `get_node` 实参 + `graphwar_button::GraphwarButton` 上抛）。
```

### `L130–L132` — const FN_SOLDIER_ICONS: u64 = 0x4c_2ef0

```rust
/// `0x4c2ef0`（0x15c0 字节）：一行玩家的**士兵图标槽**
/// （`SoldierIconContainer` → `SkinIcon`/`FaceIcon`/`HatIcon`/`EmptyIcon` + `set_texture`）。
/// 档位：**观测**。5 个槽、每槽 4 个 `TextureRect` 来自场景（`docs/16` §2.1.5）。
```

### `L135` — const FN_PLAYER_NAME: u64 = 0x4c_1e40

```rust
/// `0x4c1e40`（0x300 字节）：玩家名 `PlayerNameLabel`。档位：**观测**。
```

### `L138` — const FN_RANK_ICON: u64 = 0x4c_2140

```rust
/// `0x4c2140`（0x6b0 字节）：段位图标 `RankIcon` + `set_texture`。档位：**观测**。
```

### `L141` — const FN_MODE_PANEL_SYNC: u64 = FN_IS_LEADER_LOCAL

```rust
/// 早期名称，保留供外部地址表使用。真实职责见 [`FN_IS_LEADER_LOCAL`]。
```

### `L144` — const FN_EVENT_CALLBACKS: [u64; 3] = [0x4c_27f0, 0x4c_44b0, 0x4c_4850]

```rust
/// `on_text_change`、`on_chat_submitted` 与 `force_title_update` 的函数入口（**观测**）。
```

### `L147–L150` — const FN_ICON_PATH_TABLE: u64 = 0x4c_9190

```rust
/// GraphwarTextureLoader::new，Linux FDE 0x4c9190..0x4cf2b2。
/// 119 次 load 中，45 次写入非字符串键表，包括四格模式 4+2+2+6 次。
/// 前四次 0x4b1c80 返回的贴图通过 0x43f7c0 插入坐标轴表（逐位，
/// 见 fixtures/resource_truth.jsonl）。其余键类型使用不同单态。
```

### `L153–L155`

```rust
// ===========================================================================
// 2. 四格模式的图标表（逐位）与名字表（逐位）
// ===========================================================================
```

### `L157–L161` — const AXIS_ICONS: [&str; 4] = [

```rust
/// `AxisMode` 的四个图标，**下标 = 枚举判别值**（0..3）。
///
/// 档位：**逐位**。`0x4c9190` 里四条 `(path, len, id)`：
/// `0x4c9205`(id 0)、`0x4c928b`(1)、`0x4c9314`(2)、`0x4c939d`(3)；
/// 路径字面量在 `0x1c2efd`/`0x1c2f14`/`0x1c2f2b`/`0x1c2f42`，长度立即数全 `0x17`（23）。
```

### `L169–L170` — const FUNCTION_MODE_ICONS: [&str; 2] = ["res://fx_option.svg", "res://dx_dy_option.svg"]

```rust
/// `FunctionMode` 的两个图标（id 0/1）。档位：**逐位**
/// （`0x4c9493` id 0 → `0x1c3873` len 19；`0x4c9519` id 1 → `0x1c3886` len 22）。
```

### `L173–L174` — const TURN_MODE_ICONS: [&str; 2] = [

```rust
/// `TurnMode` 的两个图标（id 0/1）。档位：**逐位**
/// （`0x4c960f` id 0 → `0x1c329e` len 26；`0x4c9695` id 1 → `0x1c32b8` len 28）。
```

### `L180–L186` — const TIME_MODE_ICONS: [&str; 6] = [

```rust
/// `TimeMode` 的六个图标，**下标 = 判别值**（0..5；5 = 无限）。
///
/// 档位：**逐位**。`0x4c9190` 里六条：
/// `0x4c978b`(0,`0x1c3236`,18)、`0x4c9811`(1,`0x1c3248`,17)、`0x4c989a`(2,`0x1c3259`,17)、
/// `0x4c9923`(3,`0x1c326a`,17)、`0x4c99ac`(4,`0x1c327b`,17)、`0x4c9a35`(5,`0x1c328c`,18)。
/// ⚠️ 注意 0x1c3236 那一条：`strings` 会把 `res://turn_30s.svg` 与前一个字面量粘起来，
/// 只有按长度立即数切才拿到 18 字节。
```

### `L196–L204` — const MODE_NAME_TABLE: [&str; 12] = [

```rust
/// 模式名的 `&'static str` 表（`.data.rel.ro` `0x9626f0`…`0x9627a0`，
/// 紧接 `src/graphwar_name_manager.rs` 的 `Location` `0x9627b0`）。
///
/// **这是"判别值 → 线上名字"的表**：12 个 `(ptr,len)` 连续排列，
/// 顺序 = `FunctionMode` 2 个、`AxisMode` 4 个、`TimeMode` 6 个。
///
/// 档位：**逐位**（`.rela.dyn` 的 `R_X86_64_RELATIVE` addend 逐条解出，
/// 并与槽 `+8` 的长度字段互相校验）。这些名字同时就是 `*ModeInfo` /
/// `*ModeChangeRequest` 的线上字符串（`docs/09-network.md` 抓包）。
```

### `L206`

```rust
// 0x9626f0 起：FunctionMode 0..1
```

### `L209`

```rust
// 0x962710 起：AxisMode 0..3（0x962720 是 `0x19f3a0`，`strings` 会把它和邻居粘起来）
```

### `L214`

```rust
// 0x962750 起：TimeMode 0..5（0x962750 是 `0x19f768`，同理）
```

### `L223–L224` — const TURN_MODE_NAMES: [&str; 2] = ["SequentialTurns", "SimultaneousTurns"]

```rust
/// `TurnMode` 的名字表（`.data.rel.ro` `0x957d40`/`0x957d50`，
/// 紧接 `src/graphwar_color_manager.rs` 的 `Location` `0x957d60`）。档位：**逐位**。
```

### `L227–L229`

```rust
// ===========================================================================
// 3. `TimeMode`：取值表 / 时长 / 标签 / 循环
// ===========================================================================
```

### `L231–L246`

```rust
/// 回合时限档（`TurnTimeButton`，以及 `JoinLevelPopUp` 里同位置的 `TimeModeButton`）。
///
/// # 收敛：本模块**不再定义** `TimeMode`（T78，`docs/06-verification.md` (6-120)）
///
/// 本轮之前这里有**第二份** `TimeMode` 定义（6 变体、**无 `#[repr(u8)]`**、多
/// `PartialOrd/Ord/Hash`），与规范位置 `crate::graphwar_mode_manager::TimeMode`
/// 重复。原版只有一个 `enum TimeMode`（单态 `0x3cbce0`、跳表 `0x1c6350`、
/// `Serialize` 表现 `0x518a10`）⇒ 这里改成**再导出**，定义只剩
/// `src/graphwar_mode_manager.rs` 一处。两处 derive 取并集（`PartialOrd/Ord/Hash`
/// 从被删的那份接过来），`#[repr(u8)]` 由规范位置提供（被删的那份**缺**它，
/// 收敛顺带补上 —— 线上判别值是 1 字节，`repr` 显式化后不再是隐式约定）。
///
/// 判别值来源：图标 id（**逐位**）+ 名字表下标（**逐位**）。
/// ⚠️ "图标 id == 判别值"这一步是**推断**，两条同向证据：
/// `AxisMode` 的 4 个 id 与运行时 `AxisModeInfo` 的名字序列 4/4 一致；
/// 21 关的 `LevelModes::time_byte` 恒为 5，而运行时 `TimeModeInfo` 21/21 是 `TimerInf`。
```

### `L249` — const ALL_TIME_MODES: [TimeMode; 6] = [

```rust
/// 六档，按判别值升序（= 点击循环的顺序）。
```

### `L260` — const ALL: [TimeMode; 6] = ALL_TIME_MODES
- Scope: `impl TimeMode`

```rust
/// 全部六档，按判别值升序。
```

### `L263` — fn from_u8(v: u8) -> Option<TimeMode>
- Scope: `impl TimeMode`

```rust
/// 由判别值构造；越界返回 `None`（原版 `match` 没有别的分支）。
```

### `L280–L285` — fn name(self) -> &'static str
- Scope: `impl TimeMode`

```rust
/// 线上名字 / 名字表项（`"Timer30s"`…`"TimerInf"`）。档位：**逐位**（[`MODE_NAME_TABLE`]）。
///
/// T78 收敛：真值是规范位置的 [`TimeMode::as_str`]（同一批 `match` 立即数），
/// 本函数转调它；[`MODE_NAME_TABLE`] 这张 `.data.rel.ro` 表仍留在这里，
/// 并由单测 [`time_mode_name_table_matches_the_canonical_impl`] **逐项**校验两边相等
/// （表 → 真值 → 调用方，三步都有 pin）。
```

### `L290–L293` — fn icon_path(self) -> &'static str
- Scope: `impl TimeMode`

```rust
/// 按钮图标路径。档位：**逐位**（[`TIME_MODE_ICONS`]）。
///
/// T78 收敛：真值是规范位置的 [`TimeMode::icon`]，本函数转调它；表仍留在这里、
/// 由单测 [`time_mode_icon_table_matches_the_canonical_impl`] 逐项校验。
```

### `L298–L302` — fn duration_secs(self) -> Option<u32>
- Scope: `impl TimeMode`

```rust
/// 一回合的时长（秒）；`TimerInf` 没有截止时刻 ⇒ `None`。
///
/// 档位：**观测**（真实抓包，`docs/42` / `src/graphwar_tick_handler.rs`：
/// `Timer30s/1m/2m/3m/5m` = 1800/3600/7200/10800/18000 tick；
/// `TimerInf` 线上把 `end_of_turn_tick` 发 `0`）。
```

### `L304–L305` — `impl TimeMode > fn duration_secs(self) -> Option<u32>`

```rust
// T78 收敛：这里是**第二份**手写 `match`，已删；真值 = 规范位置的
// `TimeMode::seconds`（`docs/06-verification.md` (6-120)）。
```

### `L309–L314` — fn initial_timer_secs(self) -> Option<u32>
- Scope: `impl TimeMode`

```rust
/// 回合开始时计时器**显示**的秒数 = 时长 − 1。
///
/// 档位：**观测**（`docs/16` §2.1.10 真帧：3 分钟档进对局显示 `02:59`、
/// 2 分钟档显示 `01:59`；同处还观测到 `00:04`、`00:00` —— 即倒计时从 `时长-1` 走到 0）。
/// 30 秒档 ⇒ `00:29`、5 分钟档 ⇒ `04:59` 是**推断**（同一条规则的延伸，未逐帧验证）。
/// 无限档 ⇒ `None`（显示什么**未知**）。
```

### `L322–L324` — fn timer_label(self) -> Option<String>
- Scope: `impl TimeMode`

```rust
/// 计时器标签 `mm:ss`（`02:59` / `01:59` / `00:00`）；无限档 `None`（**未知**）。
///
/// 档位：同 [`TimeMode::initial_timer_secs`]（格式是观测到的 `mm:ss` 两位补零）。
```

### `L330–L334` — fn next(self) -> TimeMode
- Scope: `impl TimeMode`

```rust
/// 点一下 `TurnTimeButton` 走到的下一档（循环）。
///
/// 档位：**推断**。"点击循环"是 `docs/16` §2.1.5 的原话；循环顺序取判别值序，
/// 依据是图标 id 序 = 名字表序。**缺**：`0x4cf670` 没给这个按钮连 `pressed`，
/// 循环体应在命令总线的未穷举分支里。
```

### `L339` — fn prev(self) -> TimeMode
- Scope: `impl TimeMode`

```rust
/// 上一档（档位同 [`TimeMode::next`]）。
```

### `L344–L349` — fn from_level_byte(byte: u8) -> Option<TimeMode>
- Scope: `impl TimeMode`

```rust
/// 由关卡模式字节（`LevelModes::time_byte`）换算。
///
/// 21 关全是 `5` ⇒ [`TimeMode::TimerInf`]。这一步现在是**逐位**：
/// 名字表第 `6+5 = 11` 项就是 `"TimerInf"`（`0x9627a0`），
/// 与"运行时 `TimeModeInfo` 21/21 = `TimerInf`"互相印证。
/// （`docs/10` §7 第 6 条原为**推断**，本轮升级，见 `docs/16-client.md` 新增节。）
```

### `L355–L362` — impl AxisMode

```rust
// ===========================================================================
// 4. 三个已在 `level_manager` 里定义的枚举：补"界面/循环"这一侧
// ===========================================================================
//
// 为什么 impl 写在这里：`graphwar_level_manager.rs` 不在本任务可改的文件表里，而
// 「点一下循环到哪一档」「用哪张图标」「线上叫什么」属于**界面/选项**这一侧的证据
// （图标表在 `0x4c9190`，名字表在 `.data.rel.ro`），不是关卡数据的证据。
// 同一个 crate 内给别处定义的类型写 inherent impl 是合法的（不是 trait impl）。
```

### `L365–L370` — fn as_u8(self) -> u8
- Scope: `impl AxisMode`

```rust
// ⚠️ T78（`docs/06-verification.md` (6-120)）：这里原有的 `pub const ALL: [AxisMode; 4]` **已删**。
// 合并前 `AxisMode` 有两份定义（`axis_drawer.rs` + `graphwar_mode_manager.rs`），
// 而 `ALL` 在两个 `impl` 里各写了一遍；把定义收敛成一个类型后，同名关联常量会
// `E0592` ⇒ 只留 `axis_drawer.rs` 那份（元素与顺序与本处**逐元素相同**，
// 由 `axis_drawer::tests::axis_mode_all_survives_the_convergence` 钉住）。
// 下面这些界面侧固有项（`as_u8`/`icon_path`/`name`/`next`/`prev`）**都还在**。
```

### `L376` — fn icon_path(self) -> &'static str
- Scope: `impl AxisMode`

```rust
/// 按钮图标。档位：**逐位**（[`AXIS_ICONS`]）。
```

### `L381` — fn name(self) -> &'static str
- Scope: `impl AxisMode`

```rust
/// 线上名字（`"NoAxis"`…`"EveryUnit"`）。档位：**逐位**（[`MODE_NAME_TABLE`]）。
```

### `L386` — fn next(self) -> AxisMode
- Scope: `impl AxisMode`

```rust
/// 点一下循环到下一档。档位：**推断**（同 [`TimeMode::next`]）。
```

### `L403` — fn icon_path(self) -> &'static str
- Scope: `impl FunctionMode`

```rust
/// 按钮图标（`fx_option.svg` ⇄ `dx_dy_option.svg`）。档位：**逐位**。
```

### `L412` — fn next(self) -> FunctionMode
- Scope: `impl FunctionMode`

```rust
/// 点击切换另一档。档位：**推断**（`docs/16` §2.1.5「点击切换」）。
```

### `L429` — fn icon_path(self) -> &'static str
- Scope: `impl TurnMode`

```rust
/// 按钮图标。档位：**逐位**（[`TURN_MODE_ICONS`]）。
```

### `L434` — fn name(self) -> &'static str
- Scope: `impl TurnMode`

```rust
/// 线上名字（`"SequentialTurns"`/`"SimultaneousTurns"`）。档位：**逐位**。
```

### `L439` — fn next(self) -> TurnMode
- Scope: `impl TurnMode`

```rust
/// 点击切换另一档。档位：**推断**（`docs/16` §2.1.5「点击切换」）。
```

### `L449–L451`

```rust
// ===========================================================================
// 5. 四格模式的状态（`SetupOptions`）
// ===========================================================================
```

### `L453–L457` — struct SetupOptions

```rust
/// 四格模式 = `AxisModeButton` / `FunctionModeButton` / `TurnModeButton` /
/// `TurnTimeButton` 的值，也就是 `GameInfo` 的 4 个字段。
///
/// 字段顺序与 `.tscn` 里四个按钮同名同序（`docs/10` §3 的 `+0x38..+0x3b`：
/// `function`/`turns`/`axis`/时间）。`GameInfo` 的 9 个字段里就有这四个（`docs/07` §3.1）。
```

### `L466–L474` — const ROOM_DEFAULT_OPTIONS: SetupOptions = SetupOptions

```rust
/// 新建房间（`LanLobby/CreateButton` → `GameSetup`）时的四格初值。
///
/// 档位：**观测**。依据 = `docs/09-network.md` 里**新建房间的首个 `GameInfo`**：
/// `axis_mode="EveryUnit"`、`function_mode="NormalFunction"`、`turn_mode="SequentialTurns"`、
/// `time_mode="Timer1m"`。
///
/// 交叉验证（独立）：`docs/16` §2.1.10 的按键实验 —— 进对局后按 **1** 次
/// `TurnTimeButton` 得到 `01:59`（2 分钟档）、按 **2** 次得到 `02:59`（3 分钟档）
/// ⇒ 初值必须是**判别值 1**（`Timer1m`），否则两次按键数对不上。
```

### `L483` — fn room_default() -> SetupOptions
- Scope: `impl SetupOptions`

```rust
/// 新建房间的初值，见 [`ROOM_DEFAULT_OPTIONS`]。
```

### `L488–L492` — fn from_level(index: usize) -> Option<SetupOptions>
- Scope: `impl SetupOptions`

```rust
/// 战役第 `index` 关的四格（`JoinLevelPopUp` 里那四个按钮显示的就是它）。
///
/// 档位：**逐位**。`LEVELS[i].modes` 的 4 字节来自 `mov dword [rsp+0x58], <imm32>`
/// （`0x4ad4dd`…`0x4aefdf` 共 21 条）；时间字节 21/21 = `5` →
/// [`TimeMode::TimerInf`]（见 [`TimeMode::from_level_byte`]）。
```

### `L504` — fn icons(&self) -> [&'static str; 4]
- Scope: `impl SetupOptions`

```rust
/// 四格的图标，顺序 = 面板顺序（axis, function, turn, time）。档位：**逐位**（图标表）。
```

### `L514` — fn names(&self) -> [&'static str; 4]
- Scope: `impl SetupOptions`

```rust
/// 四格的线上名字，顺序同上。档位：**逐位**（[`MODE_NAME_TABLE`] / [`TURN_MODE_NAMES`]）。
```

### `L524` — fn timer_label(&self) -> Option<String>
- Scope: `impl SetupOptions`

```rust
/// 回合时限档的计时器标签（`02:59` 等）；无限档 `None`。
```

### `L529–L532` — fn has_turn_clock(&self) -> bool
- Scope: `impl SetupOptions`

```rust
/// 这一屏是否显示"有回合时限"（无限档不显示倒计时）。
///
/// 档位：**推断**。依据是 `docs/16` §2.1.10 观测到的标签只出现在有限档；
/// 无限档的界面上到底是什么（空串 / 隐藏 / `inf`）**未观测**。
```

### `L538–L540`

```rust
// ===========================================================================
// 6. 玩家条目（一行 = `team1_entry.tscn` / `team2_entry.tscn` 的实例）
// ===========================================================================
```

### `L542–L546` — const MAX_SOLDIERS_PER_PLAYER: u8 = 5

```rust
/// 一个玩家最多几个士兵。
///
/// 档位：**观测**。`docs/16` §2.1.5：每行的 `SoldierIconContainer` 下是
/// `MarginContainer…5`（**5 个槽**），空槽显示 `res://empty_soldier.svg`；
/// [`FN_SOLDIER_ICONS`] 按槽刷 `SkinIcon`/`FaceIcon`/`HatIcon`/`EmptyIcon`。
```

### `L549–L555` — enum Team

```rust
/// 队伍。
///
/// 档位：**观测**（`Team1Container`/`Team2Container` 两个容器就是两队，
/// `0x1c2d7f`/`0x1c2d8d`）。`ChangeTeamButton` 的图标 `arrow_right.svg`（Team1）/
/// `arrow_left.svg`（Team2）表示"往哪边换"—— 这两个箭头**不在** `.so` 里
/// （`x.svg`/`plus.svg`/`minus.svg`/`arrow_*.svg` 全库 0 命中，写在 `.tscn` 里），
/// 所以这一条只到**推断**。
```

### `L563` — fn other(self) -> Team
- Scope: `impl Team`

```rust
/// 换到对面。档位：**推断**（见 [`Team`] 的说明）。
```

### `L571` — fn container(self) -> &'static str
- Scope: `impl Team`

```rust
/// 该队的容器名（`get_node` 实参）。档位：**逐位**（`0x1c2d7f` / `0x1c2d8d`）。
```

### `L579` — fn change_icon(self) -> &'static str
- Scope: `impl Team`

```rust
/// `ChangeTeamButton` 的图标。档位：**推断**（只在 `.tscn` 里，`.so` 无字面量）。
```

### `L588–L593` — struct PlayerEntry

```rust
/// 一行玩家（[`FN_PLAYER_ROW`] 装配出来的对象）。
///
/// ⚠️ **名字是我们的**：二进制里没有 `GameSetupPlayerEntry` / `PlayerEntry` 这类类型字符串
/// （`strings` 全库 0 命中 —— 连 `graphwar_player_manager.rs` 的锚点也只有
/// `RemovePlayerButton` 串池）。所以这个结构体只是"这一行可变状态"的建模，
/// **不是**原版结构体名。
```

### `L596–L597` — `struct PlayerEntry`

```rust
/// 显示名：人类取 `user://player.config` 里的名字，Bot 取名字池里的
/// （`docs/16` §2.1.5 观测到 `Deep Blue`/`Alpha Zordon`/`ChatGPT`/`Multivac`…）。
```

### `L599` — `struct PlayerEntry`

```rust
/// Bot 的难度档（`0..=5`，`AddBotPopUp` 六个按钮）；人类 `None`。
```

### `L602` — `struct PlayerEntry`

```rust
/// 士兵数，恒在 `0..=MAX_SOLDIERS_PER_PLAYER`。
```

### `L607–L609` — fn human(name: impl Into<String>, team: Team, soldiers: u8) -> PlayerEntry
- Scope: `impl PlayerEntry`

```rust
/// 人类玩家的一行。**士兵数必须显式给**：战役局按关卡数据
/// （[`campaign_soldier_count`]），LAN 局由玩家自己加减（初始值**未观测**）。
/// `docs/143` 附 1 的教训就是"别把 1 当成默认值"。
```

### `L619` — fn bot(level: u8, name: impl Into<String>, team: Team, soldiers: u8) -> PlayerEntry
- Scope: `impl PlayerEntry`

```rust
/// Bot 的一行。难度档 `0..=5`（超界钳位，因为 `AddBotPopUp` 只有 6 个按钮）。
```

### `L633–L636` — fn add_soldier(&mut self) -> bool
- Scope: `impl PlayerEntry`

```rust
/// `AddSoldierButton`：加一个士兵，**饱和在 5**。返回是否真的变了。
///
/// 档位：**观测**（5 个槽的存在）+ **推断**（"到 5 就不再涨"由槽数推出；
/// 缺"按下后按钮变灰"的观测）。
```

### `L645–L646` — fn remove_soldier(&mut self) -> bool
- Scope: `impl PlayerEntry`

```rust
/// `RemoveSoldierButton`：减一个士兵，**饱和在 0**。删人是 `RemovePlayerButton` 的事。
/// 档位：同 [`PlayerEntry::add_soldier`]。
```

### `L655` — fn change_team(&mut self)
- Scope: `impl PlayerEntry`

```rust
/// `ChangeTeamButton`：换队。档位：**观测**（按钮存在）+ **推断**（换到对面）。
```

### `L660–L661` — fn soldier_slots(&self) -> [(u8, bool); MAX_SOLDIERS_PER_PLAYER as usize]
- Scope: `impl PlayerEntry`

```rust
/// 该行要画的槽：`(槽下标, 是否已占用)`，共 [`MAX_SOLDIERS_PER_PLAYER`] 个。
/// 未占用的槽画 `res://empty_soldier.svg`（观测，`docs/16` §2.1.5）。
```

### `L673–L675`

```rust
// ===========================================================================
// 7. 关卡数据 → 这一屏的取值（士兵数 / 回合上限）
// ===========================================================================
```

### `L677–L683` — fn campaign_soldier_count(index: usize) -> Option<u32>

```rust
/// 战役第 `index` 关的**我方士兵数**（`SETUPS[index].soldiers`）。
///
/// 档位：**逐位**（`0x476320(mgr, player, N)` 的 `edx` 立即数；`docs/10` §4 的 `S` 列，
/// 385 份回放的 `R` 列 21/21 一致）。
///
/// 这条存在的理由：`docs/16` §13 附 1 记着"默认士兵数曾被做成 1、丢掉关卡数据"这个错。
/// 战役局**必须**用这里的值。
```

### `L688–L691` — fn campaign_turn_limit(index: usize) -> Option<Option<u32>>

```rust
/// 战役第 `index` 关的回合上限：`Some(None)` = 该关无上限，`None` = 没有这一关。
///
/// 档位：**逐位**（`turn_limit_info` 载荷的 `N`；`docs/10` §4 的 `S` 列）。
/// 载荷第一个 u32 恒为 `1`、语义**未知**（`docs/10` §7 第 14 条），故不建模。
```

### `L696–L698`

```rust
// ===========================================================================
// 8. Start / Cancel 的屏切换
// ===========================================================================
```

### `L700` — enum SetupAction

```rust
/// 按下按钮之后的去向。
```

### `L703` — `enum SetupAction`

```rust
/// 进对局（[`Screen::PlayScreen`]）。
```

### `L705` — `enum SetupAction`

```rust
/// 什么都不做，**也不提示**。
```

### `L707` — `enum SetupAction`

```rust
/// 退回某一屏。
```

### `L711–L715` — fn can_start(entries: &[PlayerEntry]) -> bool

```rust
/// `Start` 能不能开始：**两个队都要有人**（自己 + 一个对手）。
///
/// 档位：**观测**（`docs/16` §2.1.5：不加 Bot 直接 ` Start ` 是**静默无操作**；
/// `docs/06-verification.md` (6-14) 是同一个观测）。
/// 判据取"两队都非空"是**推断**：缺"每队一人的边界"与"3 人 2:1 算不算"的观测。
```

### `L720–L724` — fn start_action(entries: &[PlayerEntry]) -> SetupAction

```rust
/// `GameSetup` 的 ` Start `：有对手 → `PlayScreen`；没对手 → 静默。
///
/// 档位：**观测**（`Start` → `PlayScreen.visible=1`，`docs/16` §2.1.5；屏名逐位）。
/// ⚠️ 与 `docs/16` §14.1 第 15 条对齐：原版是**纯静默**；我们自己的客户端曾给一句提示，
/// 那是**自定**行为，[`SetupAction::SilentNoOp`] 才是原版。
```

### `L733–L737` — fn exit_action() -> SetupAction

```rust
/// `GameSetup` 的返回键（`ExitButtonContainer/{ClipButton,LongPressButton}`，`return.svg`）。
///
/// 档位：**推断**。依据：进入这一屏的唯一观测路径是
/// `LanLobby/CreateButton` → `GameSetup`（`docs/16` §2.1.4），所以返回应回 `LanLobby`。
/// **缺**：按下这个返回键的观测。
```

### `L742–L745` — fn join_level_start() -> SetupAction

```rust
/// `JoinLevelPopUp` 的 ` Start `（`docs/16` §2.1.3 的 `MarginContainer2/GraphwarButton`）。
///
/// 档位：**推断**。`docs/16` §2.1.3 明写"未按下验证，避免污染存档"；
/// 同屏语义在 `GameSetup` 上是观测（→ `PlayScreen`）⇒ 方向一致，但**没有**直接观测。
```

### `L750–L753` — fn join_level_cancel() -> SetupAction

```rust
/// `JoinLevelPopUp` 的 ` Cancel `（`docs/16` §2.1.3 的 `HBoxContainer3/MarginContainer`）。
///
/// 档位：**推断**。这一屏是从 `Campaign/<level_n>` 打开的（**观测**）；
/// 命令总线里有 `exit_campaign` 键（**逐位**，`0x3b1ed4`/`0x3b1ee2`）⇒ 有回战役屏的路。
```

### `L758–L780`

```rust
// ===========================================================================
// 10. 行构件与接线：9 条 F3 函数落成**有函数体**（vaddr / FDE / 逐指令证据）
// ===========================================================================
//
// 这 9 条在 `fixtures/function_coverage.tsv` 里原来是 **F3**（"地址有登记、但没有 fn"）。
// 落地判据是 `AGENTS.md` §0.5：**每个函数能指到它自己的指令范围**。
//   * 边界：`.eh_frame` FDE（`tools/addr_probe.py fde <vaddr>`）—— 不读 Ghidra 表；
//   * 真名：`fixtures/windows_name_to_addr.tsv`（Windows 2.0.60 DLL **同版本 + 同指令集**
//     的 COFF 符号表，经 `panic::Location` 一对一锚落到 Linux .so 地址）
//     + `fixtures/name_to_addr_v2.tsv`（三向：Win 2.0.60 / Win early2026 / Android 2.0.60）；
//     旁证 = Android arm64 未 strip `.symtab` 里同模块函数的**相对顺序 + 体量**；
//   * 语义：该函数自己的指令（被调者地址、`.rodata` 字面量 + 长度立即数、字段偏移、分支）。
//
// 逐条台账（FDE 范围 / 体量 / 调用者 / Location / 档位）在
// `fixtures/setup_control_anchors.tsv`；推翻了旧结论的那一条记在 `docs/06-verification.md` (6-103.2)。
//
// ⚠️ **两条名字未定**（`AGENTS.md` §0.1：不许把推断写成结论）：
//   * `0x4b_d280` —— 体与 `0x4b_d030`（已确认的 `__init::__inner_init`）**逐项同形**，
//     名字按同族取；**哪一份对应哪个 `#[godot_api] impl I*` 块是推断**（缺 gdext 版本的
//     vtable 槽序对齐）。
//   * `0x4b_ce80` —— 候选 `__register_constants`，但 `fixtures/name_to_addr.tsv` 给的是
//     **4 选 1 的歧义**（{0x4b88d0, 0x4b8a50, 0x4bce80, 0x4bd280}）⇒ 名字标 `?`。
//   * `0x4d_88b0` 已由 LockButton 的 0x95f338+24 定为 FnOnce 入口。
```

### `L782–L785` — const FN_UPDATE_NAME: u64 = 0x4c_1e40

```rust
/// `GraphwarSetupControl::update_name` —— **x86 `0x4c1e40`**（FDE `0x4c1e40..0x4c213e`，`0x2fe` = **766 B**）。
///
/// 名字来源：`windows_name_to_addr.tsv` 唯一锚（`src/graphwar_setup_control.rs:178:127`）。
/// 既有常量 [`FN_PLAYER_NAME`] 指的就是这条。
```

### `L788–L789` — const FN_UPDATE_RANK: u64 = 0x4c_2140

```rust
/// `GraphwarSetupControl::update_rank` —— **x86 `0x4c2140`**（FDE `0x4c2140..0x4c27e7`，`0x6a7` = **1703 B**）。
/// 名字来源：唯一锚（`187:121`）。既有常量 [`FN_RANK_ICON`]。
```

### `L792–L796` — const FN_IS_LEADER_LOCAL: u64 = 0x4c_2b90

```rust
/// `GraphwarSetupControl::is_leader_local` —— **x86 `0x4c2b90`**（FDE `0x4c2b90..0x4c2ee2`，`0x352` = **850 B**）。
///
/// [`FN_MODE_PANEL_SYNC`] 是真名确定前的旧称。
/// 返回 **`bool`**（`0x4c2db9 mov bl,1` / `0x4c2e03 xor ebx,ebx` / `0x4c2e15 mov eax,ebx`）。
/// 两个 process 调用点与实测顺序见 tools/setup_messages_oracle.py。
```

### `L799–L800` — const FN_UPDATE_SOLDIERS: u64 = 0x4c_2ef0

```rust
/// `GraphwarSetupControl::update_soldiers` —— **x86 `0x4c2ef0`**（FDE `0x4c2ef0..0x4c44a3`，`0x15b3` = **5555 B**）。
/// 名字来源：唯一锚（`202:47`）。既有常量 [`FN_SOLDIER_ICONS`]。
```

### `L803–L804` — const FN_CONNECT_ENTRY_BUTTONS: u64 = 0x4c_4c20

```rust
/// `GraphwarSetupControl::connect_entry_buttons` —— **x86 `0x4c4c20`**（FDE `0x4c4c20..0x4c5b43`，`0xf23` = **3875 B**）。
/// 名字来源：唯一锚（`257:133`）。既有常量 [`FN_PLAYER_ROW`]。
```

### `L807–L818`

```rust
// ===========================================================================
// 1b. **arm64 2.0.60 侧**的三条手写方法（T98 / `docs/06-verification.md` (6-144)）
// ===========================================================================
//
// ⚠️ 口径：上面那一节的地址是 **x86-64 2.0.60**（ELF vaddr）。下面这三条只在
// **arm64 2.0.60**（`.reference/steam/android-2.0.60/libgraphwarrust.so`，未 strip）里有**真名**，
// 因此只能标成 `*_ARM64`，**绝不能**与 x86 地址互相换算（两份构建布局完全不同）。
//
// 为什么 X86 侧没有它们的名字：它们的函数体里**没有 `panic::Location`**（不 panic、不 unwrap），
// 而 527 台账的归属机制就是 Location 多数投票 ⇒ 它们在 x86 侧**进不了分母**。
// 复算：`tools/loc_xrefs.py` 全量扫 5301 个 Location，`file == src/graphwar_setup_control.rs` 的
// 结构体 70 个，**没有一个**落在这三条的体内（附录 T98 `fixtures/gap_setup.tsv`）。
```

### `L820–L835` — const FN_CLEAR_STATE_ARM64: u64 = 0x4c_6878

```rust
/// `GraphwarSetupControl::clear_state` —— **arm64 `0x4c6878`**（`st_size` = **804 B**；`bl` 调用点 1、数据槽 0）。
///
/// 名字来源：Android 2.0.60 `.symtab` 的 legacy mangled 名
/// `_ZN12graphwarrust22graphwar_setup_control20GraphwarSetupControl11clear_state17h…E`
/// （`c++filt -s rust` 还原；同一地址无别名）。档位：**观测**（兄弟构建真名）。
///
/// 体（**观测**，逐条见 `fixtures/gap_setup.tsv` 的这一行）：
/// * `0x4c68b8` `RichTextLabel::clear()` —— 作用于 `self+0x118`（聊天记录控件）；
/// * `0x4c68e0` `strb wzr,[sp,#0x10]` → `0x4c68f0` `BuildHasher::hash_one` —— 用**单字节 `false`** 作键
///   在 hashbrown 表里查图标（`self+0x210/0x218/0x228/0x230` 是调用者传进来的 map），
///   `0x4c699c` / `0x4c6adc` 两次 `Button::set_button_icon`（作用于 `self+0xc0` / `self+0xe0`）；
/// * `0x4c6b34` `strb wzr,[x19,#0x1f6]` 将聊天图标状态设为 0。
/// * `0x4c6b58` `CanvasItem::set_visible(false)` 作用于 `self+0x100`。
///
/// Linux `ready` 后直接调用 `0x4c1ae0`，观察到 ChatBox、两枚聊天按钮和 ChatPopUp
/// 四个接收者，未改动消息向量。见 `tools/setup_control_oracle.py`。
```

### `L837` — const FN_CLEAR_STATE_ARM64_SIZE: u32 = 804

```rust
/// 见 [`FN_CLEAR_STATE_ARM64`]：`.symtab` 的 `st_size`。
```

### `L840–L843` — const CLEAR_STATE_CHAT_OFFSET: usize = 0x118

```rust
/// `clear_state` 清空的聊天框字段偏移：**`+0x118`**（`Option<Gd<RichTextLabel>>`）。
///
/// 档位：**观测**（x86 `0x4c1b18` / arm64 `0x4c68b8` 的 `RichTextLabel::clear()` 作用于
/// `self+0x118`）。
```

### `L846–L849` — const CLEAR_STATE_ICON_BUTTON_OFFSETS: [usize; 2] = [0xc0, 0xe0]

```rust
/// `clear_state` 复位图标键的两个按钮字段偏移：**`+0xc0` / `+0xe0`**（`Option<Gd<Button>>`）。
///
/// **观测**。`ready` 存入 `ChatButtonSetup` 与 `ChatButtonPlay`，Linux
/// `0x4c1c12` / `0x4c1d73` 在两个目标上依次调用 `Button::set_button_icon`。
```

### `L852–L857` — const CLEAR_STATE_DEFAULT_ICON_KEY: u8 = 0

```rust
/// `clear_state` 查询默认图标时用的贴图表键：**`0_u8`**。
///
/// 档位：**观测**（x86 `0x4c1b46` / `0x4c1c98` 的 `mov byte [rsp+0x18],0`；arm64
/// `0x4c68e0 strb wzr,[sp,#0x10]` 后进 `BuildHasher::hash_one`）。贴图表本身经
/// `GraphwarTextureLoader` 的哈希表查（**观测**：调用点落在本模块 `clear_state` 体内，
/// 表类型未从二进制完整解出）。
```

### `L860` — const CLEAR_STATE_CHAT_NODE: &str = "ChatBox"

```rust
/// `ready` 在 `0x4d0850` 取得的聊天框，`0x4c1b18` 清空同一对象（**观测**）。
```

### `L863–L864` — fn clear_state_pure(chat_log: &mut Vec<String>, icon_keys: &mut [u8; 2]) -> usize

```rust
/// 独立信号测试用的日志和图标键。这里的日志记录用户提交，不等同于服务器聊天记录。
/// 实机场景使用 [`SetupControlCore::clear_state`]，保留 `chat_messages`。
```

### `L866` — `fn clear_state_pure(chat_log: &mut Vec<String>, icon_keys: &mut [u8; 2]) -> usize`

```rust
// 1) +0x118：聊天记录先清空。
```

### `L868` — `fn clear_state_pure(chat_log: &mut Vec<String>, icon_keys: &mut [u8; 2]) -> usize`

```rust
// 2)+3) +0xc0 / +0xe0：两个图标键复位为默认键 0_u8。
```

### `L873–L885` — const FN_ENABLE_PLAY_CHAT_BUTTON_ARM64: u64 = 0x4c_a2f4

```rust
/// `GraphwarSetupControl::enable_play_chat_button` —— **arm64 `0x4ca2f4`**（`st_size` = **76 B**，本模块最小）。
///
/// 体（**观测**，全读 = 12 条指令）：
/// ```text
/// 0x4ca2f8  ldr  x8,[x0,#0xd8] / cmp x8,#1 / b.ne 返回   ; +0xd8/+0xe0 = RawGd<BaseButton> 的 niche 判空
/// 0x4ca324  bl   RawGd::check_rtti(…, "upcast_ref", 10)  ; gdext 的 upcast 检查（上下文串是 gdext 自己的）
/// 0x4ca32c  eor  w1,w19,#1                               ; w1 = !enabled
/// 0x4ca338  b    BaseButton::set_disabled                ; tail-call
/// ```
/// ⇒ **语义：`play_chat_button.set_disabled(!enabled)`**（极性 `!` 有指令证据 `eor w1,w19,#1`）。
///
/// 取名「ChatButtonPlay」的依据：本模块 11 个 `get_node` 名字里只有它叫 Play+Chat（**观测**，串表）；
/// 它和 `+0xd8` 的绑定是**推断**（缺 onready 赋值点的逐条对照）——见 [`PLAY_CHAT_BUTTON_NODE`]。
```

### `L887` — const FN_ENABLE_PLAY_CHAT_BUTTON_ARM64_SIZE: u32 = 76

```rust
/// 见 [`FN_ENABLE_PLAY_CHAT_BUTTON_ARM64`]：`.symtab` 的 `st_size`（本模块 52 条里最小）。
```

### `L890–L892` — const PLAY_CHAT_BUTTON_NODE: &str = "ChatButtonPlay"

```rust
/// 「play/chat 按钮」的节点名 —— 候选来自 11 个 `get_node` 串表（`0x19ea20`… 区域）。
///
/// 档位：**推断**（名字本身是观测；与 `self+0xd8` 字段的对应未逐条证）。
```

### `L895–L901` — fn play_chat_button_disabled(enabled: bool) -> bool

```rust
/// `enable_play_chat_button` 的**极性**：`set_disabled(!enabled)`。
///
/// 档位：**逐位**（arm64 `0x4ca32c eor w1,w19,#1` —— 对入参取反后才进
/// `BaseButton::set_disabled`；`0x4ca338` 的 tail-call 实参就是 `w1`）。
///
/// 抽成常量函数的唯一理由：让"极性"成为**可断言**的东西（`AGENTS.md` §0.5 —— 期望值只能来自
/// 反汇编，不能来自我方实现的输出）。它不是原版的函数，只是本文件的一个测试钩子。
```

### `L906–L912` — const FN_ON_VISIBILITY_CHANGE_ARM64: u64 = 0x4c_91e4

```rust
/// `GraphwarSetupControl::on_visibility_change` —— **arm64 `0x4c91e4`**（`st_size` = **140 B**）。
///
/// 体（**观测**，全读）：`0x4c9200` `base_mut()` → `0x4c9214` `check_rtti(…,"upcast_ref",10)`
/// → `0x4c9234` `Object::call_deferred(<名>, 长度 18, 无参)` → 两次 guard drop。
/// 方法名字面量在 `.rodata` **`0x1a1617`**（长度立即数 `0x12` = 18）⇒ 见 [`DEFERRED_FORCE_TITLE_UPDATE`]。
///
/// ⚠️ x86 侧没有它的 Location（体内无 panic）⇒ 527 分母里没有它；Linux 侧是否被内联**未证**。
```

### `L914` — const FN_ON_VISIBILITY_CHANGE_ARM64_SIZE: u32 = 140

```rust
/// 见 [`FN_ON_VISIBILITY_CHANGE_ARM64`]：`.symtab` 的 `st_size`。
```

### `L917–L921` — const DEFERRED_FORCE_TITLE_UPDATE: &str = "force_title_update"

```rust
/// `on_visibility_change` 里 `call_deferred` 的**方法名** —— `.rodata` `0x1a1617`，长度 18。
///
/// 档位：**逐位**（字节 = `force_title_update`，长度立即数 `mov w2,#0x12` 在 `0x4c9228`；
/// arm64 与 x86 都能在 `.rodata` 里按同一串找到）。它和 `#[func] fn force_title_update` 同名
/// ⇒ 原版是"延迟调自己"的写法（**观测**）。
```

### `L924–L928` — const FN_SETUP_INNER_INIT: u64 = 0x4b_d030

```rust
/// `graphwar_setup_control::_::__init::__inner_init`（第 1 份实例）—— **x86 `0x4bd030`**
/// （FDE `0x4bd030..0x4bd27f`，`0x24f` = **591 B**；唯一 Location `608:1`）。
///
/// 档位：**观测**（名字 = `windows_name_to_addr.tsv` 唯一锚 + `name_to_addr_v2.tsv` 唯一锚）。
/// 体是 gdext 宏产物：把某个 `#[godot_api] impl I*` 块的接口登记进静态存储。
```

### `L931–L933` — const FN_SETUP_INNER_INIT_V2: u64 = 0x4b_d280

```rust
/// `__init::__inner_init` 的**第 2 份实例** —— **x86 `0x4bd280`**（FDE `0x4bd280..0x4bd426`，`0x1a6` = **422 B**；Location `95:1`）。
///
/// 档位：**观测**（体）/**推断**（它是 4 份里的哪一份）。依据见该函数的文档。
```

### `L936–L939` — const FN_SETUP_REGISTER_CONSTANTS_CANDIDATE: u64 = 0x4b_ce80

```rust
/// 候选 `__register_constants` —— **x86 `0x4bce80`**（FDE `0x4bce80..0x4bd028`，`0x1a8` = **424 B**；Location `95:1`）。
///
/// ⚠️ **名字未定**：`fixtures/name_to_addr.tsv` 把 `__register_constants` 判成"歧义"，
/// 候选 4 个（`{0x4b88d0, 0x4b8a50, 0x4bce80, 0x4bd280}`）。体是观测的，名是未知的。
```

### `L942` — const FN_SETUP_LOCK_ONCE: u64 = 0x4d_88b0

```rust
/// LockButton 的 FnOnce 入口，重复调用入口是 `0x4d1e00`（观测）。
```

### `L945–L949` — const F3_ANCHORS: &[(u64, u64, u64, u32, &str, Evidence)] = &[

```rust
/// 本批 9 条的 `(vaddr, fde_lo, fde_hi, size, 真名或候选名, 名字档位)`。
///
/// 档位：**逐位**（FDE 范围 = `.eh_frame` 解出来的边界，`tools/addr_probe.py fde` 可复跑）。
/// 这张表是为了让"每条都能指到自己的指令范围"变成**可断言的数据**，
/// 而不是散在 9 份 doc 注释里。
```

### `L962` — enum Evidence

```rust
/// 一条结论的档位（`AGENTS.md` §0.3 的四档）。
```

### `L965` — `enum Evidence`

```rust
/// 与真二进制逐字节/逐位对拍。
```

### `L967` — `enum Evidence`

```rust
/// 能指到反汇编地址 / `.rodata` 字节。
```

### `L969` — `enum Evidence`

```rust
/// 有依据但未证；**必须**在文档里写清缺什么。
```

### `L971` — `enum Evidence`

```rust
/// 不知道。
```

### `L975–L978` — const NODE_NAME_LITERALS: &[(&str, u64, usize)] = &[

```rust
/// `.rodata` 里的节点名字面量 + 长度（**逐位**：`lea` 目标 + 紧随的 `mov r<n>d,<len>` 立即数）。
///
/// 生成方法（可复跑）：`tools/addr_probe.py dis <vaddr>`，找 `lea rcx,[rip+X]` 与
/// 紧随的长度立即数，再用 `loc_xrefs.Elf.read(va, len)` 读出字节自校验。
```

### `L994–L996` — const GD_OP_LITERALS: &[(&str, u64, usize)] = &[

```rust
/// `Gd` 操作包装用的**操作名字面量**（`.rodata` + 长度立即数）。
///
/// 与 `src/graphwar_nodes.rs` 的 [`GdOp`] 是同一批名字（那里已逐条验过 4 个操作名穷举）。
```

### `L1004–L1006` — const MSG_UPCAST_FAILED: &str = "Upcast failed. This is a bug; please report it."

```rust
/// `upcast_ref` 失败臂的 panic 文案（`.rodata` `0x1c2a4b`，长度立即数 `0x2f` = **47**）。
///
/// 档位：**逐位**（`0x4c2096` 的 `lea` + `0x4c20b0 mov esi,0x2f`）。
```

### `L1009–L1011` — const MSG_OPTION_UNWRAP: &str = "called `Option::unwrap()` on a `None` value"

```rust
/// 原版经 `unwrap()` 在 `None` 上 panic 时的文案（std 侧常量，**逐位**：这就是 std 的串）。
///
/// 用它的地方逐条记在调用点的 doc 里（每个函数都有自己的 panic 槽地址）。
```

### `L1014–L1019` — const MSG_ALREADY_MUTABLY_BORROWED: &str = "already mutably borrowed"

```rust
/// `RefCell::borrow_mut` 冲突臂的文案。
///
/// ⚠️ **推断**：这一臂在原版是 std 的 `RefCell` 借用冲突 panic（`0x4c2e40`/`0x4d891c`
/// 引的是 `src/graphwar_setup_control.rs` 的 Location 槽 + `BorrowMutError` 路径）；
/// **具体文案串未在 `.rodata` 定位**（std 侧按版本会变）⇒ 这里用我方文案，
/// "会 panic" 是观测的，"文案" 是推断。
```

### `L1022–L1024`

```rust
// ---------------------------------------------------------------------------
// 10.1 两条接缝（原版这里是 gdext / 引擎调用）
// ---------------------------------------------------------------------------
```

### `L1026–L1029` — struct GdHandle

```rust
/// 原版一个 `Gd<T>` 句柄 = **两个字**。
///
/// 判据（**观测**）：这 5 个函数把入参 `rsi:rdx` **成对**存储/传递（`0x4c1e57`/`0x4c1e5c`），
/// 再整对交给 `0x4066c0`（`Gd` 操作包装 B）与 `0x447e20`（`upcast_ref` 单态化）。
```

### `L1032` — `struct GdHandle`

```rust
/// 引擎对象指针。
```

### `L1034` — `struct GdHandle`

```rust
/// 缓存的 RTTI 指针（gdext 的 `Gd` 第二字）。
```

### `L1039` — const NULL: GdHandle = GdHandle
- Scope: `impl GdHandle`

```rust
/// 空句柄（`obj == 0`）。`0x4c1e9e test r14,r14 / je` 判的就是它。
```

### `L1051–L1056` — struct OpaqueValue

```rust
/// 管理器里查到的一个值（**不透明，3 个字**）。
///
/// 判据（**观测**）：`0x4c1fd9..0x4c2002` 用 `0x91e260`（`Rc::clone` 垫片）克隆前两字，
/// 再单独搬一个字（`0x4c1ff2 mov rax,[rsp+0x38]`）。
/// **字段语义未解**（缺：`GraphwarNameManager` / `GraphwarRankManager` 的值类型定义），
/// 所以本层只透传，不解释 —— 这是"宁可标未知也不编语义"。
```

### `L1064–L1068` — struct ModuleSlot(pub &'static str)

```rust
/// 模块容器里拿到的一个模块句柄（`ModuleContainer::get::<M>()` 的结果）。
///
/// 原版的 `M` 是 72–296 字节的对象本体，**内部字段布局只有被本批函数读到的那几处是观测的**
/// （逐处写在 [`SetupModules`] 的方法文档里）。用 `Copy` 的句柄是为了让"取出模块 → 继续用"
/// 不引入借用冲突（原版是 `Rc<RefCell<..>>`，`borrow()` 标志在 `+0x10`）。
```

### `L1072–L1073` — trait SetupEngine

```rust
/// 引擎侧（Godot）接缝：原版这些调用都走 GOT 槽 / gdext 包装，引擎侧成员名**未解**的
/// 一律在方法文档里标出来（`AGENTS.md`：间接调用不能只看 `call rel32`）。
```

### `L1075–L1076` — fn gd_clone(&mut self, src: GdHandle) -> Option<GdHandle>
- Scope: `trait SetupEngine`

```rust
/// `0x4066c0` + 操作名 `"clone"`(5 B @`0x1bfe73`) —— `Gd` 操作包装 B 的 clone 臂。
/// 失败形态是 `Result`（原版 `0x4066c0` 多一条成败判别，见 `src/graphwar_nodes.rs`）。
```

### `L1079–L1081` — fn upcast_ref(&mut self, src: GdHandle) -> Option<GdHandle>
- Scope: `trait SetupEngine`

```rust
/// `0x447e20`（`update_name`/`update_rank`/`update_soldiers`/`connect_entry_buttons` 共用）
/// 与 `0x4061a0`（`update_name` 尾段）—— `upcast_ref` 单态化。
/// 返回 `None` ⇒ 原版走 `MSG_UPCAST_FAILED` 的 panic 臂。
```

### `L1084–L1086` — fn get_node_by_name(&mut self, base: GdHandle, name: &str) -> Option<GdHandle>
- Scope: `trait SetupEngine`

```rust
/// `0x3ac770` / `0x3acb00` / `0x3ab590` / `0x3ad570` / `0x3adc50`
/// —— 11 个 `get_node_by_name` 单态化里的 5 个（按返回类型分，`src/graphwar_nodes.rs` §3）。
/// 返回 `None` ⇒ 原版 `unwrap()` panic。
```

### `L1089` — fn to_godot(&mut self, src: GdHandle) -> Option<GdHandle>
- Scope: `trait SetupEngine`

```rust
/// `0x407580` + 操作名 `"to_godot"`(8 B @`0x19f850`)。
```

### `L1092` — fn set_texture(&mut self, icon: GdHandle, tex: GdHandle)
- Scope: `trait SetupEngine`

```rust
/// `0x3a01a0` + 操作名 `"set_texture"`(11 B @`0x1c2d61`)。
```

### `L1095–L1096` — fn gd_touch(&mut self, src: GdHandle)
- Scope: `trait SetupEngine`

```rust
/// `0x41ce80` / `0x405c70` / `0x405d20` / `0x4068f0` 一族 —— `Gd` 引用计数/借用包装。
/// **语义未解**（缺：引擎侧成员名）；本层只记"发生了这一步"。
```

### `L1100–L1104` — trait SetupModules

```rust
/// 模块容器接缝：每个方法 = **一个** `ModuleContainer::get::<M>()` 单态化。
///
/// 返回 `None` ⇒ 原版 `get` 返回 `None`，由**各调用点自己的** `unwrap()` panic
/// （每个函数的 panic 槽地址写在该函数文档里）。
/// 各 `get` 的地址来自 `docs/02-module-map.md` §22.3 的 25 模块表（**逐位**：三路证据交集）。
```

### `L1106` — fn name_manager(&mut self) -> Option<ModuleSlot>
- Scope: `trait SetupModules`

```rust
/// `0x46ba20` = `get::<GraphwarNameManager>()`。**观测**（§22.3 表 + `0x4c1e84`）。
```

### `L1108` — fn rank_manager(&mut self) -> Option<ModuleSlot>
- Scope: `trait SetupModules`

```rust
/// `0x46bfe0` = `get::<GraphwarRankManager>()`。**观测**（`0x4c218e`）。
```

### `L1110` — fn soldier_manager(&mut self) -> Option<ModuleSlot>
- Scope: `trait SetupModules`

```rust
/// `0x46a770` = `get::<GraphwarSoldierManager>()`。**观测**（`0x4c2f46`）。
```

### `L1112` — fn team_manager(&mut self) -> Option<ModuleSlot>
- Scope: `trait SetupModules`

```rust
/// `0x46b8b0` = `get::<GraphwarTeamManager>()`。**观测**（`0x4c2f90`）。
```

### `L1114` — fn graphics_manager(&mut self) -> Option<ModuleSlot>
- Scope: `trait SetupModules`

```rust
/// `0x46a8e0` = `get::<GraphwarGraphicsManager>()`。**观测**（`0x4c2fdd`）。
```

### `L1117–L1122` — fn name_row(&mut self, mgr: ModuleSlot, index: i32) -> Option<OpaqueValue>
- Scope: `trait SetupModules`

```rust
/// `GraphwarNameManager` 的 `HashMap<i32, _>` 查找。
///
/// 字段偏移（**观测**，全在 `0x4c1f37..0x4c1fd9`）：
/// `+0x48` = `len`（为 0 直接跳过，`0x4c1f37 cmp qword [r14+0x48],0`）、
/// `+0x30` = 桶控制字节、`+0x38` = 桶掩码、`+0x50` = hasher 状态、
/// 键比较 `0x4c1fa6 cmp ebx,[rsi-0x20]`（键在桶里 −0x20 处）、值自 `+0x18` 起。
```

### `L1125–L1126` — fn rank_row(&mut self, mgr: ModuleSlot, rank_id: u32) -> Option<OpaqueValue>
- Scope: `trait SetupModules`

```rust
/// `GraphwarRankManager` 的按 rank 查找（`0x4c2255 call 0x47dec0` = 哈希，随后 hashbrown 探测）。
/// 字段偏移**未解**（本函数只用了 `0x47dec0` 之后的探测，桶基址在寄存器里转手多次）。
```

### `L1129–L1130` — fn get_team(&mut self, mgr: ModuleSlot, team_id: u32) -> Option<ModuleSlot>
- Scope: `trait SetupModules`

```rust
/// `GraphwarTeamManager::get_team`（**x86 `0x3c2120`**，`docs/02` §… 函数表；
/// 也是 `0x473520 get_alive_teams` 的同一个被调者）。返回队伍句柄。
```

### `L1133–L1135` — fn soldier_slots(&mut self, mgr: ModuleSlot, team: ModuleSlot) -> Vec<bool>
- Scope: `trait SetupModules`

```rust
/// `GraphwarSoldierManager` 上的"这支队伍里几个兵"—— `update_soldiers` 用它决定
/// 画几个 `SkinIcon`。**语义推断**（缺：`0x3bf230` 之外那几条被调者的字段读法），
/// 只有"遍历 + 上限 5"两处是观测（[`MAX_SOLDIERS_PER_PLAYER`]）。
```

### `L1138–L1139` — fn apply_name_row(&mut self, label: GdHandle, row: OpaqueValue)
- Scope: `trait SetupModules`

```rust
/// `0x3ec130`（`update_name` 尾段，`rdi=&标签`、`rsi=&查到的值`）—— 把行数据交给标签。
/// **引擎侧成员名未解**（缺：`0x3ec130` 体内的 GOT 槽成员名）。
```

### `L1143–L1146` — const SOLDIER_ICON_ORDER: [&str; 4] = ["SkinIcon", "FaceIcon", "HatIcon", "EmptyIcon"]

```rust
/// `5` 个槽（[`MAX_SOLDIERS_PER_PLAYER`]）里"该画哪几种图标"的**顺序**。
///
/// 判据（**观测**）：`0x4c2ef0` 里 `get_node` 的字面量顺序就是
/// `SoldierIconContainer` → `SkinIcon` → `FaceIcon` → `HatIcon` → `EmptyIcon`。
```

### `L1149–L1151`

```rust
// ---------------------------------------------------------------------------
// 10.2 五个行构件 / 接线函数
// ---------------------------------------------------------------------------
```

### `L1153–L1162` — struct SetupControlIntent

```rust
/// 我方**纯意图**类型：把原版本模块的**关联函数/方法**（符号表真名
/// `graphwarwarrust::graphwar_setup_control::GraphwarSetupControl::*`）按原版的类型归属落下来。
///
/// ⚠️ **这个名字用过一次改名**（T63）：原版 `GraphwarSetupControl` **就是那个 Godot 类本体**
/// （`#[derive(GodotClass)] struct` + 方法体都写在 `src/graphwar_setup_control.rs` 里，
/// 证据：`_::__init::__inner_init 0x4bcc60` 的 `panic::Location` 落本文件；
/// `tools/addr_probe.py locs 0x4bcc60`）。T63 把 `src/_scaffold/graphwar_setup_control_class.rs`
/// 的节点类搬回本文件后，两者会撞名，所以这份**纯数据**意图类型让出名字，改成
/// `SetupControlIntent` —— 原版**没有**这个类型，它只是本文件那些关联函数的 `self` 形状。
/// （T57 在 `graphwar_plane.rs` 上踩过同一个坑，处置相同：`GraphwarPlane` → `PlaneIntent`。）
```

### `L1166–L1169` — const RANK_ICON_LAYERS: usize = 3

```rust
/// `RankIcon` 上被 `set_texture` 的层数。
///
/// 档位：**观测**（`0x4c2140` 里 `"set_texture"` 字面量出现 **3** 次：
/// `0x4c235f` / `0x4c2509` / `0x4c2639`，每段前各一条 `"upcast_ref"` 与 `"to_godot"`）。
```

### `L1172–L1174` — const ENTRY_BUTTONS: [&str; 4] = [

```rust
/// `connect_entry_buttons` 取的 4 个按钮节点名（顺序 = `.rodata` 字面量顺序）。
///
/// 档位：**逐位**（名字 + 长度立即数，见 [`NODE_NAME_LITERALS`]）。
```

### `L1183–L1205` — fn update_name<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(
- Scope: `impl SetupControlIntent`

```rust
/// `GraphwarSetupControl::update_name` —— **x86 `0x4c1e40`**。
///
/// 关联函数（无 `self`）：`(index: i32, label: Gd, modules: &Rc<RefCell<ModuleContainer>>)`。
/// 实参形态由**调用点**读出（`0x4d3ff5` 一族：`edi=r14d`、`rsi=rbp`、`rdx=r13`、
/// `rcx=[[rsp+0x68]+0x238]`）。
///
/// ```text
/// 4c1e61..4c1e8c  borrow() + get::<GraphwarNameManager>()(0x46ba20)，None ⇒ panic 0x4c207b
/// 4c1e9e/4c1ea8   test r14/r15                    ; 空 Gd 跳过 clone
/// 4c1ebe call 0x4066c0                            ; Gd 包装 B，"clone"(5 B)
/// 4c1ed2 call 0x447e20                            ; upcast_ref；4c1ed7 cmp [rsp+0x10],1 ⇒ 失败臂
/// 4c2096 lea <"Upcast failed…">(0x1c2a4b) + esi=0x2f  ; panic 47 字节文案
/// 4c1ef3 call 0x3ac770 + "PlayerNameLabel"(15, r8d=0xf @0x4c1ef8)  ; get_node_by_name
/// 4c1f37 cmp qword [r14+0x48],0 / je 0x4c2047     ; NameManager 的表为空 ⇒ 收尾
/// 4c1f4b call 0x47dec0                            ; 对 index 求哈希
/// 4c1fa6 cmp ebx,[rsi-0x20]                       ; 键比较（键在桶里 −0x20）
/// 4c1fe2 call *[0x9ba8f0] = 0x91e260              ; Rc::clone 查到的值
/// 4c2019 call 0x4061a0                            ; Gd 包装，"upcast_ref"(10 B)
/// 4c2028 call 0x3ec130(rdi=&标签, rsi=&值)        ; 交给标签（引擎侧成员名未解）
/// ```
///
/// 档位：**观测**（顺序、字面量、偏移、panic 槽）。`0x3ec130` / `0x4061a0` 的
/// 引擎侧成员名**未解**，只落"调了它 + 实参是什么"。
```

### `L1212–L1213` — `impl SetupControlIntent > fn update_name<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(`

```rust
// 0x4c1e40  —— 本函数起点；FDE 0x4c1e40..0x4c213e（0x2fe = 766 B）
// 0x4c1e84 call 0x46ba20 —— 第一个动作就是取 NameManager
```

### `L1214` — inline: `let names = modules.name_manager().expect(MSG_OPTION_UNWRAP);`

```rust
// panic 槽 0x4c207b
```

### `L1215` — `impl SetupControlIntent > fn update_name<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(`

```rust
// 0x4c1e9e / 0x4c1ea8：Gd 非空才 clone（`test r14,r14` + `test r15,r15`）
```

### `L1218` — inline: `owned = engine.gd_clone(label).expect(MSG_OPTION_UNWRAP);`

```rust
// 0x4c1ebe call 0x4066c0
```

### `L1220` — `impl SetupControlIntent > fn update_name<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(`

```rust
// 0x4c1ed2：upcast_ref；失败臂 0x4c208a → panic(47 字节文案)
```

### `L1222` — `impl SetupControlIntent > fn update_name<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(`

```rust
// 0x4c1ef3：节点名 "PlayerNameLabel"（15 B @0x1c2d52）
```

### `L1225` — inline: `.expect(MSG_OPTION_UNWRAP);`

```rust
// 0x4c20bd
```

### `L1226` — `impl SetupControlIntent > fn update_name<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(`

```rust
// 0x4c1f37..0x4c1fd9：按 index 查 NameManager 的表；查不到就什么都不做
```

### `L1228` — `impl SetupControlIntent > fn update_name<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(`

```rust
// 0x4c1fe2 Rc::clone → 0x4c2019 upcast_ref → 0x4c2028 交给标签
```

### `L1232` — `impl SetupControlIntent > fn update_name<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(`

```rust
// 0x4c2047 起：收尾（解除 borrow、掉引用、drop）
```

### `L1235–L1253` — fn update_rank<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(
- Scope: `impl SetupControlIntent`

```rust
/// `GraphwarSetupControl::update_rank` —— **x86 `0x4c2140`**。
///
/// 关联函数：`(index: i32, node: Gd, modules: &Rc<..>, rank_id: u64)` ——
/// 第 4 项从 `r8` 进来（调用点 `0x4d3a5f mov r8,[rsp+0xa0]`）。
///
/// ```text
/// 4c2168..4c2196  borrow() + get::<GraphwarRankManager>()(0x46bfe0)，None ⇒ panic 0x4c26de
/// 4c21b7/4c21c8   Gd 包装 B "clone"(5 B)，随后 4c21dc call 0x447e20 = upcast_ref
/// 4c21f6 call 0x3acb00 + "RankIcon"(8 B @0x19fb70, r8d=8 @0x4c2202)
/// 4c2255 call 0x47dec0                            ; rank 值哈希 + hashbrown 探测
/// ---- 3 段同形块（每段：upcast_ref → to_godot → set_texture → gd_touch）----
/// 4c22e9 "upcast_ref"(10) / 4c2309 0x41ce80 / 4c231e "to_godot"(8) 0x407580
/// 4c235f "set_texture"(11) 0x3a01a0 / 4c23bd 0x405d20
/// 4c2493 / 4c24b3 / 4c24c8 / 4c2509 / 4c255f     ; 第 2 段
/// 4c25e2 / 4c25cd / 4c25f8 / 4c2639 / 4c2697     ; 第 3 段
/// ```
///
/// 档位：**观测**（3 段的存在与每段的字面量顺序）。**推断**：为什么是 3 段
/// （缺：`RankIcon` 有 3 层贴图 还是 3 个段位档 —— 需要真机读 `RankIcon` 的子节点）。
```

### `L1260` — `impl SetupControlIntent > fn update_rank<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(`

```rust
// 0x4c2140  —— 本函数起点；FDE 0x4c2140..0x4c27e7（0x6a7 = 1703 B）
```

### `L1261` — inline: `let ranks = modules.rank_manager().expect(MSG_OPTION_UNWRAP);`

```rust
// 0x46bfe0
```

### `L1264` — inline: `owned = engine.gd_clone(node).expect(MSG_OPTION_UNWRAP);`

```rust
// 0x4c21b7
```

### `L1266` — inline: `let up = engine.upcast_ref(owned).expect(MSG_UPCAST_FAILED);`

```rust
// 0x4c21dc
```

### `L1269` — inline: `.expect(MSG_OPTION_UNWRAP);`

```rust
// 0x4c21f6
```

### `L1270` — `impl SetupControlIntent > fn update_rank<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(`

```rust
// 4c2255：先按 rank 值查一次
```

### `L1272` — `impl SetupControlIntent > fn update_rank<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(`

```rust
// 3 段同形块（4c22e9 / 4c2493 / 4c25e2）
```

### `L1276` — inline: `.expect(MSG_UPCAST_FAILED);`

```rust
// "upcast_ref"(10)
```

### `L1277` — inline: `engine.gd_touch(tex);`

```rust
// 0x41ce80 / 0x405d20
```

### `L1278` — inline: `let gd = engine.to_godot(tex).expect(MSG_OPTION_UNWRAP);`

```rust
// "to_godot"(8)
```

### `L1279` — inline: `engine.set_texture(icon, gd);`

```rust
// "set_texture"(11)
```

### `L1283–L1302` — fn update_soldiers<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(
- Scope: `impl SetupControlIntent`

```rust
/// `GraphwarSetupControl::update_soldiers` —— **x86 `0x4c2ef0`**（本屏最大的函数，`0x15b3` = 5555 B）。
///
/// 关联函数：`(index: i32, node: Gd, modules: &Rc<..>, extra: u64)`（第 4 项从 `r8`）。
///
/// ```text
/// 4c2f1b..4c2f4e  borrow() + get::<GraphwarSoldierManager>()(0x46a770)，None ⇒ panic 0x4c419a
/// 4c2f90 call 0x46b8b0   get::<GraphwarTeamManager>()
/// 4c2fdd call 0x46a8e0   get::<GraphwarGraphicsManager>()
/// 4c3029 call 0x3c2120   GraphwarTeamManager::get_team
/// 4c3086 call 0x3bf230   （与 is_leader_local 同一个被调者）
/// 4c30e6 call 0x3adc50 + "SoldierIconContainer"(20 B @0x1c2da6, r8d=0x14 @0x4c30f2)
/// 4c337b "SkinIcon"(8 B @0x19f3d0, r8d=8 @0x4c3370)    → 4c33b5 upcast_ref / 4c3608 to_godot / 4c3653 set_texture
/// 4c3734 "FaceIcon"(8 B @0x19f180, r8d=8 @0x4c3729)    → 同三步
/// 4c3aef "HatIcon"(7 B @0x1c2dba, r8d=7 @0x4c3ae4)     → 同三步
/// 4c3ebf "EmptyIcon"(9 B @0x1c2dc1, r8d=9 @0x4c3eb4)  → 同三步
/// ```
///
/// 档位：**观测**（4 个图标名 + 长度、3 个 `get` 的顺序、`get_team`/`0x3bf230` 的被调）。
/// **推断**：每个图标应不应该画由槽占用决定 —— 槽数 5 是逐位（[`MAX_SOLDIERS_PER_PLAYER`]），
/// "占用则画 Skin/Face/Hat、否则画 Empty" 这一层是**推断**（缺：真实局面下 4 个图标的显示组合观测）。
```

### `L1309` — `impl SetupControlIntent > fn update_soldiers<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(`

```rust
// 0x4c2ef0  —— 本函数起点；FDE 0x4c2ef0..0x4c44a3（0x15b3 = 5555 B）
```

### `L1310` — inline: `let soldiers = modules.soldier_manager().expect(MSG_OPTION_UNWRAP);`

```rust
// 0x46a770
```

### `L1311` — inline: `let teams = modules.team_manager().expect(MSG_OPTION_UNWRAP);`

```rust
// 0x46b8b0
```

### `L1312` — inline: `let _graphics = modules.graphics_manager().expect(MSG_OPTION_UNWRAP);`

```rust
// 0x46a8e0
```

### `L1315` — inline: `.expect(MSG_OPTION_UNWRAP);`

```rust
// 0x3c2120
```

### `L1323` — inline: `.expect(MSG_OPTION_UNWRAP);`

```rust
// 0x4c30e6
```

### `L1324–L1328` — `impl SetupControlIntent > fn update_soldiers<E: SetupEngine + ?Sized, M: SetupModules + ?Sized>(`

```rust
// 4 类图标，顺序即 0x4c2ef0 里 get_node 的字面量顺序。
//
// ⚠️ **不编语义**：4 段在反汇编里**没有**"按槽占用跳过"的分支证据（缺：真机在
// "有空槽 / 满槽 / 0 兵"三种局面下这 4 个节点的可见性观测），所以这里**无条件**走完
// 4 段，只把槽占用读出来留给调用方 —— 这比编一条 `if` 更诚实。
```

### `L1344–L1346`

```rust
// ---------------------------------------------------------------------------
// 10.3 三条 gdext 宏产物 / 未定的（体是观测、名可能未定）
// ---------------------------------------------------------------------------
```

### `L1348–L1355` — const INNER_INIT_SEQUENCE: &[(u64, u64, &str)] = &[

```rust
/// `graphwar_setup_control::_::__init::__inner_init` 的**调用序列**（`0x4bd030` 与 `0x4bd280` 共用）。
///
/// 判据（**观测**，两份各自的指令）：
/// * 读 `.data` 静态 `0x9c0dc0`（`mov eax,dword [rip+0x503d18]`）+ `0x9c0dc4`（`movzx ebp,word`）
///   —— 是**同一块**登记存储；
/// * 调 `0x4ffc96`（把两个内嵌函数指针常量装进登记项）→ `0x4da1e0` → `0x4da440`（gdext 胶水）。
/// 两份唯一的差别就是内嵌的那两个函数指针常量（`0x4bd030`: `0x40d3a0`/`0x415560`；
/// `0x4bd280`: `0x40dac0`/`0x40e6c0`）⇒ 它们是**不同接口**的 `__init`。
```

### `L1363–L1376` — impl SetupControlIntent

```rust
/// `__init::__inner_init` 的**源码层对应物** —— gdext 的 `#[godot_api] impl I*` 块里
/// 用户写的 `fn init(base: Base<Self>)`。
///
/// 一个源函数 → 机器层的**多份** `__init::__inner_init`（每个 `#[godot_api] impl I*` 块一份）：
///   * **x86 `0x4bd030`**（FDE `0x4bd030..0x4bd27f`，`0x24f` = 591 B；唯一 Location `608:1`）
///   * **x86 `0x4bd280`**（FDE `0x4bd280..0x4bd426`，`0x1a6` = 422 B；Location `95:1`）
///   * **x86 `0x4bcc60`**（Location `46:10`，`fixtures/name_to_addr_v2.tsv` 唯一锚）
/// 这三条在 x86 侧**地址连续**，arm64 侧也正好有连续 4 份 `__init::__inner_init`
/// （448/464/436/472 B，`tools/arm64_sym.py mod graphwar_setup_control`）⇒ 是同一族的多次单态化。
///
/// 档位：**观测**（三份各自的 FDE + 调用序列 + 内嵌函数指针常量）；
/// **推断**（"哪一份对应哪个 `impl I*` 块" —— 缺 gdext 版本的 vtable 槽序对齐）。
/// 按 `tools/function_coverage.py` 的 R3（"gdext 宏产物在源码层的对应物是用户写的 fn"）
/// 落成 `fn init`，不假装它是手写函数。
```

### `L1379–L1380` — `impl SetupControlIntent > fn init(registration: &mut dyn SetupEngine, init_a: u64, init_b: u64)`

```rust
// 0x4bd030 / 0x4bd280 / 0x4bcc60 —— 本 fn 对应的三条机器函数
// 0x4bd0a2 / 0x4bd0b0：读登记存储的两个字（.data 静态 0x9c0dc0 / 0x9c0dc4）
```

### `L1382` — `impl SetupControlIntent > fn init(registration: &mut dyn SetupEngine, init_a: u64, init_b: u64)`

```rust
// 0x4bd214 call 0x4ffc96（装项）→ 0x4bd25e 0x4da1e0 → 0x4bd26e 0x4da440（gdext 胶水）
```

### `L1387–L1388` — const INNER_INIT_V1_PTRS: (u64, u64) = (0x40_d3a0, 0x41_5560)

```rust
/// `0x4bd030` 内嵌的两个函数指针常量（`.text` 里的 `lea` 目标）。
/// 档位：**逐位**（`0x4bd11b`/`0x4bd127` 的 `lea rdx,[rip-X]`）。
```

### `L1391` — const INNER_INIT_V2_PTRS: (u64, u64) = (0x40_dac0, 0x40_e6c0)

```rust
/// `0x4bd280` 内嵌的两个函数指针常量。档位：**逐位**（`0x4bd303`/`0x4bd30f`）。
```

### `L1394–L1405` — fn register_constants_candidate(

```rust
/// `0x4bce80`（候选 `__register_constants`）的落码体：**`Once` 式惰性初始化**。
///
/// ```text
/// 4bce90 lock cmpxchg dword [0x9c0e80], ecx   ; 抢一次执行（状态字）
/// 4bceb6 movzx eax,byte [0x9c0e84]            ; 完成标志
/// 4bcec5..4bcefe 两张注册表：{0x9c0e88 槽, 0x9c0e98}, {0x9c0ea0 槽, 0x9c0eb0}
/// 4bcee9 lea rcx,[0x4d98d0] / 4bcf22 lea rcx,[0x4d9820]   ; 装进去的两个函数指针
/// 4bcfe5 mov byte [0x9c0e84],1                ; 置完成
/// 4bd007 call 0x4da330 / 4bd017 call 0x4da440 ; gdext 胶水
/// ```
///
/// 档位：**观测**（体）/ **未知**（名：4 选 1 歧义）。
```

### `L1412–L1413` — `fn register_constants_candidate(`

```rust
// 0x4bce80  —— 本函数起点；FDE 0x4bce80..0x4bd028（0x1a8 = 424 B）
// 0x4bce90：抢执行（本层用 `done` 表达"已完成就跳过"）
```

### `L1417` — `fn register_constants_candidate(`

```rust
// 0x4bcec5..0x4bcf30：两张注册表各装一个函数指针
```

### `L1420` — `fn register_constants_candidate(`

```rust
// 0x4bcfe5 mov byte [0x9c0e84],1
```

### `L1422` — `fn register_constants_candidate(`

```rust
// 0x4bd007 / 0x4bd017
```

### `L1426` — const REGISTER_CONSTANTS_PTRS: (u64, u64) = (0x4d_98d0, 0x4d_9820)

```rust
/// `0x4bce80` 装进两张注册表的两个函数指针。档位：**逐位**（`0x4bcee9` / `0x4bcf22`）。
```

### `L1429–L1434` — const LOCK_BUTTON_CLIENT_QUEUE_OFFSET: u64 = 0x1f8

```rust
/// `0x4d88b0`（锁按钮 FnOnce）用到的后端内嵌客户端队列字段偏移。
///
/// 判据（**观测**）：`0x4d88b4 mov r14,[rdi]` → `0x4d88bb cmp qword [r14+0x10],0`
/// （`RefCell` 借用标志）→ `0x4d88ca cmp qword [r14+0x1f8],0`。
/// `+0x1f8` 与 `graphwar_game_client` 那 8 个请求构造器取的**同一个**内层单元
/// （`0x4d8a28 mov rbx,[r14+0x1f8]`）。
```

### `L1437–L1439` — const FN_REQUEST_LOCK_CHANGE: u64 = 0x51_7490

```rust
/// 原版 `0x4d88b0` 里唯一的一跳：`call *[0x9bc160]` = **`0x51_7490`**。
///
/// 档位：**逐位**（GOT 槽 `0x9bc160` 的 `R_X86_64_RELATIVE` addend = `0x51_7490`）。
```

### `L1442–L1450` — mod time_mode_convergence_tests

```rust
// ---------------------------------------------------------------------------
// T78 收敛的 pin 测试（`docs/06-verification.md` (6-120)）
//
// 为什么需要这一组：本轮把 `graphwar_setup_control::TimeMode` 的**第二份定义删掉**了
// （改成 `pub use crate::graphwar_mode_manager::TimeMode;`），并把 4 对手写实现
// （`name`/`icon_path`/`duration_secs` + 规范侧的 `as_str`/`icon`/`seconds`）收敛成
// 「一处真值 + 转发」。原来的 `.data.rel.ro` 名字表 / `.rodata` 图标表**必须**仍然
// 与真值逐项相等 —— 那两张表是本模块的证据，不能因为收敛就变成没人校验的装饰。
// ---------------------------------------------------------------------------
```

### `L1456–L1457` — fn time_mode_is_the_canonical_type()
- Scope: `mod time_mode_convergence_tests`

```rust
/// **唯一定义**：本模块的 `TimeMode` 就是规范位置那一个类型（不是另一份）。
/// 这条用类型同一性钉住 —— 若有人再复制一份定义，本断言会编译失败（不是运行失败）。
```

### `L1462` — `mod time_mode_convergence_tests > fn time_mode_is_the_canonical_type()`

```rust
// 判别值逐项（E6 读数，`逐位`）：Timer30s=0 … TimerInf=5。
```

### `L1471–L1472` — fn time_mode_is_one_byte_wide()
- Scope: `mod time_mode_convergence_tests`

```rust
/// `#[repr(u8)]` 由规范位置提供（**被删的那份没有它**，收敛顺带补上）：
/// 线上判别值是 1 字节，`repr` 显式化后尺寸必须是 1。
```

### `L1476` — `mod time_mode_convergence_tests > fn time_mode_is_one_byte_wide()`

```rust
// enum 的 align 也就是 1（`repr(u8)`）。
```

### `L1480` — fn time_mode_all_is_the_discriminant_order()
- Scope: `mod time_mode_convergence_tests`

```rust
/// `ALL` 的元素与顺序 = 判别值升序（= 点击循环顺序，`docs/16` §2.1.5 的推断）。
```

### `L1489` — `mod time_mode_convergence_tests > fn time_mode_all_is_the_discriminant_order()`

```rust
// 越界判别值：原版 `match` 没有别的分支 ⇒ `None`。
```

### `L1492` — `mod time_mode_convergence_tests > fn time_mode_all_is_the_discriminant_order()`

```rust
// `ALL` 与 `ALL_TIME_MODES` 是同一张表（收敛后只留一处数据）。
```

### `L1496–L1497` — fn time_mode_name_table_matches_the_canonical_impl()
- Scope: `mod time_mode_convergence_tests`

```rust
/// 名字表（`.data.rel.ro`，`0x9627a0` 起）↔ 规范位置 `as_str()` 逐项相等。
/// 这条把「表是证据」和「match 是真值」两边钉在一起：谁改了都能被发现。
```

### `L1509` — `mod time_mode_convergence_tests > fn time_mode_name_table_matches_the_canonical_impl()`

```rust
// 反方向：线上名字 → 变体（serde 的 visit_str 口径，未知名字 ⇒ None）。
```

### `L1517` — fn time_mode_icon_table_matches_the_canonical_impl()
- Scope: `mod time_mode_convergence_tests`

```rust
/// 图标表（`0x4c9190`，**逐位**）↔ 规范位置 `icon()` 逐项相等。
```

### `L1528` — fn time_mode_duration_forwards_to_the_canonical_impl()
- Scope: `mod time_mode_convergence_tests`

```rust
/// 时长 ↔ `seconds()`；标签 = 时长 − 1（`docs/16` §2.1.10 真帧：3 分钟档 `02:59`）。
```

### `L1541` — `mod time_mode_convergence_tests > fn time_mode_duration_forwards_to_the_canonical_impl()`

```rust
// 关卡模式字节 → 档（21 关恒为 5 ⇒ TimerInf）。
```

### `L1546` — fn time_mode_cycle_is_unchanged_by_the_convergence()
- Scope: `mod time_mode_convergence_tests`

```rust
/// 循环：`next()`/`prev()` 互逆且走判别值序（收敛前后**逐元素相同**）。
```

### `L1560` — fn time_mode_default_and_room_default_are_distinct_and_pinned()
- Scope: `mod time_mode_convergence_tests`

```rust
/// 默认值来自规范位置（`#[default] Timer30s`）；房间初值仍是 `Timer1m`（观测）。
```

### `L1568–L1575` — mod axis_mode_convergence_tests

```rust
// ---------------------------------------------------------------------------
// T78 收敛的 pin 测试 · `AxisMode`（`docs/06-verification.md` (6-120)，lead 授权动 `src/axis_drawer.rs`）
//
// 本轮把 `axis_drawer.rs` 里那份 `pub enum AxisMode` 删了、改成再导出规范位置的类型，
// 同时把**本模块**原有的 `pub const ALL: [AxisMode; 4]` 删掉（同类型两个 `ALL` ⇒ E0592）。
// 本组测试钉住「删掉的那个 `ALL` 与调用点现在拿到的 `ALL` 逐元素相同」以及
// 本模块这 5 个界面侧固有项（`as_u8`/`icon_path`/`name`/`next`/`prev`）都还在。
// ---------------------------------------------------------------------------
```

### `L1580–L1582` — fn setup_control_axis_mode_all_is_element_identical_after_the_delete()
- Scope: `mod axis_mode_convergence_tests`

```rust
/// **`ALL` 的逐元素等价**（lead 条件③）：下面这个数组就是合并前
/// `graphwar_setup_control.rs` 里那份 `const ALL` 的**字面内容**（原样抄下来当基准）。
/// 合并后调用点走的是 `axis_drawer.rs` 保留下来的那一份，两者必须逐元素相同。
```

### `L1592` — `mod axis_mode_convergence_tests > fn setup_control_axis_mode_all_is_element_identical_after_the_delete()`

```rust
// `ALL` 只能在**一处**（`grep -c 'pub const ALL: [AxisMode'` 应为 1）。
```

### `L1596` — fn setup_control_axis_mode_impl_items_survive()
- Scope: `mod axis_mode_convergence_tests`

```rust
/// 本模块的 5 个界面侧固有项都还在（收敛只删了 `ALL`，别的一个没动）。
```

### `L1604` — `mod axis_mode_convergence_tests > fn setup_control_axis_mode_impl_items_survive()`

```rust
// 循环：`next`/`prev` 走判别值序，与 `AxisMode::ALL` 一致。
```

### `L1612–L1613` — fn axis_name(i: usize) -> &'static str
- Scope: `mod axis_mode_convergence_tests`

```rust
/// 名字表 2..6 项就是四个 `AxisMode` 变体名（`MODE_NAME_TABLE` 布局：先
/// `FunctionMode` 2 个、再 `AxisMode` 4 个、再 `TimeMode` 6 个）。
```

### `L1618–L1620` — fn axis_mode_default_is_no_axis()
- Scope: `mod axis_mode_convergence_tests`

```rust
/// 默认值来自规范位置（`#[default] NoAxis`）—— 收敛前 `axis_drawer` 那份**没有**
/// `Default`，收敛后可见；这个变化不影响任何调用点（`_scaffold` 里用的是
/// `AxisMode::NoAxis as u8`，不是 `Default`）。
```

### `L1628–L1646`

```rust
// ===========================================================================
// 12. Wave 2 控制器核心：`SetupControlCore`、按钮闭包、信号接线与宿主接口
// ===========================================================================
//
// 证据口径（Linux / Windows 2.0.60 / Android arm64 三构建交叉核验）：
// * `connect_entry_buttons` 的 4 条行按钮闭包向 `GraphwarButton.callbacks` 压入
//   `Box<dyn FnMut(&str)>`（并非 Godot `pressed` 信号），对应 Event 判别值
//   11 / 12 / 16 / 17，载荷均为 `EventPayload::Id(player_id)`，并带双层 `RefCell`
//   可变借用守卫（逐位）。
// * `ready` 绑定 11 个场景节点、连 3 条 Godot 信号（`RoomNameLineEdit.text_changed`、
//   `self.visibility_changed`、`ChatLineEdit.text_submitted`）、向 7 个
//   `GraphwarButton.callbacks` 压入原生闭包（4 个模式键 tag 18..=21 单元载荷 +
//   `LockButton` + `ChatButtonSetup` + `ChatButtonPlay`），并订阅 2 条后端事件
//   （`game_state_info_event` tag 30 与 `chat_message_event` tag 71）（逐位/观测）。
// * `process` 负责队伍行增删同步、`is_leader_local` 房主门控、四模式与锁图标差异刷新、
//   `ChatBox` 倒序富文本渲染、`ChatPopUp` 外部隐藏同步以及 `GameIpLabel` 的
//   `user://local_ip.config` 崩溃金丝雀探测（逐位/观测）。
// * `clear_state` 清空 `ChatBox` 控件、将两个聊天按钮图标与状态字节复位为 0、隐藏
//   `ChatPopUp`；原版三构建均不清空内部 `chat_messages` 向量（逐位）。
```

### `L1648` — const TEAM1_ENTRY_SCENE_PATH: &str = "res://team1_entry.tscn"

```rust
/// 队伍 1 玩家行场景路径（`GraphwarSetupControl::init` 加载，逐位）。
```

### `L1650` — const TEAM2_ENTRY_SCENE_PATH: &str = "res://team2_entry.tscn"

```rust
/// 队伍 2 玩家行场景路径（`GraphwarSetupControl::init` 加载，逐位）。
```

### `L1653` — const LOCAL_IP_CONFIG_PATH: &str = "user://local_ip.config"

```rust
/// `GameIpLabel` 本地局域网 IP 探测崩溃金丝雀文件路径（`GraphwarSetupControl::process`，逐位）。
```

### `L1656` — const LOCK_ICON_PATH: &str = "res://lock.svg"

```rust
/// `LockButton` 锁定态图标路径（`GraphwarTextureLoader::get_lock_option_texture(true)`，逐位）。
```

### `L1658` — const UNLOCK_ICON_PATH: &str = "res://unlock.svg"

```rust
/// `LockButton` 未锁定态图标路径（`GraphwarTextureLoader::get_lock_option_texture(false)`，逐位）。
```

### `L1661` — const EMPTY_RANK_FALLBACK_ICON_PATH: &str = crate::graphwar_texture_loader::NO_HAT_TYPO_PA...

```rust
/// `update_rank` 缺段位或未命中段位贴图时的回退路径（`GraphwarTextureLoader::get_empty_texture`，逐位）。
```

### `L1664` — const CHAT_ICON_PATHS: [&str; 3] = [

```rust
/// 三态聊天按钮图标路径表（下标 0 = 关闭无未读、1 = 打开、2 = 关闭有未读，逐位）。
```

### `L1671` — const CHAT_FONT_SIZE_DIVISOR: f32 = 50.0

```rust
/// `ChatBox` 字体大小除数：`font_size = (control_size.x / 50.0) as i32`（逐位）。
```

### `L1673` — const CHAT_OUTLINE_SIZE: i32 = 4

```rust
/// `ChatBox` 文字描边宽度（`RichTextLabel::push_outline_size(4)`，逐位）。
```

### `L1675` — const CHAT_OUTLINE_COLOR: [f32; 4] = [0.0, 0.0, 0.0, 1.0]

```rust
/// `ChatBox` 文字描边颜色（纯黑不透明 `Color(0, 0, 0, 1)`，逐位）。
```

### `L1677` — const CHAT_BODY_COLOR: [f32; 4] = [1.0, 1.0, 1.0, 1.0]

```rust
/// `ChatBox` 消息正文颜色（纯白不透明 `Color(1, 1, 1, 1)`，逐位）。
```

### `L1679` — const CHAT_FALLBACK_SENDER_RGB: [u8; 3] = [128, 128, 128]

```rust
/// `ChatBox` 发言连接已无玩家时的回退发件人 RGB（灰色 `[128, 128, 128]`，逐位）。
```

### `L1682` — const GAME_STATE_SETUP_BYTE: u8 = 1

```rust
/// `GraphwarGameState::Setup` 的字节判别值（`game_state_info_event` 回调判等 `1`，逐位）。
```

### `L1685` — const GAME_STATE_INFO_EVENT_NAME: &str = "game_state_info_event"

```rust
/// `ready` 订阅的局态后端事件名（tag 30 `GameStateInfo`，逐位）。
```

### `L1687` — const CHAT_MESSAGE_EVENT_NAME: &str = "chat_message_event"

```rust
/// `ready` 订阅的聊天后端事件名（tag 71 `ChatMessage`，逐位）。
```

### `L1690` — type SetupButtonCallback = Box<dyn FnMut(&str)>

```rust
/// 原版 `GraphwarButton.callbacks` 向量元素类型（原生回调闭包，观测）。
```

### `L1693` — enum EntryButtonKind

```rust
/// `connect_entry_buttons` 绑定的 4 个玩家行按钮种类（顺序与二进制查找顺序一致，逐位）。
```

### `L1696` — `enum EntryButtonKind`

```rust
/// `ChangeTeamButton` → `Event::ChangeTeamRequest`（tag 11）。
```

### `L1698` — `enum EntryButtonKind`

```rust
/// `RemovePlayerButton` → `Event::RemovePlayerRequest`（tag 12）。
```

### `L1700` — `enum EntryButtonKind`

```rust
/// `AddSoldierButton` → `Event::AddSoldierRequest`（tag 16）。
```

### `L1702` — `enum EntryButtonKind`

```rust
/// `RemoveSoldierButton` → `Event::RemoveSoldierRequest`（tag 17）。
```

### `L1707` — const ALL: [EntryButtonKind; 4] = [
- Scope: `impl EntryButtonKind`

```rust
/// 4 个行按钮在 `connect_entry_buttons` 中的查找与接线顺序（逐位）。
```

### `L1715` — fn node_name(self) -> &'static str
- Scope: `impl EntryButtonKind`

```rust
/// 场景节点名（逐位）。
```

### `L1725` — fn event(self) -> crate::events::Event
- Scope: `impl EntryButtonKind`

```rust
/// 按下后投递的 `Event` 变体（逐位）。
```

### `L1736` — enum SetupModeButton

```rust
/// `ready` 绑定的 4 个模式切换按钮种类（顺序与二进制一致，逐位）。
```

### `L1739` — `enum SetupModeButton`

```rust
/// `AxisModeButton` → `Event::AxisModeChangeRequest`（tag 18，单元载荷）。
```

### `L1741` — `enum SetupModeButton`

```rust
/// `FunctionModeButton` → `Event::FunctionModeChangeRequest`（tag 19，单元载荷）。
```

### `L1743` — `enum SetupModeButton`

```rust
/// `TurnModeButton` → `Event::TurnModeChangeRequest`（tag 20，单元载荷）。
```

### `L1745` — `enum SetupModeButton`

```rust
/// `TurnTimeButton` → `Event::TimeModeChangeRequest`（tag 21，单元载荷）。
```

### `L1750` — const ALL: [SetupModeButton; 4] = [
- Scope: `impl SetupModeButton`

```rust
/// 4 个模式键在 `ready` 中的接线顺序（逐位）。
```

### `L1758` — fn node_name(self) -> &'static str
- Scope: `impl SetupModeButton`

```rust
/// 场景节点名（逐位）。
```

### `L1768` — fn event(self) -> crate::events::Event
- Scope: `impl SetupModeButton`

```rust
/// 按下后投递的 `Event` 变体（逐位）。
```

### `L1779` — enum ChatButtonSlot

```rust
/// 两个聊天切换按钮槽位（`ChatButtonSetup` 与 `ChatButtonPlay`，逐位）。
```

### `L1782` — `enum ChatButtonSlot`

```rust
/// GameSetup 屏幕上的 `ChatButtonSetup`。
```

### `L1784` — `enum ChatButtonSlot`

```rust
/// PlayScreen 屏幕上的 `ChatButtonPlay`。
```

### `L1789` — fn node_name(self) -> &'static str
- Scope: `impl ChatButtonSlot`

```rust
/// 场景节点名（逐位）。
```

### `L1798` — enum SetupButtonTarget

```rust
/// `ready` 中写入原生 `GraphwarButton.callbacks` 闭包的全部 7 个按钮目标（逐位）。
```

### `L1807` — const ALL: [SetupButtonTarget; 7] = [
- Scope: `impl SetupButtonTarget`

```rust
/// `ready` 绑定 7 个原生回调按钮的顺序（逐位）。
```

### `L1818` — fn node_name(self) -> &'static str
- Scope: `impl SetupButtonTarget`

```rust
/// 场景节点名（逐位）。
```

### `L1828` — enum SetupSignalSource

```rust
/// `ready` 中 3 条 Godot 信号的发送者来源（逐位）。
```

### `L1831` — `enum SetupSignalSource`

```rust
/// 从当前控制器/树按名查找的子节点（`RoomNameLineEdit`）。
```

### `L1833` — `enum SetupSignalSource`

```rust
/// 控制器自身节点（`self.visibility_changed`，纠正旧壳误连 `ChatPopUp` 的缺口）。
```

### `L1835` — `enum SetupSignalSource`

```rust
/// 从父节点 `ScreensControl` 向下按名查找的兄弟子树节点（`ChatLineEdit`）。
```

### `L1839` — const READY_SIGNAL_WIRINGS: [(SetupSignalSource, &str, &str); 3] = [

```rust
/// `ready` 的 3 条 Godot 信号接线表（源节点、信号名、处理器名，逐位）。
```

### `L1858`

```rust
/// 房间沿用纹理加载器的聊天三态键。
```

### `L1862` — fn as_u8(self) -> u8
- Scope: `impl ChatIconState`

```rust
/// 对应 `GraphwarTextureLoader::get_chat_texture` 的键（0 / 1 / 2，逐位）。
```

### `L1867` — fn icon_path(self) -> &'static str
- Scope: `impl ChatIconState`

```rust
/// 对应聊天图标资源路径（逐位）。
```

### `L1872` — fn toggled_open(self) -> bool
- Scope: `impl ChatIconState`

```rust
/// 按下聊天按钮后的目标可见态：原版 `prev != 1`（0→true, 2→true, 1→false，逐位）。
```

### `L1877` — fn toggled_state(self) -> ChatIconState
- Scope: `impl ChatIconState`

```rust
/// 按下聊天按钮后的新图标状态（打开→`Open`，关闭→`ClosedNoUnread`，逐位）。
```

### `L1887` — fn lock_option_icon_path(locked: bool) -> &'static str

```rust
/// 根据锁定态返回 `LockButton` 图标路径（`locked=true`→`res://lock.svg`，`false`→`res://unlock.svg`，逐位）。
```

### `L1896` — fn chat_font_size_for_width(width: f32) -> i32

```rust
/// `ChatBox` 字体大小计算：`(width / 50.0) as i32`（NaN→0，正溢→`i32::MAX`，逐位）。
```

### `L1901–L1907` — fn soldier_slot_visibility(

```rust
/// `update_soldiers` 士兵槽位可见性计算（逐位）。
///
/// 原版算法：
/// * `Team::One`（`team == 0`）：初值 `counter = soldier_count - 4`，步长 `+1`（右对齐填充）；
/// * `Team::Two` 或 `None`（`team != 0`）：初值 `counter = soldier_count`，步长 `-1`（左对齐填充）；
/// * 每个槽位：`SkinIcon`/`FaceIcon`/`HatIcon` 可见性 = `counter > 0`，`EmptyIcon` 可见性 = `counter <= 0`，
///   随后 `counter = counter.saturating_add(step)`。
```

### `L1929–L1930` — fn remove_old_players<H: SetupControlHost>(host: &mut H)
- Scope: `impl GraphwarSetupControl`

```rust
/// 两个 HashMap<u32, Gd<Control>>::retain 闭包名见 macos_closure_parents.tsv。
/// Linux 0x4d33a8..0x4d38d7 先检查玩家是否还在，命中后才查其队伍。
```

### `L1938` — `impl GraphwarSetupControl > fn remove_old_players<H: SetupControlHost>(host: &mut H)`

```rust
// 仅供无客户端的离线视图使用。
```

### `L1959–L1960` — fn is_leader_local(client: &crate::graphwar_game_client::GraphwarGameClient) -> bool
- Scope: `impl GraphwarSetupControl`

```rust
/// Linux 0x4c2b90。参数为游戏客户端，+0x40 是模块容器。准备页在更新
/// 列表按钮和房名输入框时各调用一次（0x4d449d / 0x4d4d30）。
```

### `L1969–L1970` — `impl GraphwarSetupControl > fn is_leader_local(client: &crate::graphwar_game_client::GraphwarGameClient) -> bool`

```rust
// 0x4c2cdd 取最小连接号。0x4c2d4a 收集全部匹配项，0x4c2d5c
// 只用第一项查本地列表。此处不能预先按玩家编号排序。
```

### `L1979` — fn is_leader_local_from_players(players: &[(u32, u32)], local_player_ids: &[u32]) -> bool

```rust
/// 未接入模块容器的离线视图。输入的顺序必须与玩家表遍历顺序相同。
```

### `L1990–L1994` — fn resolve_rank_icon(

```rust
/// `update_rank` 单次 `set_texture` 路径解析（三支互斥合并，逐位）。
///
/// 1. `rank` 为 `None`（玩家不在 `RankManager`）→ `EMPTY_RANK_FALLBACK_ICON_PATH`；
/// 2. `rank` 对应贴图未命中 `TextureLoader` → `EMPTY_RANK_FALLBACK_ICON_PATH`；
/// 3. 命中 → 返回对应段位贴图路径。
```

### `L2005` — struct PlayerGraphicsNames

```rust
/// 玩家三层外观资源名（来自 `GraphwarGraphicsManager`，逐位）。
```

### `L2013` — struct ChatMessageEntry

```rust
/// Linux 0x4d272b..0x4d275b。每条 56 B，发送者在 +0，缓存名在 +8，正文在 +32。
```

### `L2017` — `struct ChatMessageEntry`

```rust
/// 发言者连接 id（`ChatMessage` 事件载荷）。
```

### `L2019` — `struct ChatMessageEntry`

```rust
/// 首次渲染时按该连接最小 `player_id` 从 `NameManager` 缓存下来的名字。
```

### `L2021` — `struct ChatMessageEntry`

```rust
/// 聊天消息正文。
```

### `L2025` — struct SetupBoundNodes

```rust
/// `ready` 阶段绑定的 11 个场景控件句柄是否就绪（逐位）。
```

### `L2042` — fn all() -> Self
- Scope: `impl SetupBoundNodes`

```rust
/// 全部 11 个节点都已绑定（便捷构造，供完整场景或测试使用）。
```

### `L2060` — trait SetupControlHost

```rust
/// `GraphwarSetupControl` 宿主机接口（无 Godot 类型依赖，供单测与 Wave 3 真场景共用，观测）。
```

### `L2062` — fn bind_setup_nodes(&mut self) -> SetupBoundNodes
- Scope: `trait SetupControlHost`

```rust
/// 绑定 `ready` 所需的 11 个场景节点句柄。
```

### `L2065` — fn connect_signal(&mut self, source: SetupSignalSource, signal_name: &str, handler_name: &...
- Scope: `trait SetupControlHost`

```rust
/// 连接一条 Godot 信号（`ready` 中的 3 条接线）。
```

### `L2068` — fn setup_backend(&self) -> &std::rc::Rc<std::cell::RefCell<crate::graphwar_backend::Graphw...
- Scope: `trait SetupControlHost`

```rust
/// Keep the backend alive. Resolve its current client at click time.
```

### `L2073` — fn subscribe_backend_event(&mut self, event_name: &'static str)
- Scope: `trait SetupControlHost`

```rust
/// 向 `GraphwarBackend` 订阅事件名（`game_state_info_event` 与 `chat_message_event`）。
```

### `L2076` — fn call_deferred(&mut self, method_name: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `Object::call_deferred(method_name)`（`on_visibility_change` → `"force_title_update"`）。
```

### `L2079` — fn clear_chat_line_edit(&mut self)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatLineEdit::clear()`（`on_chat_submitted` 无条件清空）。
```

### `L2082` — fn has_game_client(&self) -> bool
- Scope: `trait SetupControlHost`

```rust
/// `backend.game_client.is_some()`。
```

### `L2085` — fn has_local_server(&self) -> bool
- Scope: `trait SetupControlHost`

```rust
/// `backend.game_server.is_some()`（本地主机建房为 true，远端客户端为 false）。
```

### `L2088` — fn is_visible_in_tree(&self) -> bool
- Scope: `trait SetupControlHost`

```rust
/// `CanvasItem::is_visible_in_tree()`。
```

### `L2091` — fn control_size_x(&self) -> f32
- Scope: `trait SetupControlHost`

```rust
/// `Control::get_size().x`（供 `ChatBox` 字号计算）。
```

### `L2094` — fn all_players(&self) -> Vec<(u32, u32)>
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarPlayerManager` 全部 `(player_id, connection_id)` 条目。
```

### `L2097` — fn local_player_ids(&self) -> Vec<u32>
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarLocalPlayerManager` 本地 `player_id` 列表。
```

### `L2100` — fn player_team(&self, player_id: u32) -> Option<Team>
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarTeamManager::get_team(player_id)`。
```

### `L2103` — fn player_soldier_count(&self, player_id: u32) -> usize
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarSoldierManager::get_soldiers_from_owner(player_id).len()`。
```

### `L2106` — fn player_name(&self, player_id: u32) -> Option<String>
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarNameManager::get_name(player_id)`。
```

### `L2109` — fn player_rank(&self, player_id: u32) -> Option<u32>
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarRankManager::get_rank(player_id)`。
```

### `L2112` — fn rank_texture_path(&self, rank: u32) -> Option<String>
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarTextureLoader::get_rank_texture(rank)`。
```

### `L2115` — fn player_graphics(&self, player_id: u32) -> PlayerGraphicsNames
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarGraphicsManager` 玩家外观名（skin / face / hat）。
```

### `L2118` — fn skin_texture_path(&self, name: &str) -> Option<String>
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarTextureLoader::get_skin_texture(name)`。
```

### `L2121` — fn face_texture_path(&self, name: &str) -> Option<String>
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarTextureLoader::get_face_texture(name)`。
```

### `L2124` — fn hat_texture_path(&self, name: &str) -> Option<String>
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarTextureLoader::get_hat_texture(name)`。
```

### `L2127` — fn player_color_rgb(&self, player_id: u32) -> Option<[u8; 3]>
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarColorManager::get_color(player_id)`（RGB 字节）。
```

### `L2130` — fn current_modes(&self) -> SetupOptions
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarModeManager` + `GraphwarTurnManager` 当前四格模式。
```

### `L2133` — fn game_name(&self) -> String
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarGameStateManager` 当前房间名。
```

### `L2136` — fn is_game_locked(&self) -> bool
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarGameStateManager` 当前锁定标志。
```

### `L2139` — fn connection_socket_addr(&self) -> Option<std::net::SocketAddr>
- Scope: `trait SetupControlHost`

```rust
/// `GraphwarClientConnectionHandler` 当前连接地址。
```

### `L2142` — fn instantiate_entry(&mut self, team: Team, scene_path: &str, player_id: u32)
- Scope: `trait SetupControlHost`

```rust
/// 实例化玩家行并加入对应队伍容器（`Team1Container` / `Team2Container`）。
```

### `L2145` — fn retain_entries(&mut self, team: Team, keep: impl FnMut(u32) -> bool)
- Scope: `trait SetupControlHost`

```rust
/// 遍历此队的实际行表。不保留的行在移除前调用 queue_free。
```

### `L2149` — fn entry_soldier_slot_count(&self, team: Team, player_id: u32) -> usize
- Scope: `trait SetupControlHost`

```rust
/// 玩家行内 `SoldierIconContainer.get_children().len()`。
```

### `L2152` — fn bind_entry_button(
- Scope: `trait SetupControlHost`

```rust
/// 为新建玩家行的单个按钮挂载原生回调（`connect_entry_buttons`）。
```

### `L2161–L2163` — fn set_entry_soldier_slot(
- Scope: `trait SetupControlHost`

```rust
/// 更新玩家行第 `slot_index` 个士兵槽位的可见性与贴图。
///
/// `visible` 同时决定 `SkinIcon`/`FaceIcon`/`HatIcon` 可见性与 `EmptyIcon` 的反极性 `!visible`。
```

### `L2176` — fn set_entry_player_name(&mut self, team: Team, player_id: u32, name: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `PlayerNameLabel::set_text(name)`。
```

### `L2179` — fn set_entry_rank_texture(&mut self, team: Team, player_id: u32, texture_path: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `RankIcon.call("set_texture", texture)`（每行只调一次）。
```

### `L2182` — fn set_player_list_buttons_disabled(&mut self, disabled: bool)
- Scope: `trait SetupControlHost`

```rust
/// 对应遍历 `PlayerListContainer` 下全部 `Button` 子孙节点并调 `BaseButton::set_disabled(disabled)`。
```

### `L2185` — fn set_mode_button_icon(&mut self, button: SetupModeButton, icon_path: &str)
- Scope: `trait SetupControlHost`

```rust
/// 更新 4 个模式按钮图标（`Button::set_button_icon`）。
```

### `L2188` — fn set_room_name_editable(&mut self, editable: bool)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `RoomNameLineEdit::set_editable(editable)`。
```

### `L2191` — fn set_room_name_text(&mut self, text: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `RoomNameLineEdit::set_text(text)`。
```

### `L2194` — fn set_lock_button_icon(&mut self, icon_path: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `LockButton::set_button_icon(icon_path)`。
```

### `L2197` — fn set_chat_button_icon(&mut self, slot: ChatButtonSlot, icon_path: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatButtonSetup` / `ChatButtonPlay` 的 `Button::set_button_icon`。
```

### `L2200` — fn set_play_chat_button_disabled(&mut self, disabled: bool)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatButtonPlay::set_disabled(disabled)`。
```

### `L2203` — fn is_chat_pop_up_visible(&self) -> bool
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatPopUp::is_visible()`。
```

### `L2206` — fn set_chat_pop_up_visible(&mut self, visible: bool)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatPopUp::set_visible(visible)`。
```

### `L2209` — fn chat_box_clear(&mut self)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::clear()`。
```

### `L2211` — fn chat_box_push_font_size(&mut self, size: i32)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::push_font_size(size)`。
```

### `L2213` — fn chat_box_push_outline_size(&mut self, size: i32)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::push_outline_size(size)`。
```

### `L2215` — fn chat_box_push_outline_color(&mut self, rgba: [f32; 4])
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::push_outline_color(rgba)`。
```

### `L2217` — fn chat_box_push_color(&mut self, rgba: [f32; 4])
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::push_color(rgba)`。
```

### `L2219` — fn chat_box_append_text(&mut self, text: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::append_text(text)`。
```

### `L2221` — fn chat_box_pop(&mut self)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `ChatBox::pop()`。
```

### `L2224` — fn has_game_ip_label(&self) -> bool
- Scope: `trait SetupControlHost`

```rust
/// 场景中是否存在 `GameIpLabel`。
```

### `L2226` — fn set_game_ip_label_text(&mut self, text: &str)
- Scope: `trait SetupControlHost`

```rust
/// 对应 `GameIpLabel::set_text(text)`。
```

### `L2228` — fn read_local_ip_config(&self, path: &str) -> Option<String>
- Scope: `trait SetupControlHost`

```rust
/// 读取 `user://local_ip.config`（文件不存在返回 `None`）。
```

### `L2230` — fn write_local_ip_config(&mut self, path: &str, contents: &str)
- Scope: `trait SetupControlHost`

```rust
/// 覆写 `user://local_ip.config` 并立即关闭（对应 `store_string` + `close`）。
```

### `L2232` — fn probe_local_ip(&self) -> Result<std::net::IpAddr, String>
- Scope: `trait SetupControlHost`

```rust
/// 对应 `local_ip_address::local_ip()`。
```

### `L2236–L2247` — struct SetupControlCore

```rust
/// 原版 `GraphwarSetupControl` 的纯 Rust 状态机与控制器核心（逐位/观测）。
///
/// 全部 9 个缓存/脏标记字节的初值均对齐原版 `init`（Linux / Windows 2.0.60 逐位）：
/// * `prev_axis_mode = EveryUnit` (3)
/// * `prev_function_mode = NormalFunction` (0)
/// * `prev_turn_mode = SimultaneousTurns` (1，匹配 `GameSetup.tscn` 默认图标)
/// * `prev_time_mode = Timer1m` (1，匹配 `GameSetup.tscn` 默认图标)
/// * `prev_locked = false` (0，匹配 `GameSetup.tscn` 默认 `unlock.svg`)
/// * `chat_dirty = false` (0)
/// * `ip_dirty = true` (1)
/// * `prev_is_leader_local = None` (2)
/// * `chat_icon_state = ClosedNoUnread` (0)
```

### `L2270` — fn new() -> Self
- Scope: `impl SetupControlCore`

```rust
/// 对齐原版 `GraphwarSetupControl::init` 构造初始状态（逐位）。
```

### `L2287` — fn ready<H: SetupControlHost>(&mut self, host: &mut H) -> [bool; 3]
- Scope: `impl SetupControlCore`

```rust
/// Linux 0x4cf670（观测）。返回三条信号的连接结果供场景检查。
```

### `L2292` — `impl SetupControlCore > fn ready<H: SetupControlHost>(&mut self, host: &mut H) -> [bool; 3]`

```rust
// 1. 3 条 Godot 信号接线（严格按原版顺序：RoomNameLineEdit → self → ChatLineEdit）
```

### `L2302` — `impl SetupControlCore > fn ready<H: SetupControlHost>(&mut self, host: &mut H) -> [bool; 3]`

```rust
// Linux 0x4cf670. Each mode and lock callback captures one backend Rc.
```

### `L2340` — `impl SetupControlCore > fn ready<H: SetupControlHost>(&mut self, host: &mut H) -> [bool; 3]`

```rust
// ChatLineEdit 位于父节点子树（ChatPopUp 下）
```

### `L2346` — `impl SetupControlCore > fn ready<H: SetupControlHost>(&mut self, host: &mut H) -> [bool; 3]`

```rust
// 3. 2 条后端事件订阅
```

### `L2352` — fn on_text_change<H: SetupControlHost>(&mut self, host: &mut H, new_text: &str)
- Scope: `impl SetupControlCore`

```rust
/// Linux 0x4c2990 先写房间名，0x4c29c3 仅在有客户端时转发。
```

### `L2357–L2359` — fn on_visibility_change<H: SetupControlHost>(&mut self, host: &mut H)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::on_visibility_change`（逐位）。
///
/// 通过 `call_deferred("force_title_update")` 延迟刷新房间名输入框。
```

### `L2364–L2367` — fn force_title_update<H: SetupControlHost>(&mut self, host: &mut H)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::force_title_update`（逐位）。
///
/// 仅当 `RoomNameLineEdit` 已绑定且 `game_client` 存在时，从 `GraphwarGameStateManager`
/// 读取房间名并写回 `RoomNameLineEdit::set_text`。
```

### `L2375–L2377` — fn on_chat_submitted<H: SetupControlHost>(&mut self, host: &mut H, message: &str)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::on_chat_submitted`（逐位）。
///
/// 客户端存在时发送聊天消息；无论客户端是否存在，只要 `ChatLineEdit` 已绑定就清空输入框。
```

### `L2379–L2380` — `impl SetupControlCore > fn on_chat_submitted<H: SetupControlHost>(&mut self, host: &mut H, message: &str)`

```rust
// 0x4c4649 transfers the whole String. Even an empty submission
// reaches the connection check. 0x4c4676 also clears while offline.
```

### `L2391` — fn enable_play_chat_button<H: SetupControlHost>(&self, host: &mut H, enabled: bool)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::enable_play_chat_button`（逐位）。
```

### `L2398–L2403` — fn on_chat_button_pressed<H: SetupControlHost>(
- Scope: `impl SetupControlCore`

```rust
/// 对应 `ChatButtonSetup` / `ChatButtonPlay` 按下时的原生回调闭包（逐位）。
///
/// * 计算 `new_open = (self.chat_icon_state != Open)`（`0→1`, `2→1`, `1→0`）；
/// * 更新被点击按钮图标为 `new_open` 对应的聊天图标；
/// * 更新 `self.chat_icon_state` 为 `Open` 或 `ClosedNoUnread`；
/// * 若 `ChatPopUp` 已绑定，调用 `set_visible(new_open)`。
```

### `L2424–L2427` — fn on_game_state_info_event(&mut self, event: crate::events::Event, state_byte: u8)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `ready` 订阅的 `game_state_info_event` 后端回调（逐位）。
///
/// 断言事件为 `Event::GameStateInfo`（tag 30，否则 panic）；当状态为 `Setup`（1）时
/// 置 `ip_dirty = true`，其它状态忽略。
```

### `L2439–L2443` — fn on_chat_message_event<H: SetupControlHost>(
- Scope: `impl SetupControlCore`

```rust
/// 对应 `ready` 订阅的 `chat_message_event` 后端回调（逐位）。
///
/// 断言事件为 `Event::ChatMessage`（tag 71，否则 panic）；将 `(sender_connection_id, None, message)`
/// 压入 `chat_messages`，置 `chat_dirty = true`；若当前聊天图标态为 `ClosedNoUnread`（0），
/// 同时将 `ChatButtonSetup` 与 `ChatButtonPlay` 图标切换为 `ClosedUnread`（2）并置状态为 2。
```

### `L2481–L2484` — fn connect_entry_buttons<H: SetupControlHost>(
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::connect_entry_buttons`（逐位）。
///
/// 依次为 4 个行按钮挂载原生回调，并在末尾将 `prev_is_leader_local` 置为 `None`（强制下一次
/// 房主门控遍历刷新新建行的按钮禁用状态）。
```

### `L2491–L2494` — `impl SetupControlCore > fn connect_entry_buttons<H: SetupControlHost>(`

```rust
// Linux 0x4c4c20 reads the root at 0x4095a0, then binds the *row's*
// four buttons via 0x4098f0. Each box captures the backend and player_id.
// The root is not a fifth button. See tools/setup_request_oracle.py.
// The order of the vtables differs from the order of the code addresses.
```

### `L2514` — fn update_soldiers<H: SetupControlHost>(
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::update_soldiers`（逐位）。
```

### `L2542` — fn update_name<H: SetupControlHost>(&self, host: &mut H, team: Team, player_id: u32)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::update_name`（逐位）。
```

### `L2549` — fn update_rank<H: SetupControlHost>(&self, host: &mut H, team: Team, player_id: u32)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::update_rank`（逐位）。
```

### `L2556` — fn process<H: SetupControlHost>(&mut self, host: &mut H)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::process`（9 段完整每帧同步，逐位/观测）。
```

### `L2560` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 1. 两队旧行全部处理完，再重新读取玩家表。
```

### `L2563` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 2. 同步或新建两队玩家行
```

### `L2588` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 3. 房主门控：变化或失效时批量设置 PlayerListContainer 下按钮禁用态
```

### `L2595` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 4. 4 个模式图标差异刷新
```

### `L2614` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 5. RoomNameLineEdit 可编辑态与非房主房间名同步
```

### `L2624` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 6. LockButton 图标差异刷新
```

### `L2634` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 7. ChatBox 倒序富文本渲染（隐藏时仍执行，保证对局中聊天更新）
```

### `L2645–L2646` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// Linux 0x4d5037..0x4d50fc。整次重绘共享颜色表借用。
// 名字只在缓存缺失时查询，颜色始终取当前最小的玩家号。
```

### `L2706` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 8. ChatPopUp 外部隐藏同步（例如切换屏幕把弹窗藏掉后复位两个聊天图标）
```

### `L2722` — `impl SetupControlCore > fn process<H: SetupControlHost>(&mut self, host: &mut H)`

```rust
// 9. GameIpLabel + user://local_ip.config 崩溃金丝雀（无客户端时同样清脏位）
```

### `L2744–L2752` — fn clear_state<H: SetupControlHost>(&mut self, host: &mut H)
- Scope: `impl SetupControlCore`

```rust
/// 对应 `GraphwarSetupControl::clear_state`（逐位）。
///
/// 严格按原版顺序：
/// 1. `ChatBox::clear()`；
/// 2. `ChatButtonSetup` 图标复位为键 0；
/// 3. `ChatButtonPlay` 图标复位为键 0；
/// 4. `chat_icon_state = ClosedNoUnread` (0)；
/// 5. `ChatPopUp::set_visible(false)`。
/// 注：原版不清空 `chat_messages` 向量（Linux / Windows 两端逐位核实）。
```

### `L2771` — fn make_chat_toggle_callback<H: SetupControlHost + 'static>(

```rust
/// 构造共享 `SetupControlCore` 的聊天按钮切换原生闭包（可压入 `GraphwarButton.callbacks`，逐位）。
```

### `L2784` — fn make_game_state_event_callback(

```rust
/// 构造 `game_state_info_event` 后端订阅闭包（tag 30，逐位）。
```

### `L2793` — fn make_chat_message_event_callback<H: SetupControlHost + 'static>(

```rust
/// 构造 `chat_message_event` 后端订阅闭包（tag 71，逐位）。
```

### `L2807–L2823` — `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 11. 原版节点类 `GraphwarSetupControl`（T63 从 `src/_scaffold/graphwar_setup_control_class.rs` 搬回）
// ---------------------------------------------------------------------------
//
// 原版把 `#[derive(GodotClass)]` 的 struct 与方法体**写在同一个 `graphwar_setup_control.rs` 里**，
// 证据是 `panic::Location`：`_::__init::__inner_init 0x4bcc60` 落本文件 `46:10`
// （`fixtures/name_to_addr_v2.tsv` 唯一锚），`ready 0x4cf670`/`on_text_change 0x4c27f0`/
// `on_chat_submitted 0x4c44b0`/`force_title_update 0x4c4850`/`connect_entry_buttons 0x4c4c20`
// 的 Location 也全落本文件。我方原来把「纯逻辑」与「节点类」拆在两个文件里 —— 是我方分层，
// 不是原版的（`AGENTS.md` §4）。T57 §104.0 点名的「装着原版模块方法体的 `*_class.rs` 只剩 2 个」
// 就是本文件与 `graphwar_ad_switch_class.rs`，T63 把这两个都搬完了。
//
// **本仓唯一的结构差异（诚实登记）**：原版整个 crate 都是 gdext 扩展，不需要 `cfg`；本仓
// `cargo test`（不带 `gdext-bindings`）必须能编 ⇒ 这一层挂在
// `#[cfg(feature = "gdext-bindings")] mod node_class` 下，由 `pub use node_class::*;`
// 抬平对外路径 ⇒ `crate::graphwar_setup_control::GraphwarSetupControl` 与原版一致。
//
```

### `L2886` — `mod node_class`

```rust
// T72 归一：`join_text` 的唯一实现在 `_scaffold/api.rs`（原版没有这个助手）。
```

### `L2891–L2894` — const ALL_GET_NODE_NAMES: [&str; 11] = [
- Scope: `mod node_class`

```rust
/// 原版 `FN_SETUP_WIRING` 里 `get_node` 的 11 个名字（`0x19ea20`…`0x1c39fe`）。
///
/// 本文件只**建**其中 3 个有连接的（见 [`STUB_NODE_NAMES`]）；另外 8 个名字留在这里
/// 是为了让"我们建了哪几个"可核对，不是"原版只有 3 个"。
```

### `L2909` — const STUB_NODE_NAMES: [&str; 3] = ["RoomNameLineEdit", "ChatPopUp", "ChatLineEdit"]
- Scope: `mod node_class`

```rust
/// 本文件真的建出来的替身节点（**我方选择**：只建有连接的那几个）。
```

### `L2912–L2914` — struct GraphwarSetupControlStateMarker
- Scope: `mod node_class`

```rust
/// GameSetup 这一屏的控制器。
///
/// 值全在 [`SetupOptions`] / `Vec<PlayerEntry>` 里（纯逻辑）；本结构只做"信号 → 纯逻辑 → 信号"。
```

### `L2917` — struct GraphwarSetupControl
- Scope: `mod node_class`

```rust
/// GameSetup 这一屏的控制器（`Control` 子类）。
```

### `L2922` — `mod node_class > struct GraphwarSetupControl`

```rust
/// Linux 0x4cf440、Android 0x4cccd8。两个 PackedScene 随节点存活。
```

### `L2925` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 四格模式（`GameInfo` 的 4 个字段）。
```

### `L2928` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 玩家条目（原版由 `FN_TEAM_LIST_REBUILD` `0x4d3180` 重建）。
```

### `L2931` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 房间名（`RoomNameLineEdit.text_changed` 来的）。
```

### `L2934` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 独立测试记录的标题。实机 `force_title_update` 另写房名输入框。
```

### `L2937` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 聊天记录（[`ChatMessage`] 的落点）。
```

### `L2940` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 独立信号测试的图标键。真场景直接给两个缓存的 GraphwarButton 写贴图。
```

### `L2943` — `mod node_class > struct GraphwarSetupControl`

```rust
/// `_ready` 里真连上了几条信号（期望 = 3）。
```

### `L2946` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 没找到 / 连不上的节点名（记账，不 panic）。
```

### `L2949` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 聊天、列表和待刷新标记。信号、后端回调与每帧处理共用这一份。
```

### `L2952` — `mod node_class > struct GraphwarSetupControl`

```rust
/// 挂载到真实场景树时的活体控制器弱引用（独立脚本检查模式下为 `None`）。
```

### `L2963` — struct ChatMessage(pub String)
- Scope: `mod node_class`

```rust
/// 一条聊天消息（`chat_message` 信号的载荷在 GDScript 侧是 `String`）。
```

### `L2995` — fn ready(&mut self)
- Scope: `mod node_class > impl IControl for GraphwarSetupControl`

```rust
/// Linux 0x4cf670。子节点 ready 时场景树已包含兄弟屏和弹窗。
```

### `L3000` — `mod node_class > impl IControl for GraphwarSetupControl > fn ready(&mut self)`

```rust
// 独立信号测试和根节点动态创建的 GameSetup 替身不挂接实机后端。
```

### `L3053` — fn process(&mut self, _delta: f64)
- Scope: `mod node_class > impl IControl for GraphwarSetupControl`

```rust
/// Linux 0x4cf2c0 → 0x424c90 → 0x4d3180。隐藏时仍同步聊天与 IP。
```

### `L3063` — fn options_changed(axis: i64, function: i64, turns: i64, time: i64)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：自造的、四个 `int` 参数的信号（四格模式整组变了）。
```

### `L3068` — fn start_requested()
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：自造的、无参信号（`SetupAction::StartMatch` 时发）。
```

### `L3073` — fn exit_requested()
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：自造的、无参信号（返回键）。
```

### `L3078` — fn chat_message(text: GString)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：自造的、带 `String` 的信号（聊天）。
```

### `L3083` — fn on_text_change(&mut self, text: GString)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// `RoomNameLineEdit.text_changed` 的落点（原版方法名 `on_text_change`）。
```

### `L3094` — `mod node_class > impl GraphwarSetupControl > fn on_text_change(&mut self, text: GString)`

```rust
// Standalone signal fixture, without a client or a room.
```

### `L3099–L3106` — fn on_visibility_change(&mut self)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// `GraphwarSetupControl.visibility_changed` 的落点（原版方法名 `on_visibility_change`）。
///
/// 原版 **arm64 `0x4c91e4`（140 B）**：`self.base_mut()` → `Object::call_deferred("force_title_update")`
/// （`0x4c9234`；方法名在 `.rodata 0x1a1617`，长度立即数 18 = `0x4c9228 mov w2,#0x12`）。
/// 档位：**观测**（体逐条读完，见 [`setup::FN_ON_VISIBILITY_CHANGE_ARM64`]）。
///
/// 我方差异：原版是 `call_deferred`（下个空闲帧才跑），这里用 `Callable::call_deferred` 保持
/// **同样的延迟语义**，**不**直接 `self.force_title_update()`（那会变成同帧同步调用）。
```

### `L3114–L3116` — fn on_chat_submitted(&mut self, text: GString)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// `ChatLineEdit.text_submitted` 的落点（原版方法名 `on_chat_submitted`）。
///
/// 提交发出请求。在线时等 `chat_message_event` 回来再更新聊天页。
```

### `L3135–L3143` — fn enable_play_chat_button(&mut self, enabled: bool)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 原版 `GraphwarSetupControl::enable_play_chat_button` —— **arm64 `0x4ca2f4`（76 B）**。
///
/// 语义（**观测**）：`play_chat_button.set_disabled(!enabled)`
/// —— `0x4ca32c eor w1,w19,#1` 决定极性，`0x4ca338 b BaseButton::set_disabled` 是 tail-call。
/// 判空是 gdext `RawGd` 的 niche 检查（`0x4ca2f8 ldr x8,[x0,#0xd8] / cmp #1 / b.ne`）。
///
/// Linux `0x4c5e10` 从 `+0xd8` 读句柄，`+0xe0` 传给 `set_disabled`。
/// `ready` 和两个切换分支的执行观测见 `tools/setup_chat_oracle.py`。
/// 实机场景用缓存的 `ChatButtonPlay`，独立控件测试才在子树中查找。
```

### `L3170` — fn on_chat_button_pressed(&mut self, slot: setup::ChatButtonSlot)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// Linux 0x4d1f10。原版从按下的按钮捕获目标，立即写该图标与共享可见态。
```

### `L3178` — fn on_chat_message_event(
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// Linux 0x4d2600。原版在后端派发时复制消息，第一次未读才改两个图标。
```

### `L3197` — fn on_game_state_info_event(
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// Linux 0x4d2f70。检查变体，只有收到 Setup 才标记 IP 待刷新。
```

### `L3209` — fn core(&self) -> &setup::SetupControlCore
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 取得内部 Wave 2 纯逻辑核心引用（供 Wave 3 挂载与验收复用）。
```

### `L3214` — fn core_mut(&mut self) -> &mut setup::SetupControlCore
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 取得内部 Wave 2 纯逻辑核心可变引用。
```

### `L3223` — fn update_name<H: setup::SetupControlHost>(&self, host: &mut H, team: Team, player_id: u32...
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 对应 `GraphwarSetupControl::update_name`（委托给 [`setup::SetupControlCore`]）。
```

### `L3228` — fn update_rank<H: setup::SetupControlHost>(&self, host: &mut H, team: Team, player_id: u32...
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 对应 `GraphwarSetupControl::update_rank`（委托给 [`setup::SetupControlCore`]）。
```

### `L3233` — fn update_soldiers<H: setup::SetupControlHost>(
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 对应 `GraphwarSetupControl::update_soldiers`（委托给 [`setup::SetupControlCore`]）。
```

### `L3243` — fn connect_entry_buttons<H: setup::SetupControlHost>(
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 对应 `GraphwarSetupControl::connect_entry_buttons`（委托给 [`setup::SetupControlCore`]）。
```

### `L3253` — fn process_with_host<H: setup::SetupControlHost>(&mut self, host: &mut H)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 用显式宿主驱动与 IControl::process 相同的 9 段同步。
```

### `L3258` — fn clear_state_with_host<H: setup::SetupControlHost>(&mut self, host: &mut H)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 驱动完整 `GraphwarSetupControl::clear_state` 逻辑。
```

### `L3263` — fn clear_state(&mut self)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// Linux 0x4c1ae0 / arm64 0x4c6878。先清聊天框，再写两枚图标并隐藏弹窗。
```

### `L3269` — `mod node_class > impl GraphwarSetupControl > fn clear_state(&mut self)`

```rust
// 独立信号测试未挂载场景适配器。
```

### `L3284` — `mod node_class > impl GraphwarSetupControl > fn clear_state(&mut self)`

```rust
// 剩余的测试状态只有日志与两个图标键。
```

### `L3289` — fn force_title_update(&mut self)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 标题：四格的线上名字拼起来（挂载活体控制器后同步刷新 `RoomNameLineEdit` 房间名）。
```

### `L3302–L3304` — `mod node_class > impl GraphwarSetupControl`

```rust
// -----------------------------------------------------------------------
// 内部
// -----------------------------------------------------------------------
```

### `L3306` — fn after_options_changed(&mut self) -> i64
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// 四格变了之后：刷标题 + 发 `options_changed`，返回当前轴模式判别值。
```

### `L3315` — `mod node_class > impl GraphwarSetupControl > fn after_options_changed(&mut self) -> i64`

```rust
// 机制 1：类型安全生成器（四个 i64 参数）。
```

### `L3322` — fn emit_start_requested(&mut self)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：无参信号。
```

### `L3328` — fn emit_exit_requested(&mut self)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：无参信号。
```

### `L3334` — fn emit_chat_message(&mut self, text: &GString)
- Scope: `mod node_class > impl GraphwarSetupControl`

```rust
/// **机制 1**：带 `String` 参数的信号。
```

### `L3345` — fn team_of(raw: i64) -> Team
- Scope: `mod node_class`

```rust
/// `0`/其它 ⇒ 一队；`2` ⇒ 二队。
```

### `L3354–L3355` — `mod node_class`

```rust
// `join_text` **不在这里**（T72 归一，台账 C 档 `join_text`）：见上方 §11 头注第 2 条留下的
// 待办 —— 本轮已办，唯一实现在 `_scaffold/api.rs`（原版没有这个助手）。
```

### `L3357–L3358` — fn cycle_probe() -> (AxisMode, FunctionMode, TurnMode, TimeMode)
- Scope: `mod node_class`

```rust
/// 让 `AxisMode` / `FunctionMode` / `TurnMode` / `TimeMode` 的 `next()` 在编译期被用到
/// （它们只经 `#[func]` 调用，单测里也直接跑一遍）。
```

### `L3369–L3371` — mod tests
- Scope: `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 单测（**不碰引擎**）
// ---------------------------------------------------------------------------
```

### `L3378` — fn mode_cycles_follow_the_discriminant_order()
- Scope: `mod node_class > mod tests`

```rust
/// 四个模式的循环顺序 = 判别值序（`docs/16` §16：图标 id 序 = 名字表序）。
```

### `L3388` — fn room_defaults_are_the_observed_new_room_game_info()
- Scope: `mod node_class > mod tests`

```rust
/// 新建房间的四格初值（`ROOM_DEFAULT_OPTIONS`，**观测**）。
```

### `L3409` — fn clicking_time_mode_once_and_twice_matches_the_observed_frames()
- Scope: `mod node_class > mod tests`

```rust
/// 按 1 次 / 2 次 `TurnTimeButton` 的标签 —— `docs/16` §2.1.10 的真帧（`01:59` / `02:59`）。
```

### `L3416` — `mod node_class > mod tests > fn clicking_time_mode_once_and_twice_matches_the_observed_frames()`

```rust
// 六档循环回到起点，且无限档没有标签。
```

### `L3421` — fn start_is_silent_until_both_teams_have_someone()
- Scope: `mod node_class > mod tests`

```rust
/// Start 的判据：**两队都有人**才真开始；只有一个队是静默无操作（**观测**）。
```

### `L3437` — fn soldier_count_saturates_at_five_and_zero()
- Scope: `mod node_class > mod tests`

```rust
/// 士兵数饱和在 5 / 0（5 个槽是观测；"到 5 不再涨"是推断）。
```

### `L3451` — fn stub_nodes_are_a_subset_of_the_original_get_node_names()
- Scope: `mod node_class > mod tests`

```rust
/// 11 个 `get_node` 名字里只建了 3 个替身 —— 这个"子集"关系要钉住。
```

### `L3464` — fn team_of_maps_two_to_team_two()
- Scope: `mod node_class > mod tests`

```rust
/// `team_of` 的映射（`0`/其它 → 一队，`2` → 二队）。
```

### `L3477–L3480` — mod godot_host

```rust
/// Wave 3 真 Godot 场景宿主适配层（挂接 `game_setup.tscn` + `chat_pop_up.tscn`，观测）。
///
/// 提供场景节点句柄缓存、RichTextLabel 富文本写入与 `user://local_ip.config` 的
/// `FileAccess` 读写辅助，以及完整实时控制器 [`LiveSetupControl`]。
```

### `L3518` — const DEFAULT_LOCAL_SERVER_PORT: u16 = 35245
- Scope: `mod godot_host`

```rust
/// 默认本地局域网服务端展示端口（用于 `GameIpLabel` 与本机房间广播）。
```

### `L3521` — const TEAM1_PALETTE: [[u8; 3]; 6] = [
- Scope: `mod godot_host`

```rust
/// 两队 6 色调色板（对应客户端展示与聊天发送者颜色）。
```

### `L3543` — struct GodotSetupSceneNodes
- Scope: `mod godot_host`

```rust
/// `game_setup.tscn` + `chat_pop_up.tscn` 上与原版结构体字段一一对应的 Godot 节点句柄集合。
```

### `L3564–L3566` — fn bind_from_scene(setup_control: &Gd<Control>) -> Self
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 原版从场景树的根查找。ChatPopUp 与 GameSetup 是兄弟节点。
/// Linux 的按钮查找指定 GraphwarButton，队伍栏指定 VBoxContainer，
/// 玩家列表指定 HBoxContainer。类型过滤发生在遍历途中。
```

### `L3590` — fn bound_summary(&self) -> SetupBoundNodes
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 生成供 [`super::SetupControlCore`] 使用的绑定摘要。
```

### `L3607` — fn set_mode_button_icon(
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 按路径设置模式按钮图标。
```

### `L3625` — fn set_lock_button_icon(&mut self, icon_path: &str, loader: &GodotTextureLoader)
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 按路径设置锁按钮图标。
```

### `L3635` — fn set_chat_button_icon(
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 按路径设置聊天按钮图标。
```

### `L3651` — fn set_player_list_buttons_disabled(&self, disabled: bool)
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 递归禁用/启用 `PlayerListContainer` 下的全部 `Button` 子孙节点。
```

### `L3661` — fn rgba_to_color(rgba: [f32; 4]) -> Color
- Scope: `mod godot_host > impl GodotSetupSceneNodes`

```rust
/// 将富文本颜色数组转换为 Godot `Color`。
```

### `L3667–L3668` — fn resolve_setup_texture(
- Scope: `mod godot_host`

```rust
/// 优先从已饿汉加载的 `GodotTextureLoader` 内存表中按路径取贴图，
/// 兼容 `res://hats//no_hat.svg` 双斜杠与 `res://assets/*.ctex` 回退。
```

### `L3703` — fn read_local_ip_config(path: &str) -> Option<String>
- Scope: `mod godot_host`

```rust
/// 读取 `user://local_ip.config` 金丝雀文件（`FileAccess::open(..., READ)`）。
```

### `L3711` — fn write_local_ip_config(path: &str, contents: &str)
- Scope: `mod godot_host`

```rust
/// 写入 `user://local_ip.config` 金丝雀文件（`FileAccess::open(..., WRITE)` + `store_string` + `close`）。
```

### `L3719` — fn probe_local_ipv4() -> Result<IpAddr, String>
- Scope: `mod godot_host`

```rust
/// 探测本机出站 IPv4 地址（不发送任何网络分组），无默认路由时安全回退至 `127.0.0.1`。
```

### `L3743` — fn find_icon(root: &Gd<impl godot::obj::Inherits<Node>>, name: &str) -> Option<Gd<TextureR...
- Scope: `mod godot_host`

```rust
// 0x3acb00 查找图标时先获取 Control，然后由贴图操作要求 TextureRect。
```

### `L3786` — struct LiveSetupAdapter<'a>
- Scope: `mod godot_host`

```rust
/// 供 `SetupControlCore` 在单帧中操作真实场景树与房间状态的适配器。
```

### `L3894` — `mod godot_host > impl SetupControlHost for LiveSetupAdapter<'_> > fn subscribe_backend_event(&mut self, event_name: &'static str)`

```rust
// 0x4d0a7b / 0x4d0cde。回调中只访问节点，不二次借用派发中的 Backend。
```

### `L4006` — fn skin_texture_path(&self, name: &str) -> Option<String>
- Scope: `mod godot_host > impl SetupControlHost for LiveSetupAdapter<'_>`

```rust
// 原版图标查询用原始资源键。不要把网上收到的键当成路径加载。
```

### `L4033` — `mod godot_host > impl SetupControlHost for LiveSetupAdapter<'_> > fn game_name(&self) -> String`

```rust
// Linux 0x4c49a0 / 0x4d4d93，延迟回调也读取此时的客户端。
```

### `L4098` — `mod godot_host > impl SetupControlHost for LiveSetupAdapter<'_> > fn bind_entry_button(`

```rust
// 0x4c4dd9, 0x4c4f72, 0x4c50f2, 0x4c5272 all unwrap.
```

### `L4127–L4128` — `mod godot_host > impl SetupControlHost for LiveSetupAdapter<'_> > fn set_entry_soldier_slot(`

```rust
// 0x4c33d7/0x4c3789/0x4c3b44 先设可见性。即使隐藏也查表并写命中的贴图。
// 未收到某层或查不到资源时，保留该层原状。
```

### `L4286` — struct LiveSetupControl
- Scope: `mod godot_host`

```rust
/// 挂在真实 `game_setup.tscn` + `chat_pop_up.tscn` + `play_screen.tscn` 上的实时控制器。
```

### `L4299` — fn from_scene(
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 由准备页自身初始化。调用方已持有节点可变绑定，不能再次 bind_mut。
```

### `L4342` — fn adapter<'a>(
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 节点的 Godot 信号已持有自身的可变绑定，只需借场景句柄。
```

### `L4369` — fn create_local_room(&mut self, server_port: u16)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 离线房间探针。读取本机玩家队列里的 RankRequest，再由段位管理器更新图标。
```

### `L4428` — `mod godot_host > impl LiveSetupControl > fn create_local_room(&mut self, server_port: u16)`

```rust
// 离线房间无后端可派发 Setup。
```

### `L4436–L4437` — fn stop_session(&mut self)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 结束会话。退出和下次连接期间仍保留隐藏的玩家行。
/// 准备页可见后 process 才调用 remove_old_players（见 tools/host_scene.py）。
```

### `L4445` — fn sync_from_live_client(
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 从权威实时 `LiveGameClient` 同步玩家行、模式、锁态、房名、段位与连接地址。
```

### `L4491–L4492` — `mod godot_host > impl LiveSetupControl > fn sync_from_live_client(`

```rust
// GameNameInfo 可以携带空名。房主的输入框只在 visibility_changed
// 触发的延迟刷新中重读，其他玩家每帧由 process 同步。
```

### `L4496` — `mod godot_host > impl LiveSetupControl > fn sync_from_live_client(`

```rust
// 0x4d3180 的四个查询各自保留未命中，直到相应的 Info 到达。
```

### `L4515` — fn force_title_update(&mut self)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 对应 `GraphwarSetupControl::force_title_update`。
```

### `L4522` — fn push_chat_message(&mut self, sender_connection_id: u32, message: String)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 本地探针注入。线上消息由后端直接派发到节点。
```

### `L4529` — fn toggle_chat(&mut self, slot: ChatButtonSlot)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 切换聊天弹窗与聊天图标态（支持程序化命令 `toggle_chat` 与原生按钮回调）。
```

### `L4536` — fn toggle_lock(&mut self)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// Programmatic lock_game command. Native presses use the ready closure.
```

### `L4543` — fn clear_state(&mut self)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 对应 `GraphwarSetupControl::clear_state`（退出房间时清空聊天视图、复位双图标并隐藏弹窗）。
```

### `L4551` — fn enable_play_chat_button(&mut self, enabled: bool)
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 对应 `GraphwarSetupControl::enable_play_chat_button`。
```

### `L4558` — fn is_leader_local(&self) -> bool
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 对应 `GraphwarSetupControl::is_leader_local`。
```

### `L4575` — fn snapshot_dict(&self) -> VarDictionary
- Scope: `mod godot_host > impl LiveSetupControl`

```rust
/// 导出给过渡层 `/root/App.state` 及验收探针的房间状态字典。
```

### `L4650` — struct FakeEngine
- Scope: `mod f3_landing_tests`

```rust
/// 一个记录型的假引擎：把每次调用按顺序记下来，值都透传。
```

### `L4682` — struct FakeModules
- Scope: `mod f3_landing_tests`

```rust
/// 假模块容器，表查找按构造给值。
```

### `L4707` — fn f3_anchor_table_is_self_consistent()
- Scope: `mod f3_landing_tests`

```rust
/// FDE 表逐条自洽：`fde_hi - fde_lo == size`，且 9 条地址互不相同。
```

### `L4724–L4727` — fn node_name_literal_lengths_match_the_bytes()
- Scope: `mod f3_landing_tests`

```rust
/// `.rodata` 字面量的长度必须等于字符串自身长度（**逐位**自校验）。
///
/// 真值：`lea` 目标 + 紧随的 `mov r<n>d,<leg>` 立即数（本轮已用
/// `loc_xrefs.Elf.read(va,len)` 逐条读出来核对过）。
```

### `L4736` — `mod f3_landing_tests > fn node_name_literal_lengths_match_the_bytes()`

```rust
// 0x2f = 47（0x4c20b0 mov esi,0x2f）
```

### `L4740` — fn update_name_asks_for_the_player_name_label()
- Scope: `mod f3_landing_tests`

```rust
/// `update_name` 的节点名必须是 `PlayerNameLabel`（`0x4c1ef3` + 15 字节立即数）。
```

### `L4747` — `mod f3_landing_tests > fn update_name_asks_for_the_player_name_label()`

```rust
// 0x4c1ebe "clone"(5) 先于 0x4c1ef3 get_node
```

### `L4753` — fn update_name_with_empty_name_table_does_nothing_extra()
- Scope: `mod f3_landing_tests`

```rust
/// 空表（`0x4c1f37 cmp qword [r14+0x48],0`）⇒ 不往下走、也不 panic。
```

### `L4762` — fn update_rank_sets_three_texture_layers()
- Scope: `mod f3_landing_tests`

```rust
/// `update_rank` 的 `set_texture` 必须**恰好 3 次**（`0x4c235f`/`0x4c2509`/`0x4c2639`）。
```

### `L4773` — fn update_soldiers_walks_the_four_icon_names_in_order()
- Scope: `mod f3_landing_tests`

```rust
/// `update_soldiers` 取的容器与 4 个图标名（顺序 = `.rodata` 顺序）。
```

### `L4791` — fn upcast_failure_panics_with_the_binary_message()
- Scope: `mod f3_landing_tests`

```rust
/// `upcast_ref` 失败 ⇒ 原版走 `MSG_UPCAST_FAILED` 的 panic 臂（`0x4c208a`）。
```

### `L4800–L4803` — fn clear_state_clears_chat_log_and_resets_both_icon_keys()
- Scope: `mod f3_landing_tests`

```rust
/// `clear_state` 的**纯逻辑**部分：聊天日志清空 + 两个图标键复位到 `0_u8`。
///
/// 期望值来自指令：`0x4c1b46`/`0x4c1c98` 的 `mov byte [rsp+0x18],0`（键 = 0），
/// `+0xc0`/`+0xe0` 两个按钮字段（`0x4c1c3f`/`0x4c6adc`）。
```

### `L4813` — `mod f3_landing_tests > fn clear_state_clears_chat_log_and_resets_both_icon_keys()`

```rust
// 偏移与键值都是指令证据，不许改。
```

### `L4816` — `mod f3_landing_tests > fn clear_state_clears_chat_log_and_resets_both_icon_keys()`

```rust
// 幂等：已经空了再清一次也不 panic。
```

### `L4821–L4827` — fn arm64_only_hand_written_methods_keep_their_symbol_evidence()
- Scope: `mod f3_landing_tests`

```rust
/// **T98**：`clear_state` / `enable_play_chat_button` / `on_visibility_change` 三条**只在 arm64
/// 2.0.60 里有真名**的手写方法 —— 地址与 `st_size` 都来自 `.symtab`（观测），不许改。
///
/// 复算：
/// ```bash
/// readelf -sW .reference/steam/android-2.0.60/libgraphwarrust.so | grep -E 'clear_state|enable_play_chat_button|on_visibility_change'
/// ```
```

### `L4836` — `mod f3_landing_tests > fn arm64_only_hand_written_methods_keep_their_symbol_evidence()`

```rust
// 76 B 是本模块 52 条里最小的一条（`fixtures/gap_setup.tsv` 里 `arm64_size` 列的最小值）
```

### `L4841–L4844` — fn deferred_title_update_name_matches_the_rodata_literal()
- Scope: `mod f3_landing_tests`

```rust
/// **T98**：`on_visibility_change` 的 `call_deferred` 方法名 = `.rodata 0x1a1617`，长度 **18**。
///
/// 期望值来自指令：`0x4c9228 mov w2,#0x12`（= 18）+ 该地址的字节（`force_title_update`）。
/// 复算：`python3 -c "d=open('.reference/steam/android-2.0.60/libgraphwarrust.so','rb').read(); print(d[0x1a1617:0x1a1617+18])"`
```

### `L4851–L4854` — fn enable_play_chat_button_polarity_is_inverted()
- Scope: `mod f3_landing_tests`

```rust
/// **T98**：`enable_play_chat_button` 的极性 —— arm64 `0x4ca32c eor w1,w19,#1` ⇒ `!enabled`。
///
/// 这条断言能挡住"写成 `set_disabled(enabled)`"的那类镜像错误（本项目的 `update_sprite` 漏 `k`
/// 就是同一类 bug，见 `docs/06-verification.md` (6-58)）。
```

### `L4861–L4864` — fn play_chat_button_node_name_is_from_the_get_node_table()
- Scope: `mod f3_landing_tests`

```rust
/// **T98**：`play/chat` 按钮的节点名是 11 个 `get_node` 串表里的那一项（`观测`）；绑定是推断。
///
/// ⚠️ `ALL_GET_NODE_NAMES` 住在 `mod node_class`（gdext 壳，`cfg(feature = "gdext-bindings")`）
/// ⇒ 这条断言也**只能**在打开该 feature 时跑（否则它不可见）。它同时是对 `pub use` 抬平的检查。
```

### `L4875` — fn macro_generated_and_unknown_entries_keep_their_instruction_evidence()
- Scope: `mod f3_landing_tests`

```rust
/// 三条宏产物 / 未定名的常量：`.text` 里的内嵌函数指针与 GOT 槽被调者。
```
