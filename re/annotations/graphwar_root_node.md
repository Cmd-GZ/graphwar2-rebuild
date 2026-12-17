# Reverse-Engineering Annotations: `src/graphwar_root_node.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_root_node.rs`)
- **Current location**: `src/graphwar_root_node.rs`
- **Migrated comment lines**: 1068 full-line comments (570 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L40`

```rust
//! `graphwar_root_node.rs` —— 主场景节点（原版 **23 个可归属函数**，`fixtures/module_funcs.tsv`）。
//!
//! # 这个模块是什么
//!
//! 主场景根节点在 `INode::init` 内初始化玩家档案、后端、关卡表与贴图加载器。
//! `ready` 收集屏幕并挂载控制器。逐帧驱动、命令处理和广告显隐都在 Rust 端。
//!
//! # 地址约定
//!
//! 本文件一律用 **ELF vaddr**（`objdump` 打印的地址）。Ghidra / REA 地址 = 本文件地址
//! `+ 0x100000`（**只加一次**）。
//!
//! # 证据档位（`AGENTS.md` §0 第 3 条的四个档）
//!
//! * **逐位** —— 与真二进制**逐字节**相同。本文件够这一档的是 `.rodata` 字面量本身
//!   （每个屏名 / 命令键的字节都读回来比对过，地址由 [`Screen::addr`] /
//!   [`Command::evidence`] 给出）。
//! * **观测** —— 能指到具体指令地址（长度立即数、`mov $imm`、`call`/`jmp` 落点）。
//! * **推断** —— 有依据但没证，**每条都写明缺什么证据**。
//! * **未知** —— 没解出来；文件末尾「未知清单」逐条登记。
//!
//! ⚠️ `cargo test` 全绿只是**回归保护**，不构成复原证据（§0 第 2 条）。
//!
//! # 函数清单与已解出的角色
//!
//! | vaddr | 本文件记号 | 已解出的角色 | 档位 |
//! |---|---|---|---|
//! | `0x3a22f0` | [`FN_CONSTRUCT`] | `INode::init` 构造及共享句柄 | 观测 |
//! | `0x3a2e10` | [`FN_READY`] | `INode::ready` 取 3 个 holder 节点 | 观测 |
//! | `0x3a5760` | [`FN_STATE_MACHINE`] | 逐帧/事件状态机（Ghidra 把大量内联合成一个函数） | 部分观测 |
//! | `0x3af700` | [`FN_SCREEN_GET`] | 按名字在屏表里查节点（hashbrown 查找内联体） | 观测 |
//! | `0x3af850` | [`FN_SHOW_SCREEN`] | **按名字切屏**：屏表逐项 `set_visible(name == 目标)` + 广告 create/destroy | 观测 |
//! | `0x3afcf0` | [`FN_CHECK_SAVE_LEVEL`] | `check_save_level` 战役进度保存条件 | 观测 |
//! | `0x3b0830` | [`FN_COMMAND_BUS`] | 命令总线：小写命令键 → 动作；写 `[+0x1704]` | 观测 |
//!
//! 逐函数规格在 `docs/16-client.md` §15（屏表 §15.2、字段表 §15.3、`_ready` §15.4、
//! 广告闸门 §15.5、命令总线 §15.6、状态机 §15.7、
//! **实现侧补充与四条更正 §15.10**）。
//!
//! `gdext-bindings` 配置包括实际 Godot 节点类。自测入口位于 `_scaffold`，玩家构建不注册。
```

### `L2713–L2777`

```rust
//! 主场景实例从回收场景中读取 ScreensControl、IAP_holder 和 Ad_holder。
//! `tools/root_init_oracle.py` 核对初始化顺序和 Rc 共享关系。Linux 行号锚包括
//! `process 0x3a5760` → `src/graphwar_root_node.rs:635:22`，`ready 0x3a2e10` →
//! `:1302:9`，`purchase_confirmed 0x3afe90` → `:868:35`，`purchase_denied 0x3afb00` → `:892:35`。
//!
//! 单独实例化节点的开发检查还使用 `RootWiring::assemble_demo`。真实场景在找到
//! ScreensControl 后直接收集子屏。联网和战役各自通过客户端构造并持有模块表。
//!
//! # 基类：`Node`（**观测**）
//!
//! arm64 2.0.60 的 `.symtab` 直接把基类写进了符号：
//!
//! ```text
//! <GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::ready
//! <GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::process
//! ```
//!
//! ⇒ 基类 = `Node`、且**覆写了 `ready` 与 `process`**（这两条都不是猜的）。
//! 12 个类的同一份对照表见 `docs/16-client.md` 本轮新增的那一节。
//!
//! # 换基类要改什么（本批三个类的实测结论）
//!
//! `Node` 用 `impl INode`、`VBoxContainer` 用 `impl IVBoxContainer`、`Control` 用 `impl IControl`
//! —— **只有那个块要改**（trait 名 + `Base<T>` 类型 + `init` 的参数类型，共 3 处）。
//! `#[godot_api] impl 类名 { #[func] … #[export] … }` 与基类**无关**，一个字都不用改。
//!
//! # 怎么打开
//!
//! ```text
//! cargo build --release --features gdext-bindings
//! cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
//! godot --headless --path client --import
//! godot --headless --path client --script res://tools/base_classes_check.gd
//! ```
//!
//! # 暴露给 GDScript 的契约
//!
//! ```text
//! GraphwarRootNode : Node
//!
//!   build_scene_graph() -> int     # 幂等；建 3 个 holder + 15 个屏 + N 个 module 占位
//!   holder_names() -> PackedStringArray
//!   screen_count() -> int
//!   screen_names() -> PackedStringArray
//!   show_screen(name) -> int       # 跑一遍 0x3af850 的决策表，返回写了多少次 set_visible
//!   visible_screens() -> PackedStringArray
//!   set_screen_visible(name, visible) -> bool
//!   deferred_log() -> PackedStringArray    # create_ad_view / destroy_ad_view 的调用顺序
//!   ad_holder_present() -> bool
//!   ads_enabled() -> bool                  # 观察 GraphwarAdSwitch
//!   purchase_confirmed() / purchase_denied() -> void   # 写 +0x18
//!   manager_slot_count() -> int
//!   ready_call_count() / process_call_count() -> int
//!
//!   # ---- §42 真装配（容器侧）----
//!   wiring_done() -> bool                         # 容器已经装好（build_scene_graph 会做）
//!   container_module_count() -> int               # 容器里几个模块（= HashMap.len()）
//!   container_module_names() -> PackedStringArray # **按类型查成立**的那几个，注册序
//!   container_has_module(type_name) -> bool       # 按 TypeId 查（不是按数量）
//!   container_game_state_soldiers() -> int        # 取回 GameStateManager 再读（士兵数）
//!   container_turn_manager_soldiers(player_id) -> int
//!   container_player_manager_players() -> int
//!   module_slot_status(type_name) -> String       # "assembled" / "placeholder" / "unknown"
//!   wired_manager_count() -> int                  # 按类型查成立的个数（= 3）
//! ```
```

## Item & Inline Reverse-Engineering Comments

### `L42–L44`

```rust
// ---------------------------------------------------------------------------
// 1. 地址锚点
// ---------------------------------------------------------------------------
```

### `L46–L51` — const MODULE_FUNCS: [u64; 23] = [

```rust
/// 原版 `graphwar_root_node.rs` 的 23 个可归属函数（`fixtures/module_funcs.tsv`，
/// 判据 = `panic::Location` 里带本模块路径的函数）。
///
/// 档位：**观测**（`docs/16-client.md` §15.1 的清单；本轮逐条核对了入口字节）。
///
/// ⚠️ 构造器 [`FN_CONSTRUCT`] **不在**这 23 条里（它没有 panic 锚），单列。
```

### `L78–L85` — const FN_CONSTRUCT: u64 = 0x3a_22f0

```rust
/// 构造/装配函数入口（`docs/16-client.md` §15.1：`0xb20` 字节，含 EH 冷路径）。
///
/// 档位：**观测**（入口字节 + `ret` @`0x3a2bab` + 冷路径 `ud2` @`0x3a2c08`，
/// 冷路径一直铺到下一个函数入口 `0x3a2e10`）。
///
/// `tools/root_init_oracle.py` 从入口执行至返回。rdi 为结果缓冲，rsi 指向
/// 24 字节基类句柄（`0x3a2a45..0x3a2a54` 复制到 `+0x1620`）。Android `0x399dd0`
/// 和两份 Mac 同名符号均为 `<GraphwarRootNode as INode>::init`。
```

### `L88–L89` — const FN_READY: u64 = 0x3a_2e10

```rust
/// `INode::ready`。Linux 行号锚 `src/graphwar_root_node.rs:1302`，
/// Android 符号表和 macOS `0x12b240 / 0x16cde4` 均保留 trait 与方法名。
```

### `L92–L94` — const FN_STATE_MACHINE: u64 = 0x3a_5760

```rust
/// 逐帧 / 事件状态机总入口。档位：**部分观测**（`20288` 字节、`339` 条比较、
/// `64` 个直接调用目标；Ghidra 当成**一个**函数，很可能就是 `_process` 级入口 + 大量内联，
/// 不是「一个业务函数」）。
```

### `L97–L103` — const FN_SCREEN_GET: u64 = 0x3a_f700

```rust
/// 按名字在屏表里查节点并置可见（`GraphwarRootNode::show_pop_up`，**不隐藏其它屏**，叠层弹窗模型）。
/// 保留旧常量名 `FN_SCREEN_GET` 兼容既有测试，同时提供真名别名 [`FN_SHOW_POP_UP`]。档位：**观测**。
///
/// 判据：`cmpq $0x0,0x18(%rdi)`（表空闸门）@`0x3af70e` → `call 0x47daa0`（求哈希）
/// @`0x3af729` → `and` 掩码 @`0x3af75b` → `pcmpeqb` 探测 @`0x3af768`。
/// 屏表指针出现在 `0x3b2d61`（`add $0x1638,%rbx`）+ 调用 `0x3b2d77`
/// `("AddBotPopUp", 11)`，以及尾调用 `0x3b377c`/`0x3b37a3`。
```

### `L106` — const FN_SHOW_POP_UP: u64 = FN_SCREEN_GET

```rust
/// [`FN_SCREEN_GET`] 的真名别名：`GraphwarRootNode::show_pop_up`（叠层显示弹窗，不隐藏底层基础屏）。
```

### `L109–L115` — const FN_SHOW_SCREEN: u64 = 0x3a_f850

```rust
/// **切屏**：按名字决定屏表里每个节点的可见性，并对 `PlayScreen` 额外
/// `call_deferred("create_ad_view" | "destroy_ad_view")`。
///
/// 档位：**观测**（控制流、字面量、长度立即数逐条见 [`ScreenSwap`]）。
///
/// Linux 的屏表遍历入口。Android 同名入口是 `0x3a5ea8`，其中的 `0x3a6038`
/// 调用 `Object::call_deferred`。两种映像的地址分别见 `tools/screen_map_oracle.py`。
```

### `L118` — const FN_CHECK_SAVE_LEVEL: u64 = 0x3a_fcf0

```rust
/// `check_save_level` 检查战役存档条件，见 `0x3afd0a..0x3afdde`。
```

### `L121–L122` — const FN_COMMAND_BUS: u64 = 0x3b_0830

```rust
/// 命令总线：`fn(self, name: &str)`，`rdx` 是**长度**。档位：**观测**（键表见 [`Command`]；
/// 唯一入口 `0x3a6d7d`，在状态机 [`FN_STATE_MACHINE`] 的一个循环里）。
```

### `L125–L127`

```rust
// ---------------------------------------------------------------------------
// 2. 屏名表：15 个值（`docs/16-client.md` §15.2）
// ---------------------------------------------------------------------------
```

### `L129–L137` — enum Screen

```rust
/// 15 个界面屏名，与原版 `recovered-src/main.tscn` 中 `ScreensControl` 的 15 个子节点逐一对应
/// （7 个基础屏 + 8 个弹窗；`GraphwarRootNode::ready` 运行时遍历 `ScreensControl.get_children()`
/// 动态填入屏表）。
///
/// 更正旧误读：原版 `.rodata` 里 `ConfirmPlayExitPopUp` 是一个 20 字节连续字面量（曾被误拆为
/// `ConfirmPlay` + `ExitPopUp` 两槽）；第 15 槽是 `ChatPopUp`（`recovered-src/main.tscn` 中
/// `ScreensControl` 的子节点，由 `GraphwarSetupControl` 按名查找并切换显隐，同时也被
/// `GraphwarRootNode::show_screen` 统一隐藏）。
/// 档位：**逐位**（名字与 [`Screen::addr`] 处的 `.rodata` 字节逐字节相同；长度 = 字节数）。
```

### `L140` — `enum Screen`

```rust
/// `.rodata` `0x19fc70`，8 字节。
```

### `L142` — `enum Screen`

```rust
/// `0x19fcc0`，8 字节。
```

### `L144` — `enum Screen`

```rust
/// `0x19f380`，8 字节。
```

### `L146` — `enum Screen`

```rust
/// `0x1bda32`，9 字节。
```

### `L148–L149` — `enum Screen`

```rust
/// `0x1bd92b`，10 字节。**被单列处理**（见 [`ScreenSwap`]）：进入时（原不可见）拆广告，
/// 离开时（原可见）建广告。
```

### `L151` — `enum Screen`

```rust
/// `0x1bdaec`，11 字节。
```

### `L153` — `enum Screen`

```rust
/// `0x1bdb2f`，12 字节。
```

### `L155` — `enum Screen`

```rust
/// `0x1c39ee`，9 字节（`ScreensControl` 子节点；按钮切换由 `GraphwarSetupControl` 接管）。
```

### `L157` — `enum Screen`

```rust
/// `0x1bdaf7`，11 字节。
```

### `L159` — `enum Screen`

```rust
/// `0x1bdb02`，11 字节。
```

### `L161` — `enum Screen`

```rust
/// `0x1bdb0d`，20 字节（长度立即数 `0x14` = 20；原为单节点，非拆开的 `ConfirmPlay` + `ExitPopUp`）。
```

### `L163` — `enum Screen`

```rust
/// `0x1bdb21`，14 字节。
```

### `L165` — `enum Screen`

```rust
/// `0x1bda23`，15 字节。
```

### `L167` — `enum Screen`

```rust
/// `0x1bda3b`，12 字节。
```

### `L169` — `enum Screen`

```rust
/// `0x1bda73`，17 字节。
```

### `L173` — const ALL_SCREENS: [Screen; 15] = [

```rust
/// 全部 15 个屏（7 个基础屏 + 8 个弹窗，与 `recovered-src/main.tscn` 的 `ScreensControl` 子节点全集一致）。
```

### `L192–L195` — const SCREEN_TABLE: [(&str, u64, u32, Option<u64>); 15] = [

```rust
/// 屏名的对照表：`(名字, .rodata 地址, 字节长度, 本模块内长度立即数所在指令)`。
///
/// 第 4 项 `None`（仅 `ChatPopUp`）表示该屏由 `GraphwarSetupControl` 直接按名切换，
/// `GraphwarRootNode` 通过遍历 `ScreensControl.get_children()` 动态收进屏表。
```

### `L215` — fn name(self) -> &'static str
- Scope: `impl Screen`

```rust
/// 屏名（`.rodata` 里的 `&'static str` 原文）。档位：**逐位**。
```

### `L236–L237` — fn addr(self) -> u64
- Scope: `impl Screen`

```rust
/// 名字在 `.rodata` 里的地址（`.rodata` 的 vaddr == 文件偏移，可直接读字节对拍）。
/// 档位：**逐位**。
```

### `L258` — fn len(self) -> u32
- Scope: `impl Screen`

```rust
/// 字节长度（**不是** C 字符串长度：`.rodata` 里没有 NUL 结尾）。档位：**逐位**。
```

### `L279–L282` — fn len_immediate_site(self) -> Option<u64>
- Scope: `impl Screen`

```rust
/// 本模块代码里**用到的**长度立即数所在指令（`mov $len,%edx` 或 `%r8d`）。档位：**观测**。
///
/// 仅 `ChatPopUp` 为 `None`：它在 `GraphwarSetupControl` 内按名查找，在 `GraphwarRootNode` 中
/// 由 `ScreensControl.get_children()` 动态注册进屏表。
```

### `L303–L306` — fn from_name(name: &str) -> Result<Screen, UnknownScreenName>
- Scope: `impl Screen`

```rust
/// 名字 → 枚举。非法名字返回 [`UnknownScreenName`]，**不 panic**。
///
/// 理由：界面输入来自按钮的 `input_text`（`docs/16` §1 第 2 条），
/// 不在枚举里是**正常路径**，不是 bug。
```

### `L315–L316` — fn is_popup_by_name(self) -> bool
- Scope: `impl Screen`

```rust
/// 是否属于「弹窗」那一组（8 个叠层弹窗，均通过 `show_pop_up` / `set_visible(true)` 叠在基础屏上，
/// 并在调用 `show_screen` 时被统一隐藏）。档位：**观测**。
```

### `L352` — struct UnknownScreenName

```rust
/// 屏名不在 [`Screen`] 里的错误。零大小、`Copy`、不分配（名字由调用方持有）。
```

### `L364–L366`

```rust
// ---------------------------------------------------------------------------
// 3. `_ready()` 里取的节点（`0x3a2e10`）
// ---------------------------------------------------------------------------
```

### `L368–L370` — struct ReadyNode

```rust
/// `_ready()` 里的一个 `get_node`。
///
/// 档位：**观测**（三个 `lea` + 三个长度立即数 + 三个 `call 0x3acb00` 都能逐条对上）。
```

### `L373` — `struct ReadyNode`

```rust
/// `get_node` 的实参（节点路径的第一段）。
```

### `L375` — `struct ReadyNode`

```rust
/// 名字字面量在 `.rodata` 的地址。
```

### `L377` — `struct ReadyNode`

```rust
/// 名字的字节长度。
```

### `L379` — `struct ReadyNode`

```rust
/// `lea` 该字面量的指令地址。
```

### `L381` — `struct ReadyNode`

```rust
/// `mov $len,%r8d` 的指令地址。
```

### `L383` — `struct ReadyNode`

```rust
/// 取节点调用的地址（三个都调 `0x3acb00`）。
```

### `L387–L399` — const READY_NODES: [ReadyNode; 3] = [

```rust
/// `_ready()` 取的三个 holder 节点 —— **不是屏**，别混进 [`Screen`]。
///
/// 档位：**观测**。三个各被取**一次**：
/// * `ScreensControl`（14）= 屏控件的父节点；
/// * `IAP_holder`（10）= 内购持有者（`_ready` 里连 `purchase_confirmed` /
///   `purchase_denied` / `request_permissions_result` 一类信号）；
/// * `Ad_holder`（9）= 广告持有者，只经 [`FN_SHOW_SCREEN`] 使用。
///
/// ⚠️ **推断**：三者取出来之后 `upcast_ref` 到哪个类。同池的类型名有
/// `graphwarrust::graphwar_button::GraphwarButton`（`0x1c1c5a`，45 字节）、
/// `graphwarrust::graphwar_function_input::GraphwarFunctionInput`（`0x1c1c87`，60 字节）、
/// `graphwarrust::graphwar_ad_switch::GraphwarAdSwitch`（`0x1c1cc3`，50 字节）。
/// 缺的证据：`0x406250` 的第 2 实参没逐条解（§15.9 已登记为缺口）。
```

### `L427–L442` — const SCREENS_MAP_OFFSET: u64 = 0x1638

```rust
/// 屏表在 `self` 里的起始偏移。档位：**观测**（三个独立点互证）。
///
/// `tools/screen_map_oracle.py` 核对每桶的 24 字节 String 和 16 字节节点句柄，桶步长 **0x28 = 40 字节**，
/// 控制字节按 **16 个一组**遍历。相对 `+0x1638` 的字段：
///
/// | 相对 | 绝对 | 语义 | 判据（vaddr） |
/// |---|---|---|---|
/// | `+0x00` | `0x1638` | 控制字节指针 | `0x3af883`（`movdqa (%r15)`）；`0x3a57c8` 起的查找内联体 |
/// | `+0x08` | `0x1640` | bucket mask | `0x3af738`（`and %rsi,%rax`） |
/// | `+0x18` | `0x1650` | **条目数** | `0x3af8d7`（`dec %rbx; je`，当循环计数用）；`0x3a57ba`（`cmp qword,0`） |
/// | `+0x20` | `0x1658` | hasher | `0x3af71f`（`lea 0x20(%rdi),%rdi` → `call 0x47daa0`） |
///
/// ⚠️ 这正是 `docs/16` §15.5 旧读法要更正的地方：那里把 `[rdi+0x18]` 读成
/// 「`Option<Gd<AdHolder>>`，没有就返回」。但同一条 `dec %rbx` 把它当**循环计数**，
/// 而且 `0x3a57ba` 用**同一个偏移**判「屏表空」—— 两处一起看，它是**屏表长度**，
/// 广告持有者在第 4 实参的 `+8`。见 §15.10 更正 ③。
```

### `L445–L452` — const READY_POOL_LITERALS: [(&str, u64, u32); 8] = [

```rust
/// `_ready()` 用到的池字面量（`.rodata` `0x1bd956` 起**首尾相接**的一段）。档位：**观测**。
///
/// ⚠️ **推断**：各自角色。前四条是信号名（`connect` 口径的间接调用，但 `connect`
/// 用的 GOT 槽 `0x9bb030` 至今未定名，见 `docs/14` §9.2）；`VersionLabel` 更像节点名；
/// `process` 更像方法/属性名。缺的证据：该 GOT 槽的符号。
///
/// 最后两条**不是** `_ready` 用的，是切屏时的 `call_deferred` 方法名
/// （[`AD_VIEW_METHODS`]）—— 放在这里只因为它们与前面几条在同池相邻，方便一起对地址。
```

### `L464–L466`

```rust
// ---------------------------------------------------------------------------
// 4. 命令总线：12 条键（`0x3b0830`，`docs/16` §15.6）
// ---------------------------------------------------------------------------
```

### `L468–L471` — enum Command

```rust
/// 命令总线认识的一条键。档位：**观测**（逐条见 [`Command::evidence`]）。
///
/// 早期用于逐条定位字面量的子集。完整命令分类在 [`classify_button_command`]。
/// 按钮命令与传给 `show_screen` 的屏名属于两套键，见 `docs/16-client.md` §15.6。
```

### `L474` — `enum Command`

```rust
/// `"player_settings"`，15 字节。
```

### `L476` — `enum Command`

```rust
/// `"start_level"`，11 字节。
```

### `L478` — `enum Command`

```rust
/// `"multiplayer"`，11 字节。
```

### `L480` — `enum Command`

```rust
/// `"create_game"`，11 字节。
```

### `L482` — `enum Command`

```rust
/// `"toggle_mute"`，11 字节。
```

### `L484` — `enum Command`

```rust
/// `"exit_campaign"`，13 字节。
```

### `L486–L489` — `enum Command`

```rust
/// `"ask_exit_play"`，13 字节。
///
/// ⚠️ `docs/16` §15.6 的旧表写的是 `exit_ask_play` —— **词序反了**，
/// 立即数是 `"ask_exit"` + `"xit_play"`，见 §15.10 更正 ④。
```

### `L491` — `enum Command`

```rust
/// `"cancel_add_bot"`，14 字节。
```

### `L493` — `enum Command`

```rust
/// `"exit_lan_lobby"`，14 字节。
```

### `L495` — `enum Command`

```rust
/// `"cancel_join_ip"`，14 字节。
```

### `L497` — `enum Command`

```rust
/// `"add_bot"`，7 字节。
```

### `L499` — `enum Command`

```rust
/// `"join_ip"`，7 字节。
```

### `L503–L514` — struct CommandEvidence

```rust
/// 一条命令键的证据：两次「窗口比对」的指令地址。
///
/// 原版的比较写法很固定（**观测**）：
///
/// ```text
/// movabs $<前 8 字节>,%rax ; xor (%r12),%rax
/// movabs $<后 8 字节>,%rcx ; xor 0x<len-8>(%r12),%rcx
/// or %rax,%rcx ; je <命中>
/// ```
///
/// 第二个窗口的**偏移** `len-8` 把键长钉死了（两个窗口的并集正好覆盖整条键）。
/// 7 字节的键用 4 字节窗口，偏移 `len-4 = 3`。
```

### `L517` — `struct CommandEvidence`

```rust
/// 第一个窗口（`xor (%r12)` 之前的 `movabs`/`mov`）地址。
```

### `L519` — `struct CommandEvidence`

```rust
/// 第二个窗口（`xor 0x<offset>(%r12)` 之前的 `movabs`/`mov`）地址。
```

### `L521` — `struct CommandEvidence`

```rust
/// 第二个窗口在键字符串里的字节偏移：`>= 8` 字节的键取 `len-8`，更短的取 `len-4`。
```

### `L526` — fn as_str(self) -> &'static str
- Scope: `impl Command`

```rust
/// 命令键原文。档位：**逐位**（由两条窗口立即数按小端还原，见 [`Command::evidence`]）。
```

### `L544` — fn len(self) -> u8
- Scope: `impl Command`

```rust
/// 键的字节长度。档位：**观测**（= 第二窗口偏移 + 窗口宽度）。
```

### `L562` — fn evidence(self) -> CommandEvidence
- Scope: `impl Command`

```rust
/// 两次窗口比对的指令地址。档位：**观测**（全部落在 `0x3b0830` 内）。
```

### `L585` — fn from_name(name: &str) -> Option<Command>
- Scope: `impl Command`

```rust
/// 命令键 → 枚举；不认识返回 `None`（**不 panic**）。
```

### `L591` — const ALL_COMMANDS: [Command; 12] = [

```rust
/// 12 条命令键，顺序 = [`Command`] 的声明序（= `docs/16` §15.6 表序）。
```

### `L613–L615`

```rust
// ---------------------------------------------------------------------------
// 5. 字段表与构造期初值（`docs/16` §15.3）
// ---------------------------------------------------------------------------
```

### `L617` — mod field

```rust
/// `[self+0xNN]` 字段偏移。只收**有写入点/比较点地址**的那几个；语义没解的标 `未知`。
```

### `L619–L623` — const MAIN_SWITCH: usize = 0x15c8
- Scope: `mod field`

```rust
/// 主开关（低字节 bool）：为 0 时状态机 [`super::FN_STATE_MACHINE`] 直接跳 `0x3a60f0`。
///
/// 判据：读 `0x3a5789`；写 `0x3a60e6`(0)、`0x3a8ae9`(0)、`0x3b1ff2`、`0x3b398f`。
/// 构造期置 0：`0x3a2b25`（`movl $0x0,0x15c8(%r15)`）。
/// 档位：**观测**（读写点）；语义**推断**（缺：运行时观测它挡住的是哪条路径）。
```

### `L626–L629` — const COUNTDOWN: usize = 0x15cc
- Scope: `mod field`

```rust
/// 倒计数（dword）：读一次、`dec` 一次，就跳到 `0x3a60f0` 收工。
///
/// 判据：`0x3a5796`–`0x3a57a2`、`0x3a61d5`–`0x3a61e1`。
/// 档位：**观测**（行为）；语义**未知**（谁给它设值、单位是什么都没解）。
```

### `L632–L635` — const NANOS_OR_LEN: usize = 0x15d8
- Scope: `mod field`

```rust
/// 构造期写入 `0x3b9aca00` = `1_000_000_000`（指令 @`0x3a2b4d`）。
///
/// `0x3a60ad..0x3a60b4` 存入提示到期的秒与纳秒，`0x3a60f3` 读纳秒，
/// `0x3a618f` 清回该哨兵。时间对照见 `tools/media_capture_oracle.py`。
```

### `L638` — const SCREENS: usize = super::SCREENS_MAP_OFFSET as usize
- Scope: `mod field`

```rust
/// 屏表起点，见 [`super::SCREENS_MAP_OFFSET`]。
```

### `L641–L643` — const PLAY_CONTROL: usize = 0x1668
- Scope: `mod field`

```rust
/// play 侧控制器（指针→单元；`[单元+0x10]` 借用标记、`[单元+0x18]` 载荷），约 50 处引用。
///
/// 判据：`0x3a6a7f`、`0x3b0b75` 等；`_ready` 里从 `0x3a3249` 起写 8 处。
```

### `L646` — const OTHER_CONTROL: usize = 0x16c8
- Scope: `mod field`

```rust
/// 另一个控制器 / 数据对象，同形状。判据：`0x3a5f27`、`0x3a6a60`、`0x3b0b49`。
```

### `L649–L651` — const GATE_A: usize = 0x1702
- Scope: `mod field`

```rust
/// 闸门 A：为 1 时状态机直接跳 `0x3a60f0`。
///
/// 判据：读 `0x3a5774`、`0x3a65f1`；写 `0x3b3996`(1)、`0x3a8af3`(0)、`0x3b4094`(0)。
```

### `L654–L655` — const GATE_B: usize = 0x1703
- Scope: `mod field`

```rust
/// 闸门 B：判据：读 `0x3a57ad`、`0x3a61ec`；写 `0x3b2130`(1)、`0x3b3ad4`(1)、
/// `0x3b50d4`(0)。语义**推断**（与 A 同一个「状态机要不要早退」的判据族）。
```

### `L658–L664` — const CURRENT_SCREEN: usize = 0x1704
- Scope: `mod field`

```rust
/// **当前屏**（u8）：观测到 0/1/2/3/4 五个值，**只在** [`super::FN_COMMAND_BUS`] 里被写。
///
/// 全部写入点（本轮全量扫 `movb $imm,0x1704(%reg)`，8 处，**全在** `[0x3b0830, 0x3b4ec0)` 内）：
/// `0x3b08ac`(3)、`0x3b0931`(0)、`0x3b0996`(1)、`0x3b237f`(4)、`0x3b2caa`(0)、
/// `0x3b2e24`(0)、`0x3b3168`(2)、`0x3b3416`(0)。档位：**观测**（地址与值）。
///
/// 值 → 哪个屏：**推断**（1 = `MainMenu`，见 [`super::Screen::MainMenu`] 的注）。
```

### `L667–L674` — const GAME_STATE: usize = 0x1705
- Scope: `mod field`

```rust
/// **对局状态**（u8）：全库**只有一个**写入点 `0x3a8a09`（`mov %r15b,0x1705(%rbx)`）。
///
/// 比较点：`0x3a6e7e`(=8)、`0x3a7cd8`(=6)、`0x3afd1a`(=6)；读点 `0x3a6c0d`。
///
/// ⚠️ **未知**：枚举定义没解出来。已知能落到写入点的候选值至少 {1, 6, 7, 8}
/// （`mov $N,%r15b` 的指令：`0x3a6e7b`=8、`0x3a6f59`=6、`0x3a7467`=1、
/// `0x3a7f53`=7、`0x3a89a0`=1）。`docs/14` §2 的服务端状态机只有 6 态
/// （最大下标 5），所以值 6/8 **不可能**是那 6 个状态之一 ⇒ 另有一个枚举。
```

### `L678–L680` — const INIT_WORD_1702: u32 = 0x0801_0000

```rust
/// 构造期一次写 4 个字节的初值字（`0x3a2b30`：`movl $0x8010000,0x1702(%r15)`）。
///
/// 档位：**观测**（指令字节 `41 c7 87 02 17 00 00 00 00 01 08`）。
```

### `L683–L686` — struct InitFields

```rust
/// [`INIT_WORD_1702`] 拆出来的四个字段 = 构造期 `[+0x1702..+0x1705]` 的初值。
///
/// 小端：最低字节落在最低地址 ⇒ `+0x1702` 得 `0x00`、`+0x1703` 得 `0x00`、
/// `+0x1704` 得 `0x01`、`+0x1705` 得 `0x08`。
```

### `L689` — `struct InitFields`

```rust
/// `[+0x1702]`，[`field::GATE_A`]。
```

### `L691` — `struct InitFields`

```rust
/// `[+0x1703]`，[`field::GATE_B`]。
```

### `L693` — `struct InitFields`

```rust
/// `[+0x1704]`，[`field::CURRENT_SCREEN`] 的原始值。
```

### `L695` — `struct InitFields`

```rust
/// `[+0x1705]`，[`field::GAME_STATE`] 的原始值。
```

### `L699` — fn decode_init_word(word: u32) -> InitFields

```rust
/// 把 32 位初值字按小端拆成 4 个字段（见 [`INIT_WORD_1702`]）。
```

### `L711` — fn app_mode(self) -> Option<AppMode>
- Scope: `impl InitFields`

```rust
/// 将 `+0x1704` 字节解码为 [`AppMode`]。
```

### `L716` — fn previous_game_state(self) -> Result<Option<GraphwarGameState>, u8>
- Scope: `impl InitFields`

```rust
/// 将 `+0x1705` 字节按 Rust `Option<GraphwarGameState>` 1 字节 niche 规则解码（`8 => Ok(None)`）。
```

### `L722` — fn constructor_init_fields() -> InitFields

```rust
/// 构造期真正写下去的那组初值。档位：**观测**（`0x3a2b30`）。
```

### `L727–L733` — const CONSTRUCTOR_IMM_STORES: [(u64, usize, u64); 8] = [

```rust
/// 构造体热路径里**另外**能读到的立即数写入：`(写入指令, 偏移, 值)`。档位：**观测**。
///
/// 只收带立即数的写；从栈上搬进来的那些（`movups 0x8e(%rsp),%xmm0` 一类）
/// **不在**此表 —— 那是形参/成员拷贝，不是初值。
///
/// ⚠️ **未知**：`+0x90` / `+0xa0` 各写 `3`，语义没解（既可能是枚举值，
/// 也可能是 gdext 内部字段）。
```

### `L745–L747`

```rust
// ---------------------------------------------------------------------------
// 6. 切屏 / 广告：`0x3af850` 的决策（纯逻辑，可测）
// ---------------------------------------------------------------------------
```

### `L749–L753` — enum ScreenSwap

```rust
/// 对屏表里**一个**条目，`0x3af850` 决定的动作。档位：**观测**（控制流逐条对上）。
///
/// 这条函数做的事一句话：**让「被点名的那个屏」可见，其余全不可见**；两个名字被单列：
/// * `PlayScreen` —— 进出对局要动广告；
/// * `background` —— **完全不动**（连 `set_visible` 都不调）。
```

### `L756–L757` — `enum ScreenSwap`

```rust
/// 什么都不做。只出现在「条目是 `background` 且不是被点名的那个」时
/// （`0x3af980` 命中后直接 `jmp 0x3af8cd` 跳过 `set_visible`）。
```

### `L759` — `enum ScreenSwap`

```rust
/// `set_visible(entry, false)` —— `ebp = 0` 后走 `0x3af8a7`。
```

### `L761` — `enum ScreenSwap`

```rust
/// `set_visible(entry, true)` —— `ebp = 1` 后走 `0x3af8a7`。
```

### `L763–L765` — `enum ScreenSwap`

```rust
/// 先 `call_deferred("create_ad_view")`（`0x3afa1e`），再 `set_visible(entry, false)`。
/// 触发条件：条目是 `PlayScreen`、**没**被点名、`ads_slot` 且 `play_screen_visible`
/// 都为真（`0x3af9c7` → `0x3af9d1` → `0x3af9d7`）。
```

### `L767–L769` — `enum ScreenSwap`

```rust
/// 先 `call_deferred("destroy_ad_view")`（`0x3afad5`），再 `set_visible(entry, true)`。
/// 触发条件：条目是 `PlayScreen`、**被**点名、`ads_slot` 为真且 `play_screen_visible` 为 **false**
/// （隐藏 → 可见边沿触发；原版 `test al, al; jne skip` 在已可见时跳过拆广告）。
```

### `L774` — fn visible(self) -> Option<bool>
- Scope: `impl ScreenSwap`

```rust
/// 这个决策要不要写可见性、写成什么值。`None` = 不碰。
```

### `L783` — fn deferred_method(self) -> Option<&'static str>
- Scope: `impl ScreenSwap`

```rust
/// 这个决策要不要 `call_deferred`、调哪个方法。`None` = 不调。
```

### `L793–L803` — const AD_VIEW_METHODS: [&str; 2] = ["create_ad_view", "destroy_ad_view"]

```rust
/// `call_deferred` 的两个方法名。档位：**逐位**（`.rodata`）+ **观测**（长度立即数 + 调用点）。
///
/// | 方法 | `.rodata` | 长度 | 长度立即数 | 触发 |
/// |---|---|---|---|---|
/// | `create_ad_view` | `0x1bd9c1` | 14 | `mov $0xe,%ecx` @`0x3af9fe` | 离开 `PlayScreen` |
/// | `destroy_ad_view` | `0x1bd9cf` | 15 | `mov $0xf,%ecx` @`0x3afab5` | 进入 `PlayScreen` |
///
/// 两条都走同一个构造调用 `0x39fe10`（实参 `(out, gd, name, len, 8, 0)`），
/// 之后 `call *0x9ba720` 回收临时值 —— **推断**：那是 `Variant` 的析构，
/// 真正把它交给引擎的是 `0x39fe10` 内部（`call_deferred` 口径）。
/// 缺的证据：`0x39fe10` 的符号、`0x9ba720` 的 GOT 槽名。
```

### `L806–L814` — const SPECIAL_MAP_KEYS: [&str; 2] = ["background", "PlayScreen"]

```rust
/// `0x3af850` 里被**单列**的两个条目名。档位：**逐位**（立即数还原）。
///
/// * `background` —— `0x3af965`（`movabs $0x756f72676b636162` = `"backgrou"`）+ `0x3af976`（`xor $0x646e` = `"nd"`）；
/// * `PlayScreen` —— `0x3af98a`（`movabs $0x6572635379616c50` = `"PlayScre"`）+ `0x3af99b`（`xor $0x6e65` = `"en"`）。
///
/// ⚠️ **未知**：`background` **不在** [`Screen`] 里，而且全库**没有任何指令或重定位**
/// 引用 `.rodata` 里独立的 `background` 字面量（三处出现都是更长串的一部分，
/// 例如 `"background connect error"`）。那个分支的键从哪来，**没解出来** ——
/// 见 §15.10 未知 ③。
```

### `L817–L845` — fn screen_swap(

```rust
/// 给定的条目名 vs 被点名的屏名，`0x3af850` 对它做什么。
///
/// # 参数
///
/// * `entry` —— 屏表里**这一个**条目的键；
/// * `queried` —— 调用方想显示的屏名（第 2/3 实参 `&str`）。调用点实测：
///   `0x3a7bed`(`"PlayScreen"`,10)、`0x3a899b`(`"Campaign"`,8)、
///   `0x3b3f2b`(`"MainMenu"`/`"Campaign"`/`"LanLobby"`/`"ReplayLobby"`, 8/8/8/11)、
///   `0x3b410f`(`"ReplayLobby"`,11)、`0x3b4257` —— 全是 [`Screen`] 里的名字（**观测**）。
/// * `ads_slot` 仅表示这次调用带有 Ad_holder。Linux 0x3b420d..0x3b4257
///   在 +0x58 检查标记，复制 +0x60 起的对象，向第 4 参数写入标记和两个字。
///   0x3af9dc / 0x3afa93 检查首字，0x3af875 从 +8 取得调用目标。
/// * `play_screen_visible` —— `call *0x9baa20` 对 `PlayScreen` 节点取回的 bool
///   （只在该条目是 `PlayScreen` 时才取：`0x3af9c7`、`0x3afa7d`）。
///   **推断**：`is_visible()`；缺的证据：`0x9baa20` 的 GOT 槽符号（§15.9 已登记）。
///
/// # 决策表（观测）
///
/// | 条目 | 命中？ | `ads_slot` | `play_screen_visible` | 结果 |
/// |---|---|---|---|---|
/// | 任意（非 `PlayScreen`） | 命中 | — | — | [`ScreenSwap::Show`]（`0x3afa54`） |
/// | `PlayScreen` | 命中 | 0 | — | [`ScreenSwap::Show`]（`0x3afa8e`） |
/// | `PlayScreen` | 命中 | 1 | true（已可见） | [`ScreenSwap::Show`]（`0x3afa8e`） |
/// | `PlayScreen` | 命中 | 1 | false（隐藏→可见） | [`ScreenSwap::ShowAndDestroyAdView`]（`0x3afab5`） |
/// | `PlayScreen` | 未命中 | 0 | — | [`ScreenSwap::Hide`]（`0x3af9d1`） |
/// | `PlayScreen` | 未命中 | 1 | false（已隐藏） | [`ScreenSwap::Hide`]（`0x3af9d1`） |
/// | `PlayScreen` | 未命中 | 1 | true（可见→隐藏） | [`ScreenSwap::HideAndCreateAdView`]（`0x3af9fe`） |
/// | `background` | 未命中 | — | — | [`ScreenSwap::Leave`]（`0x3af980`） |
/// | 其它 | 未命中 | — | — | [`ScreenSwap::Hide`]（`0x3af8a0`） |
```

### `L871–L875` — fn screen_swap_plan<'a>(

```rust
/// 整张屏表过一遍，按**条目顺序**产出 `(条目, 决策)`。
///
/// ⚠️ 顺序：原版是 `HashMap` 迭代（16 个控制字节一组、桶步长 40 字节），
/// **迭代序未知**；本函数只保调用方给的顺序，不声称与原版一致。
/// 要逐事件对拍必须运行时观测一遍（缺的证据：迭代序）。
```

### `L888–L896` — trait ScreenHost

```rust
/// 「按名字切屏」这一整套动作要在宿主上做的事。**意图结构，不调 Godot。**
///
/// 原版对应三条 gdext 调用：
/// * `upcast_ref` + `call *0x9ba978`（第 2 实参 = bool）→ [`ScreenHost::set_visible`]；
/// * `0x39fe10` + `call *0x9ba720`（`(out, gd, name, len, 8, 0)`）→ [`ScreenHost::call_deferred`]；
/// * `call *0x9baa20`（无参、返回 bool）→ [`ScreenHost::play_screen_visible`]。
///
/// ⚠️ **推断**：三条 GOT 槽的成员名（`0x9ba978` / `0x9baa20` / `0x9ba720`）都还没定名，
/// 见 `docs/16` §15.9。
```

### `L898` — fn set_visible(&mut self, screen: &str, visible: bool)
- Scope: `trait ScreenHost`

```rust
/// 把 `screen` 的可见性置成 `visible`。
```

### `L900` — fn call_deferred(&mut self, method: &str)
- Scope: `trait ScreenHost`

```rust
/// 在 `Ad_holder` 上延后调用 `method`（`create_ad_view` / `destroy_ad_view`）。
```

### `L902` — fn play_screen_visible(&self) -> bool
- Scope: `trait ScreenHost`

```rust
/// `PlayScreen` 节点现在的可见性（原版只对它取这一个 bool）。
```

### `L906–L908` — fn apply_screen_swap<H: ScreenHost + ?Sized>(host: &mut H, entry: &str, swap: ScreenSwap)

```rust
/// 把 [`screen_swap`] 的决策落到宿主上，**顺序同原版**：
/// `call_deferred` 先于 `set_visible`（`0x3afa1e`、`0x3afad5` 都在跳回
/// `0x3af8a7` 写可见性之前）。
```

### `L918–L921` — fn apply_show_screen<H: ScreenHost + ?Sized>(

```rust
/// 一次性把整张表过完（原版 `0x3af850` 的循环体）。
///
/// `play_screen_visible` 只在遇到 `PlayScreen` 条目时才问宿主 —— 与原版一致
/// （`call *0x9baa20` 在 `PlayScreen` 的两个分支里各取一次）。
```

### `L936–L938`

```rust
// ---------------------------------------------------------------------------
// 6b. `AppMode`（+0x1704）、`GraphwarGameState`（+0x1705, C-09 结案）与完整 39+2 命令总线
// ---------------------------------------------------------------------------
```

### `L940–L942` — enum AppMode

```rust
/// 原版主模式枚举（`GraphwarRootNode` 字段 `+0x1704`）。
///
/// 档位：**观测**（Linux 与 Windows 命令总线全分支写入点交叉核对；构造期初值字节为 `1`）。
```

### `L954` — const DEFAULT_INIT: Self = Self::Campaign
- Scope: `impl AppMode`

```rust
/// 构造期写入 `[+0x1704]` 的初值（`1`；启动后由菜单命令覆写）。
```

### `L957` — fn as_u8(self) -> u8
- Scope: `impl AppMode`

```rust
/// 原始字节值（`0..=4`）。
```

### `L962` — fn from_u8(raw: u8) -> Option<Self>
- Scope: `impl AppMode`

```rust
/// 原始字节 → 枚举。
```

### `L974` — fn exit_screen(self) -> Screen
- Scope: `impl AppMode`

```rust
/// 退出对局 / 退出设置 / 断线确认时的返回目标屏（`exit_play`/`exit_game_setup`/`ok_disconnected` 共用）。
```

### `L985`

```rust
// 在根节点 +0x1705 保存可空的管理器状态，空值随平台变化，见 C-09。
```

### `L988` — const GAME_STATE_NONE_NICHE: u8 = 8

```rust
/// Linux `Option<GraphwarGameState>::None` 的 1 字节 niche 编码值（构造期写入 `+0x1705` 的 `0x08`）。
```

### `L991` — const ALL_GAME_STATES: [GraphwarGameState; 8] = GraphwarGameState::VARIANTS

```rust
/// 全部 8 个有效对局状态（按判别值升序）。
```

### `L994` — fn decode_optional_game_state(raw: u8) -> Result<Option<GraphwarGameState>, u8>

```rust
/// 按 Rust 1 字节 niche 编码解码 `[+0x1705]`：`0..=7 => Ok(Some(_))`、`8 => Ok(None)`。
```

### `L1003` — fn encode_optional_game_state(state: Option<GraphwarGameState>) -> u8

```rust
/// 将 `Option<GraphwarGameState>` 编码为原始字节（`None => 8`）。
```

### `L1011` — const DEFAULT_DISCONNECT_REASON: &str = "You have been disconnected."

```rust
/// 默认断线提示文案（`GameStateManager` 未提供具体原因时的兜底）。档位：**观测**。
```

### `L1014` — struct RootControlState

```rust
/// `GraphwarRootNode` 控制面核心状态（对应 `+0xb0`、`+0x15c8`、`+0x15cc`、`+0x1702..+0x1705`）。
```

### `L1017` — `struct RootControlState`

```rust
/// `[+0x1704]`：当前主模式（初值 `AppMode::Campaign = 1`）。
```

### `L1019` — `struct RootControlState`

```rust
/// `[+0x1705]`：上一帧观察到的客户端对局状态（初值 `None`，niche 编码 `8`）。
```

### `L1021` — `struct RootControlState`

```rust
/// `[+0xb0]`：当前选中的战役关卡键（例如 `"level_0"`；`None` 对应哨兵）。
```

### `L1023` — `struct RootControlState`

```rust
/// `[+0x1702]`：是否正在导出摘要视频（`save_summary` 置位）。
```

### `L1025` — `struct RootControlState`

```rust
/// 写入器在 +0xc8。仅在它存在时读取 +0x16fc 的终点。
```

### `L1027` — `struct RootControlState`

```rust
/// `[+0x1703]`：是否正在等待权限回调（`request_permissions` 返回 `false` 时置位）。
```

### `L1029` — `struct RootControlState`

```rust
/// `[+0x15c8]`：截图/录制捕获闸门。
```

### `L1031` — `struct RootControlState`

```rust
/// `[+0x15cc]`：捕获前等待帧数倒计数。
```

### `L1033` — `struct RootControlState`

```rust
/// 0x15d0，nanos == 1_000_000_000 时尚无到期提示。
```

### `L1038` — fn new() -> Self
- Scope: `impl RootControlState`

```rust
/// 构造期初值（与 `constructor_init_fields()` 逐字节对应：`00 / 00 / 01 / 08`）。
```

### `L1060` — trait GameStateTransitionHost

```rust
/// `GraphwarRootNode::process` 状态迁移（`current != previous_game_state`）的宿主回调接口。
```

### `L1079–L1080` — fn process_game_state_transition<H: GameStateTransitionHost + ?Sized>(

```rust
/// 执行一次 `GraphwarRootNode::process` 的对局状态迁移（8 态 + `None` 跳表语义）。
/// 返回是否触发了状态变化并写回 `state.previous_game_state`。档位：**观测**。
```

### `L1115–L1116` — `fn process_game_state_transition<H: GameStateTransitionHost + ?Sized>(`

```rust
// Linux 0x3a71bc 检查上一状态是否命中 0x83，0x3a7d73 另放行回放。
// 重复 show_screen 会同时关闭已叠加的弹窗。
```

### `L1154` — const ADD_BOT_STRENGTHS: [u32; 6] = [3, 10, 25, 100, 250, 1000]

```rust
/// `add_bot_0..=add_bot_5` 对应的 6 档 AI 强度（档位：**逐位**）。
```

### `L1157` — const CMD_NEXT_CHECKPOINT: &str = "\u

```rust
/// 回放下一检查点命令键（UTF-8 3 字节 `\xe2\x8f\xad`）。档位：**逐位**。
```

### `L1160` — const CMD_PREV_CHECKPOINT: &str = "\u

```rust
/// 回放上一检查点命令键（UTF-8 6 字节 `\xe2\x8f\xae\xef\xb8\x8e`，含 U+FE0E 文本变体选择器）。档位：**逐位**。
```

### `L1163–L1164` — const STATIC_BUTTON_COMMAND_KEYS: [&str; 40] = [

```rust
/// 除 `contains("level_")` 外的全部 38 条固定 `process_button_pressed` 命令键 + 2 条
/// `GraphwarBackend::button_pressed` 兜底键（合计 40 条固定键 + 1 条 `"level_"` 子串匹配 = 39 + 2 臂）。
```

### `L1208–L1209` — enum ButtonCommand<'a>

```rust
/// `GraphwarRootNode::process_button_pressed` + `GraphwarBackend::button_pressed` 的完整穷举分派枚举
/// （39 + 2 条已验证分支 + 1 条未命中兜底）。档位：**逐位/观测**。
```

### `L1251–L1252` — fn classify_button_command(cmd: &str) -> ButtonCommand<'_>

```rust
/// 按原版 `process_button_pressed`（含前置检查、`contains("level_")`、长度跳表与后端兜底）
/// 的确切优先级分类一条命令键。档位：**逐位/观测**。
```

### `L1254` — `fn classify_button_command(cmd: &str) -> ButtonCommand<'_>`

```rust
// 前置三分支：player_settings (15) / exit_player_settings (20) / campaign (8)
```

### `L1261` — `fn classify_button_command(cmd: &str) -> ButtonCommand<'_>`

```rust
// Two-Way 子串匹配：contains("level_")（start_level / cancel_level 不含尾下划线，不冲突）
```

### `L1265` — `fn classify_button_command(cmd: &str) -> ButtonCommand<'_>`

```rust
// 长度跳表 3..=21（35 条固定命令）
```

### `L1302` — `fn classify_button_command(cmd: &str) -> ButtonCommand<'_>`

```rust
// 兜底：GraphwarBackend::button_pressed 仅处理 start_game 与 fire
```

### `L1309` — trait CommandBusHost

```rust
/// 命令总线宿主回调：下游尚未全量接活的控制器通过 trait 挂钩表达，不猜实现。
```

### `L1382–L1383` — fn process_button_pressed<'a, H: CommandBusHost + ?Sized>(

```rust
/// 执行完整 `GraphwarRootNode::process_button_pressed`（39 臂 + 2 后端兜底臂）。
/// 返回实际命中的 [`ButtonCommand`]。档位：**逐位/观测**。
```

### `L1473` — `fn process_button_pressed<'a, H: CommandBusHost + ?Sized>(`

```rust
// 0x3b1c04..0x3b1cce。先隐式静音和暂停，再找严格晚于当前 tick 的剪辑点。
```

### `L1538` — `fn process_button_pressed<'a, H: CommandBusHost + ?Sized>(`

```rust
// 0x3b3d84..0x3b3da7。摘要取最后一个剪辑点，跳转用普通检查点表。
```

### `L1634–L1662`

```rust
// ---------------------------------------------------------------------------
// 7. 未知清单（照实写；`AGENTS.md` §0 第 3 条）
// ---------------------------------------------------------------------------
//
// 1. `+0x1705` 为 Option<GraphwarGameState>，8 表示 None，见 C-09。
// 2. 命令键见 classify_button_command（39 条精确命令及 2 条模式）。
// 3. `background` 这个键从哪来：全库无独立字面量、无重定位引用（见 [`SPECIAL_MAP_KEYS`]）。
//    ⇒ 该分支可能是死分支/防御性代码，也可能屏表的键不是取自 `.rodata` 的 `&'static str`。
// 4a. 【T97 结案】**`+0xb0` 的写入点**（T71 §123.8 第 4 条要的 `mov …,0xb0(%reg)` 全 `.text` 扫描）：
//    在 `graphwar_root_node.rs` 归属的函数内**共 6 条**（脚本：`python3` 逐条 capstone 解 `.text`
//    152 万条指令，按 `.eh_frame` FDE 归属；正对照命中已知的 `0x3b50d4`）：
//    * `0x3a2ae9 mov qword [r15+0xb0], rbp` —— 在构造器 [`FN_CONSTRUCT`]（`0x3a22f0`）里 ⇒ **初值**；
//    * `0x3b0dc7..0x3b0dd5` 依次写入 r15、r14、r15。取关卡时
//      `0x3b2bac..0x3b2bb3` 读后两字作为指针和长度。释放时如 `0x3b2dfa..0x3b2e17`
//      首字进 rsi，第二字进 rdi。〔推断〕这里是 24 字节的 Option<String>，
//      +0xb0 容量或空值哨兵、+0xb8 指针、+0xc0 长度。空串也能进入 0x4183b0。
//    * 另四处均只写首字清空选关。`0x3b2d85/0x3b2df0/0x3b3fed/0x3b4160`
//      装入 1<<63，分别在 `0x3b2db2/0x3b2e1d/0x3b401a/0x3b418d` 写入。
//      `check_save_level` 只读。见 tools/check_save_level_oracle.py 和 tools/campaign_scene.py。
// 4b. `0x3afd43` 读取 backend RcInner +0x1f8，即 GraphwarBackend +0x1e0。
//     `tools/root_init_oracle.py` 核对这一槽在构造时为空，参见 BackendField::CLIENT。
// 4c. 【T97】**`GATE_B`（`+0x1703`）写点已闭合**：全 `.text` 写 3 条 ——
//    `0x3b2130` / `0x3b3ad4`（都 `=1`，都在 [`FN_COMMAND_BUS`] 里）；
//    `0x3b50d4`（`=0`，在 `request_permissions_result`，T71 已落码）。
//    读 2 条：`0x3a57ad` / `0x3a61ec`（都在 `process`）。⇒ 置位 = 命令总线，清零 = 权限回调。
// 5. 屏表按实占桶遍历，广告与显隐顺序见 tools/screen_map_oracle.py。
//    原版源文件中 Gd 的具体静态类型仍待核实。
// 6. 0x3a5760 的完整内联边界仍待核实，见 docs/16-client.md §15.7。
// 7. 0x3b3783 的 20 字节键与 recovered-src/main.tscn 中 ConfirmPlayExitPopUp 等长同名。
```

### `L1664–L1667`

```rust
// ---------------------------------------------------------------------------
// 8. `check_save_level`（`0x3afcf0`）与 `request_permissions_result`（`0x3b4ec0`）
//    Linux root 的行号锚分别是 656、661、676 和 861。
// ---------------------------------------------------------------------------
```

### `L1669–L1670` — mod save_level

```rust
/// `check_save_level` 用到的 `GraphwarRootNode` 字段偏移与判据常数。
/// 档位：**观测**（每条都给了指令地址；地址口径 ELF vaddr）。
```

### `L1672–L1673` — const PLAY_CONTROL: usize = 0x1668
- Scope: `mod save_level`

```rust
/// `self+0x1668` = GraphwarBackend（`Rc<RefCell<_>>`：`+0` 强引用计数、
/// `+0x10` 借用标记、`+0x18` 载荷）。同 [`super::field::PLAY_CONTROL`]。
```

### `L1675–L1677` — const PLAY_CONTROL_GATE: usize = 0x1f8
- Scope: `mod save_level`

```rust
/// 载荷 `+0x1e0`（= 单元 `+0x1f8`）那个 qword：**为 0 就直接返回**。
/// 判据：`0x3afd43` `cmp qword [r14+0x1f8], 0` / `0x3afd4b je`。
/// `GraphwarBackend::client` 的空槽，见 `tools/root_init_oracle.py` 和 BackendField::CLIENT。
```

### `L1679–L1680` — const MODULE_CONTAINER: usize = 0x238
- Scope: `mod save_level`

```rust
/// 载荷 `+0x220`（= 单元 `+0x238`）= 模块容器 `Rc<RefCell<>>`（`docs/16` §41）。
/// 判据：`0x3afd51` `mov r12,[r14+0x238]`。
```

### `L1682–L1684` — const MODULE_FLAG: usize = 0x137
- Scope: `mod save_level`

```rust
/// GameStateManager 的胜方字节在载荷 +0x11f，RcInner +0x137。只在 0 时继续。
/// 判据：`0x3afd95` `movzx ebp, byte [rax+0x137]` + `0x3afdb0 test bpl,bpl`。
/// `tools/check_save_level_oracle.py` 复核 0x46be70 返回的正是该注册对象。
```

### `L1686–L1687` — const CAMPAIGN_CONTROL: usize = 0x16d0
- Scope: `mod save_level`

```rust
/// `self+0x16d0` = 战役控制器（`None` ⇒ 不写）。判据：`0x3afdb5` `mov r14,[rbx+0x16d0]`。
/// ⚠️ 与 [`super::field::OTHER_CONTROL`]（`0x16c8`）**不是**同一个字段（旧注释未区分）。
```

### `L1689–L1690` — const LEVEL_KEY: usize = 0xb0
- Scope: `mod save_level`

```rust
/// `0x3afddb mov rsi,rbx` 传 self+0xb0 给 0x4183b0。首字在 0x3afd0a
/// 与空值哨兵比较，空串与未选关不同。〔推断〕源码为 Option<String>。
```

### `L1692–L1694` — const REQUIRED_GAME_STATE: u8 = 6
- Scope: `mod save_level`

```rust
/// `[+0x1705]`（[`super::field::GAME_STATE`]）必须等于这个值才继续。
/// 判据：`0x3afd1a` `cmp byte [rdi+0x1705], 6` / `0x3afd21 jne`。
/// `Some(GraphwarGameState::EndingGame)`，见 C-09。
```

### `L1696–L1697` — const LEVEL_KEY_SENTINEL: u64 = (i64::MAX as u64) + 1
- Scope: `mod save_level`

```rust
/// `[self+0xb0]` 与之相等就直接返回。判据：`0x3afcfc` `movabs r15,0x7fff…ff`、
/// `0x3afd06` `lea rax,[r15+1]`、`0x3afd0a` `cmp [rdi+0xb0],rax` ⇒ `i64::MAX as u64 + 1`。
```

### `L1699–L1700` — const SAVE_WRITER: u64 = 0x41_83b0
- Scope: `mod save_level`

```rust
/// 写存档那一步的**唯一**被调者：`0x3afdde` `call 0x4183b0`
/// （= `campaign.save` 的写者；`addr_probe.py callers 0x4183b0` = 全 `.text` 仅此 1 处）。
```

### `L1705–L1707` — fn check_save_level<N: crate::graphwar_campaign_control::CampaignLevelNodes>(
- Scope: `impl GraphwarRootNode`

```rust
/// Linux 0x3afcf0。0x3a7cd3 发生在 Setup 分支改写上一状态之前，
/// 0x3b385f 发生在 exit_play 清掉关卡和客户端之前。两个调用方均已判断战役模式。
/// 读出胜方后先释放后端和模块的共享借用，再借用战役控制器写入。
```

### `L1720` — inline: `let backend = backend.borrow();`

```rust
// 0x3afd27..0x3afdac
```

### `L1722` — inline: `let manager = client.get_module::<GraphwarGameStateManager>();`

```rust
// 0x3afd73
```

### `L1723` — inline: `if manager.borrow().winner != Some(GraphwarGameResult::Team1) {`

```rust
// 0x3afd95
```

### `L1728` — inline: `ctrl.borrow_mut().save_current_level(level, file);`

```rust
// 0x3afdde
```

### `L1733` — mod permissions_result

```rust
/// `request_permissions_result`（`0x3b4ec0`）用的偏移与字面量。档位：**观测**。
```

### `L1735–L1740` — const LOG_BUFFER: usize = 0x16b0
- Scope: `mod permissions_result`

```rust
/// `self+0x16b0` = 日志缓冲：`Rc<RefCell<Vec<String>>>`。
///
/// 判据：`0x3b4ff2` `mov r12,[r15+0x16b0]`；`0x3b4ff9`/`0x3b5014`/`0x3b50ad` 是
/// `RefCell` 的 borrow/释放（`[单元+0x10]` = 借用标记，`[单元+0x18]` = `Vec` 头：
/// `+0x18` ptr、`+0x20` cap、`+0x28` len）；`0x3b5093` `lea rcx,[r15+r15*2]` +
/// `0x3b5097` 三个 qword 写入 ⇒ **元素 24 字节 = `String`**。
```

### `L1742–L1744` — const GATE_B: usize = 0x1703
- Scope: `mod permissions_result`

```rust
/// `self+0x1703` = [`super::field::GATE_B`]：本函数把它**写 0**。
/// 判据：`0x3b50d4` `mov byte [rax+0x1703], 0`（`field::GATE_B` 的注里早就登记了这条
/// 写入点，本轮才知道它属于哪个函数）。另外两个写 1 的点是 `0x3b2130` / `0x3b3ad4`。
```

### `L1746–L1747` — const MESSAGE_PREFIX: &str = "Request permissions returned. "
- Scope: `mod permissions_result`

```rust
/// 消息前缀，`.rodata` `0x1a95d0`（首字节 `0x1e` = **长度 30**，串从 `0x1a95d1` 起）。
/// 档位：**逐位**（字节读回 = `"Request permissions returned. "`，30 字节）。
```

### `L1749–L1751` — const GLOBAL_HOOK: u64 = 0x9c_18f0
- Scope: `mod permissions_result`

```rust
/// 那个「取虚表第 0x11e0 项调用」的全局单例槽：`0x3b50db` `mov rax,[0x9c18f0]`、
/// `0x3b50e2` `movzx ecx, byte [rax+0x14f0]`、`0x3b50f6` `call [rax+0x11e0]`。
/// **未定名**（缺：`0x9c18f0` 这个类的符号）⇒ 本文件不模拟它。
```

### `L1755` — struct PermissionsResult

```rust
/// 一次权限询问的结果（`request_permissions_result` 的三个入参去掉 `self`）。
```

### `L1758` — `struct PermissionsResult`

```rust
/// 第 2 实参（`0x3b4ed4` `mov [rsp+0x50], rsi`）：权限名（字符串类）。
```

### `L1760` — `struct PermissionsResult`

```rust
/// 第 3 实参的低字节（`0x3b4ed9` `mov [rsp+6], dl`）：是否授予。
```

### `L1764–L1767` — mod media_path

```rust
// ---------------------------------------------------------------------------
// 9. 截图与媒体目录。tools/media_capture_oracle.py 固定时钟，执行原版 Linux
// process 0x3a5760..0x3a619c、get_media_storage_path 0x3b00d0 和权限回调。
// 时间戳在日志前缀。+0x16b0 收到的是日志，路径由独立的 sret 写出。
```

### `L1771` — const SYSTEM_DIR: i32 = 6
- Scope: `mod media_path`

```rust
/// 0x3b0119，Godot SystemDir::PICTURES。
```

### `L1774` — const IOS: &str = "iOS"
- Scope: `mod media_path`

```rust
/// 0x3b0305..0x3b031f 比较三字节。
```

### `L1776` — const MEDIA_DIR: &str = "user://graphwar_media/"
- Scope: `mod media_path`

```rust
/// 0x3b0489 指向 0x1bda84，长度 22，含末尾斜杠。
```

### `L1778` — const DIR_PREFIX: &str = "/Graphwar"
- Scope: `mod media_path`

```rust
/// 0x3b03cc..0x3b03e0，在非 iOS 分支追加 9 个字节。
```

### `L1796` — struct GraphwarRootNode

```rust
/// The Godot class and the engine-free build share the same associated methods.
```

### `L1801–L1802` — fn get_media_storage_path<H: MediaPathHost + ?Sized>(host: &mut H) -> String
- Scope: `impl GraphwarRootNode`

```rust
/// Linux 0x3b00d0，Android 0x3a670c。三个调用点在 0x3a59d8、0x3a6ec3、0x3a7c2a。
/// 0x3b0197 完成第一条日志，0x3b0516..0x3b051f 才写返回的目录。
```

### `L1843` — fn finish_permissions_request(
- Scope: `impl RootControlState`

```rust
/// 0x3b4ec0。授权和拒绝都在 0x3b50d4 清零等待标志。
```

### `L1859–L1860` — fn publish_media(host: &mut impl MediaCaptureHost, method: &str, path: &str)
- Scope: `impl GraphwarRootNode`

```rust
/// Linux 0x3a5d80、0x3a5e73 对系统名做两次独立查询。写入返回错误时仍传原路径。
/// 普通片段和摘要使用同样的两处分支和同一个视频方法名。
```

### `L1870–L1871` — fn process_capture(host: &mut impl MediaCaptureHost)
- Scope: `impl GraphwarRootNode`

```rust
/// 帧开始时处理截图，先等待一次绘制，再等待权限回调。
/// 视频摘要也用捕获标志，但 0x3a5774 将它分派到另一个循环。
```

### `L1898` — `impl GraphwarRootNode > fn process_capture(host: &mut impl MediaCaptureHost)`

```rust
// 0x3a6117..0x3a612f 是严格大于。等于截止时刻的这一帧仍显示提示。
```

### `L1906` — fn process_video_capture(host: &mut impl VideoCaptureHost)
- Scope: `impl GraphwarRootNode`

```rust
/// 0x3a619c..0x3a6a16。在按钮收件箱和后端 process 之前，截取上一帧的视口。
```

### `L1926` — `impl GraphwarRootNode > fn process_video_capture(host: &mut impl VideoCaptureHost)`

```rust
// 窗口在录制中途变更尺寸时，避免向编码器传入错误的行长。
```

### `L1933` — `impl GraphwarRootNode > fn process_video_capture(host: &mut impl VideoCaptureHost)`

```rust
// 0x3a65d0、0x3a65ea，跳到下一个检查点后等待一帧绘制。
```

### `L1937` — `impl GraphwarRootNode > fn process_video_capture(host: &mut impl VideoCaptureHost)`

```rust
// 0x3a69ef..0x3a6a06 取 player.tick + 1，与上方的客户端时钟分开。
```

### `L1982` — struct FakeHost
- Scope: `mod media_path_tests`

```rust
/// 一个只会照抄给定输入、并记录调用序的宿主。
```

### `L2023` — fn system_dir_is_six_and_not_shared()
- Scope: `mod media_path_tests`

```rust
/// `0x3b0119 mov esi,6` / `0x3b011e xor edx,edx`。
```

### `L2033–L2035` — fn ios_constant_is_the_three_immediates()
- Scope: `mod media_path_tests`

```rust
/// `0x3b030d` `movzx eax,word[rdi]` / `0x3b0310 xor eax,0x4f69` /
/// `0x3b0315 movzx ecx,byte[rdi+2]` / `0x3b0319 xor ecx,0x53`：
/// 三个立即数**反解**出 `"iOS"`（`0x4f69` 小端 = `i`,`O`；`0x53` = `S`），长度 3。
```

### `L2045–L2046` — fn dir_prefix_is_the_movabs_nine_bytes()
- Scope: `mod media_path_tests`

```rust
/// `0x3b03cc movabs rax,0x617768706172472f` + `0x3b03da mov byte [..+8],0x72`
/// + `0x3b03e0 add rsi,9`：字面量 **9 字节**，逐字节 = 立即数的小端展开 + `0x72`。
```

### `L2056` — fn media_dir_is_twenty_two_bytes()
- Scope: `mod media_path_tests`

```rust
/// `0x3b0495 mov edx,0x16` = 22 = 传给 `globalize_path` 的字面量长度。
```

### `L2061` — `mod media_path_tests > fn media_dir_is_twenty_two_bytes()`

```rust
// `.rodata 0x1bda84` 起 22 字节必须与字面量逐字节相同（含尾斜杠）。
```

### `L2068` — fn display_error_is_fifty_five_bytes()
- Scope: `mod media_path_tests`

```rust
/// 三处 `mov esi,0x37`（55）对应 `.rodata 0x1bdbd2` 起的 55 字节。
```

### `L2076` — fn directory_log_is_from_root_line_904()
- Scope: `mod media_path_tests`

```rust
/// 0x1a602c 和 0x1a559e 分别给出日志前缀和内容。
```

### `L2085` — fn log_element_stride_is_three_qwords()
- Scope: `mod media_path_tests`

```rust
/// `0x3b0235 lea rcx,[rbp*2]; add rcx,rbp` ⇒ 元素 3 个 qword = 24 字节 = `String`。
```

### `L2092` — fn non_ios_uses_the_system_dir_and_never_globalizes()
- Scope: `mod media_path_tests`

```rust
/// 非 iOS：目录 = `Os::get_system_dir_full(6,false)` 的结果（`0x3b0325` 那条 fallthrough）。
```

### `L2102` — fn ios_uses_globalize_path_of_the_media_dir()
- Scope: `mod media_path_tests`

```rust
/// iOS：目录 = `ProjectSettings::globalize_path("user://graphwar_media")`（`0x3b049a`）。
```

### `L2113` — fn ios_branch_needs_the_exact_three_bytes()
- Scope: `mod media_path_tests`

```rust
/// 平台名不是逐字节 `"iOS"`（大小写/长度不同）都走非 iOS 分支。
```

### `L2137` — struct Recorder
- Scope: `mod tests`

```rust
/// 记录宿主动作的顺序，用来验证 `call_deferred` 先于 `set_visible`。
```

### `L2157` — struct CountingHost
- Scope: `mod tests`

```rust
/// 包一层，统计 `play_screen_visible` 被问了几次（原版只在 `PlayScreen` 分支问）。
```

### `L2203–L2204` — `mod tests > fn screen_addr_and_len_are_the_verified_ones()`

```rust
// 逐条对上 `.rodata`：`readv.py <addr>` 读回的字节 == 名字；长度 == 字节数。
// 与 docs/16 §15.10 的表一致；EndGamePopUp 是 12（旧表写 11，是错的）。
```

### `L2229–L2230` — fn screen_addr_plus_len_hits_next_literal()
- Scope: `mod tests`

```rust
/// `.rodata` 里的紧邻关系是长度的**第二个独立来源**：`addr + len` 必须
/// 正好等于下一个字面量的起点。
```

### `L2263` — `mod tests > fn screen_name_round_trip_both_ways()`

```rust
// 15 个名字互不相同（双向唯一）
```

### `L2287` — `mod tests > fn unknown_screen_name_is_an_error_not_a_panic()`

```rust
// 非屏的节点名不能被当成屏
```

### `L2298` — `mod tests > fn len_immediate_sites_are_inside_referencing_functions()`

```rust
// 长度立即数必须落在引用了该屏名的函数里：0x3a5760 或 0x3b0830 两段之内。
```

### `L2341` — `mod tests > fn ready_nodes_are_three_and_not_screens()`

```rust
// 三条指令的先后：lea < 长度 < 取节点
```

### `L2345` — `mod tests > fn ready_nodes_are_three_and_not_screens()`

```rust
// 三个 holder 在 .rodata 里首尾相接
```

### `L2377` — `mod tests > fn commands_round_trip_and_lengths()`

```rust
// 12 条互不相同
```

### `L2395` — `mod tests > fn command_windows_pin_the_key_length()`

```rust
// 两次 mov 的先后
```

### `L2397` — `mod tests > fn command_windows_pin_the_key_length()`

```rust
// 两条窗口立即数的间距：8 字节窗口 0xe（movabs+movabs），4 字节窗口 9
```

### `L2405` — `mod tests > fn command_windows_pin_the_key_length()`

```rust
// 全都在命令总线里
```

### `L2431` — `mod tests > fn command_keys_are_the_verified_ones()`

```rust
// 旧表把第 7 条写成 exit_ask_play —— 词序反了，这里钉住正确写法
```

### `L2443` — `mod tests > fn layout_offsets_match_docs()`

```rust
// 4 个连写字段必须连续
```

### `L2447` — `mod tests > fn layout_offsets_match_docs()`

```rust
// 屏表的四个字段（控制字节 / mask / 条目数 / hasher）
```

### `L2460` — `mod tests > fn constructor_init_word_decodes_to_00_00_01_08()`

```rust
// 小端拆字节：最低字节 -> 最低地址
```

### `L2462` — `mod tests > fn constructor_init_word_decodes_to_00_00_01_08()`

```rust
// 拆解方向必须对（否则 4 个字段会整体错位）
```

### `L2488–L2489` — `mod tests > fn constructor_immediate_stores_are_consistent()`

```rust
// 主开关的 0 值不在「立即数写入」表里也无妨（它在 0x3a2b25，值是 0）：
// 这里只断言表里 0x58 那条确实是 0。
```

### `L2500` — `mod tests > fn screen_swap_truth_table()`

```rust
// 命中且不是 PlayScreen -> Show
```

### `L2503` — `mod tests > fn screen_swap_truth_table()`

```rust
// PlayScreen 命中：仅当隐藏 → 可见（play_screen_visible == false）且 ads_slot 为真才拆广告
```

### `L2511` — `mod tests > fn screen_swap_truth_table()`

```rust
// PlayScreen 未命中
```

### `L2518` — `mod tests > fn screen_swap_truth_table()`

```rust
// background：未命中什么都不做，命中则显示
```

### `L2521` — `mod tests > fn screen_swap_truth_table()`

```rust
// 其它未命中 -> Hide
```

### `L2563` — `mod tests > fn special_keys_are_exactly_background_and_play_screen()`

```rust
// PlayScreen 就是 Screen 里那个；background 不是屏
```

### `L2591` — `mod tests > fn apply_writes_deferred_before_visible()`

```rust
// Leave 一条都不写
```

### `L2606` — `mod tests > fn apply_show_screen_matches_the_loop()`

```rust
// PlayScreen 未命中 + ads_slot + play 可见 -> 先建广告再隐藏；background 不动。
```

### `L2647` — `mod tests > fn module_funcs_are_twenty_three_unique()`

```rust
// 全部落在 .text（0x37b940 .. 0x94eb84）
```

### `L2651` — `mod tests > fn module_funcs_are_twenty_three_unique()`

```rust
// 0x3af850 / 0x3af700 没有 panic 锚，因此不在清单里 —— 但它们确实在模块区间内
```

### `L2659–L2663` — mod t71_tests

```rust
// ---------------------------------------------------------------------------
// T71：`check_save_level`（0x3afcf0）/ `request_permissions_result`（0x3b4ec0）
// 期望值**全部来自反汇编立即数**，不是本实现的输出（`AGENTS.md` §0 第 2 条）。
// 真正的存档调用与借用冲突另由 tests/campaign_control_truth.rs 对拍。
// ---------------------------------------------------------------------------
```

### `L2668` — fn sentinel_is_i64_max_plus_one()
- Scope: `mod t71_tests`

```rust
/// 哨兵 = `0x3afd06 lea rax,[r15+1]`（r15 = `0x3afcfc movabs 0x7fffffffffffffff`）。
```

### `L2676` — fn constants_are_the_instruction_immediates()
- Scope: `mod t71_tests`

```rust
/// 常数 = 指令里的立即数本体（不是从本实现反推的）。
```

### `L2679` — inline: `assert_eq!(save_level::REQUIRED_GAME_STATE, 6);`

```rust
// 0x3afd1a cmp byte [rdi+0x1705], 6
```

### `L2680` — inline: `assert_eq!(save_level::PLAY_CONTROL, 0x1668);`

```rust
// 0x3afd27 mov r14,[rbx+0x1668]
```

### `L2681` — inline: `assert_eq!(save_level::MODULE_CONTAINER, 0x238);`

```rust
// 0x3afd51 mov r12,[r14+0x238]
```

### `L2682` — inline: `assert_eq!(save_level::PLAY_CONTROL_GATE, 0x1f8);`

```rust
// 0x3afd43 cmp qword [r14+0x1f8],0
```

### `L2683` — inline: `assert_eq!(save_level::MODULE_FLAG, 0x137);`

```rust
// 0x3afd95 movzx ebp,byte [rax+0x137]
```

### `L2684` — inline: `assert_eq!(save_level::CAMPAIGN_CONTROL, 0x16d0);`

```rust
// 0x3afdb5 mov r14,[rbx+0x16d0]
```

### `L2685` — inline: `assert_eq!(save_level::LEVEL_KEY, 0xb0);`

```rust
// 0x3afddb mov rsi,rbx (rbx = self+0xb0)
```

### `L2686` — inline: `assert_eq!(save_level::SAVE_WRITER, 0x41_83b0);`

```rust
// 0x3afdde call 0x4183b0
```

### `L2687` — inline: `assert_eq!(permissions_result::GATE_B, 0x1703);`

```rust
// 0x3b50d4 mov byte [rax+0x1703],0
```

### `L2689` — inline: `assert_eq!(permissions_result::LOG_BUFFER, 0x16b0);`

```rust
// 0x3b4ff2 mov r12,[r15+0x16b0]
```

### `L2690` — inline: `assert_eq!(permissions_result::MESSAGE_PREFIX.len(), 0x1e);`

```rust
// 0x1a95d0 首字节 0x1e
```

### `L2708–L2710` — mod node_class

```rust
// ===========================================================================
// 原版方法体：原版 `GraphwarRootNode` 的 gdext 节点类（`Node` 子类）（T57 从 `src/graphwar_root_node.rs` 搬回）
// ===========================================================================
```

### `L2849–L2851` — const HOLDER_NAMES: [&str; 3] = [READY_NODES[0].name, READY_NODES[1].name, READY_NODES[2]....
- Scope: `mod node_class`

```rust
/// `_ready` 里三个 holder 的节点名（[`READY_NODES`]，**观测**）。
///
/// 顺序同原版：`ScreensControl` → `IAP_holder` → `Ad_holder`。
```

### `L2854` — const AD_HOLDER_CLASS: &str = crate::graphwar_ad_switch::CLASS
- Scope: `mod node_class`

```rust
/// 原版 main.tscn 的 Ad_holder/GraphwarAdSwitch。
```

### `L2857–L2860` — const MANAGER_REGISTRATION_COUNT: usize = graphwar_module_container::REGISTRATION_SITES[0]...
- Scope: `mod node_class`

```rust
/// `GraphwarGameClient::new` 注册了多少个 manager（`graphwar_module_container::REGISTRATION_SITES[0]`）。
///
/// 档位：**观测**（arm64 `0x409c70` 的注册点数；`graphwar_module_container` 的
/// `ADD_MODULE_COUNT` = 25 是**表里**的模块类型数，两者不同）。
```

### `L2863–L2865` — const SETUP_SCREEN_NAME: &str = "GameSetup"
- Scope: `mod node_class`

```rust
/// **Setup 屏**的屏名（`docs/16` §15.2 的 `.rodata` 原文 `0x1bda32`，9 字节）。
///
/// 与 `Screen::GameSetup.name()` 相等（单测断言，不另写第二份名字）。
```

### `L2868–L2871` — const GAME_SCREEN_NAME: &str = "PlayScreen"
- Scope: `mod node_class`

```rust
/// **Game 屏**的屏名（`docs/16` §15.2 的 `.rodata` 原文 `0x1bd92b`，10 字节）。
///
/// ⚠️ 它是 `0x3af850` 里**被单列处理**的那一屏（进出口要动广告），但这一条不影响
/// 本文件把它当成"Game 屏"用：Game 屏的内容（棋盘 / 士兵）挂在这一屏下面。
```

### `L2874–L2877` — const PLANE_NODE_NAME: &str = "GraphwarPlane"
- Scope: `mod node_class`

```rust
/// Game 屏里棋盘节点的**节点名**。
///
/// 档位：**观测** —— `docs/16` §2.1.10 的运行时 dump 里那条链是
/// `PlayScreen/.../GamePlane/PlaneContainer/GraphwarPlane`，节点自己的名字就是它。
```

### `L2880–L2885` — const VIEWPORT_SIZE: (f32, f32) = (1600.0, 900.0)
- Scope: `mod node_class`

```rust
/// Game 屏（以及棋盘 / 绘制器）的尺寸 = `client/project.godot` 的
/// `display/window/size/viewport_width/height`（1600×900）。
///
/// 档位：**我方选择** —— 原版这一屏的尺寸由 `.tscn` 的容器布局给
/// （`PlayScreen/.../PlaneContainer`），我们没有那套场景；写死一个视口尺寸
/// 只是为了让 `entity_drawer::sprite_transform` 的 `k = size.x / 50` 不至于乘 0。
```

### `L2888–L2889` — type ScreenMap = HashMap<String, Gd<Control>>
- Scope: `mod node_class`

```rust
// Linux 0x3af700、0x3af850 和 Android 0x3a5d60、0x3a5ea8。
// 每个桶由 24 字节字符串和 16 字节控件句柄组成。
```

### `L2892` — struct NoopCampaignNodes
- Scope: `mod node_class`

```rust
/// 无真战役按钮树时的空节点接收器（仅用于未挂载场景树的隔离写盘路径）。
```

### `L2901` — enum RootRuntimeOp
- Scope: `mod node_class`

```rust
/// 供命令总线执行完毕后在 `GraphwarRootNode` 主体上直接落地的实时运行期操作。
```

### `L2926` — struct LiveRootBackendHost<'a>
- Scope: `mod node_class`

```rust
/// 将回放和客户端事件泵接到后端。房间信息由后端在处理完本帧事件后直接读取。
```

### `L2950` — struct TransitionActions
- Scope: `mod node_class`

```rust
/// 在 `process_game_state_transition` 期间收集延迟落地动作，避免同时可变借用多个子系统。
```

### `L3026–L3029` — enum AppBridgeAction
- Scope: `mod node_class`

```rust
/// 供尚未迁回 Rust 的过渡屏（Batch 3B/3C 与 Wave 4）消费的桥接动作。
///
/// 由 `GraphwarRootNode` 在完成全部原生 Rust 节点/状态更新后统一产出，
/// 再在释放借用后交给 `/root/App._apply_root_actions`，彻底杜绝 gdext 重入借用 panic。
```

### `L3122–L3123` — fn populate_join_level_popup_nodes(
- Scope: `mod node_class`

```rust
/// 按原版 `GraphwarRootNode::process_button_pressed` 填充 `JoinLevelPopUp` 内的标题、说明、
/// 四格模式图标与 `TimeModeButton` 回合上限显示（含 `level_10` 弹窗 `Some(4)` 特异点）。
```

### `L3191` — struct LiveCommandBusHost<'a>
- Scope: `mod node_class`

```rust
/// 将 39 + 2 命令总线 [`CommandBusHost`] 接到真实 `GraphwarRootNode` 场景与控制器上的活体宿主。
```

### `L3221–L3222` — `mod node_class > impl LiveCommandBusHost<'_> > fn push_stop_match_once(&mut self)`

```rust
// stop_live_session 已依次调用 stop_client 和 stop_server。
// 同一按钮的两次通知只应生成一次完整清理。
```

### `L3270` — `mod node_class > impl MediaCaptureHost for GraphwarRootNode > fn call_album_holder(&mut self, holder: &str, method: &str, path: &str)`

```rust
// 0x39fe10 调用 Object.call_deferred。脚本收到路径后回调 log。
```

### `L3278` — `mod node_class > impl MediaCaptureHost for GraphwarRootNode > fn viewport_image(&mut self) -> Option<Self::Image>`

```rust
// 无渲染设备的检查进程没有可读纹理，沿用缺少 PlayScreen 的收尾路径。
```

### `L3435` — `mod node_class > impl CommandBusHost for LiveCommandBusHost<'_> > fn on_video_end_tick(&self, summary: bool) -> Option<u32>`

```rust
// Linux 0x3b1c93 通过客户端的泛型方法取时钟，再读 +0x58。
```

### `L3465` — `mod node_class > impl CommandBusHost for LiveCommandBusHost<'_> > fn on_is_leader_local(&self) -> bool`

```rust
// 0x3b2d47..0x3b2d77。只有 add_bot 取当前客户端，无客户端时不弹窗。
```

### `L3514` — `mod node_class > impl CommandBusHost for LiveCommandBusHost<'_> > fn on_start_lan_broadcaster(&mut self)`

```rust
// 槽位门控由后端处理，包括已装入但绑定失败的情形。
```

### `L3545` — `mod node_class > impl CommandBusHost for LiveCommandBusHost<'_> > fn on_request_add_bot(&mut self, strength: u32)`

```rust
// Linux 0x3b397a → 0x516970。排入请求，玩家行由后续下行事件建立。
```

### `L3552` — `mod node_class > impl CommandBusHost for LiveCommandBusHost<'_> > fn on_toggle_mute(&mut self)`

```rust
// 0x3b174f..0x3b17d4。先翻转音频控制器的用户位，释放借用后才写盘。
```

### `L3651` — `mod node_class > impl CommandBusHost for LiveCommandBusHost<'_> > fn on_enable_play_chat_button(&mut self, enabled: bool)`

```rust
// Linux 0x3b2312 / 0x3b2c3a → 0x4c5e10。每次按节点名查此屏。
```

### `L3660` — `mod node_class > impl CommandBusHost for LiveCommandBusHost<'_> > fn on_setup_clear_state(&mut self)`

```rust
// Linux 0x3b2f06 → 0x4c1ae0。clear_state 负责视图，宿主另清会话状态。
```

### `L3672` — `mod node_class > impl CommandBusHost for LiveCommandBusHost<'_> > fn on_log(&mut self, line: u32, message: &str)`

```rust
// Linux 0x3b1e5d、0x3b2111、0x3b3ab5。脚本回调前释放 RefMut。
```

### `L3699` — `mod node_class > impl CommandBusHost for LiveCommandBusHost<'_> > fn on_backend_button_pressed(&mut self, cmd: &str)`

```rust
// 0x3b2266 → 0x514a10，调用后直接归还后端借用。
```

### `L3710` — fn button_command_tag(cmd: ButtonCommand<'_>) -> &'static str
- Scope: `mod node_class`

```rust
/// 命令枚举的诊断短名（供 `last_button_command()` 观测）。
```

### `L3753–L3770` — struct GraphwarRootNode
- Scope: `mod node_class`

```rust
/// `GraphwarRootNode` 的节点骨架。
///
/// 子节点树（建好之后）：
///
/// ```text
/// GraphwarRootNode            ← 本类（Node）
/// ├── ScreensControl         ← 空 Node 容器（原版 ready 里 get_node 过）
/// │   ├── MainMenu … DisconnectedPopUp   （15 个 Control，名字 = Screen::name()）
/// │   ├── GameSetup          ← **Setup 屏**：GraphwarSetupControl（真节点类）
/// │   └── PlayScreen         ← **Game 屏**：Control 容器
/// │       └── GraphwarPlane            ← 棋盘本体（真节点类）
/// │           └── @EntityDrawer@N      ← 实体绘制器（真节点类，自动名）
/// ├── IAP_holder             ← 空 Node 占位（原版 ready 里 get_node 过）
/// ├── Ad_holder              ← Control
/// │   └── GraphwarAdSwitch   ← 购买状态
/// └── GraphwarModuleContainer
///     └── GraphwarBanList … （25 个空 Node，名字 = 模块类名；**真装配在 Rust 容器里**）
/// ```
```

### `L3776` — `mod node_class > struct GraphwarRootNode`

```rust
/// 从 ScreensControl 收集的场景节点。
```

### `L3779` — `mod node_class > struct GraphwarRootNode`

```rust
/// 仅供开发自测按场景子节点顺序列名。切屏始终直接遍历 screens。
```

### `L3783` — `mod node_class > struct GraphwarRootNode`

```rust
/// 贴图加载器共享句柄（原版 `+0x16a0`：`Rc<RefCell<GraphwarTextureLoader>>`，在 `init` 中构造）。
```

### `L3786` — `mod node_class > struct GraphwarRootNode`

```rust
/// 玩家配置共享句柄（原版 `+0x16a8`：`Rc<RefCell<GraphwarPlayerConfig>>`，在 `init` 中读取 `user://player.config`）。
```

### `L3789` — `mod node_class > struct GraphwarRootNode`

```rust
/// 玩家选项屏控制器（原版 `GraphwarPlayerScreenControl`，在 `ready` 中挂载）。
```

### `L3792` — `mod node_class > struct GraphwarRootNode`

```rust
/// 〔观测〕0x3a2977 构造，0x3b0eb9 取根节点 +0x1670，0x3b0ec6 查表。
```

### `L3795` — `mod node_class > struct GraphwarRootNode`

```rust
/// 战役控制器（原版 `GraphwarCampaignControl`，在 `ready` 中挂载并执行 `load_current_level`）。
```

### `L3798` — `mod node_class > struct GraphwarRootNode`

```rust
/// 对局界面控件控制器（原版 `GraphwarPlayScreenControl`，在 `ready` 中挂载）。
```

### `L3801` — `mod node_class > struct GraphwarRootNode`

```rust
/// 音频控制器（原版 `GraphwarAudioControl`，在 `ready` 中挂载）。
```

### `L3804` — `mod node_class > struct GraphwarRootNode`

```rust
/// 后端实时网络与会话容器（LAN UDP 广播器 + Global Broker TCP 处理器）。
```

### `L3807` — `mod node_class > struct GraphwarRootNode`

```rust
/// 大厅源切换控制器（原版 `GraphwarLobbyControl`，绑定 `ShowLocalButton` / `ShowGlobalButton` / `GraphwarLanVBox`）。
```

### `L3810` — `mod node_class > struct GraphwarRootNode`

```rust
/// 回放屏主线程分帧加载控制器（原版 `GraphwarReplayScreenControl`）。
```

### `L3813` — `mod node_class > struct GraphwarRootNode`

```rust
/// 房间设置与聊天控制器（原版 `GraphwarSetupControl` + `ChatPopUp` + `RankIcon`）。
```

### `L3816` — `mod node_class > struct GraphwarRootNode`

```rust
/// `GraphwarReplayScreenControl` 点击 `PlayReplayButton` 后送回的事件流与路径通道。
```

### `L3821` — `mod node_class > struct GraphwarRootNode`

```rust
/// 当前局域网 UDP 监听端口（默认 42968；支持运行时改绑临时端口用于隔离测试）。
```

### `L3824` — `mod node_class > struct GraphwarRootNode`

```rust
/// Linux +0x1600。保留独立的报告地址，复原端没有接通自动上报。
```

### `L3828` — `mod node_class > struct GraphwarRootNode`

```rust
/// 目录或显式 TCP 地址。None 保持离线。
```

### `L3831` — `mod node_class > struct GraphwarRootNode`

```rust
/// 独立检查用时钟与实播日志。主场景由音频控制器直接查询当前客户端。
```

### `L3836` — `mod node_class > struct GraphwarRootNode`

```rust
/// 0x3b2b4f / 0x3b3605。两个本地主机入口读取同一份启动参数。
```

### `L3838` — `mod node_class > struct GraphwarRootNode`

```rust
/// 实时 60 Hz 游戏客户端内核（覆盖战役、房主、客机联机与回放四种模式）。
```

### `L3841` — `mod node_class > struct GraphwarRootNode`

```rust
/// 真场景 `PlayScreen` 内的活体棋盘与函数输入框句柄。
```

### `L3850` — `mod node_class > struct GraphwarRootNode`

```rust
/// 按钮管理器（原版 `ButtonManager`，在 `ready` 中先于 `PlayerScreenControl::load_items` 挂载）。
```

### `L3852` — `mod node_class > struct GraphwarRootNode`

```rust
/// 0x3a3aa8 写入 root +0x16c0。仅订阅 PlayScreen 的后代。
```

### `L3855` — `mod node_class > struct GraphwarRootNode`

```rust
/// 按钮命令发送端（交给 `ButtonManager` 闭包推入命令）。
```

### `L3858` — `mod node_class > struct GraphwarRootNode`

```rust
/// 按钮命令接收端（`process` 每帧排空并派发给 `process_button_pressed`）。
```

### `L3861` — `mod node_class > struct GraphwarRootNode`

```rust
/// 控制面状态（`AppMode`、`previous_game_state`、`selected_level` 与捕获闸门）。
```

### `L3864` — `mod node_class > struct GraphwarRootNode`

```rust
// Linux +0xc8。八份 Mac 均具名 drop_glue::<Option<GraphwarVideoWriter>>。
```

### `L3867` — `mod node_class > struct GraphwarRootNode`

```rust
/// Linux +0x58 的 Ad_holder 负责脚本调用，+0x70 的开关保存购买结果。
```

### `L3871–L3876` — `mod node_class > struct GraphwarRootNode`

```rust
/// **已装配的模块容器**（22 个 manager，顺序 = 原版注册序，见 [`crate::_scaffold::root_wiring`]）。
///
/// 原版这条链是 `root+0x1668`（某个 manager 的 `Rc<RefCell<_>>`）→ 该 manager `+0x238`
/// （`Rc<RefCell<GraphwarModuleContainer>>`）→ `.borrow().get_module::<X>()`
/// （`docs/02` §22.1）。我们没有那两跳，直接把容器挂在根节点上——**形状不同**，
/// 但容器的语义（`TypeId` 键 + `Rc<RefCell<M>>` 值）是同一个。
```

### `L3879` — `mod node_class > struct GraphwarRootNode`

```rust
/// **Setup 屏**的真节点类（`GameSetup` 那一屏）。
```

### `L3882` — `mod node_class > struct GraphwarRootNode`

```rust
/// **Game 屏**里的棋盘本体（`GraphwarPlane`，`PlayScreen/GraphwarPlane`）。
```

### `L3885` — `mod node_class > struct GraphwarRootNode`

```rust
/// 棋盘下的实体绘制器（`GraphwarPlane/@EntityDrawer@N`，**观测**的父子关系）。
```

### `L3888` — `mod node_class > struct GraphwarRootNode`

```rust
/// 三个 holder 是否已经建好（幂等标志）。
```

### `L3891` — `mod node_class > struct GraphwarRootNode`

```rust
/// `call_deferred` 的方法名流水。
```

### `L3894` — `mod node_class > struct GraphwarRootNode`

```rust
/// `_ready` / `_process` 被调到几次（观测点）。
```

### `L3897` — `mod node_class > struct GraphwarRootNode`

```rust
/// 累计 `set_visible` 写成功多少次（观测点）。
```

### `L3899` — `mod node_class > struct GraphwarRootNode`

```rust
/// Linux +0x16b0。0x3a2854 复制强引用供 GLOBAL_LOGGER 持有。
```

### `L3901` — `mod node_class > struct GraphwarRootNode`

```rust
/// 复原端 log_take 的观察位置。HTTP 请求始终能读到全部消息。
```

### `L3903` — `mod node_class > struct GraphwarRootNode`

```rust
/// 最近一次 [`GraphwarRootNode::show_screen`] 的屏名。
```

### `L3906` — `mod node_class > struct GraphwarRootNode`

```rust
/// 最近一次经 39 + 2 命令总线派发的命令分类短名。
```

### `L3911–L3917` — fn ensure_scene_graph(&mut self) -> i64
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 建出或挂载节点骨架（幂等）。
///
/// * 真场景模式（如 `client/scenes/main.tscn` 中已存在 `ScreensControl`）：直接扫描真实
///   `ScreensControl` 的全部 `Control` 子节点填入动态屏表，并绑定已有 `Ad_holder`，**绝不**
///   重复构造占位节点；
/// * 独立测试模式（`base_classes_check.gd` / `assemble_check.gd` 等单独实例化根节点、树内尚无
///   `ScreensControl`）：保留原有的 4 子节点骨架 + 22-manager `RootWiring::assemble_demo()`。
```

### `L3951–L3953` — `mod node_class > impl GraphwarRootNode > fn ensure_scene_graph(&mut self) -> i64`

```rust
// ⓪ **模块容器装配**（`docs/16` §41）：22 个 manager 按原版注册序、按 `TypeId` 进容器。
//    先于建屏做，因为 Game 屏里的 3 个假实体与容器里 `GameStateManager` 的
//    3 个 `Target` 是同一份数据（[`DEMO_SOLDIERS`]）。
```

### `L3958` — `mod node_class > impl GraphwarRootNode > fn ensure_scene_graph(&mut self) -> i64`

```rust
// ① ScreensControl + 15 个屏（原版：`get_node("ScreensControl")` 之后写屏表 `+0x1638`）
```

### `L3964–L3965` — `mod node_class > impl GraphwarRootNode > fn ensure_scene_graph(&mut self) -> i64`

```rust
// Setup 屏：**真节点类** `GraphwarSetupControl`（`docs/16` §35 那个类）。
// 原版这一屏在 `.tscn` 里，我们这里由这个类自己建替身子节点。
```

### `L3972` — `mod node_class > impl GraphwarRootNode > fn ensure_scene_graph(&mut self) -> i64`

```rust
// 屏表装的是 `Control`（屏的基类），`GraphwarSetupControl` 是它的子类。
```

### `L3979–L3981` — `mod node_class > impl GraphwarRootNode > fn ensure_scene_graph(&mut self) -> i64`

```rust
// Game 屏：`Control` 容器 + 棋盘 + 实体绘制器（见 `build_game_screen`）。
// 原版这一屏有 `play_screen_control`（Rust）；我们还没有那个模块的节点层，
// 所以这里只是一个容器 —— **不是**"已经复原了 PlayScreenControl"。
```

### `L3992` — `mod node_class > impl GraphwarRootNode > fn ensure_scene_graph(&mut self) -> i64`

```rust
// 其余 13 个屏仍是 `Control` 占位。
```

### `L4004` — `mod node_class > impl GraphwarRootNode > fn ensure_scene_graph(&mut self) -> i64`

```rust
// ② IAP_holder：原版只 `get_node` 一次（内购信号挂在它上面），本骨架留空占位
```

### `L4009` — `mod node_class > impl GraphwarRootNode > fn ensure_scene_graph(&mut self) -> i64`

```rust
// ③ 与原版相同的父子关系。独立检查不加载广告 SDK 或平台脚本。
```

### `L4019–L4021` — `mod node_class > impl GraphwarRootNode > fn ensure_scene_graph(&mut self) -> i64`

```rust
// ④ 管理器**节点槽**：一个空 Node 容器 + 按 `MODULES` 建的空 Node。
//    ⚠️ 名字是原版类名，但节点是空的 —— **真装配在 Rust 容器里**（第 ⓪ 步），
//    节点树这一层只是把 25 个槽画出来（`module_slot_status()` 才回答装没装）。
```

### `L4035` — fn texture_loader(&self) -> Rc<RefCell<GodotTextureLoader>>
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 供下游 Rust 节点/控制器借用的贴图加载器共享句柄（原版 `+0x16a0`）。
```

### `L4040` — fn player_config(&self) -> Rc<RefCell<GraphwarPlayerConfig>>
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 供下游 Rust 节点/控制器借用的玩家档案共享句柄（原版 `+0x16a8`）。
```

### `L4045` — fn play_screen_control(&self) -> Option<Rc<RefCell<GodotPlayScreenHost>>>
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 供下游 Rust 节点/控制器借用的对局界面控制器共享句柄。
```

### `L4050` — fn audio_control(&self) -> Option<Rc<RefCell<GodotAudioControl>>>
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 供下游 Rust 节点/控制器借用的音频控制器共享句柄。
```

### `L4055` — fn mount_play_screen_control_if_present(&mut self)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 真场景模式下挂载 `GodotPlayScreenHost`、活体 `GraphwarPlane`（及其 5 个绘制器）。
```

### `L4081–L4082` — fn mount_audio_control_if_present(&mut self)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 真场景模式下挂载 `GodotAudioControl`（加载 5 静态音量槽 + `humm.wav`，绑定 `MuteButton`
/// 并应用 `user://player.config` 中的初始静音状态）。
```

### `L4099` — `mod node_class > impl GraphwarRootNode > fn mount_audio_control_if_present(&mut self)`

```rust
// 0x3a43ce..0x3a441c。挂载后读档一次，PlayerScreen 不再重设总线。
```

### `L4116` — fn mount_campaign_control_if_present(&mut self)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 真场景模式下挂载 `LiveCampaignControl` 并立即执行 `load_current_level`（刷新 `level_0..=20` 可见性）。
```

### `L4131` — fn apply_version_label_if_present(&self)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 真场景模式下将主菜单 `VersionLabel` 设置为工程版本号（缺省回退 `"2.0.60"`）。
```

### `L4139` — `mod node_class > impl GraphwarRootNode > fn apply_version_label_if_present(&self)`

```rust
// Linux 0x3a4742..0x3a47f9。这里构造编译期版本，独立于项目设置。
```

### `L4144` — fn mount_lobby_control_if_present(&mut self)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 真场景模式下挂载大厅的两个按钮。房间列表每帧从根节点借用当前后端。
```

### `L4153` — `mod node_class > impl GraphwarRootNode > fn mount_lobby_control_if_present(&mut self)`

```rust
// Linux 原版在主菜单没有绑定 LAN 端口。由 Multiplayer 等命令启动。
```

### `L4157` — fn mount_replay_screen_if_present(&mut self)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 真场景模式下挂载 `LiveReplayScreenControl`（主线程每帧加载 1 份回放条目）。
```

### `L4173` — fn register_setup_control(
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// GraphwarSetupControl 在自己的 ready 中取得后端。此时父节点尚未 ready。
```

### `L4191` — fn room_snapshot_to_dict(
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 将单个房间快照转换为 GDScript 侧可读字典（供 `GwNet` 适配层与自检查询）。
```

### `L4218–L4219` — fn dispatch_command_collecting_actions(
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 经由原版 39 + 2 命令总线派发一条命令，立即落地全部原生 Rust 节点与状态更新，
/// 并收集待交由 `/root/App._apply_root_actions` 的过渡桥动作数组。
```

### `L4275–L4276` — fn show_screen(
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// Linux 0x3af850 / Android 0x3a5ea8。按哈希表实占桶遍历，只有 PlayScreen
/// 会读旧可见性。延迟调用的记录和写入次数供开发自测观察。
```

### `L4301` — fn show_pop_up(screens: &mut ScreenMap, name: &str) -> bool
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// Linux 0x3af700 / Android 0x3a5d60。仅改命中项，保留底层屏幕。
```

### `L4334` — fn clear_plane_state(&mut self)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
// 0x3a89e7 / 0x3b0b37 / 0x3b3cc6。清绘制状态不拆场景，不清输入框。
```

### `L4350` — `mod node_class > impl GraphwarRootNode > fn clear_live_play_visuals(&mut self)`

```rust
// 输入框的文本、标签和上一次取得焦点的回合号随场景存活。见 §105。
```

### `L4463–L4464` — `mod node_class > impl GraphwarRootNode > fn start_live_campaign_level(&mut self, level_key: &str) -> bool`

```rust
// 0x3b2bba 调 setup_level，0x3b2bc4 跳至 0x3b425c 返回。
// 本帧后端还会照常 process。让准备、等待输入依次由状态迁移处理。
```

### `L4502–L4503` — `mod node_class > impl GraphwarRootNode > fn start_live_host_session(&mut self) -> bool`

```rust
// 0x3b3612 / 0x3b363a 后经 0x3b226c 返回。与远端连接共用每帧的
// Connecting → Setup 迁移，等 GameStateInfo 决定何时显示准备页。
```

### `L4507–L4508` — fn process_join_button_pressed(&mut self, addr: std::net::SocketAddr)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 〔观测〕Windows RVA 0x1d68a0。Linux 0x4f923c 和 Android 0x450d68
/// 在房间列表的消息接收循环内展开，借用后端的行号都是 630:22。
```

### `L4513–L4514` — fn start_live_remote_session(
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
// IP 输入框另在 398:34 直接借用后端。两条路径都由后端安装新客户端，
// 进入 Connecting 时才显示弹窗。这里保留诊断接口的旁观选项。
```

### `L4543–L4544` — `mod node_class > impl GraphwarRootNode > fn start_live_replay_events(&mut self, events: LoadedGame, path: Option<String>) -> bool`

```rust
// 0x3a6dd8..0x3a6e3d 接受包括空 Vec 在内的每个成功接收值。
// 从一个回放切往另一个时，旧槽由 0x514f20 按原顺序替换。
```

### `L4618` — `mod node_class > impl GraphwarRootNode > fn apply_runtime_ops(&mut self, ops: Vec<RootRuntimeOp>)`

```rust
// 无渲染设备、便携版未编编码器或初始化失败。不要继续隐藏控件或跳转。
```

### `L4644` — `mod node_class > impl GraphwarRootNode > fn apply_runtime_ops(&mut self, ops: Vec<RootRuntimeOp>)`

```rust
// 0x3b3c8d，在 save_summary 的平面清场之前。
```

### `L4650` — `mod node_class > impl GraphwarRootNode > fn apply_runtime_ops(&mut self, ops: Vec<RootRuntimeOp>)`

```rust
// 0x3b0b37 已由前置 PlaneClearState 处理。
```

### `L4686` — `mod node_class > impl GraphwarRootNode > fn apply_runtime_ops(&mut self, ops: Vec<RootRuntimeOp>)`

```rust
// 0x3b16ad / 0x3b36e4。下一帧由正常的绘制循环读取新开关。
```

### `L4806` — `mod node_class > impl GraphwarRootNode > fn sync_live_client_to_scene(&mut self)`

```rust
// 外部观测队列不参与实机调度。
```

### `L4836` — `mod node_class > impl GraphwarRootNode > fn sync_live_client_to_scene(&mut self)`

```rust
// 1. 棋盘与五大绘制层（Axis / Obstacle / Entity / Function / Effect）
```

### `L4844` — `mod node_class > impl GraphwarRootNode > fn sync_live_client_to_scene(&mut self)`

```rust
// 0x4b6339，棋盘从当前客户端读取活跃函数及原始点列。
```

### `L4858` — `mod node_class > impl GraphwarRootNode > fn sync_live_client_to_scene(&mut self)`

```rust
// 3. PlayScreen 顶栏与复盘控件（Timer / ViewFunctions / PlayPause / YButton）
```

### `L4877` — `mod node_class > impl GraphwarRootNode > fn sync_live_client_to_scene(&mut self)`

```rust
// 4. 四种音频回调在事件泵内入队。每帧只处理一次整个队列。
```

### `L4892` — `mod node_class > impl GraphwarRootNode > fn pump_live_backend_frame(&mut self) -> u32`

```rust
// 0x3a6a4e 后端先于 0x3a6b0b 回放列表。设置页与对局屏仍各有宿主同步步骤。
```

### `L4897` — `mod node_class > impl GraphwarRootNode > fn pump_live_backend_frame(&mut self) -> u32`

```rust
// 1. 驱动原版对局状态迁移表（Connecting / Setup / Match / EndingGame / Disconnected）
```

### `L4945` — `mod node_class > impl GraphwarRootNode > fn pump_live_backend_frame(&mut self) -> u32`

```rust
// Linux 0x3af700。断线提示与连接提示均保留下层，切屏才关闭。
```

### `L4950` — `mod node_class > impl GraphwarRootNode > fn pump_live_backend_frame(&mut self) -> u32`

```rust
// 2. 只更新房间快照。界面由 GraphwarSetupControl 自己的 process 刷新。
```

### `L4966` — `mod node_class > impl GraphwarRootNode > fn pump_live_backend_frame(&mut self) -> u32`

```rust
// 3. 同步对局界面、五大绘制层与音频
```

### `L4986` — fn mount_player_screen_if_present(&mut self)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 真场景模式下挂载 `GraphwarPlayerScreenControl`、填充商品网格并连接 `IAP_holder` 信号。
```

### `L5022` — fn control_state(&self) -> &RootControlState
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 只读访问控制面核心状态（`AppMode` / `previous_game_state` / `selected_level`）。
```

### `L5027` — fn control_state_mut(&mut self) -> &mut RootControlState
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 可变访问控制面核心状态。
```

### `L5032` — fn process_button_pressed<'a, H: CommandBusHost + ?Sized>(
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// `GraphwarRootNode::process_button_pressed`（完整 39 + 2 臂命令分发入口，关联函数形态）。
```

### `L5041–L5052` — fn build_game_screen(&mut self, screen: &mut Gd<Control>)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// Game 屏（`PlayScreen`）的内容：棋盘 + 实体绘制器 + 3 个假实体。
///
/// 节点的**名字与父子关系**都是观测到的（`docs/16` §2.1.10 的运行时 dump）：
///
/// ```text
/// PlayScreen/.../GraphwarPlane            ← 有自己的名字
/// GraphwarPlane/@EntityDrawer@N           ← **没有** set_name（引擎自动名）
/// ```
///
/// 3 个假实体走 [`EntityDrawer`] 的 `spawn_entity`（每个建 3 个 `Sprite2D` + 1 个
/// `RichTextLabel`，`docs/16` §34）；它们的 id / 坐标 / 名字来自
/// [`crate::_scaffold::root_wiring::DEMO_SOLDIERS`]（**我方选择**的假数据）。
```

### `L5057` — `mod node_class > impl GraphwarRootNode > fn build_game_screen(&mut self, screen: &mut Gd<Control>)`

```rust
// 使用棋盘 init 创建的同一套绘制器。
```

### `L5062–L5063` — `mod node_class > impl GraphwarRootNode > fn build_game_screen(&mut self, screen: &mut Gd<Control>)`

```rust
// 实体绘制器：原版是 `GraphwarPlane` 的**子节点**、**没** `set_name`
// ⇒ 这里也不命名（引擎会给 `@EntityDrawer@N`，与 dump 里一致）。
```

### `L5066–L5067` — `mod node_class > impl GraphwarRootNode > fn build_game_screen(&mut self, screen: &mut Gd<Control>)`

```rust
// 3 个假士兵：`spawn_entity` / `set_entity_name` 是本类的 `#[func]`
// （`entity_drawer.rs` 里是私有方法）⇒ 走动态调用，等价于 GDScript 那一侧。
```

### `L5085` — fn child_slot_count(&self) -> i64
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 根节点当前有几个直接子节点（观测点）。
```

### `L5092` — fn initial_options(mut argv: Vec<String>) -> (super::StartupOptions, bool)
- Scope: `mod node_class`

```rust
/// 自建测试工具使用同一个引擎分隔符，不把工具的参数交给游戏解析器。
```

### `L5105` — fn initial_broker_endpoint(
- Scope: `mod node_class`

```rust
/// 正常桌面沿用原版目录。分析与回归脚本默认离线，可显式选择环回服务器。
```

### `L5116` — `mod node_class > fn initial_broker_endpoint(`

```rust
// 旧脚本可用空串或 off 禁止外连，错误的覆盖值也不触发公网查询。
```

### `L5135` — `mod node_class > impl INode for GraphwarRootNode > fn init(base: Base<Node>) -> Self`

```rust
// Linux 0x3a27d0..0x3a2868。线程本地槽与节点持有同一个日志器。
```

### `L5138` — `mod node_class > impl INode for GraphwarRootNode > fn init(base: Base<Node>) -> Self`

```rust
// 0x3a2891..0x3a2984。屏表、后端订阅表、关卡表、贴图表依次取得哈希种子。
```

### `L5209–L5211` — fn ready(&mut self)
- Scope: `mod node_class > impl INode for GraphwarRootNode`

```rust
/// `_ready`：扫描 `ScreensControl`、挂载输入框和两个按钮管理器、`GraphwarCampaignControl`、
/// `GodotPlayScreenHost`、`GodotAudioControl`、`GraphwarPlayerScreenControl`、`LiveLobbyControl`、
/// `LiveReplayScreenControl`，最后设置 `VersionLabel`。准备页在子节点 ready 时已经接线。
```

### `L5213` — `mod node_class > impl INode for GraphwarRootNode > fn ready(&mut self)`

```rust
// Linux 0x3a2e4f。两个 Godot 单例只在主线程访问。报告传送另由宿主接入。
```

### `L5218` — `mod node_class > impl INode for GraphwarRootNode > fn ready(&mut self)`

```rust
// Linux 0x3a2ea8。回收子节点的 _ready 可在此之前调用 log。
```

### `L5232–L5233` — `mod node_class > impl INode for GraphwarRootNode > fn ready(&mut self)`

```rust
// 0x3a2e10 挂入四个独立回调。编辑、回车和键盘各持一个后端 Rc，
// 只有普通按钮回调持 Sender<String>。这里不重借用根节点。
```

### `L5280–L5283` — fn process(&mut self, _delta: f64)
- Scope: `mod node_class > impl INode for GraphwarRootNode`

```rust
/// `_process`：排空 `ButtonManager` 命令通道、
/// 消费 `LiveReplayScreenControl` 回放通道、
/// 驱动原版 60 Hz `GraphwarBackend::process`（含回放/对局客户端/LAN/Broker）、
/// 执行对局状态迁移与 `LiveSetupControl` / `PlayScreen` 五大绘制层 / `GodotAudioControl` 同步。
```

### `L5295–L5296` — `mod node_class > impl INode for GraphwarRootNode > fn process(&mut self, _delta: f64)`

```rust
// 0x3a6d7d 取普通命令，0x3b2266 再转发给后端。长按 fire 的直接回调已在
// 按键当帧执行，两次调用各自使用当时的缓存与回合。
```

### `L5301–L5302` — `mod node_class > impl INode for GraphwarRootNode > fn process(&mut self, _delta: f64)`

```rust
// 0x3a6a23 → 0x3a6dd8。每次成功接收立即交给后端，直到通道为空。
// 路径只供调试显示，不能由路径另开一次文件或合并多次选择。
```

### `L5315` — `mod node_class > impl INode for GraphwarRootNode > fn process(&mut self, _delta: f64)`

```rust
// 驱动原版 60 Hz GraphwarBackend::process（回放/游戏客户端/LAN/Broker）及全套实时控制器同步。
```

### `L5319` — `mod node_class > impl INode for GraphwarRootNode > fn process(&mut self, _delta: f64)`

```rust
// Linux 0x3a8a10..0x3a8a33。正常帧末处理本帧已到达的请求。
```

### `L5326` — fn request_permissions_result(&mut self, permission: GString, granted: bool)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// Linux 0x3b4ec0。MainLoop.on_request_permissions_result 的订阅目标。
```

### `L5336–L5337` — fn log(_this: Gd<Self>, message: String)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// Linux 0x3b7328 的实例方法。两个入口都复制对象句柄，然后走 0x3b6b20。
/// gd_self 允许持有根节点的回调直接记日志，无需再次借用根节点。
```

### `L5343` — fn purchase_confirmed(&mut self)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// Linux 0x3afe90。依次更新界面、档案和开关，再通知父控件。
```

### `L5356` — `mod node_class > impl GraphwarRootNode > fn purchase_confirmed(&mut self)`

```rust
// 0x3aff44..0x3aff82 单独检查 Ad_holder 是否存在。
```

### `L5364` — fn purchase_denied(&mut self)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// Linux 0x3afb00。锁定外观并写开关，不调用父控件。
```

### `L5379` — fn purchase_pending(&mut self)
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// `GraphwarRootNode::purchase_pending()`：显示 `PendingBlock` 并锁定外观提交。
```

### `L5391` — fn strip_asset_prefix<'a>(raw: &'a str, prefix: &str) -> Option<&'a str>
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 剥离可选资产目录前缀并返回短名（空串返回 `None`）。
```

### `L5405` — fn play_screen_show_names(&self) -> bool
- Scope: `mod node_class > impl GraphwarRootNode`

```rust
/// 对局屏当前名字显示开关态（原版初值 `true`）。
```

### `L5417–L5419` — mod tests
- Scope: `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 单测（**不碰引擎**）
// ---------------------------------------------------------------------------
```

### `L5478` — fn holder_names_are_the_ready_nodes()
- Scope: `mod node_class > mod tests`

```rust
/// 三个 holder 名字就是 `READY_NODES`（不是重新编的）。
```

### `L5486` — `mod node_class > mod tests > fn holder_names_are_the_ready_nodes()`

```rust
// holder 不是屏
```

### `L5491` — fn screen_table_is_fifteen_round_trip_names()
- Scope: `mod node_class > mod tests`

```rust
/// 屏表条目数 = 15，且每个名字都能往返。
```

### `L5500` — fn forwarding_agrees_with_the_module_decision_table()
- Scope: `mod node_class > mod tests`

```rust
/// 切屏决策表：本类转发过去的就是这条式子（用模块的纯函数对一遍）。
```

### `L5503` — `mod node_class > mod tests > fn forwarding_agrees_with_the_module_decision_table()`

```rust
// 命中非 PlayScreen ⇒ Show（可见性 true）
```

### `L5509` — `mod node_class > mod tests > fn forwarding_agrees_with_the_module_decision_table()`

```rust
// PlayScreen 命中 + ads_slot + 原先不可见（隐藏 → 可见）⇒ 先 destroy_ad_view 再显示
```

### `L5513` — `mod node_class > mod tests > fn forwarding_agrees_with_the_module_decision_table()`

```rust
// PlayScreen 已可见再次命中 ⇒ 不重复拆广告
```

### `L5515` — `mod node_class > mod tests > fn forwarding_agrees_with_the_module_decision_table()`

```rust
// PlayScreen 未命中 + ads_slot + 可见 ⇒ 先 create_ad_view 再隐藏
```

### `L5519` — `mod node_class > mod tests > fn forwarding_agrees_with_the_module_decision_table()`

```rust
// background 未命中 ⇒ 不碰
```

### `L5524` — fn manager_counts_are_two_different_numbers()
- Scope: `mod node_class > mod tests`

```rust
/// 管理器计数：25 个槽、22 个注册点（两个数不是一回事）。
```

### `L5530` — `mod node_class > mod tests > fn manager_counts_are_two_different_numbers()`

```rust
// 表里的名字都是原版类名（首字母大写、带 Graphwar 前缀的占多数）
```

### `L5538` — fn ad_holder_class_is_the_module_class()
- Scope: `mod node_class > mod tests`

```rust
/// `Ad_holder` 的目标类名与模块常量一致。
```

### `L5550–L5556`

```rust
// ---------------------------------------------------------------------------
// 10. `show_pop_up` 与 `print_help_and_exit_if_requested`（2026-11-28 T109 落码）
//
// 这两条与 `user_args` 一起是 T97/T105 挂在「分母外真缺」里的 3 条（`fixtures/gap_rootnode.tsv`、
// `fixtures/denom_outside.tsv`）。三条体内都**没有** `panic::Location` ⇒ 527 分母看不见。
// T113 后续核验及实际命令行入口见 §11 和 tools/root_args_oracle.py。
// ---------------------------------------------------------------------------
```

### `L5558–L5561` — const POPUP_TABLE_ITEMS_OFFSET: usize = 0x18

```rust
/// 弹窗节点表在根节点里的字段偏移：`+0x18` 的 `items`、`+0x20` 的 hasher（hashbrown 形状）。
///
/// 档位：**观测**（`0x3a5d80 ldr x8,[x0,#0x18]` + `cbz` 空表短路；`0x3a5d98 bl hash_one`
/// 的 hasher 来自 `x0..`（对应 `+0x20`））。
```

### `L5564–L5566` — const POPUP_TABLE_STRIDE: usize = 0x28

```rust
/// 弹窗节点表的**槽位步长**：`0x28`（40 字节）。
///
/// 档位：**观测**（`0x3a5dac mov w24,#0x28` + `mneg` 算偏移）。
```

### `L5569–L5572` — const SHOW_POP_UP_VISIBLE: bool = true

```rust
/// `show_pop_up` 里那次置可见的实参：**`true`**。
///
/// 档位：**观测**（`0x3a5e80 mov x0, x19` + `0x3a5e84 mov w1,#0x1` + `0x3a5ea4 b 0x7e68e0`
/// = **尾调用** `CanvasItem::set_visible`，见符号名）。
```

### `L5575` — trait PopUpHost

```rust
/// `show_pop_up` 需要的宿主能力：按名字在**根节点的弹窗表**里取节点，并置可见。
```

### `L5577` — type Node: Copy
- Scope: `trait PopUpHost`

```rust
/// 节点句柄（原版是 `Gd<CanvasItem>`）。
```

### `L5580` — fn popup_by_name(&mut self, name: &str) -> Option<Self::Node>
- Scope: `trait PopUpHost`

```rust
/// `+0x18` 那张表按**字节串键**查（`0x3a5dfc bl memcmp` 比内容、`0x3a5de8` 比长度）。
```

### `L5583` — fn upcast_canvas_item(&mut self, node: Self::Node) -> Self::Node
- Scope: `trait PopUpHost`

```rust
/// `0x3a5e7c` 的 `check_rtti`（诊断名 `"upcast_ref"`，10 字节）。
```

### `L5586` — fn set_visible(&mut self, node: Self::Node, visible: bool)
- Scope: `trait PopUpHost`

```rust
/// `CanvasItem::set_visible`（`0x7e68e0`，**尾调用**）。
```

### `L5590–L5614` — fn show_pop_up<H: PopUpHost + ?Sized>(host: &mut H, name: &str) -> bool

```rust
/// `GraphwarRootNode::show_pop_up`（arm64 **`0x3a5d60`** / **328** B）：
/// `show_pop_up(name)` —— 按名字找到弹窗节点并 `set_visible(true)`。
///
/// 逐条指令：
///
/// ```text
/// 0x3a5d80  ldr x8,[x0,#0x18] ; cbz → 0x3a5e48(ret)   ; 表空 ⇒ 什么都不做
/// 0x3a5d98  bl BuildHasher::hash_one(&name)           ; 键 = 字节串（x1=ptr, x2=len）
/// 0x3a5dac  mov w24,#0x28                             ; 槽位步长 40
/// 0x3a5de8  cmp x19, x8                               ; 先比长度
/// 0x3a5dfc  bl memcmp                                 ; 再比内容
/// 0x3a5e68  sub x19, x27, #0x10                       ; 命中 ⇒ 值指针（节点）
/// 0x3a5e7c  bl RawGd::check_rtti("upcast_ref")        ; 0x3a5e70/0x3a5e78
/// 0x3a5e84  mov w1,#0x1                               ; 参数 = true
/// 0x3a5ea4  b CanvasItem::set_visible (0x7e68e0)      ; **尾调用**
/// ```
///
/// ⇒ 语义 = **"按名字显示一个弹窗"**（表里没有该名字 ⇒ 静默返回，不 panic —— 未命中臂
/// `0x3a5e48` 只有恢复寄存器 + `ret`）。
///
/// 档位：**观测**。返回值：原版无返回值，本层返回"是否命中并置了可见"。
///
/// ⚠️ 承载说明：原版这是 `GraphwarRootNode` 的方法，而本仓库的 `GraphwarRootNode` 类型定义在
/// `#[cfg(feature = "gdext-bindings")] mod node_class` 里（不带 gdext 特性就没有这个类型）
/// ⇒ 本层把它落成**同模块的自由函数**，第 1 个参数 `host` 就是原版的 `self`。
```

### `L5616` — `fn show_pop_up<H: PopUpHost + ?Sized>(host: &mut H, name: &str) -> bool`

```rust
// 0x3a5d80 的空表/未命中短路
```

### `L5620` — `fn show_pop_up<H: PopUpHost + ?Sized>(host: &mut H, name: &str) -> bool`

```rust
// 0x3a5e7c
```

### `L5622` — `fn show_pop_up<H: PopUpHost + ?Sized>(host: &mut H, name: &str) -> bool`

```rust
// 0x3a5e84 + 0x3a5ea4
```

### `L5627–L5629` — const CLAP_ERROR_KIND_OFFSET: usize = 0xdd

```rust
/// clap 的 `ErrorKind` 字节在 `clap_builder::error::ErrorInner` 里的偏移：`+0xdd`。
///
/// 档位：**观测**（`0x3ab1d4 ldrb w8,[x19,#0xdd]`）。
```

### `L5632–L5634` — const CLAP_PRINT_KINDS_MASK: u8 = 0x2

```rust
/// 判定"这是 help/version 请求"的位掩码：`0x2`。
///
/// 档位：**观测**（`0x3ab1dc orr w8, w8, #0x2`）。
```

### `L5637–L5641` — const CLAP_PRINT_KINDS_EQ: u8 = 0x0e

```rust
/// 掩码后的比较值：`0xe`（= 14）。
///
/// 档位：**观测**（`0x3ab1e0 cmp w8, #0xe`）。
///
/// Linux 0x3b52bb 观测帮助为 0x0c、版本为 0x0e。见 fixtures/root_args_truth.jsonl。
```

### `L5644–L5646` — const CLAP_ERROR_INNER_SIZE: usize = 0xe0

```rust
/// `clap_builder::error::ErrorInner` 的大小：**224 字节**（`0xe0`）、对齐 8。
///
/// 档位：**观测**（`0x3ab1f4 mov w1,#0xe0` + `0x3ab1f8 mov w2,#0x8` 传给 `__rust_dealloc`）。
```

### `L5649` — enum HelpOutcome

```rust
/// [`GraphwarRootNode::print_help_and_exit_if_requested`] 的两种结局。
```

### `L5652` — `enum HelpOutcome`

```rust
/// 不是 help/version 请求 ⇒ **继续**（原版接着走别的分支）。
```

### `L5654` — `enum HelpOutcome`

```rust
/// 是 ⇒ `Error::print(..)` + `stdout().flush()` + `fflush(0)` + `_exit(0)`。
```

### `L5658` — fn classify_cli_error(error_kind: Option<u8>) -> HelpOutcome

```rust
/// 原版错误字节的独立判据。运行时使用 clap 的枚举，不读取库的私有布局。
```

### `L5661` — inline: `return HelpOutcome::Proceed;`

```rust
// 0x3ab1c8 的非 Err 臂
```

### `L5663` — `fn classify_cli_error(error_kind: Option<u8>) -> HelpOutcome`

```rust
// 0x3ab1dc + 0x3ab1e0 的判据：**或上 0x2 再比 0xe**
```

### `L5672–L5698`

```rust
// ---------------------------------------------------------------------------
// 11. `user_args` 与命令行参数表（2026-11-28 T113 落码）
// ---------------------------------------------------------------------------
//
// Android 0x3ab2bc 仅负责分隔和复制。派生体 0x3b0bd8（5752 B）交给
// clap 生成，选项来源见 fixtures/user_args_table.tsv。
//
// # `user_args` 逐条指令（arm64 `0x3ab2bc`）
//
// ```text
// 0x3ab2e4  bl std::env::args()                  ; 进程 argv
// 0x3ab2f0  bl Vec<String>::from_iter            ; 收集成 Vec<String>
// 0x3ab334  ldr x12,[elem,#0x10] ; 0x3ab338 cmp x12,#2     ; 只认长度 == 2 的元素
// 0x3ab344  ldrh w11,[ptr] ; 0x3ab348 cmp w11,w10          ; w10 = 0x2d2d = "--"
// 0x3ab350  ...                                  ; 命中 ⇒ 算「后面还有几个」（x25 = len-1-index）
// 0x3ab3a0  mov x8,#0x7267 / movk #0x7061,lsl16 / movk #0x7768,lsl32 / movk #0x7261,lsl48
// 0x3ab3c0  str x8,[x0]                          ; 首元素 = "graphwar"（8 字节）
// 0x3ab490  add x23, x8, #0x18                   ; 从命中项**下一个**开始
// 0x3ab4ac  bl String::clone                     ; 逐条克隆
// 0x3ab328  cmp x8,x26 ; b.eq 0x3ab380           ; 扫完没命中 ⇒ 只造 ["graphwar"]
// ```
//
// ⇒ **`user_args()` = `["graphwar"] ++ argv[pos("--")+1..]`**，`pos` 取**第一个** `"--"`
// （命中即跳进构造臂，不再扫）。
//
// 例如没有前导分隔符时，`--broker-address …` 不会到达解析器。长选项为连字符，
// `broker_address` 同时也是可用别名，见 fixtures/root_args_truth.jsonl。
```

### `L5700–L5703` — const USER_ARGS_PROGRAM_NAME: &str = "graphwar"

```rust
/// 合成 argv[0]：**`"graphwar"`**（8 字节，`0x3ab3a0`–`0x3ab3b8` 的四条 `movk` 拼出
/// `0x7261_7768_7061_7267`，`0x3ab3c0 str x8,[x0]` 写进新分配的首元素）。
///
/// 档位：**观测**。
```

### `L5706–L5708` — const USER_ARGS_SEPARATOR: &str = "--"

```rust
/// 分隔符：**`"--"`**（长度 2 + 前两字节 `0x2d2d`）。
///
/// 档位：**观测**（`0x3ab310 mov w10,#0x2d2d` + `0x3ab338 cmp x12,#2` + `0x3ab348 cmp w11,w10`）。
```

### `L5711–L5716` — fn user_args_from<I>(argv: I) -> Vec<String>

```rust
/// `user_args` 的**纯函数内核**：给定完整 argv（含 argv[0]），返回 clap 实际看到的参数表。
///
/// 规则（与 `0x3ab2bc` 逐条对应）：
/// 1. 首元素固定是 [`USER_ARGS_PROGRAM_NAME`]（**原版合成的**，不是进程真实 argv[0]）；
/// 2. 从 argv 里找**第一个** [`USER_ARGS_SEPARATOR`]，把它**之后**的元素按原样接上；
/// 3. 没有分隔符 ⇒ **只剩** `["graphwar"]`（分隔符之前的参数**全部丢弃**）。
```

### `L5721` — `fn user_args_from<I>(argv: I) -> Vec<String>`

```rust
// 0x3ab2f0：收集成 Vec<String>（原版是 std::env::args().collect()）
```

### `L5723` — `fn user_args_from<I>(argv: I) -> Vec<String>`

```rust
// 0x3ab380 / 0x3ab3a0：先造出只有 "graphwar" 的那个 Vec
```

### `L5726` — `fn user_args_from<I>(argv: I) -> Vec<String>`

```rust
// 0x3ab330–0x3ab34c：找第一个 len==2 且字节为 "--" 的元素
```

### `L5728` — `fn user_args_from<I>(argv: I) -> Vec<String>`

```rust
// 0x3ab490：从 pos+1 开始逐条 clone（等价于 all[pos+1..].iter().cloned()）
```

### `L5734–L5735` — struct Args

```rust
/// Android 0x3b0bd8/0x3b2250 的 clap 派生体。五个隐藏别名都由 Linux
/// 0x3aab20 实测接受，长名和帮助文本参照 `CLI_ARG_TABLE`。
```

### `L5753` — struct StartupOptions

```rust
/// Linux 0x3a27c6 时仍在栈和寄存器中的五个值，类型名为复原端所加。
```

### `L5764` — fn startup_from(argv: Vec<String>, mut log: impl FnMut(u32, String)) -> StartupOptions
- Scope: `impl Args`

```rust
/// 根节点初始化时再次解析。clap 报错整组回退，两个 SocketAddr 各自失败。
```

### `L5769` — `impl Args > fn startup_from(argv: Vec<String>, mut log: impl FnMut(u32, String)) -> StartupOptions`

```rust
// 0x3a24af..0x3a24d3
```

### `L5778` — `impl Args > fn startup_from(argv: Vec<String>, mut log: impl FnMut(u32, String)) -> StartupOptions`

```rust
// 0x3a2564 / 0x3a26af。与在线目录内容的解析不同，此处没有 trim。
```

### `L5799` — fn user_args() -> Vec<String>
- Scope: `impl GraphwarRootNode`

```rust
/// Android 0x3ab2bc / Linux 0x3b5390。保留首个分隔符之后的所有参数。
```

### `L5804–L5805` — fn print_help_and_exit_if_requested()
- Scope: `impl GraphwarRootNode`

```rust
/// Android 0x3ab19c / Linux 0x3b5290。只处理主动请求的帮助、版本。
/// 其他解析错误留给创建根节点时的第二次解析，首次解析不打印它们。
```

### `L5813–L5814` — `impl GraphwarRootNode > fn print_help_and_exit_if_requested()`

```rust
// SAFETY: fflush(NULL) 刷新所有 C 输出流，随后按原版 0x3b5370
// 直接退出进程。调用点在 Core，尚未创建游戏节点和后台线程。
```

### `L5824` — struct CliArgSpec

```rust
/// 一条 CLI 参数的实测规格。
```

### `L5827` — `struct CliArgSpec`

```rust
/// `Arg::new(<id>)` 的 id（= 原版 `Args` 的字段名）。
```

### `L5829` — `struct CliArgSpec`

```rust
/// `.long(...)` 的长名（kebab-case）。
```

### `L5831` — `struct CliArgSpec`

```rust
/// `.value_names([...])` 的显示名（= id 的大写形式）。
```

### `L5833` — `struct CliArgSpec`

```rust
/// `help` 原文。
```

### `L5835` — `struct CliArgSpec`

```rust
/// 值类型：`true` = `u16`（端口），`false` = `String`（地址）。
```

### `L5837` — `struct CliArgSpec`

```rust
/// 解析完默认值后字段是否必须有值（`from_arg_matches_mut`）。
```

### `L5839` — `struct CliArgSpec`

```rust
/// id / value_name / help / long 四个串在 `.rodata` 的槽地址（arm64）。
```

### `L5843–L5859` — const CLI_ARG_TABLE: [CliArgSpec; 5] = [

```rust
/// `#[derive(Args)]` 生成的 5 条命令行参数（= `Args` 结构体的 5 个字段）。
///
/// 档位：**观测**（id / long / value_name / help 四条串各有 `.rodata` 槽地址与长度，
/// `from_arg_matches_mut` 的 `try_remove_one` 长度、`Error::raw` 次数、`Arg::value_parser`
/// 的 `ValueParserFactory` 单态类型都互相对上）。五个显示名与默认值另经 Linux 帮助输出核验。
///
/// 取证链（arm64）：
/// * `augment_args` **`0x3b0bd8`** / 5752 B：5 次 `Arg::value_names`、3 次
///   `_<u16 as ValueParserFactory>::value_parser`（`0x3b1178`/`0x3b1518`/`0x3b1890`）、
///   2 次 String 的 `Arg::value_parser`，5 次 `StyledStr::from`（help 串，长度 149/43/30/95/152）；
/// * `FromArgMatches::from_arg_matches_mut` **`0x3b2250`** / 860 B：5 次 `try_remove_one`，
///   长度依次 **14 / 14 / 11 / 11 / 20**（= 5 个 id 的字节数），其中 u16 那份单态被
///   **14/11/11** 三处用（⇒ 3 个端口），String 那份被 **14/20** 两处用（⇒ 2 个地址）；
///   随后 2 次 `clap_builder::error::Error::raw`（长度 **64** = `"The following required
///   argument was not provided: broadcast_port"`、**61** = 同句 + `logger_port`）
///   这两个字段有默认值，原版 Linux `-- --help` 分别显示 42968、46868。
/// * 命令名/版本：`Command::new("Graphwar II")` + 版本 `"0.1.0"`（`.rodata 0x19afd2` / `0x19afdd`）。
```

### `L5908–L5910` — const CLI_COMMAND_NAME: &str = "Graphwar II"

```rust
/// `Command::new(...)` 的命令名：**`"Graphwar II"`**（`.rodata 0x19afd2`，11 字节）。
///
/// 档位：**观测**（`augment_args` 里唯一一次 `StyledStr::from` 长度 11 的调用）。
```

### `L5913–L5917` — const CLI_VERSION: &str = "0.1.0"

```rust
/// clap 报的版本号：**`"0.1.0"`**（`.rodata 0x19afdd`，5 字节）。
///
/// 档位：**观测**（紧跟命令名之后的 5 字节，与 `Command::version` 的取用点相邻）。
///
/// ⚠️ 与游戏版本 `2.0.60`（`graphwar_version_get_full_version`）**不是同一个东西**。
```

### `L5928` — fn first_element_is_the_synthesized_program_name()
- Scope: `mod user_args_tests`

```rust
/// 合成 argv[0] 是 `"graphwar"`（8 字节），且**真实 argv[0] 被丢弃**。
```

### `L5932` — inline: `assert_eq!(USER_ARGS_PROGRAM_NAME.len(), 8);`

```rust
// str x8,[x0] 写 8 字节
```

### `L5937` — fn only_arguments_after_the_separator_survive()
- Scope: `mod user_args_tests`

```rust
/// 只取 `--` **之后**的参数；`--` 本身不进结果。
```

### `L5944` — fn without_separator_everything_is_dropped()
- Scope: `mod user_args_tests`

```rust
/// 没有 `--` ⇒ 只剩 `["graphwar"]`（前面的 `--broker-address` 也会被丢弃）。
```

### `L5954` — fn the_first_separator_wins()
- Scope: `mod user_args_tests`

```rust
/// 取**第一个** `--`（命中即跳进构造臂，不再扫）。
```

### `L5961–L5962` — fn only_the_exact_two_byte_separator_matches()
- Scope: `mod user_args_tests`

```rust
/// 判据是「长度 == 2 且两字节 == `--`」：不是 `--` 的 2 字节串不命中，
/// 更长的 `--xxx` 也不命中（`0x3ab338 cmp x12,#2` + `0x3ab348 cmp w11,w10`）。
```

### `L5976` — fn real_argv_starts_with_the_synthesized_name()
- Scope: `mod user_args_tests`

```rust
/// 真进程 argv 也必须走同一条规则（本测试跑在 `cargo test` 里，argv 里没有 `--`）。
```

### `L5984` — fn cli_arg_table_matches_the_binary_lengths()
- Scope: `mod user_args_tests`

```rust
/// 参数表：5 条、3 个端口、2 个必填，且每条串的字节数必须等于反汇编里读出的长度。
```

### `L5990` — `mod user_args_tests > fn cli_arg_table_matches_the_binary_lengths()`

```rust
// 必填的正好是两个端口（Error::raw 的两条消息只点名这两个）
```

### `L5993` — `mod user_args_tests > fn cli_arg_table_matches_the_binary_lengths()`

```rust
// 长度（= .rodata 里紧邻槽之间的差，全部由反汇编的 (ptr,len) 实参读出）
```

### `L6008` — `mod user_args_tests > fn cli_arg_table_matches_the_binary_lengths()`

```rust
// value_name 必须就是 id 的大写
```
