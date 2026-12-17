# Reverse-Engineering Annotations: `src/graphwar_mode_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_mode_manager.rs`)
- **Current location**: `src/graphwar_mode_manager.rs`
- **Migrated comment lines**: 117 full-line comments (48 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L25`

```rust
//! `GraphwarModeManager` 保存计时、坐标轴、函数三种模式。回合模式存放在
//! `GraphwarTurnManager`。界面上的四个按钮见 `docs/16-client.md` §16、§30.6。
//!
//! 〔观测〕准备页通过 `GraphwarBackend` 和 `GraphwarGameClient` 请求改档。
//! 服务端检查房主身份，`GraphwarGameStateManager` 在 Setup 下读取当前值再写回。
//! 客户端收到 45/46/47/48 后更新各自的管理器。见 `tools/backend_requests.py`、
//! `tools/client_remote_dispatch_oracle.py`、`tools/mode_requests.py`。
//!
//! 〔逐位〕Linux 0x47651b、0x477470、0x476661 分别写入分配起点 +0x31、
//! +0x32、+0x30。回合模式由 0x47679b 调 0x462d20。每次改档发一条对应事件。
//! 新连接的重播另由两处订阅触发，见 `tools/mode_publish.py`。
//!
//! 〔观测〕Android 2.0.60 的 `handle_server_remote_event` 调用三个具名 setter，
//! `GraphwarLevelManager::setup_level` 也调 `set_time_mode`。服务端的改档路径
//! 内联写表和入队，直接调用图只覆盖部分写入点。
//!
//! ## 原版函数清单（arm64 符号，`观测`）
//!
//! `GraphwarModeManager`: `new`、`set_axis_mode`、`set_function_mode`、`set_time_mode`、
//! `send_all_info_events`、`subscribe_to_events_event_handler`（只有 `{{closure}}`）。
//! 另有 `AxisMode`/`FunctionMode`/`TimeMode` 的 serde `serialize`/`deserialize`
//! （枚举变体取值见 `docs/07` §5.2，**本模块不重抄**）。
//!
//! 注意 `0x4b07a0` 上**三个** `__FieldVisitor::expecting` 是同一地址（`14` 字节的
//! 同一个函数体）——链接器把三个枚举的同形小函数合并了，别误读成"只有一个枚举"。
```

## Item & Inline Reverse-Engineering Comments

### `L35–L37` — enum AxisMode

```rust
/// `axis_mode`（`docs/07` §5.2，判别值 = 声明顺序，`逐位`）。
///
/// 语义：坐标轴网格画多密。`OnlyMain` 只画主轴，`EveryUnit` 每格都画。
```

### `L48` — enum FunctionMode

```rust
/// `function_mode`（`docs/07` §5.2，`逐位`）。2 个变体。
```

### `L57–L71` — enum TimeMode

```rust
/// `time_mode`（`docs/07` §5.2，`逐位`）。6 个变体，**按秒数升序**，最后一个是无限。
///
/// # 唯一定义（T78 收敛，`docs/06-verification.md` (6-120)）
///
/// 本轮之前这个枚举有**两份定义**：这里 + `graphwar_setup_control.rs` 里一份
/// （那份**没有** `#[repr(u8)]`，且多 `PartialOrd/Ord/Hash`）。原版只有一个
/// `enum TimeMode`（单态 `0x3cbce0`、跳表 `0x1c6350`），所以本轮把
/// `graphwar_setup_control` 那份**定义删掉**、改成 `pub use` 指到这里，
/// 两份的 derive 集合取**并集**（`PartialOrd/Ord/Hash` 从被删的那份接过来）。
///
/// 界面/循环那一侧的固有项（`ALL`/`from_u8`/`as_u8`/`name`/`icon_path`/
/// `duration_secs`/`initial_timer_secs`/`timer_label`/`next`/`prev`/`from_level_byte`）
/// 仍写在 `graphwar_setup_control.rs` 的 `impl TimeMode` 里 —— 同一个 crate 内给
/// 别处定义的类型写 inherent impl 是合法的，而且那些项的证据（图标表 `0x4c9190`、
/// 名字表 `.data.rel.ro`）属于界面侧。**`ALL` 只在界面侧存在一处**。
```

### `L85–L88` — fn seconds(self) -> Option<u32>
- Scope: `impl TimeMode`

```rust
/// 每回合的秒数；`TimerInf` 没有时限（原版 `turn_inf.svg`，无倒计时）。
///
/// 这是**数据层真值**；界面侧的 [`graphwar_setup_control::TimeMode::duration_secs`]
/// 转调本函数（T78 收敛前它是第二份手写 `match`，见 `docs/06-verification.md` (6-120)）。
```

### `L100–L104` — fn icon(self) -> &'static str
- Scope: `impl TimeMode`

```rust
/// 界面上那张图标的资源名（`docs/16-client.md` §28 的 `.rodata` 实测值）。
///
/// 界面侧 [`graphwar_setup_control::TimeMode::icon_path`] 转调本函数；那张
/// `.rodata` 表 `TIME_MODE_ICONS` 仍留在 `graphwar_setup_control`，并由单测
/// `time_mode_icon_table_matches_the_canonical_impl` **逐项交叉校验**（T78）。
```

### `L116–L124` — fn as_str(self) -> &'static str
- Scope: `impl TimeMode`

```rust
/// 协议里用的名字（serde 外部表示的变体名）。
///
/// 界面侧 [`graphwar_setup_control::TimeMode::name`] 转调本函数；名字表
/// `MODE_NAME_TABLE` 仍留在 `graphwar_setup_control`，由单测
/// `time_mode_name_table_matches_the_canonical_impl` 逐项交叉校验（T78）。
///
/// **逐位**：单态 `0x3cbce0` 的 `Serialize` 体里是跳表 `0x1c6350`（6 项），每个 case
/// 一条 `lea r?,[rip+变体名]` + `mov r32,LEN`（LEN 自校验）⇒ 线上写的就是变体名字面量。
/// 见 `fixtures/struct_audit_plan2.txt` §1 E6 与 `docs/06-verification.md` (6-109.4)。
```

### `L136–L137` — fn from_str(s: &str) -> Option<Self>
- Scope: `impl TimeMode`

```rust
/// 从协议名解析（反方向 = serde 的 `visit_str` 逐名字比较；未知名字返回 `None`，
/// 与 serde 的「未知变体 ⇒ 反序列化失败」一致）。
```

### `L151–L155` — impl AxisMode

```rust
/// **协议名**（serde 外部表示）的两个方向：`serialize_str(变体名)` / `visit_str` 逐字节比较。
///
/// **逐位**：单态 `0x3cb560` 的 `Serialize` 体里是跳表 `0x1be124`（4 项），每个 case
/// 一条 `lea r?,[rip+变体名]` + `mov r32,LEN`（LEN 自校验）；变体名与判别值见
/// `fixtures/struct_audit2.tsv` 的 `AxisMode` 行（`docs/06-verification.md` (6-109.4)）。
```

### `L157` — fn as_str(self) -> &'static str
- Scope: `impl AxisMode`

```rust
/// 协议里用的名字。
```

### `L167` — fn from_str(s: &str) -> Option<Self>
- Scope: `impl AxisMode`

```rust
/// 从协议名解析（未知名字 ⇒ `None`）。
```

### `L179–L182` — impl FunctionMode

```rust
/// **协议名**（serde 外部表示）的两个方向，见 [`AxisMode`] 的同一段说明。
///
/// **逐位**：单态 `0x3cb670` 没有跳表（2 变体走 `cmp byte,0` + `cmovne`），
/// 两个变体名都在 `.rodata` 里、由 `Serialize` 的两条 `lea` 取用（`docs/06-verification.md` (6-109.4)）。
```

### `L184` — fn as_str(self) -> &'static str
- Scope: `impl FunctionMode`

```rust
/// 协议里用的名字。
```

### `L192` — fn from_str(s: &str) -> Option<Self>
- Scope: `impl FunctionMode`

```rust
/// 从协议名解析（未知名字 ⇒ `None`）。
```

### `L202–L227` — struct GraphwarModeManager

```rust
/// 三个模式的**同一个**持有者。
///
/// `TurnMode` 故意**不在这里**（见模块文档）。加进来会与
/// `graphwar_turn_manager` 形成两个真相，而机器码里没有第二个副本。
///
/// # 事件流（任务 40 补，`wired` 的第二件）
///
/// `new`（x86 `0x5186c0`）**只订阅 1 条**（`观测`）：
///
/// ```text
/// 0x518753  lea rsi,'new_connection_event' / 0x518761 mov edx,0x14
/// 0x51875a  lea r8, slot 0x9626c8 (+0x20 = 0x9626e8 → 跳板 0x5186a0 → 0x5185a0 send_all_info_events)
/// 0x51876c  call [slot 0x9bac88] -> 0x3d38f0          ; subscribe_to_event
/// ```
///
/// ⚠️ 这与 `docs/16` §41 的"15 号槽 `assembled`"相比**多一条新事实**：
/// 该模块订阅的是 `new_connection_event`（不是四个 `*_mode_change_request`），
/// 也就是说"收到新连接就把三个模式重播一遍"，**不**从服务器遥控里订阅模式变更。
///
/// `new` 同时给出 32 字节布局（`观测`，`0x5186ff`–`0x51870b`，管理体基址 = `rax+0x18`）：
/// `+0x00` 弱自句柄 / `+0x08` 事件队列 `Rc` / `+0x10` 容器 `Weak` /
/// `+0x18` `word 0x0301`（= 两个模式字节 `0x01/0x03`，第三个 `+0x1a = 0`）。
/// Linux 0x51870b 的初值顺序为 Timer1m、EveryUnit、NormalFunction。
///
/// 发方向 3 条（`观测`，arm64 `0x497dc8` / `0x497ec0` / `0x497e44` + `0x497f3c`）：
/// `AxisModeInfo`(45) / `FunctionModeInfo`(46) / `TimeModeInfo`(48)。
```

### `L246` — const SUBSCRIBED_EVENTS: [&str; 1] = ["new_connection_event"]

```rust
/// `new` 订阅的那一条（`0x518753` 的 `lea rsi` + `mov edx, 0x14`）。
```

### `L250` — fn new(
- Scope: `impl GraphwarModeManager`

```rust
/// Linux 0x5186c0，经 0x9bbcf0 在 0x4512b6、0x517d36 各构造一次。
```

### `L277` — fn with_modes(
- Scope: `impl GraphwarModeManager`

```rust
/// 独立测试用的模式快照，与实机的共享队列隔离。
```

### `L291` — fn set_axis_mode(&mut self, axis_mode: AxisMode)
- Scope: `impl GraphwarModeManager`

```rust
/// Android 0x497dc8，写入后发 45。
```

### `L301` — fn set_function_mode(&mut self, function_mode: FunctionMode)
- Scope: `impl GraphwarModeManager`

```rust
/// Android 0x497ec0，写入后发 46。
```

### `L311–L312` — fn set_time_mode(&mut self, time_mode: TimeMode)
- Scope: `impl GraphwarModeManager`

```rust
/// Linux 0x518530，0x49be4d 经 0x9bbfc8 调用。+0x18 写入后在 0x518569 发 48。
/// arm64 0x497e44 具有相同 Location :113，见 tools/turn_manager_oracle.py。
```

### `L326` — fn get_function_mode(&self) -> FunctionMode
- Scope: `impl GraphwarModeManager`

```rust
/// 读取当前函数模式（对应原版 `FunctionPoints` 等路径读取的 `function_mode` 字节）。
```

### `L331` — fn get_time_mode(&self) -> TimeMode
- Scope: `impl GraphwarModeManager`

```rust
/// 读取当前时间模式（对应原版结构体中的 `time_mode` 字节）。
```

### `L336–L337` — fn send_all_info_events(&mut self)
- Scope: `impl GraphwarModeManager`

```rust
/// 对应 `0x497f3c`：三个事件按 `45 / 46 / 48` 顺序全量广播。
/// 0x5185e5、0x518611、0x51863c 各借用队列一次。turn_mode 在另一管理器中。
```

### `L356` — fn new_registers_the_single_observed_subscription()
- Scope: `mod tests`

```rust
/// 订阅方向：`new`（`0x5186c0`）只订一条 `new_connection_event`。
```

### `L406` — `mod tests > fn setters_write_back_and_emit()`

```rust
// 判别值与 `docs/07` §3.3 全表的 45 / 46 / 48 一致
```

### `L426` — fn new_connection_replays_three_modes()
- Scope: `mod tests`

```rust
/// `new_connection_event` 的处理 = 三个模式全量重播（跳板 `0x5186a0` → `0x5185a0`）。
```
