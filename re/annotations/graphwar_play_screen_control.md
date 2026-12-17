# Reverse-Engineering Annotations: `src/graphwar_play_screen_control.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_play_screen_control.rs`)
- **Current location**: `src/graphwar_play_screen_control.rs`
- **Migrated comment lines**: 1176 full-line comments (517 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L52`

```rust
//! `graphwar_play_screen_control.rs` —— 对局界面控制器（10 个可归属函数）。
//!
//! # 这个模块是什么
//!
//! 原版把界面控制器写在 Rust 里（见 `AGENTS.md` §0 第 4 条），`client/` 下的
//! `screens/play_screen.gd` 是照 `.tscn` 与截图重写的**仿制品**。本文件只放
//! **已被反汇编证据支持**的那部分，解不出的部分显式留空（末尾"未知"一节）。
//!
//! # 地址约定
//!
//! 这里一律用 **ELF 虚地址（vaddr）**，即 `objdump` 打印的地址；
//! Ghidra / REA 地址 = 本文件地址 + `0x100000`（只加一次）。
//!
//! # 证据档位（`AGENTS.md` §0 第 3 条的四档）
//!
//! * **观测** —— 能指到具体指令地址 / 具体 `.rodata` 字符串；
//! * **推断** —— 有依据但没证，写明缺什么；
//! * **未知** —— 没解出来。
//!
//! 本文件**没有**任何"逐位验证"级结论：逐位对拍的对象是采样器/求值器这类纯函数，
//! 界面控制器目前只有静态观测。`cargo test` 全绿只是回归保护，**不构成复原证据**。
//!
//! # 10 个可归属函数（`fixtures/module_funcs.tsv`）
//!
//! 函数边界取自 `analysis/funcstarts_ghidra_va.pkl`；`0x3d9b50 … 0x3dcbb0`
//! 这 8 个函数首尾相接（每个的结束地址 = 下一个的开始地址），互相印证了边界。
//!
//! | vaddr | 大小 | 本文件的记号 | 已解出的角色 | 档位 |
//! |---|---|---|---|---|
//! | `0x3d9000` | `0x3c0` | [`GraphwarPlayScreenControl::add_tie_icon`] / [`FN_ADD_TIE_ICON`] | **Wave 2A 更正并落码**：取 `VictoryPlayerContainer1` / `SkinIcon`，置可见并对 `SkinIcon` 调 `set_texture(empty_set.svg)`（旧版误记为"写 `f(x) = ` 标签"） | 观测 |
//! | `0x3d9b50` | `0x2f0` | [`FN_SET_WIDGETS_A`] | 5 个节点的 `CanvasItem::set_visible` 置 `(0,0,0,1,1)` → **回放视图** | 观测 |
//! | `0x3d9e40` | `0x2f0` | [`FN_SET_WIDGETS_B`] | 同 5 个节点置 `(1,1,1,0,0)` → **对局视图** | 观测 |
//! | `0x3da130` | `0x12b0` | [`GraphwarPlayScreenControl::update_end_game_pop_up`] / [`FN_SHOW_VICTORY`] | **Wave 2A 落码**：`get_team_overview` + 胜负横幅（含旁观/回放空串）+ 1..=10 槽复位 + 玩家/靶子兜底 + 平局 `add_tie_icon` | 观测 |
//! | `0x3db3e0` | `0x1090` | [`GraphwarPlayScreenControl::add_player_victory_icon`] | **T95 已落码**：取 `VictoryPlayerContainer{index}` 一格 → 三个图标节点 → 皮肤/脸/帽子三张贴图 `set_texture` + `set_visible(true)` | 观测 |
//! | `0x3dc470` | `0x1c0` | [`GraphwarPlayScreenControl::update_names_button_texture`] | **T95 已落码**：按 `self+0x89` 的 u8 键查图标表（`+0x120`）→ `Button::set_button_icon`（`self+0x58`） | 观测 |
//! | `0x3dc630` | `0x1c0` | [`GraphwarPlayScreenControl::update_view_function_button_texture`] | **T95 已落码**：同形，键 `self+0x88`、表 `+0xf0`、按钮 `self+0x48` | 观测 |
//! | `0x3dc7f0` | `0x3c0` | [`GraphwarPlayScreenControl::new`] / [`SUBSCRIBED_SIGNALS`] | **Wave 2A 更正并落码**：通过 `GraphwarBackend::subscribe_to_event` 订阅 `function_info_event` + `function_fire_event` 并初始化 144 B 字段 | 观测 |
//! | `0x3dcbb0` | `0x2250` | [`GraphwarPlayScreenControl::process`] | **Wave 2A 落码**：4 段每帧同步（A `TimerLabel` / B `ViewFunctionsLabel` 逆序历史 / C `PlayPauseButton` / D `YButton` 微分方程模式） | 观测 |
//! | `0x522070` | `0x480` | [`ACTION_NODES`] | `new` 内部 `Rc::new_cyclic_in`：取 `TimerLabel` / `ViewFunctionsLabel`(z=10) / `ViewFunctionButton` / `ShowNames` / `PlayPauseButton` / `YButton` | 观测 |
//!
//! # 调用关系（直接调用，`analysis/insns.pkl` 全量扫）
//!
//! ```text
//! 0x3a2e10 (root_node) ──→ 0x3dc7f0 ──→ {0x522070, 0x3dc630, 0x3dc470}
//! 0x3a5760 (root_node) ──→ 0x3d9b50 ×4, 0x3da130, 0x3dcbb0
//! 0x3b0830 (root_node) ──→ 0x3d9b50 ×3, 0x3d9e40 ×4, 0x3dc470, 0x3dc630
//! 0x3da130 ──→ 0x3d9000 ×2, 0x3db3e0 ×3
//! ```
//!
//! ⇒ **没有任何一处**把 `play_screen_control` 的函数接进 `function_active_event` /
//! `function_points_event`（见下面 [`SUBSCRIBED_SIGNALS`] 一节）。这对
//! "弹道什么时候清掉"这条问题是否定证据（`docs/14-turn.md` §9.3）。
```

### `L825–L828`

```rust
//! 弹道生命周期（§6）/ 回合时钟（§7）/ AI 闸门（§8）的纯逻辑断言。
//!
//! 这些断言**不碰引擎**，钉的是"什么时候落地 / 什么时候算飞完 / 结算几次"
//! 这三条流程；`GDExtension` 那一层由 `client/tools/play_flow_check.gd` 覆盖。
```

## Item & Inline Reverse-Engineering Comments

### `L54–L56`

```rust
// ---------------------------------------------------------------------------
// 1. 界面节点名（观测：`.rodata` 里的字面量 + 取节点调用的长度立即数）
// ---------------------------------------------------------------------------
```

### `L58–L61` — const PLAY_WIDGET_NODES: [&str; 3] = ["LeftButtonGrid", "RightButtonGrid", "FireContainer"...

```rust
/// 取节点 `/` 上抛（`upcast_ref`）时用的**对局控件**三个节点名。
///
/// 三个都在 `0x3d9b50` 与 `0x3d9e40` 里各被取一次，取完立即调
/// `call *0x9ba978`（GOT 槽，`esi` = 布尔）。档位：**观测**（串与调用点都能指到）。
```

### `L64` — const REPLAY_WIDGET_NODES: [&str; 2] =

```rust
/// 取节点时用的**回放控件**两个节点名。同上。档位：**观测**。
```

### `L68` — const OTHER_NODES: [(&str, u64); 8] = [

```rust
/// 界面里的其余节点名，各自能指到引用它的函数。档位：**观测**（名字），角色多为**推断**。
```

### `L80` — const ACTION_NODES: [&str; 5] = [

```rust
/// `0x522070` 里取的那批节点名 + 一个信号名。档位：**观测**（引用），角色**推断**。
```

### `L89` — const PLAYER_INFO_SIGNAL: &str = "player_info_event"

```rust
/// `0x522070` 引用的信号名（**不在** 15 条远程事件名表里，故单列）。档位：**观测**。
```

### `L92–L94`

```rust
// ---------------------------------------------------------------------------
// 2. 控件模式（0x3d9b50 / 0x3d9e40 这一对）
// ---------------------------------------------------------------------------
```

### `L96–L97` — enum ViewFunctionMode

```rust
/// macOS 两个架构保留了本模块的键类型。取值对应 Linux 0x4c9190
/// 构造的 +0xc0 表，变体拼写为推断。
```

### `L105–L122` — enum UiMode

```rust
/// 对局 / 回放两种控件布局。
///
/// `0x3d9b50` 与 `0x3d9e40` 是**结构完全相同的孪生函数**：同样按 5 个节点名取节点、
/// 同样上抛、同样调 `*0x9ba978`，唯一的差别是传进去的布尔值**恰好互补**：
///
/// | 节点 | 顺序 | `0x3d9b50` 的 `esi` | `0x3d9e40` 的 `esi` | 指令地址 |
/// |---|---|---|---|---|
/// | `LeftButtonGrid`          | 1 | `0` (`xor %esi,%esi` @`0x3d9be2`) | `1` (`mov $0x1,%esi` @`0x3d9ecf`) | 观测 |
/// | `RightButtonGrid`         | 2 | `0` (@`0x3d9c64`) | `1` (@`0x3d9f51`) | 观测 |
/// | `FireContainer`           | 3 | `0` (@`0x3d9ce6`) | `1` (@`0x3d9fd3`) | 观测 |
/// | `LeftReplaysButtonsGrid`  | 4 | `1` (@`0x3d9d65`) | `0` (`xor`) | 观测 |
/// | `RightReplaysButtonsGrid` | 5 | `1` (@`0x3d9de3`) | `0` (`xor`) | 观测 |
///
/// ⇒ 这两个函数是**互斥的一对**：一个进对局视图，一个进回放视图。
///
/// ⚠️ **推断**：`*0x9ba978` 这个 GOT 槽的具体成员名（`set_visible` / `set_disabled` /
/// `set_process` …）**没有**从二进制确认——只能确认它收一个 `bool` 且作用于刚取到的节点。
/// 缺的证据：`0x9ba978` 指向的 gdext 引擎函数指针的符号（需要运行时读 GOT 或调试）。
```

### `L125` — `enum UiMode`

```rust
/// 正常对局：三个对局控件可见，两个回放控件隐藏。对应 `0x3d9e40`。
```

### `L127` — `enum UiMode`

```rust
/// 看回放：三个对局控件隐藏，两个回放控件可见。对应 `0x3d9b50`。
```

### `L132–L134` — fn widget_flags(self) -> [bool; 5]
- Scope: `impl UiMode`

```rust
/// 该模式下 5 个节点的布尔值，**顺序与二进制里的调用顺序一致**。
///
/// 顺序是 `PLAY_WIDGET_NODES` 三个再 `REPLAY_WIDGET_NODES` 两个。
```

### `L137` — `impl UiMode > fn widget_flags(self) -> [bool; 5]`

```rust
// 0x3d9b50: (0,0,0,1,1)
```

### `L139` — `impl UiMode > fn widget_flags(self) -> [bool; 5]`

```rust
// 0x3d9e40: (1,1,1,0,0)
```

### `L144` — fn widgets(self) -> [(&'static str, bool); 5]
- Scope: `impl UiMode`

```rust
/// 该模式下 `(节点名, 布尔)`，供直接对拍用。
```

### `L156` — fn flag_of(self, node: &str) -> Option<bool>
- Scope: `impl UiMode`

```rust
/// 该模式下某个节点应被置成的布尔值；不在 5 个节点里返回 `None`。
```

### `L165` — const FN_SET_WIDGETS_A: u64 = 0x3d9b_50

```rust
/// `0x3d9b50`：把 5 个节点置成 `(0,0,0,1,1)` ⇒ 回放视图。
```

### `L168` — const FN_SET_WIDGETS_B: u64 = 0x3d9e_40

```rust
/// `0x3d9e40`：把 5 个节点置成 `(1,1,1,0,0)` ⇒ 对局视图。
```

### `L171–L173`

```rust
// ---------------------------------------------------------------------------
// 3. 订阅的信号
// ---------------------------------------------------------------------------
```

### `L175–L195` — const SUBSCRIBED_SIGNALS: [&str; 2] = ["function_info_event", "function_fire_event"]

```rust
/// `0x3dc7f0` 里通过 `GraphwarBackend::subscribe_to_event` 订阅的两条事件名。档位：**观测**。
///
/// 更正说明（Wave 2A，arm64 `.symtab` 实证）：早期静态分析将 `call *0x9bb030` 误认作
/// `Object::connect`，arm64 符号表证实其真实目标为 `GraphwarBackend::subscribe_to_event`，
/// 两条订阅共用同一闭包（仅置 `self.function_event_dirty = true`，即 `+0x8b = 1`）。
///
/// 两个事件名都从 `.rodata` 的**同一段连续串**里取，长度立即数都是 `0x13 = 19`：
///
/// | 信号 | 串地址 | 订阅调用点 |
/// |---|---|---|
/// | `function_info_event` | `0x1bf61a` | `0x3dc98b`（`lea ...%rsi`）→ `0x3dc9a1`（`call *0x9bb030`） |
/// | `function_fire_event` | `0x1bf607` | `0x3dca26` → `0x3dca3c` |
///
/// # 这条为什么重要
///
/// 15 条远程事件名（[`REMOTE_EVENT_NAMES`]）在 `.rodata` 里是**一段连续的字面量**，
/// `0x3d5260` 是录制器构造器，它会订阅其中的事件，详见 `GraphwarGameRecorder`。
/// 本模块内部**只有** `0x3dc7f0` 订阅了其中两个名字。
///
/// ⇒ 静态上，`play_screen_control` **没有**把自己挂到 `function_active_event` /
/// `function_points_event` 上。
```

### `L198–L201` — const FN_CONNECT: u64 = 0x3d_c7f0

```rust
/// `0x3dc7f0` 取节点的那个名字（`get_node` 的路径实参）。档位：**观测**。
///
/// `0x1bf9a7` 处长 `0x12 = 18`，紧接着就是 panic 位置串
/// `src/graphwar_play_screen_control.rs:561` —— 这也是该模块唯一一条行号信息。
```

### `L204` — const CONNECT_NODE: &str = "ViewFunctionsLabel"

```rust
/// `0x3dc7f0` 用的节点名。
```

### `L207–L208` — const PANIC_LOCATION: (&str, u32) = ("src/graphwar_play_screen_control.rs", 561)

```rust
/// 本模块里唯一出现的 panic 位置：`src/graphwar_play_screen_control.rs:561`。
/// 由 `0x3dc7f0` 与 `0x3dcbb0` 引用（`0x1bf9a7` / `0x1bf9a9` 附近）。档位：**观测**。
```

### `L211–L215` — const REMOTE_EVENT_NAMES: [&str; 15] = [

```rust
/// 15 条远程事件名，**按 `.rodata` 里的先后顺序**（`0x1bf5b0` 起）。
///
/// 档位为观测。这里仅列连续字面量，完整录制顺序见 `graphwar_game_recorder::SUBSCRIPTIONS`。
/// ⚠️ **推断**：这段顺序是本仓库此前踩过坑的那种"串里的位置 ≠ 判别值"
/// （见 `src/events.rs` 头部），所以这里**只记名字与顺序，不声称任何判别值**。
```

### `L234` — fn subscribed_remote_events() -> Vec<&'static str>

```rust
/// 本模块实际订阅的、属于 [`REMOTE_EVENT_NAMES`] 的那几条。档位：**观测**。
```

### `L243–L245`

```rust
// ---------------------------------------------------------------------------
// 4. 胜负横幅（0x3da130）
// ---------------------------------------------------------------------------
```

### `L247–L248` — const FN_SHOW_VICTORY: u64 = 0x3da_130

```rust
/// `0x3da130`：`GraphwarPlayScreenControl::update_end_game_pop_up`（胜负横幅与头像位填充）。
/// 档位：**观测**（三平台指令完全闭合，见 [`GraphwarPlayScreenControl::update_end_game_pop_up`]）。
```

### `L251–L257` — const FN_READY_LABELS: u64 = 0x3d_9000

```rust
/// `0x3d9000`：历史旧名保留以兼容 `_scaffold/endgame_class.rs` 与既有单测；
/// 真实符号为 **`GraphwarPlayScreenControl::add_tie_icon`**（见 [`FN_ADD_TIE_ICON`]）。
///
/// 更正说明（Wave 2A，arm64 `.symtab` + Win COFF 实证）：旧注误认为本函数"写 `f(x) = ` 标签"，
/// 原因是 `.rodata` 中 `"set_texture"` 紧邻 `"     "` 与 `"f(x) = "`。实际它取
/// `VictoryPlayerContainer1` 与其子节点 `SkinIcon`，将容器置可见，并对 `SkinIcon`
/// 调用 `set_texture(TextureLoader[+0x290])`（即 `res://empty_set.svg`）。档位：**观测**。
```

### `L260` — const FN_ADD_TIE_ICON: u64 = FN_READY_LABELS

```rust
/// `0x3d9000` 的真实语义别名：`GraphwarPlayScreenControl::add_tie_icon`。档位：**观测**。
```

### `L263` — const EMPTY_SET_ICON_PATH: &str = "res://empty_set.svg"

```rust
/// `add_tie_icon` 所使用的平局图标资源路径（`TextureLoader+0x290` / RcBox `+0x2a8`）。档位：**观测**。
```

### `L266` — const TIE_SLOT_CONTAINER: &str = "VictoryPlayerContainer1"

```rust
/// `add_tie_icon` 取用的固定槽位容器名。档位：**观测**。
```

### `L269` — const VICTORY_SLOT_COUNT: u32 = 10

```rust
/// `update_end_game_pop_up` 复位循环 `1..=10` 的槽位总数。档位：**观测**。
```

### `L272–L275` — const VICTORY_TEXTS: [&str; 6] = [

```rust
/// 胜负横幅的全部字面量，**按 `.rodata` 里的先后顺序**（`0x1bf91e` 起）。
///
/// 注意 `"YOU lOST"` 里的 `l` 是**小写 L**（`0x19fcc8`），原版就是这么写的，
/// 不是本仓库的笔误。档位：**观测**。
```

### `L285–L290` — enum VictoryBanner

```rust
/// 横幅文字的选择。
///
/// ⚠️ **这张映射表的"变体 → 字面量"是观测（每个字面量都能指到 `.rodata`），
/// 但"哪种结局走哪个变体"是未知。** 缺的证据：`0x3da130` 里那几处
/// `memcmp`/分支的**输入**（是 `GameStateInfo` 的哪个字段、还是 `TurnCountInfo` 的计数）。
/// 已知的只有：`0x3da130` 是唯一引用这 6 条串的函数，调用者只有 `0x3a5760` 一处。
```

### `L293` — `enum VictoryBanner`

```rust
/// 横幅显示"1 队获胜"。
```

### `L295` — `enum VictoryBanner`

```rust
/// 横幅显示"2 队获胜"。
```

### `L297` — `enum VictoryBanner`

```rust
/// 我方获胜（本地玩家所在队赢）。
```

### `L299` — `enum VictoryBanner`

```rust
/// 我方没赢（本地玩家所在队输，但没说谁赢）。
```

### `L301` — `enum VictoryBanner`

```rust
/// 我方输了。
```

### `L303` — `enum VictoryBanner`

```rust
/// 平局。
```

### `L308` — fn text(self) -> &'static str
- Scope: `impl VictoryBanner`

```rust
/// 该横幅的文字，逐字取自 `.rodata`。
```

### `L321` — const VICTORY_LABELS: [&str; 2] = ["TeamVictoryLabel", "SelfVictoryLabel"]

```rust
/// `0x3da130` 用到的两个横幅标签节点名。档位：**观测**。
```

### `L324` — const VICTORY_ICONS: [&str; 3] = ["SkinIcon", "FaceIcon", "HatIcon"]

```rust
/// `0x3da130` 用到的三个头像/皮肤图标节点名。档位：**观测**（角色**推断**）。
```

### `L327–L347`

```rust
// ---------------------------------------------------------------------------
// 5. 对局流程：**胜负判定** —— **已搬走**（2026-11-26，按 `panic::Location` 证据）
// ---------------------------------------------------------------------------
//
// 这一节原来的 `LevelRules` / `LevelKind` / `MatchState` / `Verdict` / `TARGET_TEAM`
// 全部搬进 `src/graphwar_game_state_manager.rs` §7。判据是那三个函数的 Location
// **一个都不落播放屏模块**：
//
// | 函数 | Location 主文件 | 行号 | 锚点数 |
// |---|---|---|---|
// | `0x473520` `get_alive_teams` | `graphwar_game_state_manager.rs` | `:867 :868 :869 :875 :876` | 5 |
// | `0x4759f0` `queue_end_turn_trigger::{{closure}}` | 同上 | `:191 :256 :839 :840 :847 :848 :851 :852 :859 :860 :905 :906` | 12 |
// | `0x4780c0` `set_state` | 同上 | `:223 :224 :230 :231 :256` | 5 |
//
// 逐条复跑：`$PY tools/addr_probe.py locs <addr>`；全量台账：`fixtures/boundary_audit.tsv`
// （`tools/boundary_audit.py --check`）。**公开路径没变**：下面这条 `pub use` 让
// `graphwar_play_screen_control::LevelRules` 继续可用（`_scaffold/play_flow_class.rs`
// 与本文末尾的 test 模块都靠它），所以搬运没有改任何调用方。
//
// 本文件剩下的是**播放屏自己的东西**：节点名 / 控件模式 / 订阅 / 胜负横幅（§1–§4），
// 以及弹道生命周期与回合时钟的**指针注释**（§6–§7，实体已搬走或仍在评估）。
```

### `L352–L354`

```rust
// 测试专用：弹道生命周期 2026-11-26 按 `Location` 证据搬到
// `crate::graphwar_game_state_manager`（见 §6 的指针注释）。本文件的两个 test 模块
// 仍然覆盖那台状态机，靠 `use super::*` 把下面这批名字带进去。
```

### `L360–L367`

```rust
// ---------------------------------------------------------------------------
// 6. 弹道生命周期 —— **已搬走**
// ---------------------------------------------------------------------------
//
// 2026-11-26：按 `panic::Location` 证据搬到 `src/graphwar_game_state_manager.rs`
// （`handle_tick` `0x470840` + `execute_results` `0x472470` 的 Location 都在那个文件）。
// 本文件只留播放屏自己的东西（节点名 / 控件模式 / 订阅 / 胜负横幅）。
// 本模块的测试仍覆盖那台状态机（`use crate::graphwar_game_state_manager::*;`）。
```

### `L369–L386`

```rust
// ---------------------------------------------------------------------------
// 7. 回合时钟：超时谓词（`handle_tick` 的那三个合取项）
// ---------------------------------------------------------------------------
//
// 原版判据（`docs/14` §11.3，`0x470989`–`0x4709ec`，**观测**）：
//
// ```text
// 0x470989  cmp BYTE [self+0x120], 2     ; state == WaitingForFunctions
// call TurnManager::get_end_of_turn_tick (0x462ec0)
// cmp  eax, 1                            ; 取到了截止 tick
// cmp  now_tick, end                     ; now >= end
// cmp  BYTE [self+0x11c], 0              ; "有人在等"标志
//   → call fire_functions (0x470eb0)     ; **把已提交的函数打出去**
// ```
//
// 三个合取项一项都不能省 —— 谓词本体已经落在 [`crate::turnstate::should_auto_fire`]
// （带真值表），本节只负责"回合开始 → 截止 tick → 动作"这一圈**流程**，以及一个
// **我方**加的闩（见 [`TurnClock::decide`]）。
```

### `L388` — enum TurnAction

```rust
/// 回合时钟的结论。
```

### `L391` — `enum TurnAction`

```rust
/// 什么都不做。
```

### `L393` — `enum TurnAction`

```rust
/// 到点了：按原版把**已提交的函数**打出去（`0x4709ec` 的 `call fire_functions`）。
```

### `L397–L400` — struct TurnClock

```rust
/// 一回合的时钟（tick 制，60 Hz；`docs/14` §1.1）。
///
/// 时长来自 `TimeMode` 那张表（`docs/14` §3.3.2 的六档实测），
/// 与 [`crate::graphwar_tick_handler::turn_duration_ticks`] 是**同一张表**。
```

### `L404` — `struct TurnClock`

```rust
/// 本回合已经过去的 tick（含不足一 tick 的余量，按 60 Hz 累积）。
```

### `L407–L408` — `struct TurnClock`

```rust
/// **我方**加的闩：这一回合已经自动开过火（原版靠 `fire_functions` 改状态自锁，
/// 我们这边开火可能失败（输入框空 / 轮到 AI），失败时要防每帧重试）。
```

### `L415` — inline: `TurnClock::new(5)`

```rust
// TimerInf
```

### `L420–L421` — fn new(time_mode: u8) -> Self
- Scope: `impl TurnClock`

```rust
/// `time_mode` 是原版那个判别值（`0..=5`，`graphwar_mode_manager::TimeMode`）：
/// `0 = Timer30s … 4 = Timer5m, 5 = TimerInf`。
```

### `L432` — fn set_time_mode(&mut self, time_mode: u8)
- Scope: `impl TurnClock`

```rust
/// 换时间档（换局 / 设置屏改了档位）。**同时重置回合**。
```

### `L438` — fn restart(&mut self)
- Scope: `impl TurnClock`

```rust
/// 回合开始：计时归零、闩清零（旧 `.gd` 的 `_time_left = GwModes.turn_seconds(...)`）。
```

### `L445` — fn turn_duration_ticks(&self) -> Option<i64>
- Scope: `impl TurnClock`

```rust
/// 本回合的时长（tick）；`None` = `TimerInf`，没有截止时刻。
```

### `L450–L453` — fn end_of_turn_tick(&self) -> Option<i64>
- Scope: `impl TurnClock`

```rust
/// 回合截止 tick —— 相对"回合开始"的 tick 轴（回合开始时为 0）。
///
/// 原版是绝对 tick（`turn_start_tick + duration`，`docs/14` §3.2）；本层用
/// "本回合已过 tick" 做基准，两者只差一个常量偏移，**判据不变**。
```

### `L458` — fn advance(&mut self, seconds: f64) -> i64
- Scope: `impl TurnClock`

```rust
/// 推进时钟（按秒，内部换成 60 Hz 的 tick）。返回本回合已过 tick。
```

### `L469` — fn seconds_left(&self) -> Option<f64>
- Scope: `impl TurnClock`

```rust
/// 倒计时剩几秒（给 `TimerLabel` 排版用；`None` = 无限时档，原版是空白）。
```

### `L477` — fn elapsed_ticks(&self) -> i64
- Scope: `impl TurnClock`

```rust
/// 本回合已过 tick。
```

### `L482–L492` — fn decide(&mut self, in_flight: bool, running: bool) -> TurnAction
- Scope: `impl TurnClock`

```rust
/// 判"现在该不该自动开火"。
///
/// `in_flight` / `running` 是**播放屏自己的状态**：本屏没有服务端，状态机靠这两个
/// 布尔投影（`docs/16-client.md` §53.4 写明了这条投影是**我方**的）：
///
/// ```text
/// running == false            -> EndingGame
/// in_flight == true           -> ExecutingResults
/// 否则                        -> WaitingForFunctions   ← 只有这一档可能超时
/// waiting = running && !in_flight                  ← 对应 [self+0x11c] != 0
/// ```
```

### `L515` — fn auto_fired_total(&self) -> i64
- Scope: `impl TurnClock`

```rust
/// 累计自动开火次数（诊断）。
```

### `L520` — fn snapshot(&self) -> ClockSnapshot
- Scope: `impl TurnClock`

```rust
/// 只读快照。
```

### `L533` — struct ClockSnapshot

```rust
/// [`TurnClock::snapshot`] 的只读形状。
```

### `L537` — `struct ClockSnapshot`

```rust
/// `None` = `TimerInf`（没有截止时刻）。
```

### `L545` — fn time_mode_at(index: u8) -> crate::graphwar_mode_manager::TimeMode

```rust
/// 判别值 → `TimeMode`（`0 = Timer30s … 5 = TimerInf`，越界按 `TimerInf`）。
```

### `L558–L565`

```rust
// ---------------------------------------------------------------------------
// 8. AI 回合闸门（"Bot 什么时候开火"）
// ---------------------------------------------------------------------------
//
// ⚠️ **这一整节都是我方自定**：原版是 `aigen` 进化器（`docs/13`、`docs/147`），
// "AI 什么时候开火"的原版时序**没有任何观测**（`docs/16-client.md` §52.6 #3）。
// 搬到 Rust 的理由不是"更像原版"，而是**判据只能有一份**：现在它从 GDScript 挪过来，
// 与 `GwLevelRules` / `GwTurnDriver` 同处一层，视图层不再有"轮到 AI 了吗"的分支。
```

### `L567` — struct BotTurn

```rust
/// AI 回合的思考闸门（**我方自定**）。
```

### `L571` — `struct BotTurn`

```rust
/// 还要想多久；`< 0` = 没在等（人类回合 / 已开火 / 停了）。
```

### `L582` — fn new(think_seconds: f64) -> Self
- Scope: `impl BotTurn`

```rust
/// `think_seconds` 是**自定**的思考时长（旧 `.gd` 的 `BOT_THINK_SECONDS = 0.6`）。
```

### `L587` — fn arm(&mut self)
- Scope: `impl BotTurn`

```rust
/// 轮到 AI：起倒计时。
```

### `L592` — fn disarm(&mut self)
- Scope: `impl BotTurn`

```rust
/// 离开 AI 的回合 / 停局：取消倒计时。
```

### `L609–L612` — fn tick(&mut self, delta: f64, can_fire: bool) -> bool
- Scope: `impl BotTurn`

```rust
/// 推进一帧。返回"现在该让它开火了"。
///
/// `can_fire` = 视图层能给出的三个前置（在跑、没有弹道在飞、不在 automation 里；
/// 旧 `.gd` 的 `_tick_bot_turn` 那三行早退）。
```

### `L626–L632` — fn bot_aim_expression(

```rust
/// AI 一发的函数串：一条过射手、指向最近敌人的直线（**我方自定**，`f(x) = m·x`）。
///
/// 为什么这样能指过去：修正常数 `c = y0 − f(±x0)`（`docs/24` §6.2）把曲线钉在射手身上，
/// 所以 `m = (y敌 − y我)/(x敌 − x我)` 的那条线正好穿过敌人。
///
/// `others` 按**士兵下标顺序**给，取**第一个**活着的敌人（与旧 `.gd` 的循环同序）。
/// 每条是 `(x, y, team, alive)`。
```

### `L641` — `fn bot_aim_expression(`

```rust
// 射手指的是"自己"那一条 —— 按坐标判等（`is_same` 的等价物；同一位置不会有两个士兵）。
```

### `L682` — `mod tests`

```rust
// ---- 5. 胜负判定 ----------------------------------------------------
```

### `L684–L685` — fn campaign_rules_match_level_table()
- Scope: `mod tests`

```rust
/// `docs/118` §7.1 的四关：0（1 靶/无上限）、6（2 靶/上限 6）、7（1 靶/上限 1）、
/// 5（有 Bot/无靶子/无上限）。分类与上限都来自 `graphwar_level_manager::SETUPS`。
```

### `L703` — fn targets_cleared_wins()
- Scope: `mod tests`

```rust
/// 打靶关：靶子全清 ⇒ 人类通关（`0x475a88`：Team2 没有活实体）。
```

### `L717` — `mod tests > fn targets_cleared_wins()`

```rust
// 靶子还在、没到上限 ⇒ 继续（旧实现这里判人类胜，是 bug）
```

### `L730` — fn turn_limit_loses_with_team2()
- Scope: `mod tests`

```rust
/// 第 8 关（index 7）：上限 1 用尽 ⇒ 判负，胜方 = Team2（`0x475a64` + 胜方字节写死 1）。
```

### `L747` — fn versus_wipes()
- Scope: `mod tests`

```rust
/// 对战关：对方全灭 ⇒ 通关；我方全灭 ⇒ 失败（`docs/84`：45/45 实测）。
```

### `L773` — fn no_verdict_when_nobody_present()
- Scope: `mod tests`

```rust
/// 双方都不在场（回放模式没有玩家表）⇒ **判不了**，不能像旧实现那样"0 == 0 ⇒ 有人赢"。
```

### `L782` — fn winner_byte_table_is_the_binary_one()
- Scope: `mod tests`

```rust
/// 胜方字节 = 真值 `0x478133`–`0x478236` 那张表，本层**没有**第二份实现。
```

### `L789` — `mod tests > fn winner_byte_table_is_the_binary_one()`

```rust
// 两边都还有人：设过上限 ⇒ Team2（`adc al,1` 那条），否则没人赢。
```

### `L792` — `mod tests > fn winner_byte_table_is_the_binary_one()`

```rust
// 同一发把两边都清空 ⇒ 字节 2，人类判负（真值里没有样本，`docs/150` §6）。
```

### `L804` — fn targets_count_as_team2_survivors()
- Scope: `mod tests`

```rust
/// 靶子算 **Team2** 的存活实体（`docs/150` §Q1）⇒ "靶子全清" 与 "Team2 全灭" 是同一条。
```

### `L816` — `mod tests > fn targets_count_as_team2_survivors()`

```rust
// 只有靶子的关：`teams_present` 里没有 Team2，但判据会把它加进来。
```

### `L832–L840` — `mod lifecycle_tests`

```rust
// ===================================================================
// T59 真值（**冻结语料 403 份快照**的实测值）—— 观测档
// ===================================================================
// 复算：`.reference/venv/bin/python tools/gen_test_expectations2.py`
//        → `fixtures/test_expectation_truth2.tsv` 的 `L/*` 段（`--check` 只比对不写）。
// 语料指纹：`fixtures/guardrails.json` 的 `corpus`（403 份逐份 sha256，names_sha256 = c3325c0b…）。
//
// 本节此前是 S-self（期望值由我方模型给，`docs/06-verification.md` (6-85) 的 341 条之一）：下面每个真值常量
// 都换成"真机那一次运行长什么样"，改错实现就会红。
```

### `L842–L844` — const REAL_TURN_DURATIONS: &[(u8, &str, i64, usize)] = &[
- Scope: `mod lifecycle_tests`

```rust
/// 六档时长的**真值**：`EndOfTurnInfo.end_of_turn_tick − 记录 tick` 的**中位数**，按最近一次
/// `TimeModeInfo` 归档（`EndOfTurnInfo.time_mode` 是**陈旧默认字段**：137 个 Timer2m 回合里它
/// 写的是 `Timer1m`；893 个 TimerInf 回合才跟着写 `TimerInf`）。抖动 = 收包时钟（±20 tick）。
```

### `L852–L853` — const REAL_TIMEOUT_FIRES: usize = 15
- Scope: `mod lifecycle_tests`

```rust
/// 真语料里 `FunctionFire.tick >= end_of_turn_tick` 的**超时开火**次数（15 次，4 份回放）。
/// 单份最多 4 次（`1782673653`：28972/54968/63191/70558）。
```

### `L858–L861` — const REAL_ACTIVE_TICK: i64 = 30864
- Scope: `mod lifecycle_tests`

```rust
/// `1782642582` 第 1 批（tick 30774）的真实 tick 关系（sha256
/// `fbed66caf5dbc2610a28776176366da0a22816f67d47c3e218c722f408d598e9`）：
/// `FunctionActive.active_tick = 30864`（两发同起），`DeathEffect.start_tick = 30894`，
/// 两条 `ExplosionEffect.start_tick = 30911 / 30931`。
```

### `L865` — const REAL_FUNC_A: &str = "(7.2/4.5)x"
- Scope: `mod lifecycle_tests`

```rust
/// 同一批的真实函数文本（`153656` 的直线与 `153431` 的 sigmoid）与真实起止 x。
```

### `L873` — const REAL_TURN_COUNT_PER_BATCH: (usize, usize, usize) = (1070, 19, 1089)
- Scope: `mod lifecycle_tests`

```rust
/// 真语料 1089 个结算批里：**1070 批恰有 1 次 `TurnCountInfo`**，19 批 0 次（末批，游戏已结束）。
```

### `L875` — const REAL_FILES_FIRST_TURN_COUNT_ZERO: (usize, usize) = (381, 381)
- Scope: `mod lifecycle_tests`

```rust
/// 381 份带 `TurnCountInfo` 的回放，**首个值全是 0**（新局回合数从 0 起）。
```

### `L877` — const REAL_DEATH_EFFECTS: [(&str, usize); 3] =
- Scope: `mod lifecycle_tests`

```rust
/// 真语料死亡特效类型（皮肤决定）：`AshEffect` 363 / `DeathEffect` 463 / `SparkEffect` 54。
```

### `L880` — const REAL_DEATH_BEFORE_EXPLOSION: (usize, usize) = (299, 0)
- Scope: `mod lifecycle_tests`

```rust
/// 380 个含死亡的批里，**299/299** 的死亡特效全部早于同批爆炸特效；反向 **0** 例。
```

### `L882–L883` — const REAL_DEATH_MONOTONE: (usize, usize) = (196, 198)
- Scope: `mod lifecycle_tests`

```rust
/// 198 个含 ≥2 条死亡特效的批里，**196** 个按 start_tick 单调不减（例外 2 个见
/// `fixtures/test_expectation_truth2.tsv` 的 `L02` 段）。
```

### `L885` — const REAL_EXPLOSION_MINUS_ACTIVE: (usize, i64, i64) = (2120, 0, 161)
- Scope: `mod lifecycle_tests`

```rust
/// 真实 `active_tick → ExplosionEffect.start_tick` 的差：n=2120、min=0、median=161 tick。
```

### `L888–L889` — const REAL_TIMERINF_EOT_ZERO: (usize, usize) = (893, 0)
- Scope: `mod lifecycle_tests`

```rust
/// 真语料里 `EndOfTurnInfo` 走 `TimerInf` 时的 `end_of_turn_tick` —— **893 次全是 0**（哨兵），
/// 且 234 份含 TimerInf 回合的回放里**一次超时开火都没有**。
```

### `L896–L901` — fn kills_land_only_when_the_curve_reaches_the_point()
- Scope: `mod lifecycle_tests`

```rust
/// 命中**按点序号**落地：弹道还没走到那个点，就不许落地。
///
/// T59 真值（观测）：`1782642582` 第 1 批 `active_tick=30864`、`DeathEffect.start_tick=30894`
/// （**+30 tick**）、两条 `ExplosionEffect` 在 **+47 / +67 tick** ⇒ 真机里"打死人"发生在
/// **弹道还在飞**的时候，而不是到达那一刻。下面的 3000/900 两个点序号就是
/// `30 tick × 30 点/tick`（揭示速率 30 的出处：`.rodata 0x19ef90`，`0x4b67ba mulsd`）。
```

### `L909` — `mod lifecycle_tests > fn kills_land_only_when_the_curve_reaches_the_point()`

```rust
// 走到第 9 点：一条都不落（旧的 10 号点还没到）
```

### `L913` — `mod lifecycle_tests > fn kills_land_only_when_the_curve_reaches_the_point()`

```rust
// 走到第 10 点：正好落 7 号士兵（边界是 `<=`，不是 `<`）
```

### `L920` — `mod lifecycle_tests > fn kills_land_only_when_the_curve_reaches_the_point()`

```rust
// 走到第 49 点：还差一点
```

### `L922` — `mod lifecycle_tests > fn kills_land_only_when_the_curve_reaches_the_point()`

```rust
// 走到第 50 点：落 3 号
```

### `L927–L928` — `mod lifecycle_tests > fn kills_land_only_when_the_curve_reaches_the_point()`

```rust
// ---- T59 真值：真批的 tick 关系换算成点序号 ----
// 真机 `active_tick + 30` 才出现 DeathEffect ⇒ 若揭示速率是 30 点/tick，那个点是第 900 点。
```

### `L938` — inline: `let point_from_real_ticks = (real_death_delta as usize) * 30;`

```rust
// 30 点/tick
```

### `L945–L948` — fn kills_are_sorted_by_point_before_landing()
- Scope: `mod lifecycle_tests`

```rust
/// 命中表**先排序再落地**：给进来是乱的，落地顺序必须按点序号升序。
///
/// T59 真值（观测）：真语料 198 个含 ≥2 条死亡特效的批里 **196** 个的 `start_tick` 单调不减
/// （2 个例外见 truth2 表 `L02`）⇒ 真机确实是"按到达先后"落地，不是随机序。
```

### `L962` — `mod lifecycle_tests > fn kills_are_sorted_by_point_before_landing()`

```rust
// T59 真值：真批里死亡特效的 start_tick 也是单调不减（196/198 批）
```

### `L966–L971` — fn arrival_needs_the_whole_curve()
- Scope: `mod lifecycle_tests`

```rust
/// "飞完了" = 点数 < 2 或揭示点数 >= 总点数（旧 `.gd` 的 `_curve_finished`）。
///
/// T59 真值（观测）：真批 `1782642582` 第 1 批的两发，`ExplosionEffect.start_tick − active_tick`
/// = **47 / 67 tick**；用**真采样器**（`graphwar_shot_calculator::shot_points`，331 条真值夹具）
/// 对同一批的真实函数文本点出的点数 N 换算成揭示 tick `ceil(N/30)` 必须 **≤ 真实到达 tick**
/// （到达不可能早于"整条曲线露完"）。改坏揭示速率（例如 30 → 1）这条立刻红。
```

### `L982` — `mod lifecycle_tests > fn arrival_needs_the_whole_curve()`

```rust
// 幂等：再推一次不再吐事件
```

### `L986–L988` — `mod lifecycle_tests > fn arrival_needs_the_whole_curve()`

```rust
// ---- T59 真值：真批的点数 → 揭示 tick ≤ 真实到达 tick ----
// 只对**直线**那一发做点数换算：真批的 `end_x` 是碰撞点，而 sigmoid 那一发在到达碰撞点前
// 就已冲出画布（我方采样器停在画布边界）⇒ 它的点数推不出碰撞时刻（如实说明，不硬凑）。
```

### `L990` — inline: `let _ = (REAL_FUNC_B, REAL_START_B, REAL_END_B);`

```rust
// sigmoid 那发的原文仍登记在真值表里
```

### `L995–L996` — `mod lifecycle_tests > fn arrival_needs_the_whole_curve()`

```rust
// 真批的 `end_x` 是**被障碍挡住**那一刻的 x（不是整条曲线的末端），所以点数要按
// "采样点走到 end_x 为止"来数：找采样序列里最接近 end_x 的那个点的下标。
```

### `L1004–L1006` — `mod lifecycle_tests > fn arrival_needs_the_whole_curve()`

```rust
// ±1 tick 的不确定性：真机的 `end_x` 是**碰撞点**，而采样点落在碰撞点之前的最后一步上，
// 所以"N 的准确值"与"碰撞那一刻露了几个点"可能差一整步 ⇒ 只比 **区间**：
// [ceil((N−30)/30), ceil((N+30)/30)]。
```

### `L1014` — `mod lifecycle_tests > fn arrival_needs_the_whole_curve()`

```rust
// 到达那一刻：总点数 N 的曲线，revealed = N-1 还没到、revealed = N 才到
```

### `L1022–L1026` — fn tiny_curve_arrives_immediately()
- Scope: `mod lifecycle_tests`

```rust
/// 一条线都没有（0/1 点）⇒ 直接算飞完（与旧 `.gd` 的 `_curve_total < 2` 同一条）。
///
/// T59：**换不了**（如实登记）。403 份语料里 `FunctionPoints.end_x` 与 `start_x` 相等的样本
/// **0 例**（最短的弹道也点出 >1 个点），所以"0/1 点弹道"在真机里没有对应物；这一条保留为
/// **契约断言**（`_curve_total < 2` 的等价物），不当成复原证据。
```

### `L1035–L1038` — fn arrival_lands_the_remaining_kills_first()
- Scope: `mod lifecycle_tests`

```rust
/// 到达时把**剩余的**命中一次性落完（`_on_shot_arrived` 的 `_apply_kills_up_to(1<<30)`）。
///
/// T59 真值（观测）：真语料 380 个含死亡的批里 **299/299** 的死亡特效都早于同批**所有**
/// 爆炸特效（反向 0 例）⇒ "到达时补落剩余命中"与真机顺序一致（`fixtures/test_expectation_truth2.tsv` L05 段）。
```

### `L1044` — `mod lifecycle_tests > fn arrival_lands_the_remaining_kills_first()`

```rust
// 第 1 点先落，然后越界的 9 号也落，最后才是到达
```

### `L1050` — `mod lifecycle_tests > fn arrival_lands_the_remaining_kills_first()`

```rust
// ---- T59 真值：真批里死亡全部早于爆炸 ----
```

### `L1058` — `mod lifecycle_tests > fn arrival_lands_the_remaining_kills_first()`

```rust
// 越界的命中（点序号 ≥ 总点数）在到达那一步全部落完，且**先于** Arrived 事件。
```

### `L1067–L1072` — fn the_same_victim_lands_once_per_shot()
- Scope: `mod lifecycle_tests`

```rust
/// 同一发里同一个受害者只落一次（原版 `if alive` 守卫的等价物）。
///
/// T59 真值（观测）：真语料 380 个含死亡的批里 **378** 个批内死亡坐标互不相同；例外 2 个
/// （`1782677734` / `1783011370`）同一批出现**坐标完全相同**的两条死亡特效 —— 既可能是两个士兵
/// 叠在同一位置，也可能是协议重播，**我方闩按序号去重、不按坐标**，两种情况都只落一次。
/// 另有 **339 个实体**有多条 `LifeInfo(alive=false)`（跨批广播）⇒ "一局只死一次"在原始流里不成立。
```

### `L1087` — `mod lifecycle_tests > fn the_same_victim_lands_once_per_shot()`

```rust
// 下一发重新算：闩是**每发**清的
```

### `L1091` — `mod lifecycle_tests > fn the_same_victim_lands_once_per_shot()`

```rust
// T59 真值：真批里同一坐标的重复死亡（2/380 批）不许落两次
```

### `L1105–L1109` — fn targets_count_separately_from_soldiers()
- Scope: `mod lifecycle_tests`

```rust
/// 靶子走另一条计数（`targets_landed`），与士兵互不干扰。
///
/// T59 真值（观测）：真语料的死亡特效类型是**皮肤决定**的三种
/// （`AshEffect` 363 / `DeathEffect` 463 / `SparkEffect` 54）——`SparkEffect` 正是靶子（皮肤
/// `target`，见 `1782640359` 的真实批）用的那一种，所以"靶子 vs 士兵"在真机里确实是两条路径。
```

### `L1131` — `mod lifecycle_tests > fn targets_count_separately_from_soldiers()`

```rust
// T59 真值：三种死亡特效类型在真语料里的真实条数（皮肤分流）
```

### `L1139–L1142` — fn settle_happens_once_per_shot()
- Scope: `mod lifecycle_tests`

```rust
/// 结算**每发只收一次**（压平模式先收，到达时不再收）。
///
/// T59 真值（观测）：真语料 1089 个结算批里 **1070 批恰有 1 次 `TurnCountInfo`**、
/// **19 批 0 次**（末批：游戏结束前没有下一个回合）⇒ "每个结算批只算一个回合"与真机一致。
```

### `L1154` — `mod lifecycle_tests > fn settle_happens_once_per_shot()`

```rust
// 压平模式：begin(already_settled = true) ⇒ 结算已被消费过
```

### `L1159` — `mod lifecycle_tests > fn settle_happens_once_per_shot()`

```rust
// 下一发照常 +1
```

### `L1163` — `mod lifecycle_tests > fn settle_happens_once_per_shot()`

```rust
// T59 真值：真语料每批恰一个回合计数（末批除外）
```

### `L1168–L1170` — fn reset_clears_everything_including_turns()
- Scope: `mod lifecycle_tests`

```rust
/// `reset()` 连回合数一起归零（换局）。
///
/// T59 真值（观测）：真语料 381 份带 `TurnCountInfo` 的回放，**首个值全是 0** ⇒ "新局回合数从 0 起"。
```

### `L1192` — `mod lifecycle_tests > fn reset_clears_everything_including_turns()`

```rust
// T59 真值：381/381 份回放的首个 turn_count 都是 0
```

### `L1196–L1199` — fn advancing_while_idle_does_nothing()
- Scope: `mod lifecycle_tests`

```rust
/// 不在飞时推进是空操作（视图层每帧都调，不许有副作用）。
///
/// T59：真语料侧只能间接支撑（1089 个结算批的窗口以外没有 `TurnCountInfo`/爆炸特效），
/// 这一条仍是**契约断言**（幂等），不含语义 —— 见 truth2 表的 `L10` 段。
```

### `L1208` — `mod lifecycle_tests`

```rust
// ---- 7. 回合时钟 ----------------------------------------------------
```

### `L1210–L1215` — fn turn_clock_durations_match_the_six_modes()
- Scope: `mod lifecycle_tests`

```rust
/// 六档时长：**T59 换成冻结语料的实测中位数**（观测档），不再比 `TimeMode::seconds()` 自己。
///
/// 真值 = `EndOfTurnInfo.end_of_turn_tick − 记录 tick` 的中位数（按最近一次 `TimeModeInfo` 归档）：
/// Timer30s **1803**(n=6)、Timer1m **3600**(n=108)、Timer2m **7204**(n=137)、Timer3m **10801**(n=9)；
/// 抖动全是收包时钟（±20 tick，60 tick/s ⇒ 0.33 s）。TimerInf 的真值是**哨兵 0**（893 次无一例外）。
/// `Timer5m` 语料里只有 22 次 `TimeModeInfo`、**没有 EndOfTurnInfo 样本** ⇒ 那一档仍按 `docs/14` §3.3.2。
```

### `L1226` — `mod lifecycle_tests > fn turn_clock_durations_match_the_six_modes()`

```rust
// TimerInf：真语料 893 次 end_of_turn_tick == 0（哨兵）⇒ 没有截止 tick
```

### `L1229` — `mod lifecycle_tests > fn turn_clock_durations_match_the_six_modes()`

```rust
// Timer5m：语料无样本 ⇒ 退回 docs/14 §3.3.2 的 18000（证据档：文档转录，不是本轮观测）
```

### `L1233–L1237` — fn auto_fire_needs_all_three_conjuncts()
- Scope: `mod lifecycle_tests`

```rust
/// 到点才自动开火；三个合取项（状态 / 时钟 / 有人在等）缺一不可（`0x470989`）。
///
/// T59 真值（观测）：真语料里 **15 次** `FunctionFire.tick ≥ end_of_turn_tick`（4 份回放，
/// 单份最多 4 次）—— 这些开火发生在截止时刻（delta 0/+1/+5/+21 tick），玩家不可能这么准，
/// 即真机的**服务端超时开火**。所以"到点自动开火"不是我们编的流程。
```

### `L1240` — inline: `let mut c = TurnClock::new(1);`

```rust
// Timer1m = 3600 tick
```

### `L1242` — `mod lifecycle_tests > fn auto_fire_needs_all_three_conjuncts()`

```rust
// 没到点
```

### `L1246` — `mod lifecycle_tests > fn auto_fire_needs_all_three_conjuncts()`

```rust
// 到点：到 60.0 s ⇒ 3600 tick
```

### `L1250` — `mod lifecycle_tests > fn auto_fire_needs_all_three_conjuncts()`

```rust
// 闩：同一回合只给一次
```

### `L1254` — `mod lifecycle_tests > fn auto_fire_needs_all_three_conjuncts()`

```rust
// T59 真值：真语料 15 次超时开火（单份最多 4 次，文件 1782673653）
```

### `L1260–L1263` — fn auto_fire_is_suppressed_while_in_flight_or_stopped()
- Scope: `mod lifecycle_tests`

```rust
/// 弹道在飞（≈ `ExecutingResults`）或局已结束（≈ `EndingGame`）⇒ 都不超时。
///
/// T59 真值（观测）：真语料的 15 次超时开火**全部落在截止时刻 ±21 tick 内**（不在飞行途中），
/// 与"飞行/结束时不判超时"一致（`fixtures/test_expectation_truth2.tsv` 的 `L12` 段逐条列了 tick）。
```

### `L1266` — inline: `let mut c = TurnClock::new(0);`

```rust
// Timer30s = 1800 tick
```

### `L1273` — `mod lifecycle_tests > fn auto_fire_is_suppressed_while_in_flight_or_stopped()`

```rust
// T59 真值：真机超时开火只发生在一个回合的边界（±21 tick 内），不在 ExecutingResults 中
```

### `L1277–L1280` — fn timer_inf_never_times_out()
- Scope: `mod lifecycle_tests`

```rust
/// `TimerInf` 永远不超时（战役关就是这一档：`TimeModeInfo` 21/21 = `TimerInf`）。
///
/// T59 真值（观测）：真语料 **893** 次 `TimerInf` 的 `EndOfTurnInfo.end_of_turn_tick` 全是 **0**
/// （哨兵），且 234 份含 TimerInf 回合的回放里**一次超时开火都没有**（`L14` 段）。
```

### `L1288` — `mod lifecycle_tests > fn timer_inf_never_times_out()`

```rust
// T59 真值：893 次哨兵 0、0 次超时
```

### `L1292–L1295` — fn seconds_left_counts_down()
- Scope: `mod lifecycle_tests`

```rust
/// 倒计时是"总时长 − 已过"，且向下夹到 0（`format_clock` 那边向下取整）。
///
/// T59 真值（观测）：真语料里 `end_of_turn_tick` 是**绝对 tick**（与记录 tick 同基数：
/// 60 s 档差的中位数 = 3600），回合内所有事件的 tick 都小于它 ⇒ 倒计时确实是"截止 − 现在"。
```

### `L1298` — inline: `let mut c = TurnClock::new(2);`

```rust
// Timer2m
```

### `L1305` — `mod lifecycle_tests > fn seconds_left_counts_down()`

```rust
// T59 真值：60 s 档的中位数 = 3600 tick ⇒ 截止 tick 是绝对值
```

### `L1309–L1312` — fn restart_clears_the_latch()
- Scope: `mod lifecycle_tests`

```rust
/// 回合开始时闩要清掉（新回合可以再超时一次）。
///
/// T59 真值（观测）：`1782673653` 一份回放里出现 **4 次**超时开火（28972 / 54968 / 63191 / 70558）
/// ⇒ 真机每回合都能再超时一次（闩是每回合清的），不是我方假设。
```

### `L1325` — `mod lifecycle_tests > fn restart_clears_the_latch()`

```rust
// T59 真值：同一份回放里 4 次超时 ⇒ 闩每回合清；这里跑到 4 次
```

### `L1335–L1338` — fn clock_keeps_fractional_ticks()
- Scope: `mod lifecycle_tests`

```rust
/// 60 Hz 的帧余量不许丢：60 × (1/60) 秒 = 恰 60 tick。
///
/// T59 真值（观测/派生）：真语料 60 s 档 = **3600 tick**（n=108 的中位数）⇒ 1 s = 60 tick，
/// 与 `docs/06-verification.md` (6-44) 实测的 59.94–60.01 tick/s 独立一致。
```

### `L1347` — `mod lifecycle_tests > fn clock_keeps_fractional_ticks()`

```rust
// T59 真值：60 s 档 = 3600 tick ⇒ 60 tick/s
```

### `L1352` — `mod lifecycle_tests`

```rust
// ---- 8. AI 闸门 ----------------------------------------------------
```

### `L1354–L1359` — fn bot_gate_counts_down_then_fires_once()
- Scope: `mod lifecycle_tests`

```rust
/// 思考倒计时：起表 → 到点才放行，且放行一次就把表停掉。
///
/// T59：**换不了**（如实登记）。真语料能测到的只是"bot 的 `FunctionFire.tick − 回合开始 tick`"
/// （n=397：min 4 / p10 18 / median 285 tick），它混合了网络延迟、服务端排队与超时自动开火，
/// **观测不到 bot 内部的倒计时**。所以 0.6 s 这个常数仍是我方自造（来源：旧 `.gd`），
/// 且与真语料的中位数（≈4.75 s）**不一致** —— 这是"我方模型 vs 真机口径"的已知差，登记在此。
```

### `L1373–L1375` — fn bot_gate_freezes_when_it_cannot_fire()
- Scope: `mod lifecycle_tests`

```rust
/// `can_fire == false`（弹道在飞 / 停了）时表**不动**。
///
/// T59：**换不了**（如实登记，同上一节：会话流里没有 bot 内部倒计时的观测点）。
```

### `L1387–L1393` — fn bot_aim_expression_is_the_same_line()
- Scope: `mod lifecycle_tests`

```rust
/// 直线瞄准：`m = (y敌 − y我)/(x敌 − x我)`，6 位小数，形状与旧 `.gd` 逐字符一致。
///
/// T59：**换不了**（如实登记）。真语料的 bot `FunctionInfo.function` 里**没有一条**是
/// `{:.6}*x` 这种形状（394 条 bot 函数：`(0.43*x)`、`(x/-7.96)`、`sin(x)`、`-11.54`、
/// 以及进化出来的 sigmoid 组合），所以"直线瞄准"是**旧 `.gd` 的 UI 兜底**，不是原版 bot 的发函数
/// 路径 —— 这一条不能当复原证据。真 bot 的函数形状统计在 `fixtures/test_expectation_truth2.tsv` 的
/// `L20` 段（`bot_function_shapes`）。
```

### `L1396` — `mod lifecycle_tests > fn bot_aim_expression_is_the_same_line()`

```rust
// 射手 (−18,−5.1)，敌人 (18,−5.1) ⇒ m = 0
```

### `L1398` — `mod lifecycle_tests > fn bot_aim_expression_is_the_same_line()`

```rust
// 射手 (0,0)，敌人 (2,4) ⇒ m = 2
```

### `L1400` — `mod lifecycle_tests > fn bot_aim_expression_is_the_same_line()`

```rust
// 没有敌人 ⇒ "0"（不是 "0.000000*x"：旧 `.gd` 的兜底分支）
```

### `L1402` — `mod lifecycle_tests > fn bot_aim_expression_is_the_same_line()`

```rust
// 死人不算
```

### `L1404` — `mod lifecycle_tests > fn bot_aim_expression_is_the_same_line()`

```rust
// 竖直对齐 ⇒ 旧 `.gd` 的 `absf(dx) < 1e-6` 兜底
```

### `L1409–L1428`

```rust
// ---------------------------------------------------------------------------
// 10. F3 落码（T62）：`enable_replay_buttons` / `disable_replay_buttons`
// ---------------------------------------------------------------------------
//
// `fixtures/function_coverage.tsv` 里本模块 10 行有 **6 条 F3**（全是 `register-only`：
// "地址有登记（注释里写了）但没有贴到任何函数体"）。本节把其中**两条能逐指令读完的**落成
// 独立 `fn`，其余 4 条（`0x3db3e0` / `0x3dc470` / `0x3dc630` / `0x522070`）没落，
// 缺什么写在 `docs/06-verification.md` (6-111) 的遗留清单里。
//
// 这一对孪生函数（`0x3d9b50` / `0x3d9e40`）的形状**已经在本文件 §2 建立**：
// 5 个节点名、取节点的调用链、`(0,0,0,1,1)` 与 `(1,1,1,0,0)` 两组布尔值、逐条指令地址
// 全在 [`UiMode`] 的文档里。§2 缺的只是**函数体**，本节补上：
//
// ```text
// 3d9b50 / 3d9e40  两个函数逐条同形，各 5 个块；每块 4 跳：
//   4068f0  clone 自身节点（`lea rsi,"clone",5`）
//   3ab190  按 (节点名池, 名长) 取子节点 → Result（3d9bae 判 1 / 3d9c30 判 0）
//   4066c0  上抛（`lea rsi,"upcast_ref",0xa`）
//   8ab200  call *0x9ba978（收一个 bool）
// ```
```

### `L1430–L1437` — trait WidgetSink

```rust
/// `0x3d9b50` / `0x3d9e40` 需要的三跳。原版没有这个 trait（**我方接缝**）。
///
/// 判据（全部**观测**，地址在 [`UiMode`] 的文档表里）：
/// * `0x4068f0` 收 `("clone", 5)`；
/// * `0x3ab190` / `0x3ab290` 收 `(节点名池地址, 名字长度)`，返回带判别值的 `Result`
///   （判别值 1 与 0 各有一条 `unwrap` panic 臂：`0x3d9dfc` / `0x3d9e09`）；
/// * `0x4066c0` 收 `("upcast_ref", 10)`；
/// * `call *0x9ba978` 收 `esi` = 布尔。
```

### `L1439` — type Node: Copy
- Scope: `trait WidgetSink`

```rust
/// 节点句柄（原版是 `Gd<…>`；本层只要可复制）。
```

### `L1442` — fn get_node(&mut self, name: &str) -> Option<Self::Node>
- Scope: `trait WidgetSink`

```rust
/// `0x3ab190`：按节点名取子节点。`None` ⇒ 原版在那个 `unwrap` 臂上 panic。
```

### `L1445` — fn upcast_ref(&mut self, node: Self::Node) -> Self::Node
- Scope: `trait WidgetSink`

```rust
/// `0x4066c0`：`upcast_ref`（字面量 10 字节，`0x3d9bc3`）。
```

### `L1448–L1451` — fn set_flag(&mut self, node: Self::Node, value: bool)
- Scope: `trait WidgetSink`

```rust
/// `call *0x9ba978`（`0x3d9be4` 等 5 处）：那个收 `bool` 的引擎方法。
///
/// ⚠️ **推断**：成员名（`set_visible` / `set_disabled` …）**没有**从二进制确认
/// —— 见本文 §2 的说明。本层只保证"作用于刚取到的节点 + 收一个 bool"。
```

### `L1455–L1458` — fn apply_widget_flags<S>(sink: &mut S, mode: UiMode) -> usize

```rust
/// `enable_replay_buttons` / `disable_replay_buttons` 共用的 5 步。
///
/// 顺序与二进制里的调用顺序一致（[`UiMode::widgets`] 的数组顺序就是它）。
/// 返回实际置了几次（**我方观测值**；原版没有返回值）。
```

### `L1465` — `fn apply_widget_flags<S>(sink: &mut S, mode: UiMode) -> usize`

```rust
// 0x3ab190 一族：取节点；缺失 ⇒ 原版 unwrap panic
```

### `L1467` — `fn apply_widget_flags<S>(sink: &mut S, mode: UiMode) -> usize`

```rust
// 0x4066c0：upcast_ref
```

### `L1469` — `fn apply_widget_flags<S>(sink: &mut S, mode: UiMode) -> usize`

```rust
// call *0x9ba978
```

### `L1476` — const MSG_NO_NODE: &str = "called `Option::unwrap()` on a `None` value"

```rust
/// 取节点失败时原版走的那条 `unwrap` 臂（`0x3d9dfc` / `0x3d9e09`）的 std 文案。
```

### `L1479–L1480` — const STRUCT_SIZE: usize = 0x90

```rust
/// 原版 `GraphwarPlayScreenControl` 结构体布局常量（大小 `0x90` = 144 B，RcBox `0xa8` = 168 B）。
/// 档位：**观测**（arm64 `new`/`process`/`update_*_button_texture` 与 `weak_caller` 144 B 互相印证）。
```

### `L1482` — const RCBOX_SIZE: usize = 0xa8

```rust
/// `RcBox<RefCell<GraphwarPlayScreenControl>>` 总尺寸（`0x18 + 0x90 = 0xa8`）。档位：**观测**。
```

### `L1484` — const REFRESH_TICK_OFFSET: usize = 0x00

```rust
/// 字段偏移：`Option<u32>` 刷新 tick（在 `process` 中读取，写入点 `未知`）。档位：**观测**。
```

### `L1486` — const VIEW_FUNCTIONS_OFFSET: usize = 0x88

```rust
/// 字段偏移：`view_functions: bool`（二态开关，初值 `false`）。档位：**观测**。
```

### `L1488` — const SHOW_NAMES_OFFSET: usize = 0x89

```rust
/// 字段偏移：`show_names: bool`（初值 `true`）。档位：**观测**。
```

### `L1490` — const VIEW_FUNCTIONS_TOGGLE_DIRTY_OFFSET: usize = 0x8a

```rust
/// 字段偏移：`view_functions_toggle_dirty: bool`（初值 `false`）。档位：**观测**。
```

### `L1492` — const FUNCTION_EVENT_DIRTY_OFFSET: usize = 0x8b

```rust
/// 字段偏移：`function_event_dirty: bool`（初值 `false`）。档位：**观测**。
```

### `L1494` — const LAST_GAME_STATE_OFFSET: usize = 0x8c

```rust
/// 字段偏移：`last_game_state: u8`（初值 `7`）。档位：**观测**。
```

### `L1496` — const INITIAL_LAST_GAME_STATE: u8 = 7

```rust
/// `last_game_state` 构造初值：`7`（非 `0..=5` 有效态，保证首帧 `process` 必刷）。档位：**观测**。
```

### `L1498` — const VIEW_FUNCTIONS_LABEL_Z_INDEX: i32 = 10

```rust
/// `new` 中对 `ViewFunctionsLabel` 设置的 `z_index`。档位：**观测**。
```

### `L1500` — const PAUSED_TICK_SENTINEL: u32 = 1_000_000_000

```rust
/// `GraphwarTickHandler+0x28` 的暂停哨兵值（`1_000_000_000` ns = 1s）。档位：**观测**。
```

### `L1502` — const TIMER_BLANK_TEXT: &str = "     "

```rust
/// 无截止 tick 且无回合上限时 `TimerLabel` 的 5 个空格占位串。档位：**逐位**。
```

### `L1504` — const WAITING_FOR_FUNCTIONS_STATE: u8 = 2

```rust
/// `GameState::WaitingForFunctions` 判别值。档位：**观测**。
```

### `L1506` — const DIFF_EQ_FUNCTION_MODE: u8 = 1

```rust
/// `FunctionMode::DiffEqFunction` 判别值。档位：**观测**。
```

### `L1508–L1509` — const DEFAULT_ENTRY_COLOR: [f32; 4] = [50.0 / 255.0, 50.0 / 255.0, 50.0 / 255.0, 1.0]

```rust
/// 玩家在 `ColorManager` 中缺色时 `process` 使用的默认 RGB `(50, 50, 50)` 归一化色。
/// 档位：**观测**（`fmov 50.0` 再除以 `255.0`）。
```

### `L1512–L1524` — struct GraphwarPlayScreenControl

```rust
/// 原版对局界面控制器 `GraphwarPlayScreenControl`（144 B 状态机核心）。
///
/// 字段布局对应原版 `0x90` 字节结构体中的全部纯状态位（Godot 节点句柄与 `TextureLoader`
/// 借用由宿主 trait 或 `#[cfg(feature = "gdext-bindings")] pub mod godot_host` 注入，
/// 保证纯 Rust 单元测试与实时 Godot 挂载共用同一套逻辑、零重复实现）。
///
/// * `+0x00` `refresh_tick: Option<u32>` — 在 `process` B 段被读取（`now_tick >= t` 触发重绘），
///   写入点在当前静态分析中为**未知**；
/// * `+0x88` `view_functions: bool` — 二态开关（`false` = 隐藏函数历史，`true` = 显示）；
/// * `+0x89` `show_names: bool` — 是否显示实体名字（构造初值 `true`）；
/// * `+0x8a` `view_functions_toggle_dirty: bool` — `toggle_view_functions` 置脏；
/// * `+0x8b` `function_event_dirty: bool` — `function_info_event`/`function_fire_event` 回调置脏；
/// * `+0x8c` `last_game_state: u8` — 上次刷新时的游戏状态（构造初值 `7`）。
```

### `L1527` — `struct GraphwarPlayScreenControl`

```rust
/// 0x52236a 写入的弱自引用。对局页销毁后，后端中的两个闭包只保留失效的弱引用。
```

### `L1529` — `struct GraphwarPlayScreenControl`

```rust
/// `+0x00` 定时刷新 tick（`process` 读取，`now_tick >= t` 触发重绘；写点`未知`）。
```

### `L1531` — `struct GraphwarPlayScreenControl`

```rust
/// `+0x88` 是否展示函数历史/当前函数（二态 `bool`，初值 `false`）。
```

### `L1533` — `struct GraphwarPlayScreenControl`

```rust
/// `+0x89` 是否展示士兵名字标签（初值 `true`）。
```

### `L1535` — `struct GraphwarPlayScreenControl`

```rust
/// `+0x8a` 切换 `view_functions` 后的脏标记（初值 `false`）。
```

### `L1537` — `struct GraphwarPlayScreenControl`

```rust
/// `+0x8b` 收到 `function_info_event` / `function_fire_event` 后的脏标记（初值 `false`）。
```

### `L1539` — `struct GraphwarPlayScreenControl`

```rust
/// `+0x8c` 上一次 `ViewFunctionsLabel` 刷新时的状态字节（初值 `7`）。
```

### `L1544` — fn default() -> Self
- Scope: `impl Default for GraphwarPlayScreenControl`

```rust
/// 独立绘制探针使用的状态。挂载时由 `new` 建立弱自引用和两条订阅。
```

### `L1559–L1560` — fn new(
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// Linux 0x3dc7f0 → 0x522070。先更新两个按钮，再经 0x514b40 向后端登记。
/// 0x953a68 与 0x953aa8 的 FnMut 槽都指向 0x3dcb90 → 0x3d22a0。
```

### `L1576` — `impl GraphwarPlayScreenControl > fn new(`

```rust
// 0x953a68 / 0x953aa8 为两张独立表，两个入口槽均被折叠到相同地址。
```

### `L1588–L1589` — fn on_function_event(&mut self)
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// 收到 `function_info_event` 或 `function_fire_event` 时的事件回调体（`+0x8b = 1`）。
/// 档位：**观测**。
```

### `L1594–L1597` — fn toggle_names<S>(&mut self, sink: &mut S) -> bool
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `GraphwarPlayScreenControl::toggle_names`（Win COFF 实证；Linux/arm64 内联）。
///
/// 翻转 `self.show_names`（`+0x89 ^= 1`），并按新值刷新 `ShowNames` 按钮图标。
/// 档位：**观测**。
```

### `L1607–L1611` — fn toggle_view_functions<S>(&mut self, sink: &mut S) -> bool
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `GraphwarPlayScreenControl::toggle_view_functions`（Win COFF 实证；Linux/arm64 内联）。
///
/// 原版是**二态 `bool` 开关**（`+0x88 ^= 1`），不是仿制客户端里的三态枚举：
/// 翻转 `self.view_functions`，刷新 `ViewFunctionButton` 图标，并置
/// `self.view_functions_toggle_dirty = true`（`+0x8a = 1`）。档位：**观测**。
```

### `L1622–L1631` — fn enable_replay_buttons<S>(sink: &mut S) -> usize
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `0x3d9b50` —— `GraphwarPlayScreenControl::enable_replay_buttons`
/// （真名 `v2唯一锚`；FDE `0x3d9b50..0x3d9e40`，0x2f0）。
///
/// 把 5 个节点置成 `(0,0,0,1,1)`：三个对局控件（`LeftButtonGrid` / `RightButtonGrid` /
/// `FireContainer`）关掉、两个回放控件（`LeftReplaysButtonsGrid` /
/// `RightReplaysButtonsGrid`）打开 ⇒ **进回放视图**。
///
/// 逐条指令：`0x3d9be2`/`0x3d9c64`/`0x3d9ce6` 是 `xor %esi,%esi`（false），
/// `0x3d9d65`/`0x3d9de3` 是 `mov $0x1,%esi`（true），arm64 `.symtab` 实证目标为
/// `CanvasItem::set_visible`。档位：**观测**。
```

### `L1636` — `impl GraphwarPlayScreenControl > fn enable_replay_buttons<S>(sink: &mut S) -> usize`

```rust
// 0x3d9b50 本函数起点；FDE 0x3d9b50..0x3d9e40
```

### `L1640–L1645` — fn disable_replay_buttons<S>(sink: &mut S) -> usize
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `0x3d9e40` —— `GraphwarPlayScreenControl::disable_replay_buttons`（真名 `v2唯一锚`；
/// 体长 0x2f0）。
///
/// 与 [`Self::enable_replay_buttons`] **逐条同形**、布尔值**恰好互补**：`(1,1,1,0,0)`
/// （`0x3d9ecf`/`0x3d9f51`/`0x3d9fd3` 是 `mov $0x1,%esi`；`0x3da008`/`0x3da0d3` 是 `xor`）
/// ⇒ **回对局视图**。档位：**观测**。
```

### `L1650` — `impl GraphwarPlayScreenControl > fn disable_replay_buttons<S>(sink: &mut S) -> usize`

```rust
// 0x3d9e40 本函数起点；体长 0x2f0
```

### `L1655–L1657`

```rust
// ---------------------------------------------------------------------------
// 11. 单测（期望值来自 §2 表里的**指令地址**与 §10 的调用顺序，不来自实现本身）
// ---------------------------------------------------------------------------
```

### `L1659–L1723`

```rust
// ---------------------------------------------------------------------------
// 5. 胜利横幅的玩家头像位 + 两个按钮图标（T95 落码）
// ---------------------------------------------------------------------------
//
// 这三条在 `fixtures/function_coverage.tsv` 里都是 `F3 register-only`（地址只登记、没有函数体）。
// 本轮逐条读通并落码；名字全部来自 `fixtures/name_to_addr_v2.tsv` 的 v2 三向唯一锚（硬）。
//
// | 函数 | x86 vaddr / FDE | arm64 vaddr / size |
// |---|---|---|
// | `add_player_victory_icon` | **`0x3db3e0`** / `0x108e`（4240 B） | `0x3e0b64` / `0xbb4` |
// | `update_names_button_texture` | **`0x3dc470`** / `0x1c0` | `0x3e1718` / `0x1b8` |
// | `update_view_function_button_texture` | **`0x3dc630`** / `0x1c0` | `0x3e18d0` / `0x1b8` |
//
// ## `add_player_victory_icon`（`0x3db3e0`）：把一个玩家头像刷进胜利横幅的**一格**
//
// T62（`docs/06`）把这条记成"三层嵌套循环没读通、缺 `0x447d10`/`0x447e20`/`0x3acb00` 三跳身份"。
// 本轮在 **arm64 未 strip 的 `.symtab`** 上重读，三跳的身份全部落地，而且**没有嵌套循环** ——
// 它是**三段同形的顺序块**（皮肤 / 脸 / 帽子），每块 = 一次 hash 查找 + 一次取贴图 + 一次 `set_texture`：
//
// ```text
// 0x3e0ba8  取 22 字节字面量 "VictoryPlayerContainer"（arm64 0x19bf62 / x86 0x1bf952）
// 0x3e0bdc  <u32>::_fmt（w2 = 0xa ⇒ 十进制）把第 2 个实参拼上去
//           ⇒ 节点名 = "VictoryPlayerContainer{index}"
// 0x3e0ce4  GraphwarNodes::get_node_by_name_rec(…, &容器名)     ; 0x3a51a8
// 0x3e0d50  get_node_by_name_rec(…, "SkinIcon")   ; 0x179470
// 0x3e0dcc  get_node_by_name_rec(…, "FaceIcon")   ; 0x1791f0
// 0x3e0e48  get_node_by_name_rec(…, "HatIcon")    ; 0x19bf78
// 0x3e0e7c  GraphwarModuleContainer::get_module::<GraphwarTextureLoader>  ; 0x49fb84
// 0x3e0ec0  RawGd::check_rtti("upcast_ref",10)     ; 0x19bdff
// 0x3e0ecc  CanvasItem::set_visible(容器, true)    ; 0x7e68e0
// —— 皮肤块 ——
// 0x3e0ed0  ldr x8,[loader+0x48]  ; 皮肤缓存表非空？
// 0x3e0ee8  hash_one(&loader+0x50, &graphics_id)
//           hashbrown 查找（键 u32 = **第 1 个实参**）     ; 表项键在 entry-0x20
// 0x3e0f9c  GraphwarTextureLoader::get_skin_texture(…)     ; 0x40c1cc
// 0x3e0fbc  check_rtti(&贴图,"upcast_ref") + check_rtti(…,"to_godot",8)  ; 0x1799a0
// 0x3e101c  Object::call(SkinIcon, "set_texture", 11, [贴图.to_variant()])  ; 0x19bec0
// —— 脸块 / 帽子块同形：表在 +0x78/+0x80、get_face_texture(0x40c0a4)；
//    表在 +0xa8/+0xb0、get_hat_texture(0x40bf7c) ——
// 失败臂的串：`"Upcast failed. This is a bug; please report it."`（0x19be91）
// ```
//
// ⇒ **语义**：`add_player_victory_icon(graphics_id, index)` = 取 `VictoryPlayerContainer{index}`
// 这一格，把 `graphics_id` 对应的**皮肤 / 脸 / 帽子**三张贴图刷到它的三个子节点上，并把这一格
// 设为可见。**没有循环**（三段是展开的，不是三层嵌套）。
//
// ## 两个 `update_*_button_texture`（各 `0x1c0`）
//
// 两者**同形**，只差三处立即数（逐条对上）：
//
// | | `update_names_button_texture` | `update_view_function_button_texture` |
// |---|---|---|
// | 图标表长度字段 | `Rc` 载荷 `+0x120`（arm64 `0x3e1740`） | `+0xf0`（`0x3e18f8`） |
// | 索引字节 | `self+0x89`（`0x3e1768`） | `self+0x88`（`0x3e1920`） |
// | 目标按钮 | `self+0x58`（`0x3e180c`） | `self+0x48`（`0x3e19c4`） |
//
// 共同形状：`顺序受控` → 图标表为空就整条返回 → 按 u8 键在 `Rc<RefCell<…>>` 的 hashbrown 表里查
// （`self+0x10` 是那个 Rc：借用标记 `+0x10`、表 `+0x108`、掩码 `+0x110`、hasher `+0x128`）→
// 命中就 `RawGd::clone` + `Button::set_button_icon`（arm64 `0x420688`）→ 再 `RefCounted::unreference`
// 释放那份克隆。
//
// ⚠️ x86 侧 `0x3dc5e1` 那条 `call [rax+0x418]`（T62 记的"卡在 `[rax+0x418]` 的 gdext 虚调用"）
// 本轮定位清楚：arm64 同一位置是 `BindingStorage::ensure_main_thread` → `[x8+0xd10]` →
// `ldarb [x8+0x14f0]` → `blr [x8+0x418]`，即 **gdext 引擎接口表里的一格**（`RefCounted::unreference`
// 的 ptrcall），**不是游戏业务代码** ⇒ 不构成缺口，也不需要落码。
```

### `L1725–L1728` — const VICTORY_ICON_NODES: [&str; 3] = ["SkinIcon", "FaceIcon", "HatIcon"]

```rust
/// 胜利横幅一格里三个图标节点的名字（按反汇编里的取节点顺序）。
///
/// 顺序 = arm64 的 `get_node_by_name_rec` 调用顺序：`SkinIcon`(`0x3e0d50`) →
/// `FaceIcon`(`0x3e0dcc`) → `HatIcon`(`0x3e0e48`)。档位：**观测**。
```

### `L1731–L1734` — const VICTORY_SLOT_PREFIX: &str = "VictoryPlayerContainer"

```rust
/// 胜利横幅每一格的容器名**前缀**：拼上玩家的展示位序号（十进制）。
///
/// 真值：22 字节字面量 `"VictoryPlayerContainer"`（arm64 `0x19bf62` / x86 `0x1bf952`）
/// + `<u32>::_fmt`（十进制，arm64 `0x3e0bdc`，`w2 = 0xa`）。档位：**观测**。
```

### `L1737–L1740` — const ICON_SET_TEXTURE: &str = "set_texture"

```rust
/// 往图标节点上刷贴图用的动态方法名（`Object::call` 的第一个实参）。
///
/// 真值：`"set_texture"`（11 字节，arm64 `0x19bec0`；arm64 侧三处 `Object::call` = `0x3e101c`
/// / `0x3e11d0` / `0x3e1384`）。档位：**观测**。
```

### `L1743` — enum VictoryTextureKind

```rust
/// 三个贴图来源（皮肤 / 脸 / 帽子）——顺序与反汇编里的三段一致。
```

### `L1746` — `enum VictoryTextureKind`

```rust
/// `GraphwarTextureLoader::get_skin_texture`（arm64 `0x40c1cc`）。
```

### `L1748` — `enum VictoryTextureKind`

```rust
/// `GraphwarTextureLoader::get_face_texture`（arm64 `0x40c0a4`）。
```

### `L1750` — `enum VictoryTextureKind`

```rust
/// `GraphwarTextureLoader::get_hat_texture`（arm64 `0x40bf7c`）。
```

### `L1755` — const ALL: [VictoryTextureKind; 3] = [
- Scope: `impl VictoryTextureKind`

```rust
/// 三段顺序（= 反汇编里块的顺序：皮肤 → 脸 → 帽子）。
```

### `L1763` — trait VictoryIconSink

```rust
/// `add_player_victory_icon` 需要的那半套 gdext 能力（**我方抽象，不是原版类型**）。
```

### `L1765` — type Node: Copy
- Scope: `trait VictoryIconSink`

```rust
/// 节点句柄。
```

### `L1767` — type Texture: Copy
- Scope: `trait VictoryIconSink`

```rust
/// 贴图句柄。
```

### `L1770` — fn get_node_by_name_rec(&mut self, name: &str) -> Option<Self::Node>
- Scope: `trait VictoryIconSink`

```rust
/// `GraphwarNodes::get_node_by_name_rec`（arm64 `0x3a51a8`）。`None` ⇒ 原版走 `unwrap` 的 panic 臂。
```

### `L1772` — fn set_visible(&mut self, node: Self::Node, visible: bool)
- Scope: `trait VictoryIconSink`

```rust
/// `CanvasItem::set_visible`（arm64 `0x7e68e0`，实参 `w1 = 1`）。
```

### `L1774` — fn has_cached_texture(&self, kind: VictoryTextureKind, graphics_id: u32) -> bool
- Scope: `trait VictoryIconSink`

```rust
/// `graphics_id` 对应的贴图缓存里有没有这一条（三张表在 loader 载荷 `+0x48`/`+0x78`/`+0xa8`）。
```

### `L1776` — fn get_texture(&mut self, kind: VictoryTextureKind, graphics_id: u32) -> Option<Self::Text...
- Scope: `trait VictoryIconSink`

```rust
/// `GraphwarTextureLoader::get_*_texture`（三个 arm64 地址见 [`VictoryTextureKind`]）。
```

### `L1778` — fn call_set_texture(&mut self, node: Self::Node, texture: Self::Texture)
- Scope: `trait VictoryIconSink`

```rust
/// `Object::call(node, "set_texture", [texture.to_variant()])`（arm64 `0x36bdf4`）。
```

### `L1782` — trait ButtonIconSink

```rust
/// 两个 `update_*_button_texture` 需要的能力。
```

### `L1784` — type Texture: Copy
- Scope: `trait ButtonIconSink`

```rust
/// 图标句柄。
```

### `L1787` — fn icon_table_is_empty(&self, table: IconTable) -> bool
- Scope: `trait ButtonIconSink`

```rust
/// 图标表为空？（`update_names` 读 `+0x120`；`update_view_function` 读 `+0xf0`）。
```

### `L1789` — fn icon_for_index(&mut self, table: IconTable, index: u8) -> Option<Self::Texture>
- Scope: `trait ButtonIconSink`

```rust
/// 按 u8 键查图标表（键来自 `self+0x89` / `self+0x88`）。
```

### `L1791` — fn set_button_icon(&mut self, button: ButtonSlot, icon: Self::Texture)
- Scope: `trait ButtonIconSink`

```rust
/// `Button::set_button_icon`（arm64 `0x420688`）。
```

### `L1795` — enum IconTable

```rust
/// 两张图标表（分别挂在 `ShowNames` 与 `ViewFunctionButton` 上）。
```

### `L1798` — `enum IconTable`

```rust
/// `update_names_button_texture` 用的那张（长度字段 `+0x120`、hasher `+0x128`）。
```

### `L1800` — `enum IconTable`

```rust
/// `update_view_function_button_texture` 用的那张（长度字段 `+0xf0`）。
```

### `L1804` — enum ButtonSlot

```rust
/// 两个按钮在 `self` 里的位置（只给测试/记录用，不参与逻辑）。
```

### `L1807` — `enum ButtonSlot`

```rust
/// `self + 0x58`：`ShowNames` 按钮（`update_names_button_texture` 的目标）。
```

### `L1809` — `enum ButtonSlot`

```rust
/// `self + 0x48`：`ViewFunctionButton`（`update_view_function_button_texture` 的目标）。
```

### `L1814–L1823` — fn add_player_victory_icon<S>(sink: &mut S, graphics_id: u32, index: u32) -> usize
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `add_player_victory_icon`（x86 **`0x3db3e0`** / FDE `0x108e`；arm64 `0x3e0b64` / `0xbb4`）。
///
/// 逐条依据见本节开头；`graphics_id` = 第 1 个实参（三张贴图表的键），
/// `index` = 第 2 个实参（拼进容器名，`0x3e0bdc` 的十进制格式化）。
///
/// 返回真正刷上去的贴图张数（0..=3；没有对应贴图就不调 `set_texture`，
/// 这也是原版的行为：三处 `get_*_texture` 的返回值都先判 `tag == 1` 才继续）。
///
/// 档位：**观测**（节点名 / 顺序 / 三个取贴图调用 / `set_texture` 串 / `set_visible(…, true)`
/// 都有地址）；返回条数是**我方**为了可测加的。
```

### `L1828` — `impl GraphwarPlayScreenControl > fn add_player_victory_icon<S>(sink: &mut S, graphics_id: u32, index: u32) -> usize`

```rust
// 0x3e0ba8 + 0x3e0bdc：22 字节前缀 + 十进制序号。
```

### `L1830` — `impl GraphwarPlayScreenControl > fn add_player_victory_icon<S>(sink: &mut S, graphics_id: u32, index: u32) -> usize`

```rust
// 0x3e0ce4：容器节点（拿不到就 panic —— 原版是 unwrap）。
```

### `L1834` — `impl GraphwarPlayScreenControl > fn add_player_victory_icon<S>(sink: &mut S, graphics_id: u32, index: u32) -> usize`

```rust
// 0x3e0d50 / 0x3e0dcc / 0x3e0e48：三个图标节点，顺序固定。
```

### `L1842–L1843` — `impl GraphwarPlayScreenControl > fn add_player_victory_icon<S>(sink: &mut S, graphics_id: u32, index: u32) -> usize`

```rust
// 0x3e0e7c：贴图装载器（`get_module::<GraphwarTextureLoader>`；拿不到就 panic）。
// 0x3e0ecc：先把这一格设为可见（在刷贴图**之前**）。
```

### `L1845` — `impl GraphwarPlayScreenControl > fn add_player_victory_icon<S>(sink: &mut S, graphics_id: u32, index: u32) -> usize`

```rust
// 三段同形块：皮肤 → 脸 → 帽子。
```

### `L1849` — `impl GraphwarPlayScreenControl > fn add_player_victory_icon<S>(sink: &mut S, graphics_id: u32, index: u32) -> usize`

```rust
// 先看缓存有没有（`ldr x8,[loader+0x48/0x78/0xa8]` + hashbrown 查找）。
```

### `L1862–L1867` — fn update_names_button_texture<S>(sink: &mut S, icon_index: u8) -> bool
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `update_names_button_texture`（x86 **`0x3dc470`** / FDE `0x1c0`；arm64 `0x3e1718`）。
///
/// `icon_index` 是原版 `self + 0x89` 那个 `u8`（`0x3e1768 ldrb w11,[x19,#0x89]`）；
/// 返回 `true` 表示真的设了图标（表为空 / 键不存在都返回 `false`）。
///
/// 档位：**观测**（三个差异点见本节表）。
```

### `L1872` — `impl GraphwarPlayScreenControl > fn update_names_button_texture<S>(sink: &mut S, icon_index: u8) -> bool`

```rust
// 0x3dc49b/0x3e1740：图标表长度为 0 ⇒ 整条返回（不做任何事）
```

### `L1876` — `impl GraphwarPlayScreenControl > fn update_names_button_texture<S>(sink: &mut S, icon_index: u8) -> bool`

```rust
// 0x3dc4e9 / 0x3e1768：键 = self + 0x89 那个 u8
```

### `L1880` — `impl GraphwarPlayScreenControl > fn update_names_button_texture<S>(sink: &mut S, icon_index: u8) -> bool`

```rust
// 0x3dc567 起：RawGd::clone → Button::set_button_icon(self+0x58)
```

### `L1885–L1888` — fn update_view_function_button_texture<S>(sink: &mut S, icon_index: u8) -> bool
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `update_view_function_button_texture`（x86 **`0x3dc630`** / FDE `0x1c0`；arm64 `0x3e18d0`）。
///
/// 与 [`Self::update_names_button_texture`] 同形，只差三处立即数：
/// 表长度 `+0xf0`、键 `self + 0x88`、目标按钮 `self + 0x48`。
```

### `L1893` — `impl GraphwarPlayScreenControl > fn update_view_function_button_texture<S>(sink: &mut S, icon_index: u8) -> bool`

```rust
// 0x3dc64b 附近 / 0x3e18f8：`[x20+0xf0] == 0` ⇒ 返回
```

### `L1897` — `impl GraphwarPlayScreenControl > fn update_view_function_button_texture<S>(sink: &mut S, icon_index: u8) -> bool`

```rust
// 0x3e1920：键 = self + 0x88
```

### `L1901` — `impl GraphwarPlayScreenControl > fn update_view_function_button_texture<S>(sink: &mut S, icon_index: u8) -> bool`

```rust
// 0x3e19d8：Button::set_button_icon(self+0x48)
```

### `L1911` — struct FakeIcons
- Scope: `mod victory_icon_tests`

```rust
/// 记录调用顺序的假 sink。
```

### `L1944` — fn victory_icon_names_and_order_come_from_the_binary()
- Scope: `mod victory_icon_tests`

```rust
/// 节点名 = `"VictoryPlayerContainer"` + 十进制序号；取节点顺序固定；三层贴图顺序固定。
```

### `L1974` — fn missing_cache_entry_skips_that_block()
- Scope: `mod victory_icon_tests`

```rust
/// 缓存里没有 ⇒ 该块整段跳过（原版先看表长度 + 查键，查不到就不调 get_*_texture）。
```

### `L1985` — fn container_name_uses_decimal_index()
- Scope: `mod victory_icon_tests`

```rust
/// 容器名按**十进制**拼（`<u32>::_fmt` + `w2 = 0xa`）。
```

### `L1993` — fn button_icon_updates_follow_the_same_shape()
- Scope: `mod victory_icon_tests`

```rust
/// 两个 `update_*_button_texture`：空表 / 缺键都返回 false；命中才设图标。
```

### `L2019` — `mod victory_icon_tests > fn button_icon_updates_follow_the_same_shape()`

```rust
// 空表 ⇒ 一次都不设
```

### `L2025` — `mod victory_icon_tests > fn button_icon_updates_follow_the_same_shape()`

```rust
// 缺键 ⇒ 不设；命中 ⇒ 设到正确的槽位
```

### `L2038` — fn victory_icon_constants_match_the_binary()
- Scope: `mod victory_icon_tests`

```rust
/// 常量与反汇编里的串/长度逐条对上。
```

### `L2057` — struct FakeSink
- Scope: `mod f3_landing_tests`

```rust
/// 记下 `(节点名, 上抛次数, 布尔)` 的假 sink。
```

### `L2069–L2070` — `mod f3_landing_tests > impl WidgetSink for FakeSink > fn get_node(&mut self, name: &str) -> Option<usize>`

```rust
// 5 个动作节点都在 `PLAY_WIDGET_NODES` / `REPLAY_WIDGET_NODES` 里；
// 名字必须是 `'static`，测试里只放这 5 个，别的一律 None。
```

### `L2093` — fn enable_replay_buttons_sets_the_five_flags_in_order()
- Scope: `mod f3_landing_tests`

```rust
/// `0x3d9b50` 的 5 个 `esi`：`(0,0,0,1,1)`，节点顺序 = 二进制里的调用顺序。
```

### `L2115` — fn disable_replay_buttons_is_the_exact_complement()
- Scope: `mod f3_landing_tests`

```rust
/// `0x3d9e40` 与上一条**逐项互补**（同一个模板的两份实例化）。
```

### `L2129` — fn missing_node_panics_like_the_original_unwrap()
- Scope: `mod f3_landing_tests`

```rust
/// 节点缺失 ⇒ 原版在 `0x3d9dfc` / `0x3d9e09` 的 `unwrap` 臂上 panic。
```

### `L2148–L2153`

```rust
// ---------------------------------------------------------------------------
// 12. `clear_state`（2026-11-28 T109 落码；52 B —— 全模块最小的一个真缺口）
// ---------------------------------------------------------------------------
//
// 体内没有 `panic::Location` ⇒ 527 分母看不见它（`fixtures/denom_outside.tsv` 的 0x3deb08 行）。
// 它是**整个 52 字节**的一个函数：一次 `check_rtti` + 一次**尾调用**。
```

### `L2155–L2158` — const DEBUG_TEXT_OFFSET: usize = 0x38

```rust
/// 调试/历史文本标签在控制器里的字段偏移：`+0x38`。
///
/// 档位：**观测**（`0x3deb20 add x0,x0,#0x38` / `0x3deb2c add x0,x19,#0x38`
/// 两处都把这个偏移交给 `RichTextLabel` 的方法）。
```

### `L2161–L2165` — const CLEAR_STATE_RTTI_TAG: &str = "upcast_ref"

```rust
/// `clear_state` 作用对象的引擎类名字面量：`"upcast_ref"`（10 字节）。
///
/// 档位：**观测**（`0x3deb18 adrp 0x19b000 + 0x3deb1c add #0xdff` = `.rodata 0x19bdff`，
/// `0x3deb24 mov w2,#0xa`）。⚠️ 这是 godot-rust `check_rtti` 固定传的诊断用名字，
/// **不是**控件类名；真正的类由 `RichTextLabel::clear` 这条尾调用确定。
```

### `L2168–L2171` — const RICH_TEXT_LABEL_CLEAR: u32 = 0x7b_5858

```rust
/// `clear_state` 里那次尾调用的目标：`RichTextLabel::clear`（arm64 **`0x7b5858`**）。
///
/// 档位：**观测**（`0x3deb38 b 0x7b5858` —— 是 `b` 不是 `bl`，**尾调用**，
/// 所以本函数 52 字节里没有任何收尾逻辑）。
```

### `L2174–L2176` — trait DebugLabelSink

```rust
/// `clear_state` 需要的宿主能力：拿到 `+0x38` 那个 `RichTextLabel` 并清空它。
///
/// 与 [`WidgetSink`] 同口径：引擎侧一律走 trait，本层只描述**调了谁、什么顺序**。
```

### `L2178` — type Label: Copy
- Scope: `trait DebugLabelSink`

```rust
/// 标签句柄（原版是 `Gd<RichTextLabel>`）。
```

### `L2181` — fn debug_text_label(&mut self) -> Self::Label
- Scope: `trait DebugLabelSink`

```rust
/// `self+0x38` 的 `RichTextLabel`。
```

### `L2184` — fn rich_text_clear(&mut self, label: Self::Label)
- Scope: `trait DebugLabelSink`

```rust
/// `RichTextLabel::clear`（`0x7b5858`）。
```

### `L2189–L2204` — fn clear_state<S>(sink: &mut S) -> usize
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `GraphwarPlayScreenControl::clear_state`（arm64 **`0x3deb08`** / **52** B）：
/// 把调试文本标签清空。
///
/// 逐条指令（全函数只有 13 条）：
///
/// ```text
/// 0x3deb14  mov x19, x0                     ; self
/// 0x3deb18  adrp x1, 0x19b000 ; +0x3deb1c add #0xdff = 0x19bdff  ; "upcast_ref"
/// 0x3deb20  add x0, x0, #0x38               ; self+0x38 = RichTextLabel
/// 0x3deb24  mov w2, #0xa                    ; 名字长度 10
/// 0x3deb28  bl RawGd::check_rtti            ; 类型检查（失败 ⇒ panic 臂）
/// 0x3deb2c  add x0, x19, #0x38
/// 0x3deb38  b RichTextLabel::clear (0x7b5858) ; **尾调用**
/// ```
///
/// 档位：**观测**（每条都指到指令）。返回值：原版无返回值，本层返回"清了几次"以便断言。
```

### `L2209` — `impl GraphwarPlayScreenControl > fn clear_state<S>(sink: &mut S) -> usize`

```rust
// 0x3deb20 / 0x3deb2c：字段 +0x38
```

### `L2211` — `impl GraphwarPlayScreenControl > fn clear_state<S>(sink: &mut S) -> usize`

```rust
// 0x3deb38：尾调用 RichTextLabel::clear
```

### `L2217–L2243`

```rust
// ---------------------------------------------------------------------------
// 13. `append_debug_text` / `append_function_entry`（2026-11-28 T113 落码）
// ---------------------------------------------------------------------------
//
// 这两条与 [`GraphwarPlayScreenControl::clear_state`] 一样，体内**没有** `panic::Location`
// ⇒ 527 分母看不见（`fixtures/denom_outside.tsv` 的 `0x3deec8` / `0x3df07c` 两行）。
// T109 已经把**操作序列**读出来了，但明确登记「实参值没解、只落序列=空壳」；本轮补的是**值**：
//
// * 颜色 = `.rodata` 的 16 字节常量槽（4×f32），槽地址 → 值的对照见每个常量；
// * 字号 = `(Control::get_size().x / 25.0) as i32`（25.0 的来源两侧不同：arm64 是
//   `fmov s0,#25.0` 立即数，x86 是 `.rodata` 的 f32 0x41c80000）；
// * outline 尺寸 = 立即数 4；outline 颜色 = 另一条 `.rodata` 槽；
// * `append_function_entry` 的尾部文本 = 三段拼接 + 7 次 `str::replace`（见
//   [`wrap_operators_with_zero_width_space`]）。
//
// # 双构建对照（为什么能同时标"观测"而不是"单份反汇编的猜测"）
//
// | 事实 | arm64（未 strip，符号名可读） | Linux x86（stripped，结构指纹候选名） |
// |---|---|---|
// | 函数地址 | `append_debug_text` = **0x3deec8**（436 B）、`append_function_entry` = **0x3df07c**（1424 B） | 0x3d93c0（`0x1c7` 字节）、0x3d9590（`0x5bc` 字节）—— `fixtures/hybrid_names.tsv` 的高置信候选 |
// | 序列 | push_color → get_size → push_font_size → push_outline_size → push_outline_color → append_text → append_text("\n") → pop×N | 同（GOT 槽序 0x9baff8 / 0x9bb000 / 0x9bb008 / 0x9bb010 / 0x9bb018 / 0x9bb020 一一对应） |
// | debug 的 pop 数 | **3** | **3** |
// | function_entry 的 pop 数 | **4** | **4**（pop 指针被提到 `r15` 后 `call r15`×4，只 `mov` 一次槽 ⇒ 数"槽出现次数"会误读成 1） |
//
// 〔逐位〕tools/play_text_oracle.py 在 Linux 与 Android 上执行两个入口，
// 记录七组字符串、颜色位串、字号和样式栈操作。调试文字只弹三次，函数记录弹四次。
// 〔观测〕macOS x86_64 的具名入口为 0x95ef0 / 0x960c0，arm64 为 0xbe3a0 / 0xbe554。
```

### `L2245–L2251` — const DEBUG_TEXT_COLOR: [f32; 4] = [1.0, 1.0, 1.0, 1.0]

```rust
/// `append_debug_text` 的 `push_color` 实参：`.rodata` 常量槽里的 **4×f32 = (1,1,1,1)**（白）。
///
/// 档位：**观测**。
/// * arm64：`0x3deef4 adrp x1,0x198000` + `0x3deef8 add x1,x1,#0xed0` ⇒ 槽 **`0x198ed0`**，
///   16 字节 = `00 00 80 3f`×4；
/// * x86：`0x3d93e2 lea rsi,[rip-0x23a6e9]` ⇒ 槽 **`0x19ed00`**，同 16 字节；
/// * "Color 按**指针**传"的证据：`0x7b4df0 ldr q0,[x19]`（包装函数把 x1 当 Color\* 读 16 字节）。
```

### `L2254–L2259` — const DEBUG_OUTLINE_COLOR: [f32; 4] = [0.0, 0.0, 0.0, 1.0]

```rust
/// `push_outline_color` 的实参：`.rodata` 常量槽里的 **4×f32 = (0,0,0,1)**（黑）。
///
/// 档位：**观测**。
/// * arm64：`0x3def80 adrp x1,0x197000` + `0x3def84 add x1,x1,#0x110` ⇒ 槽 **`0x197110`**，
///   前 12 字节全 0、第 4 个 f32 = `00 00 80 3f`（=1.0）；
/// * x86：`0x3d9491 lea rsi,[rip-0x23c528]` ⇒ 槽 **`0x19cf70`**，同 16 字节。
```

### `L2262–L2270` — const FONT_SIZE_DIVISOR: f32 = 25.0

```rust
/// 字号的除数：**25.0**。
///
/// 档位：**观测**。
/// * arm64：`0x3def38 fmov s0,#25.00000000`（立即数，进 `fdiv`）；
/// * x86：`0x3d942f divss xmm0,[0x1b9b8c]`，该槽 4 字节 = `00 00 c8 41`（f32 = 25.0）。
///
/// 公式 = `(get_size().x / 25.0) as i32`：arm64 `0x3def3c fdiv` + `0x3def40 fcvtzs w1,s0`
/// （截断 + 饱和），x86 `0x3d9437 cvttss2si` + `0x3d943b..0x3d944f` 的 `ucomiss/cmov` 夹取
/// （Rust `as i32` 的饱和语义）⇒ 两侧同义。
```

### `L2273–L2275` — const OUTLINE_SIZE: i32 = 4

```rust
/// `push_outline_size` 的实参：**4**。
///
/// 档位：**观测**（arm64 `0x3def64 mov w1,#4`；x86 `0x3d9472 mov esi,4`）。
```

### `L2278–L2280` — const NEWLINE: &str = "\n"

```rust
/// 两条函数**共同**的收尾换行串：单字节 **`"\n"`**。
///
/// 档位：**观测**（arm64 `0x3deff4`/`0x3defc8` = `.rodata 0x19bdfe` 的一个字节 `0a`；x86 `0x3d94d4`/`0x1bf7e6`）。
```

### `L2283–L2286` — const DEBUG_TEXT_POPS: usize = 3

```rust
/// `append_debug_text` 的 `pop` 次数：**3**（与 4 次 push 不对称 —— 原版如此，见本节开头）。
///
/// 档位：**观测**（arm64 `0x3deff0` / `0x3df00c` / `0x3df028` 三条 `bl RichTextLabel::pop`；
/// x86 三条 `call [GOT 0x9bb020]`）。
```

### `L2289–L2292` — const FUNCTION_ENTRY_POPS: usize = 4

```rust
/// `append_function_entry` 的 `pop` 次数：**4**（4 push / 4 pop 对称）。
///
/// 档位：**观测**（arm64 `0x3df4c0` / `0x3df4d8` / `0x3df4f0` / `0x3df508`；
/// x86 `0x3d9a0a mov r15,[GOT 0x9bb020]` 后 `0x3d9a14`/`0x3d9a2a`/`0x3d9a40`/`0x3d9a56` `call r15`）。
```

### `L2295–L2300` — const ENTRY_LABEL_SUFFIX: &str = ": "

```rust
/// `append_function_entry` 第一段文本的后缀：`": "`（冒号 + 空格）。
///
/// 档位：**观测**。原版是把这两个字节**直接写进** `arg1` 的字符串缓冲区尾部：
/// arm64 `0x3df1c0 mov w9,#0x203a` + `0x3df1c4 strh w9,[x8,x1]`（长度 +2，`0x3df1bc add x10,x1,#2`）；
/// x86 `0x3d96d2 mov word ptr [rax+rsi],0x203a`（`0x3d96d8 add rsi,2`）。
/// 小端 `0x203a` ⇒ 先 `':'`(0x3a) 后 `' '`(0x20)。
```

### `L2303–L2306` — const FUNCTION_PREFIX: &str = "f(x) = "

```rust
/// 函数文本的前缀（`arg3 == 0` 时）：**`"f(x) = "`**，7 字节。
///
/// 档位：**观测**。arm64 `.rodata 0x19bed0`（`0x3df210 add x8,x8,#0xed0`）；
/// x86 `.rodata 0x1bf8c0`（`0x3d9734 lea rsi,[rip-0x219e7b]`）。
```

### `L2309–L2312` — const DERIVATIVE_PREFIX: &str = "dy/dx = "

```rust
/// 导函数文本的前缀（`arg3 != 0` 时）：**`"dy/dx = "`**，8 字节。
///
/// 档位：**观测**。arm64 `.rodata 0x179a08`（`0x3df218 add x10,x10,#0xa08`）；
/// x86 `.rodata 0x19f8d8`（`0x3d972d lea rcx,[rip-0x239e5c]`）。
```

### `L2315–L2321` — const PREFIX_SELECTION_SITES: [u64; 3] = [0x3d_f208, 0x3d_f220, 0x3d_f228]

```rust
/// 前缀选择的三条指令（证明 `arg3` 只用来**二选一**，不是长度/计数）：
///
/// ```text
/// 0x3df208  cmp  w22, #0                       ; arg3 == 0 ?
/// 0x3df220  csel x1, x10, x8, ne               ; ne ⇒ "dy/dx = "(x10) / eq ⇒ "f(x) = "(x8)
/// 0x3df228  cinc x2, x9, ne                    ; 长度 = 7 + (ne ? 1 : 0) = 7 / 8
/// ```
```

### `L2324–L2329` — const ZERO_WIDTH_OPERATORS: [char; 7] = ['+', '-', '*', '/', '^', '(', ')']

```rust
/// `append_function_entry` 里被插零宽空格的字符表，**顺序即原版调用顺序**：
/// `+` `-` `*` `/` `^` `(` `)`。
///
/// 档位：**观测**（7 次 `bl alloc::str::_<impl str>::replace`，实参对槽：
/// arm64 **`0x19bf7f/0x19bf80`**、`…87/…88`、`…8f/…90`、`…97/…98`、`…9f/…a0`、`…a7/…a8`、`…af/…b0`；
/// x86 `0x1bf96f/0x1bf970` … `0x1bf99f/0x1bf9a0`（每对相距 8 字节：1 字节 `from` + 7 字节 `to`））。
```

### `L2332–L2334` — const ZERO_WIDTH_SPACE: char = '\u

```rust
/// 插入的零宽空格：`U+200B`，UTF-8 **3 字节 `e2 80 8b`**。
///
/// 档位：**观测**（上一条那 7 个 `to` 槽的内容；`+` 那对 = 槽 `0x19bf80` 起 `e2 80 8b 2b e2 80 8b`）。
```

### `L2337–L2340` — trait RichTextDebugSink

```rust
/// `append_debug_text` / `append_function_entry` 需要的宿主能力。
///
/// 与 [`DebugLabelSink`] 同口径：引擎侧一律走 trait，本层只描述**调了谁、什么顺序、什么实参**。
/// 方法名就是 `RichTextLabel` 的方法名，便于对着符号表核。
```

### `L2342` — type Label: Copy
- Scope: `trait RichTextDebugSink`

```rust
/// 标签句柄（原版是 `Gd<RichTextLabel>`）。
```

### `L2345` — fn debug_text_label(&mut self) -> Self::Label
- Scope: `trait RichTextDebugSink`

```rust
/// 调试文字在 `0x3deee8` 取 `self+0x38`。函数记录在 `0x3df0a8` 直接保留标签参数。
```

### `L2348` — fn push_color(&mut self, label: Self::Label, color: [f32; 4])
- Scope: `trait RichTextDebugSink`

```rust
/// `RichTextLabel::push_color(color)` —— Color 在 arm64 是按**指针**传（`ldr q0,[x19]`）。
```

### `L2351` — fn get_size(&mut self, label: Self::Label) -> (f32, f32)
- Scope: `trait RichTextDebugSink`

```rust
/// `Control::get_size() -> Vector2`；本层只取 `.x`（原版 `fmov s8,s0` 只存 x 分量）。
```

### `L2354` — fn push_font_size(&mut self, label: Self::Label, size: i32)
- Scope: `trait RichTextDebugSink`

```rust
/// `RichTextLabel::push_font_size(size: i32)`。
```

### `L2357` — fn push_outline_size(&mut self, label: Self::Label, size: i32)
- Scope: `trait RichTextDebugSink`

```rust
/// `RichTextLabel::push_outline_size(size: i32)`。
```

### `L2360` — fn push_outline_color(&mut self, label: Self::Label, color: [f32; 4])
- Scope: `trait RichTextDebugSink`

```rust
/// `RichTextLabel::push_outline_color(color)`。
```

### `L2363` — fn append_text(&mut self, label: Self::Label, text: &str)
- Scope: `trait RichTextDebugSink`

```rust
/// `RichTextLabel::append_text(text)`。
```

### `L2366` — fn pop(&mut self, label: Self::Label)
- Scope: `trait RichTextDebugSink`

```rust
/// `RichTextLabel::pop()`。
```

### `L2370` — fn font_size_for_width(width: f32) -> i32

```rust
/// 字号公式：`(width / 25.0) as i32`（截断 + 饱和；两侧指令见 [`FONT_SIZE_DIVISOR`]）。
```

### `L2375–L2378` — fn wrap_operators_with_zero_width_space(text: &str) -> String

```rust
/// 把 [`ZERO_WIDTH_OPERATORS`] 里的每个字符两侧各插一个 [`ZERO_WIDTH_SPACE`]（原版 7 次 `str::replace`）。
///
/// Linux `0x3e7195` / Android `0x3ed430` 每次匹配追加 7 字节。
/// 相邻符号之间保留两个 U+200B。仅用于显示，不写回历史或输入框。
```

### `L2392–L2417` — fn append_debug_text<S>(&self, sink: &mut S, text: String)
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `GraphwarPlayScreenControl::append_debug_text`（arm64 **`0x3deec8`** / **436** B；
/// Linux x86 **0x3d93c0** / `0x1c7` B）：
/// 往调试文本标签里追加一段灰/白色小字。
///
/// 逐条指令：
///
/// ```text
/// 0x3deed8  mov  x19, x1                        ; arg1 = 要追加的文本
/// 0x3deee8  add  x0, x0, #0x38                  ; self+0x38 = RichTextLabel
/// 0x3deef0  bl   RawGd::check_rtti("upcast_ref") ; 之后每次取标签前都重复这一次
/// 0x3deef8  x1 = .rodata 0x198ed0               ; Color(1,1,1,1)
/// 0x3def00  bl   RichTextLabel::push_color
/// 0x3def1c  bl   Control::get_size              ; 返回 Vector2
/// 0x3def30  fmov s8, s0                         ; 只留 .x
/// 0x3def38  fmov s0, #25.0 ; 0x3def3c fdiv ; 0x3def40 fcvtzs w1,s0
/// 0x3def48  bl   RichTextLabel::push_font_size  ; = (x/25) as i32
/// 0x3def64  mov  w1, #4
/// 0x3def68  bl   RichTextLabel::push_outline_size
/// 0x3def84  x1 = .rodata 0x197110               ; Color(0,0,0,1)
/// 0x3def8c  bl   RichTextLabel::push_outline_color
/// 0x3defac  bl   RichTextLabel::append_text(arg1)
/// 0x3defd4  bl   RichTextLabel::append_text("\n")
/// 0x3deff0 / 0x3df00c / 0x3df028  bl RichTextLabel::pop   ; **3 次**
/// ```
///
/// 档位：**观测**（arm64 逐条 + x86 同构同值，对照表见本节开头）。
```

### `L2422` — `impl GraphwarPlayScreenControl > fn append_debug_text<S>(&self, sink: &mut S, text: String)`

```rust
// 0x3deee8：self+0x38
```

### `L2424` — `impl GraphwarPlayScreenControl > fn append_debug_text<S>(&self, sink: &mut S, text: String)`

```rust
// 0x3deef8 → 0x3def00
```

### `L2426` — `impl GraphwarPlayScreenControl > fn append_debug_text<S>(&self, sink: &mut S, text: String)`

```rust
// 0x3def1c → 0x3def48
```

### `L2429` — `impl GraphwarPlayScreenControl > fn append_debug_text<S>(&self, sink: &mut S, text: String)`

```rust
// 0x3def64 → 0x3def68
```

### `L2431` — `impl GraphwarPlayScreenControl > fn append_debug_text<S>(&self, sink: &mut S, text: String)`

```rust
// 0x3def84 → 0x3def8c
```

### `L2433` — `impl GraphwarPlayScreenControl > fn append_debug_text<S>(&self, sink: &mut S, text: String)`

```rust
// 0x3defac / 0x3defd4
```

### `L2436` — `impl GraphwarPlayScreenControl > fn append_debug_text<S>(&self, sink: &mut S, text: String)`

```rust
// 0x3deff0 / 0x3df00c / 0x3df028（**3** 次，不是 4）
```

### `L2442–L2477` — fn append_function_entry<S>(
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `GraphwarPlayScreenControl::append_function_entry`（arm64 **`0x3df07c`** / **1424** B；
/// Linux x86 **0x3d9590** / `0x5bc` B）：往调试文本标签里追加一条"函数记录"。
///
/// Linux `0x3dd7b3` / `0x3ddaef` 传入标签、两个 String、模式位及颜色地址。
/// 实参：`arg1` = 前缀标签（后接 `": "`）、`arg2` = 函数文本（做零宽空格处理）、
/// `arg3`(w3) = 是否导函数（只用于二选一前缀）、`arg4`(x4) = **颜色指针**（由调用方算）。
///
/// 逐条指令（只列与语义有关的）：
///
/// ```text
/// 0x3df098  mov  x23, x4                        ; arg4 = &Color
/// 0x3df09c  mov  w22, w3                        ; arg3 = bool（导函数？）
/// 0x3df0a0  mov  x21, x2                        ; arg2
/// 0x3df0a4  mov  x20, x1                        ; arg1
/// 0x3df0c8  bl   RichTextLabel::push_color      ; 实参 = x23（**不是常量**）
/// 0x3df0f0  bl   Control::get_size ; 0x3df114 fdiv 25.0 ; 0x3df118 fcvtzs
/// 0x3df120  bl   RichTextLabel::push_font_size  ; = (x/25) as i32
/// 0x3df144  mov  w1,#4 ; 0x3df14c bl push_outline_size
/// 0x3df16c  x1 = .rodata 0x197110 ; 0x3df178 bl push_outline_color   ; 黑
/// 0x3df194  ldr  q0,[x20] / 0x3df198 ldr x1,[x20,#0x10]  ; arg1 的 String 头
/// 0x3df1c0  mov  w9,#0x203a ; 0x3df1c4 strh   ; 尾部写 ": "（长度 +2）
/// 0x3df1d8  bl   RichTextLabel::append_text(arg1 + ": ")
/// 0x3df208  cmp  w22,#0 ; 0x3df220 csel ; 0x3df228 cinc   ; "f(x) = "(7) / "dy/dx = "(8)
/// 0x3df230  bl   RichTextLabel::append_text(前缀)
/// 0x3df24c  ldr  q0,[x21] → 0x3df264 bl String::clone          ; 克隆 arg2
/// 0x3df284  bl   str::replace("+" → "\u{200b}+\u{200b}")               ; 7 次
/// 0x3df468  bl   RichTextLabel::append_text(替换后的 arg2)
/// 0x3df4a8  bl   RichTextLabel::append_text("\n")
/// 0x3df4c0 / 0x3df4d8 / 0x3df4f0 / 0x3df508  bl RichTextLabel::pop  ; **4 次**
/// ```
///
/// ⚠️ `arg4`（颜色）**不是常数**：调用点 `0x3e27dc` / `0x3e2a70` 用它把"字节色 / 255"算出来
/// （`0x3e27b0 fdiv v0.4s, v3.4s, q0.4s`，v3 的前三分量是 `ucvtf` 过的字节）。
/// 本层如实把颜色作为**入参**，不编一个常数。
///
/// 档位：**观测**（arm64 逐条 + x86 同构同值）。
```

### `L2488` — `impl GraphwarPlayScreenControl`

```rust
// 前 5 步与 append_debug_text 完全相同，只有 push_color 的实参来自调用方
```

### `L2494` — `impl GraphwarPlayScreenControl`

```rust
// 0x3df194 → 0x3df1d8：arg1 + ": "
```

### `L2497` — `impl GraphwarPlayScreenControl`

```rust
// 0x3df208 → 0x3df230：二选一前缀
```

### `L2506` — `impl GraphwarPlayScreenControl`

```rust
// 0x3df24c → 0x3df468：arg2 克隆后 7 次 replace
```

### `L2509` — `impl GraphwarPlayScreenControl`

```rust
// 0x3df4a8
```

### `L2511` — `impl GraphwarPlayScreenControl`

```rust
// 0x3df4c0 / 0x3df4d8 / 0x3df4f0 / 0x3df508
```

### `L2522` — struct Recorder
- Scope: `mod append_text_tests`

```rust
/// 记录所有调用的假宿主：`(方法名, 实参文本)`。
```

### `L2558` — fn colors_are_the_rodata_bit_patterns()
- Scope: `mod append_text_tests`

```rust
/// 颜色常量必须是真二进制 `.rodata` 槽里的位模式（不是"看起来像白/黑"）。
```

### `L2561` — `mod append_text_tests > fn colors_are_the_rodata_bit_patterns()`

```rust
// 0x198ed0: 00 00 80 3f ×4 ⇒ 0x3f800000
```

### `L2565` — `mod append_text_tests > fn colors_are_the_rodata_bit_patterns()`

```rust
// 0x197110: 00000000 00000000 00000000 3f800000
```

### `L2570` — `mod append_text_tests > fn colors_are_the_rodata_bit_patterns()`

```rust
// 25.0 的位模式（x86 槽 0x1b9b8c = 00 00 c8 41）
```

### `L2574–L2575` — fn debug_text_operation_sequence_is_the_binary_one()
- Scope: `mod append_text_tests`

```rust
/// 顺序 + 实参：push_color → get_size → push_font_size → push_outline_size →
/// push_outline_color → append_text(text) → append_text("\n") → pop×3。
```

### `L2589` — inline: `"push_font_size(4)",`

```rust
// (100 / 25) as i32
```

### `L2601` — fn font_size_is_width_over_twenty_five_truncated()
- Scope: `mod append_text_tests`

```rust
/// 字号 = `(width / 25.0) as i32`：截断（不是四舍五入）+ 负值截向 0。
```

### `L2609` — inline: `assert_eq!(font_size_for_width(-25.0), -1);`

```rust
// fcvtzs / cvttss2si 都截向 0
```

### `L2610` — inline: `assert_eq!(font_size_for_width(f32::NAN), 0);`

```rust
// `as i32` 饱和 ⇒ NaN → 0
```

### `L2611` — inline: `assert_eq!(font_size_for_width(f32::INFINITY), i32::MAX);`

```rust
// 饱和
```

### `L2614` — fn pop_counts_are_three_and_four()
- Scope: `mod append_text_tests`

```rust
/// pop 次数：debug = 3，function_entry = 4（两构建都数过）。
```

### `L2636` — fn function_entry_text_order_and_prefix_selection()
- Scope: `mod append_text_tests`

```rust
/// 三段文本的拼接顺序 + 前缀二选一 + `": "` 后缀（全部来自反汇编串槽）。
```

### `L2646` — inline: `assert_eq!(s.ops[1], "push_color([1.0, 0.5, 0.25, 1.0])");`

```rust
// 颜色来自入参
```

### `L2648` — inline: `assert_eq!(s.ops[3], "push_font_size(3)");`

```rust
// 75/25
```

### `L2651` — inline: `assert_eq!(s.ops[6], format!("append_text({:?})", "3: "));`

```rust
// arg1 + ": "
```

### `L2653` — `mod append_text_tests > fn function_entry_text_order_and_prefix_selection()`

```rust
// 每个运算符前后各有一个零宽空格
```

### `L2667` — fn zero_width_space_is_the_three_byte_utf8_one()
- Scope: `mod append_text_tests`

```rust
/// 零宽空格：U+200B = 3 字节 `e2 80 8b`；7 个运算符、顺序照原版。
```

### `L2676` — fn operator_wrapping_covers_all_seven_and_is_not_idempotent()
- Scope: `mod append_text_tests`

```rust
/// 7 次 replace 逐个生效；**不是**幂等（原版每调一次就再插一层 —— 如实断言）。
```

### `L2684` — `mod append_text_tests > fn operator_wrapping_covers_all_seven_and_is_not_idempotent()`

```rust
// 7 个运算符产生 14 个零宽空格，重复处理会叠加。
```

### `L2691` — fn prefix_lengths_match_the_cinc_immediates()
- Scope: `mod append_text_tests`

```rust
/// 前缀串的字节数必须与 `csel/cinc` 的 7/8 对上。
```

### `L2695` — inline: `assert_eq!(FUNCTION_PREFIX.len(), 7);`

```rust
// 0x3df228 cinc x2, #7, ne
```

### `L2699` — inline: `assert_eq!(ENTRY_LABEL_SUFFIX.as_bytes(), &[0x3a, 0x20]);`

```rust
// strh #0x203a
```

### `L2704–L2706`

```rust
// ---------------------------------------------------------------------------
// 14. `add_tie_icon` + `update_end_game_pop_up`（Wave 2A 完整还原）
// ---------------------------------------------------------------------------
```

### `L2708` — trait TieIconSink

```rust
/// `GraphwarPlayScreenControl::add_tie_icon` 所需的宿主接缝（纯逻辑可测 + Godot 宿主复用）。
```

### `L2710` — type Node: Copy
- Scope: `trait TieIconSink`

```rust
/// 节点句柄。
```

### `L2712` — type Texture: Copy
- Scope: `trait TieIconSink`

```rust
/// 贴图句柄。
```

### `L2715` — fn get_node_by_name_rec(&mut self, name: &str) -> Option<Self::Node>
- Scope: `trait TieIconSink`

```rust
/// 按节点名递归查找（`VictoryPlayerContainer1` / `SkinIcon`）。
```

### `L2717` — fn set_visible(&mut self, node: Self::Node, visible: bool)
- Scope: `trait TieIconSink`

```rust
/// `CanvasItem::set_visible(node, visible)`。
```

### `L2719` — fn empty_set_texture(&mut self) -> Option<Self::Texture>
- Scope: `trait TieIconSink`

```rust
/// 取 `TextureLoader` 中的 `empty_set.svg` 贴图（`TextureLoader+0x290`）。
```

### `L2721` — fn call_set_texture(&mut self, node: Self::Node, texture: Self::Texture)
- Scope: `trait TieIconSink`

```rust
/// `Object::call(node, "set_texture", [texture.to_variant()])`。
```

### `L2727` — struct EndGamePlayer

```rust
/// 结算弹窗读取的玩家摘要行（供 [`compute_team_overview`] 与 [`EndGamePopUpHost`] 共用）。
```

### `L2730` — `struct EndGamePlayer`

```rust
/// 玩家实体 id（`GraphwarPlayerManager` 键）。
```

### `L2732` — `struct EndGamePlayer`

```rust
/// 玩家所属连接 id（与 `GraphwarLocalPlayerManager` 比对）。
```

### `L2734` — `struct EndGamePlayer`

```rust
/// 队伍判别值（`Some(0)` = Team1，`Some(1)` = Team2，`None` = 无队/哨兵 2）。
```

### `L2736` — `struct EndGamePlayer`

```rust
/// 是否由 `GraphwarComputerPlayerManager` 接管（机器人不计入本地人类阵营）。
```

### `L2740` — fn compute_team_overview(

```rust
/// 离线摘要的适配。运行时从模块容器取本地 ID，见 `GraphwarDrawUtil`。
```

### `L2758–L2766` — fn end_game_banner_texts(

```rust
/// 按原版 `update_end_game_pop_up` 的精确分支计算 `(TeamVictoryLabel, SelfVictoryLabel)`。
///
/// 档位：**观测**（三平台指令逐分支闭合）：
/// * `GraphwarGameResult::Team1`（Team1 胜）：
///   - `has_local_team1 && !has_local_team2` ⇒ `("Team 1 Victory!", "YOU WON")`
///   - `!has_local_team1 && has_local_team2` ⇒ `("Team 1 Victory!", "YOU lOST")`（小写 `l`）
///   - `has_local_team1 == has_local_team2`（旁观 / 回放 / 本机双人热座）⇒ `("Team 1 Victory!", "")`
/// * `GraphwarGameResult::Team2`（Team2 胜）：对称；
/// * `GraphwarGameResult::Draw`（平局）⇒ `("Tie!", "YOU DID NOT WIN")`。
```

### `L2774` — inline: `VICTORY_TEXTS[2]`

```rust
// "YOU WON"
```

### `L2776` — inline: `VICTORY_TEXTS[4]`

```rust
// "YOU lOST"
```

### `L2780` — inline: `(VICTORY_TEXTS[0], self_text)`

```rust
// "Team 1 Victory!"
```

### `L2784` — inline: `VICTORY_TEXTS[2]`

```rust
// "YOU WON"
```

### `L2786` — inline: `VICTORY_TEXTS[4]`

```rust
// "YOU lOST"
```

### `L2790` — inline: `(VICTORY_TEXTS[1], self_text)`

```rust
// "Team 2 Victory!"
```

### `L2792` — inline: `GraphwarGameResult::Draw => (VICTORY_TEXTS[5], VICTORY_TEXTS[3]),`

```rust
// ("Tie!", "YOU DID NOT WIN")
```

### `L2796–L2799` — trait EndGamePopUpHost

```rust
/// `GraphwarPlayScreenControl::update_end_game_pop_up` 所需的完整宿主能力。
///
/// 设计原则：本 trait 只提供节点查找、文案/可见性/贴图写入与 manager 只读查询，
/// 不重复任何胜负分支或槽位循环逻辑，Wave 2B 可直接为真实 Godot 场景树实现本 trait。
```

### `L2801` — type Node: Copy
- Scope: `trait EndGamePopUpHost`

```rust
/// 节点句柄。
```

### `L2803` — type Texture: Copy
- Scope: `trait EndGamePopUpHost`

```rust
/// 贴图句柄。
```

### `L2806` — fn get_node_by_name_rec(&mut self, name: &str) -> Option<Self::Node>
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarNodes::get_node_by_name_rec`。
```

### `L2808` — fn get_child_icon(&mut self, container: Self::Node, name: &str) -> Option<Self::Node>
- Scope: `trait EndGamePopUpHost`

```rust
/// 在指定容器子树内按名查找图标子节点（`SkinIcon` / `FaceIcon` / `HatIcon`）。
```

### `L2813` — fn set_label_text(&mut self, label: Self::Node, text: &str)
- Scope: `trait EndGamePopUpHost`

```rust
/// `Label::set_text`。
```

### `L2815` — fn set_visible(&mut self, node: Self::Node, visible: bool)
- Scope: `trait EndGamePopUpHost`

```rust
/// `CanvasItem::set_visible`。
```

### `L2817` — fn clear_texture(&mut self, node: Self::Node)
- Scope: `trait EndGamePopUpHost`

```rust
/// `Object::call(node, "set_texture", [Variant::nil()])`（清空 1..=10 槽旧贴图）。
```

### `L2819` — fn call_set_texture(&mut self, node: Self::Node, texture: Self::Texture)
- Scope: `trait EndGamePopUpHost`

```rust
/// `Object::call(node, "set_texture", [texture.to_variant()])`。
```

### `L2821` — fn has_cached_texture(&self, kind: VictoryTextureKind, entity_id: u32) -> bool
- Scope: `trait EndGamePopUpHost`

```rust
/// 皮肤/脸/帽贴图缓存是否有该实体记录。
```

### `L2823` — fn get_texture(&mut self, kind: VictoryTextureKind, entity_id: u32) -> Option<Self::Textur...
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarTextureLoader::get_*_texture`。
```

### `L2825` — fn empty_set_texture(&mut self) -> Option<Self::Texture>
- Scope: `trait EndGamePopUpHost`

```rust
/// `TextureLoader` 中的 `empty_set.svg` 贴图（平局图标）。
```

### `L2828` — fn team_overview(&self) -> TeamOverview
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarDrawUtil::get_team_overview`。
```

### `L2830` — fn game_result(&self) -> Option<GraphwarGameResult>
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarGameStateManager` 的胜负结果，未定时为 `None`。
```

### `L2832` — fn player_ids(&self) -> Vec<u32>
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarPlayerManager` 玩家 id 列表。
```

### `L2834` — fn all_position_entity_ids(&self) -> Vec<u32>
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarPlanePosManager::get_all_positions()` 实体 id 列表（用于无玩家匹配时的靶子兜底）。
```

### `L2836` — fn team_of(&self, entity_id: u32) -> Option<u8>
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarTeamManager::get_team(entity_id)`（`Some(0)`=Team1，`Some(1)`=Team2，`None`=2）。
```

### `L2840` — struct EndGamePopUpResult

```rust
/// `update_end_game_pop_up` 执行结果摘要（供调用方与外部真值测试校验）。
```

### `L2843` — `struct EndGamePopUpResult`

```rust
/// 写入 `TeamVictoryLabel` 的文本。
```

### `L2845` — `struct EndGamePopUpResult`

```rust
/// 写入 `SelfVictoryLabel` 的文本（旁观/回放/双人热座为 `""`）。
```

### `L2847` — `struct EndGamePopUpResult`

```rust
/// 复位清理的 `VictoryPlayerContainer1..=10` 槽位数（恒为 10）。
```

### `L2849` — `struct EndGamePopUpResult`

```rust
/// 已填充的 `(entity_id, slot_index)` 列表（1 基槽位序号）。
```

### `L2851` — `struct EndGamePopUpResult`

```rust
/// 是否触发了 `PlanePosManager::get_all_positions()` 兜底循环（例如纯靶子关 Team2 获胜）。
```

### `L2853` — `struct EndGamePopUpResult`

```rust
/// 是否调用了 `add_tie_icon`。
```

### `L2930–L2936` — fn add_tie_icon<S>(&self, sink: &mut S) -> bool
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `GraphwarPlayScreenControl::add_tie_icon`（Linux `0x3d9000` / arm64 + Win COFF 实证）。
///
/// 1. 查找 `VictoryPlayerContainer1` 及其子节点 `SkinIcon`；
/// 2. 将 `VictoryPlayerContainer1` 设为可见（`set_visible(true)`）；
/// 3. 对 `SkinIcon` 调用 `set_texture(empty_set.svg)`。
///
/// 档位：**观测**。
```

### `L2956–L2967` — fn update_end_game_pop_up<H>(&self, host: &mut H) -> Option<EndGamePopUpResult>
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `GraphwarPlayScreenControl::update_end_game_pop_up`（Linux `0x3da130` / arm64 + Win COFF 实证）。
///
/// 逐段与原版二进制等价（**观测**）：
/// 1. 取 `TeamVictoryLabel` 与 `SelfVictoryLabel`；
/// 2. 读取 `team_overview` 和胜负结果，未定时返回，已定时写入两条文案。
/// 3. 复位槽位 `1..=10`：`set_visible(false)` 并清空 `SkinIcon`/`FaceIcon`/`HatIcon` 贴图
///    （原版**不**修改 `custom_minimum_size`，不存在仿制品的 `SLOT_ROW_FRACTION`）；
/// 4. 遍历 `PlayerManager`：将属于胜方的玩家按 `1, 2, ...` 顺序写入 `add_player_victory_icon`；
///    若为平局（`Draw`）则立即调 `add_tie_icon` 并返回；
/// 5. 若第 4 步未写入任何玩家（例如纯打靶关 Team2 获胜或空玩家表回放），回退遍历
///    `PlanePosManager::get_all_positions()`，找到首个匹配实体写入 `add_player_victory_icon`
///    （或平局时 `add_tie_icon`）后立即结束。
```

### `L2980` — `impl GraphwarPlayScreenControl > fn update_end_game_pop_up<H>(&self, host: &mut H) -> Option<EndGamePopUpResult>`

```rust
// Linux 0x3da2e9 → 0x1bea50[3] → 0x3daea6 直接归还借用并返回。
```

### `L2986` — `impl GraphwarPlayScreenControl > fn update_end_game_pop_up<H>(&self, host: &mut H) -> Option<EndGamePopUpResult>`

```rust
// 复位槽位 1..=10：隐藏容器并将三层图标贴图置 nil（不改 custom_minimum_size）。
```

### `L3009` — `impl GraphwarPlayScreenControl > fn update_end_game_pop_up<H>(&self, host: &mut H) -> Option<EndGamePopUpResult>`

```rust
// 循环 1：遍历 PlayerManager。
```

### `L3049` — `impl GraphwarPlayScreenControl > fn update_end_game_pop_up<H>(&self, host: &mut H) -> Option<EndGamePopUpResult>`

```rust
// 循环 2：PlayerManager 中未命中任何胜方玩家时，回退至 PlanePosManager（例如打靶关 Team2 胜）。
```

### `L3094–L3096`

```rust
// ---------------------------------------------------------------------------
// 15. `process`（Linux `0x3dcbb0` / arm64 + Win COFF 完整 4 段还原）
// ---------------------------------------------------------------------------
```

### `L3098` — enum PlayPauseIcon

```rust
/// `PlayPauseButton` 的目标图标状态（`process` C 段）。档位：**观测**。
```

### `L3101` — `enum PlayPauseIcon`

```rust
/// 暂停态（`tick_override_nanos == 1_000_000_000`）⇒ 显示 `play_option.svg`（`TextureLoader+0x250`）。
```

### `L3103` — `enum PlayPauseIcon`

```rust
/// 播放态 ⇒ 显示 `pause_option.svg`（`TextureLoader+0x240`）。
```

### `L3107–L3113` — fn format_timer_label(

```rust
/// `process` A 段：`TimerLabel` 格式化（**逐位**验证 `core::fmt` 模板）。
///
/// * `end_of_turn_tick == Some(end)` ⇒ `rem = end.saturating_sub(now_tick)`，
///   `format!("{:02}:{:02}", rem / 3600, (rem / 60) % 60)`（向下取整，解释了 3m 首刻即显示 `02:59`）；
/// * `end_of_turn_tick == None` 且 `turn_limit == Some(limit)` ⇒
///   `format!("{:^5}", limit.saturating_sub(turn_count))`（居中宽 5，空格填充）；
/// * 两者皆 `None`（无限时且无回合上限）⇒ `"     "`（**5 个 ASCII 空格**，非空串）。
```

### `L3133` — fn play_pause_is_paused(tick_override_nanos: u32) -> bool

```rust
/// `process` C 段：由 `GraphwarTickHandler+0x28` 的纳秒覆盖哨兵判断是否处于暂停态。档位：**观测**。
```

### `L3138–L3143` — fn y_button_disabled_for_function_mode(function_mode: u8) -> bool

```rust
/// `process` D 段：`YButton` 的禁用判据（`function_mode ^ 1`）。
///
/// * `function_mode == 0`（`NormalFunction`）⇒ `disabled = true`；
/// * `function_mode == 1`（`DiffEqFunction`）⇒ `disabled = false`（允许输入 `y`）。
///
/// 档位：**观测**（驳斥仿制客户端恒定禁用的旧实现）。
```

### `L3148–L3149` — fn rgb_to_entry_color(rgb: Option<[u8; 3]>) -> [f32; 4]

```rust
/// `process` B 段：将 `ColorManager` 的 RGB 三字节转为 Godot `Color` 浮点四元组；
/// 缺省色为 `(50/255, 50/255, 50/255, 1.0)`。档位：**观测**。
```

### `L3162` — trait PlayScreenProcessHost

```rust
/// `GraphwarPlayScreenControl::process` 所需的完整宿主能力（涵盖 A/B/C/D 四段）。
```

### `L3164` — type Label: Copy
- Scope: `trait PlayScreenProcessHost`

```rust
/// `ViewFunctionsLabel` 句柄。
```

### `L3167` — fn has_game_client(&self) -> bool
- Scope: `trait PlayScreenProcessHost`

```rust
/// `[backend+0x1e0] != 0`：当前是否存在活跃的 `GraphwarGameClient`。
```

### `L3170–L3171` — fn now_tick(&self) -> u32
- Scope: `trait PlayScreenProcessHost`

```rust
// --- Section A: TimerLabel ---
/// `GraphwarTickHandler` 当前整数 tick（`+0x40`）。
```

### `L3173` — fn end_of_turn_tick(&self) -> Option<u32>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarTurnManager::get_end_of_turn_tick()`。
```

### `L3175` — fn turn_limit(&self) -> Option<u32>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarGameStateManager` 回合上限（`+0xc8` 标志 + 数值）。
```

### `L3177` — fn turn_count(&self) -> u32
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarGameStateManager` 已进行回合数。
```

### `L3179` — fn set_timer_text(&mut self, text: &str)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `TimerLabel::set_text`。
```

### `L3182–L3183` — fn game_state(&self) -> u8
- Scope: `trait PlayScreenProcessHost`

```rust
// --- Section B: ViewFunctionsLabel ---
/// `GraphwarGameStateManager` 当前状态字节（`2` = `WaitingForFunctions`）。
```

### `L3185` — fn function_mode(&self) -> u8
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarModeManager+0x1a`（`0` = `NormalFunction`，`1` = `DiffEqFunction`）。
```

### `L3187` — fn current_turn_soldiers(&self) -> Vec<u32>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarTurnManager::get_current_turn_soldiers()`。
```

### `L3189` — fn soldier_owner(&self, soldier_id: u32) -> Option<u32>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarSoldierManager` 士兵所属玩家 id。
```

### `L3191` — fn function_text(&self, soldier_id: u32) -> Option<String>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarFunctionManager::get_function_text(soldier_id)`。
```

### `L3193` — fn player_name(&self, player_id: u32) -> Option<String>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarNameManager` 玩家名字。
```

### `L3195` — fn player_color(&self, player_id: u32) -> Option<[u8; 3]>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarColorManager` 玩家颜色（RGB 三字节）。
```

### `L3197` — fn function_history(&self) -> &[crate::function_history_recorder::FunctionData]
- Scope: `trait PlayScreenProcessHost`

```rust
/// `FunctionHistoryRecorder` 历史列表（`process` 以**逆序**遍历）。
```

### `L3200` — fn view_functions_label(&mut self) -> Self::Label
- Scope: `trait PlayScreenProcessHost`

```rust
/// `ViewFunctionsLabel` 节点句柄。
```

### `L3202` — fn rich_text_clear(&mut self, label: Self::Label)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::clear`。
```

### `L3204` — fn rich_text_push_color(&mut self, label: Self::Label, color: [f32; 4])
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::push_color`。
```

### `L3206` — fn rich_text_get_size(&mut self, label: Self::Label) -> (f32, f32)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `Control::get_size`。
```

### `L3208` — fn rich_text_push_font_size(&mut self, label: Self::Label, size: i32)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::push_font_size`。
```

### `L3210` — fn rich_text_push_outline_size(&mut self, label: Self::Label, size: i32)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::push_outline_size`。
```

### `L3212` — fn rich_text_push_outline_color(&mut self, label: Self::Label, color: [f32; 4])
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::push_outline_color`。
```

### `L3214` — fn rich_text_append_text(&mut self, label: Self::Label, text: &str)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::append_text`。
```

### `L3216` — fn rich_text_pop(&mut self, label: Self::Label)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::pop`。
```

### `L3219–L3220` — fn tick_override_nanos(&self) -> u32
- Scope: `trait PlayScreenProcessHost`

```rust
// --- Section C: PlayPauseButton ---
/// `GraphwarTickHandler+0x28` 覆盖纳秒值（`1_000_000_000` 表示暂停）。
```

### `L3222` — fn current_play_pause_icon(&self) -> Option<PlayPauseIcon>
- Scope: `trait PlayScreenProcessHost`

```rust
/// 当前 `PlayPauseButton` 上显示的图标态（若相同则不重复调用 `set_button_icon`）。
```

### `L3224` — fn set_play_pause_icon(&mut self, icon: PlayPauseIcon)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `PlayPauseButton::set_button_icon`。
```

### `L3227–L3228` — fn y_button_is_disabled(&self) -> bool
- Scope: `trait PlayScreenProcessHost`

```rust
// --- Section D: YButton ---
/// `YButton::is_disabled()`。
```

### `L3230` — fn set_y_button_disabled(&mut self, disabled: bool)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `YButton::set_disabled(disabled)`。
```

### `L3234` — struct ProcessReport

```rust
/// 单帧 `GraphwarPlayScreenControl::process` 的执行摘要（诊断/测试观测用）。
```

### `L3237` — `struct ProcessReport`

```rust
/// 是否越过了 `[backend+0x1e0] != 0` 闸门。
```

### `L3239` — `struct ProcessReport`

```rust
/// A 段写入 `TimerLabel` 的文本。
```

### `L3241` — `struct ProcessReport`

```rust
/// B 段是否因脏闸门触发了 `ViewFunctionsLabel` 刷新。
```

### `L3243` — `struct ProcessReport`

```rust
/// B 段追加的待开火条目数（`WaitingForFunctions`）。
```

### `L3245` — `struct ProcessReport`

```rust
/// B 段逆序追加的历史条目数（`FunctionHistoryRecorder`）。
```

### `L3247` — `struct ProcessReport`

```rust
/// C 段是否更新了 `PlayPauseButton` 图标。
```

### `L3249` — `struct ProcessReport`

```rust
/// D 段是否更新了 `YButton.disabled`。
```

### `L3304–L3314` — fn process<H>(&mut self, host: &mut H) -> ProcessReport
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `GraphwarPlayScreenControl::process`（Linux `0x3dcbb0` / arm64 + Win COFF 实证）。
///
/// 以 `[backend+0x1e0] != 0` 为总闸门，顺序执行四段同步：
/// * **A 段 `TimerLabel`**：`{:02}:{:02}` / `{:^5}` / `"     "`（5 空格）；
/// * **B 段 `ViewFunctionsLabel`**：脏闸门（事件脏 / 状态变更 / 开关脏 / `refresh_tick` 到点）→
///   清空标签 → 若 `view_functions == true`，先在 `WaitingForFunctions(2)` 下追加当前回合士兵函数，
///   再在**所有状态**下逆序遍历 `FunctionHistoryRecorder` 追加历史函数；
/// * **C 段 `PlayPauseButton`**：依据 `tick_override_nanos == 1_000_000_000` 切换播放/暂停图标；
/// * **D 段 `YButton`**：依据 `ModeManager+0x1a` 同步 `set_disabled(function_mode ^ 1)`。
///
/// 档位：**观测**（A 段格式串为**逐位**；`refresh_tick` 写点为**未知**）。
```

### `L3325` — `impl GraphwarPlayScreenControl > fn process<H>(&mut self, host: &mut H) -> ProcessReport`

```rust
// --- Section A: TimerLabel ---
```

### `L3336` — `impl GraphwarPlayScreenControl > fn process<H>(&mut self, host: &mut H) -> ProcessReport`

```rust
// --- Section B: ViewFunctionsLabel ---
```

### `L3375` — `impl GraphwarPlayScreenControl > fn process<H>(&mut self, host: &mut H) -> ProcessReport`

```rust
// 在所有状态下逆序遍历 FunctionHistoryRecorder。
```

### `L3390` — `impl GraphwarPlayScreenControl > fn process<H>(&mut self, host: &mut H) -> ProcessReport`

```rust
// --- Section C: PlayPauseButton ---
```

### `L3401` — `impl GraphwarPlayScreenControl > fn process<H>(&mut self, host: &mut H) -> ProcessReport`

```rust
// --- Section D: YButton ---
```

### `L3412–L3414`

```rust
// ---------------------------------------------------------------------------
// 16. 实时 Godot 宿主接缝（Wave 2B 挂载用，仅 `gdext-bindings` 启用）
// ---------------------------------------------------------------------------
```

### `L3416–L3417` — mod godot_host

```rust
/// `GraphwarPlayScreenControl` 的实时 Godot 宿主实现（非 `GodotClass`；原版由
/// `GraphwarRootNode` 以 `Rc<RefCell<GraphwarPlayScreenControl>>` 持有）。
```

### `L3435` — fn find_node_rec(root: &Gd<Node>, name: &str) -> Option<Gd<Node>>
- Scope: `mod godot_host`

```rust
/// 在子树内按节点名深度优先查找（与原版 `GraphwarNodes::get_node_by_name_rec` 同语义）。
```

### `L3451` — struct PlayScreenButtonTextures
- Scope: `mod godot_host`

```rust
/// 供按钮图标刷新使用的贴图组（由 `GraphwarTextureLoader` 提供）。
```

### `L3454` — `mod godot_host > struct PlayScreenButtonTextures`

```rust
/// `(hide_names, view_names)` 对应 `show_names = false / true`。
```

### `L3456` — `mod godot_host > struct PlayScreenButtonTextures`

```rust
/// `(view_recent_functions, view_all_functions)` 对应 `view_functions = false / true`。
```

### `L3458` — `mod godot_host > struct PlayScreenButtonTextures`

```rust
/// `(pause_option, play_option)` 对应 `paused = false / true`。
```

### `L3460` — `mod godot_host > struct PlayScreenButtonTextures`

```rust
/// 平局图标 `res://empty_set.svg`。
```

### `L3465` — fn from_texture_loader(
- Scope: `mod godot_host > impl PlayScreenButtonTextures`

```rust
/// 从已初始化的 `GodotTextureLoader` 填充全部对局控件贴图句柄。
```

### `L3487` — struct PendingFunctionEntry
- Scope: `mod godot_host`

```rust
/// `WaitingForFunctions` 阶段单条待开火士兵函数快照（供 `process_snapshot` B 段使用）。
```

### `L3495` — struct PlayScreenFrameSnapshot
- Scope: `mod godot_host`

```rust
/// 供 `GodotPlayScreenHost::process_snapshot` 驱动核心 4 段 `process` 的帧快照。
```

### `L3512` — struct GodotPlayScreenHost
- Scope: `mod godot_host`

```rust
/// 绑定到 `play_screen.tscn`（及可选 `endgame_pop_up.tscn`）真实节点的宿主。
```

### `L3514` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// 核心状态机（144 B 控制器语义）。
```

### `L3516` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `PlayScreen` 根节点。
```

### `L3518` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// 可选 `EndGamePopUp` 根节点（平局/胜负弹窗节点查找起点）。
```

### `L3520` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `TimerLabel`。
```

### `L3522` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `ViewFunctionsLabel`（`z_index = 10`）。
```

### `L3524` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `ViewFunctionButton`。
```

### `L3526` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `ShowNames`。
```

### `L3528` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `PlayPauseButton`。
```

### `L3530` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `YButton`。
```

### `L3532` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// 按钮与平局贴图句柄。
```

### `L3537–L3538` — fn bind_from_play_screen(
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 从已挂载的 `PlayScreen` 节点树构造宿主，设置 `ViewFunctionsLabel.z_index = 10`，
/// 清空场景占位文本并按初始状态同步 `ShowNames` / `ViewFunctionButton` 图标。
```

### `L3583` — fn set_end_game_pop_up(&mut self, popup: Gd<Control>)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 更新 `EndGamePopUp` 节点引用（若挂接时弹窗后创建）。
```

### `L3588` — fn show_names(&self) -> bool
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 当前名字显示开关状态。
```

### `L3593` — fn view_functions(&self) -> bool
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 当前二态函数历史开关状态。
```

### `L3598` — fn on_function_event(&mut self)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 标记函数信息/开火事件脏位，触发下一帧 `ViewFunctionsLabel` 刷新。
```

### `L3603` — fn reset_for_match(&mut self)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 新开局/退局时复位 `ViewFunctionsLabel` 与状态脏位。
```

### `L3613` — fn set_replay_buttons(&mut self, replay: bool) -> usize
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 切换 5 个回放/对局布局节点可见性（直接调用 `CanvasItem::set_visible`）。
```

### `L3626` — fn clear_view_functions_label(&mut self)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 清空 `ViewFunctionsLabel`。
```

### `L3634` — fn append_debug_text(&mut self, text: String)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 根节点输出保存结果时，与函数记录共用同一个 RichTextLabel。
```

### `L3642` — fn toggle_names(&mut self) -> bool
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 切换名字显示并同步 `ShowNames` 图标。
```

### `L3653` — fn toggle_view_functions(&mut self) -> bool
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 切换函数历史面板（二态 `bool`）并同步 `ViewFunctionButton` 图标与脏标记。
```

### `L3664` — fn add_tie_icon(&mut self) -> bool
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 在 `EndGamePopUp` 上执行 `add_tie_icon`。
```

### `L3678–L3679` — fn update_end_game_pop_up<F>(
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 在真实的 `EndGamePopUp` 节点树上执行完整 `update_end_game_pop_up`（重置 1..=10 槽、
/// 写入胜负横幅与胜利者/靶子/平局图标，零逻辑重复）。
```

### `L3707–L3708` — fn process_snapshot(&mut self, snapshot: &PlayScreenFrameSnapshot) -> ProcessReport
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 驱动核心 4 段 `GraphwarPlayScreenControl::process`（A `TimerLabel` /
/// B `ViewFunctionsLabel` / C `PlayPauseButton` / D `YButton`）落地至真实 Godot 节点。
```

### `L3719` — fn set_timer_text(&mut self, text: &str)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 写入 `TimerLabel`。
```

### `L3724` — fn sync_play_pause_icon(&mut self, icon: PlayPauseIcon)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 同步 `PlayPauseButton` 图标（与当前图标一致时跳过）。
```

### `L3741` — fn sync_y_button_disabled(&mut self, disabled: bool)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 同步 `YButton.disabled`。
```

### `L4066–L4067` — struct GodotEndGamePopUpHost<F>
- Scope: `mod godot_host`

```rust
/// 将真实 `EndGamePopUp` 节点树适配为 [`super::EndGamePopUpHost`]，供 Wave 2B 直接调用
/// `core.update_end_game_pop_up(&mut host)`，零逻辑重复。
```
