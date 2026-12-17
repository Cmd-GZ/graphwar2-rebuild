# Reverse-Engineering Annotations: `src/graphwar_game_state_manager.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_game_state_manager.rs`)
- **Current location**: `src/graphwar_game_state_manager.rs`
- **Migrated comment lines**: 1122 full-line comments (623 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L20`

```rust
//! GraphwarGameStateManager 负责房间阶段、回合、同步确认和结算。
//!
//! 〔观测〕Linux `0x477bc0` 构造 296 字节实例，模块表第 7 项保存强引用。
//! 数据 +208 是弱自引用，+216 是共享队列，+224 是容器弱引用。订阅使用
//! [`WeakCaller`]，由 [`GraphwarEventHandler`] 持有。地址和派发名见 [`SUBSCRIBED_EVENTS`]。
//!
//! | tag | 订阅点 | 回调入口 | 行为 |
//! |---|---|---|---|
//! | 0 | `0x477c92` | `0x470840` | 取出到点的回调，检查超时开火、返回准备室 |
//! | 5 | `0x477ce8` | `0x477140` | 准备中且未锁时按玩家数接纳，已满 10 人则静默。其余状态或已锁时排入 6 |
//! | 14 | `0x477d3e` | `0x476a20` | 清理待移除实体，按士兵表、坐标及生命状态发 44，检查自动开火 |
//! | 6 | `0x477d94` | `0x477540` | 移除连接，按阶段决定是否结算，原最小连接离开时请求清理封禁 |
//! | 37 | `0x477dea` | `0x4758b0` | 从待开火表移除该 owner 的所有项，表空发 38 |
//! | 51 | `0x477e40` | `0x4741a0` | 按皮肤名更新所属士兵的死亡特效 |
//! | 71 | `0x477e96` | `0x473d00` | 统计 `-skip`，全员同意后检查开局条件 |
//!
//! 〔逐位〕`tools/state_callbacks_oracle.py` 复跑两个角色、七个入口和状态写入。
//! `tools/room_cycle_oracle.py` 从上行请求一直跑到换人或回大厅，保存逐次事件、
//! 坐标点列摘要和主网格摘要。哈希表迭代顺序和摘要覆盖范围见 `docs/06-verification.md`。
//! 离线 [`crate::game::OfflineMatch`] 的计数工具单独位于 `_scaffold/offline_events.rs`。
```

## Item & Inline Reverse-Engineering Comments

### `L55–L56` — enum GraphwarGameState

```rust
/// Android 0x4a52f4 / 0x4a53e8 的 serde 类型。Linux 0x46f020 跳表与
/// 0x46f0c0 读取的名称序列一致。根节点、房间、事件和客户端共享该类型。
```

### `L71` — fn as_u8(self) -> u8
- Scope: `impl GraphwarGameState`

```rust
/// 原始判别值（`0..=7`）。
```

### `L76` — const VARIANTS: [Self; 8] = [
- Scope: `impl GraphwarGameState`

```rust
/// Linux 0x9586d0 的八个项目，按 serde 序号排列。
```

### `L100` — fn is_in_match(self) -> bool
- Scope: `impl GraphwarGameState`

```rust
/// 是否处于对局进行态（`WaitingForFunctions..=ExecutingResults`，即 `2..=5`）。
```

### `L111` — fn as_str(self) -> &'static str
- Scope: `impl GraphwarGameState`

```rust
/// 协议里用的名字。
```

### `L130–L131` — enum GraphwarGameResult

```rust
/// Android 符号与 macOS 的 serde 字段访问器保留了 GraphwarGameResult 类型名。
/// Linux 0x478133..0x478236 写 0、1、2。变体拼写为推断，不作为协议字符串。
```

### `L141` — fn from_u8(raw: u8) -> Option<Self>
- Scope: `impl GraphwarGameResult`

```rust
/// 只解析已裁决的结果。未定值分别为 3 和 0xff。
```

### `L151` — fn from_alive(team1: bool, team2: bool, limit_set: bool) -> Self
- Scope: `impl GraphwarGameResult`

```rust
/// 双方都有存活实体时只检查回合上限是否存在，包括 Some(0)。
```

### `L162–L165` — const ENDING_TO_SETUP_DELAY_TICKS: u32 = 300

```rust
/// `EndingGame` 状态下等待自动返回 `Setup` 的延迟 tick 数（300 tick = 60 Hz 下 5.0 秒）。
///
/// 证据档：**逐位**（三平台 `queue_end_turn_trigger` 闭包立即数 300 写入回大厅截止 tick，
/// `handle_tick` 第 ③ 段在服务端侧判 `now_tick > return_to_setup_tick` 后清零并回 `Setup`）。
```

### `L168–L170` — const MAX_PLAYERS: usize = 10

```rust
/// 房间最大玩家数上限（`request_new_player` 与 `handle_new_connection_event` 共享门限）。
///
/// 证据档：**逐位**（Linux / Android arm64 / Windows 2.0.60 三平台均以无符号比较 `< 10` 门控）。
```

### `L173–L175` — const MAX_SOLDIERS_PER_PLAYER: usize = 5

```rust
/// 单名玩家最大士兵数上限（`add_soldier_to_player` 门限）。
///
/// 证据档：**逐位**（Linux / Android arm64 / Windows 2.0.60 三平台均以无符号比较 `< 5` 门控）。
```

### `L178–L181` — const EXECUTION_LEAD_IN_TICKS: u32 = 60

```rust
/// `execute_results` 弹道激活与命中/销毁前摇 tick 数（60 tick = 60 Hz 下 1.0 秒）。
///
/// 证据档：**逐位**（三平台 `execute_results` 中 `FunctionActive`、`QueueDestroyObstacle`、
/// `LifeQueuedDeath`、`EffectInfo` 均加立即数 60）。
```

### `L184–L186` — const EXECUTION_END_TURN_OFFSET_TICKS: u32 = 120

```rust
/// `execute_results` 回合结束触发器相对当前 tick 的基础偏移（120 tick = 60 前摇 + 60 淡出）。
///
/// 证据档：**逐位**（三平台 `execute_results` 计算 `current_tick + 120 + points.len() / 30`）。
```

### `L189–L191` — const EXECUTION_POINTS_PER_TICK: u32 = 30

```rust
/// 弹道每 tick 揭示点数（30 点/tick，三平台以无符号魔数除法 `/ 30` 计算）。
///
/// 证据档：**逐位**。
```

### `L194–L196` — const OBSTACLE_HOLE_RADIUS: f64 = 0.5

```rust
/// `execute_results` 排队销毁障碍的默认炸坑半径（0.5 棋盘单位）。
///
/// 证据档：**逐位**（Linux / Android arm64 / Windows 2.0.60 三平台加载双精度常量 0.5）。
```

### `L199–L201` — const SHOT_STEP: f64 = 0.01

```rust
/// `fire_functions` 构造 `GraphwarShotCalculator` 时使用的采样步长（0.01 棋盘单位）。
///
/// 证据档：**逐位**（三平台向 `calculate_shot_results` 传入双精度常量 0.01 与 `dig_holes = true`）。
```

### `L204–L208` — fn time_mode_turn_ticks(mode: TimeMode) -> Option<u32>

```rust
/// `TimeMode` 到单回合时限 tick 数的映射（60 Hz）。
///
/// 证据档：**逐位**（Android arm64 `GraphwarTurnManager::next_turn` 六分支立即数：
/// `Timer30s = 1800`、`Timer1m = 3600`、`Timer2m = 7200`、`Timer3m = 10800`、
/// `Timer5m = 18000`、`TimerInf = None`）。
```

### `L220`

```rust
/// GSM +48 原样保留计算器的 32 字节枚举。0x472470 只对其中三个变体产生事件。
```

### `L223–L224` — type TickTrigger = Box<dyn FnMut(&mut GraphwarGameStateManager)>

```rust
/// 0x4708b6 每项 16 字节，0x47091f 通过虚表 +0x20 传入 &mut Self。
/// 0x959350 的实例零捕获，入口 0x4759f0。FnMut 是据调用槽推断的约束。
```

### `L227` — const EVENT_TICK: u16 = 0

```rust
/// `tick_event` 的判别值（订阅 1；也是 [`Event::TickEvent`]）。
```

### `L229` — const EVENT_NEW_CONNECTION: u16 = 5

```rust
/// `new_connection_event` 的判别值（订阅 2）。
```

### `L231` — const EVENT_CONNECTION_REMOVED: u16 = 6

```rust
/// `connection_removed_event` 的判别值（订阅 4）。
```

### `L233` — const EVENT_ENTITY_REMOVED: u16 = 14

```rust
/// `entity_removed_event` 的判别值（订阅 3）。
```

### `L235` — const EVENT_FUNCTION_POINTS: u16 = 37

```rust
/// `function_points_event` 的判别值（订阅 5）。
```

### `L237` — const EVENT_SKIN_GRAPHICS_INFO: u16 = 51

```rust
/// `skin_graphics_info_event` 的判别值（订阅 6）。
```

### `L239` — const EVENT_CHAT_MESSAGE: u16 = 71

```rust
/// `chat_message_event` 的判别值（订阅 7）。
```

### `L242` — struct Subscription

```rust
/// 一条订阅（`new` 里一次 `subscribe_to_event`）。
```

### `L245` — `struct Subscription`

```rust
/// 事件名（`.rodata` 原文，长度已与 `docs/07` §7.2 对上）。
```

### `L247` — `struct Subscription`

```rust
/// 判别值（`0x3d38f0` 的分派结果）。
```

### `L249` — `struct Subscription`

```rust
/// 原版处理器名（arm64 `.symtab` 原文；x86 侧无名）。
```

### `L251` — `struct Subscription`

```rust
/// 订阅点：`0x477bc0` 体内那条 `call [0x9bac88]`。
```

### `L253` — `struct Subscription`

```rust
/// 处理器入口（x86 vaddr）。
```

### `L255` — `struct Subscription`

```rust
/// 处理器**体内**（不含被调函数）的 `add_event` 处数。
```

### `L257` — `struct Subscription`

```rust
/// 我方是否真的实现了这个处理器（7/7 均已落码，见模块文档 §4）。
```

### `L261` — const SUBSCRIBED_EVENTS: [Subscription; 7] = [

```rust
/// `GraphwarGameStateManager::new` 的 7 条订阅（**观测**，见模块文档 §1）。
```

### `L330` — struct GraphwarGameStateManager

```rust
/// 〔观测〕Linux 0x477bc0、0x522b50。偏移相对 Rc 盒的 +0x18。
```

### `L334–L337` — `struct GraphwarGameStateManager`

```rust
/// 数据 `+0x18` 上的连接号表。0x477304 接纳时写入，0x470eb0 同步时克隆。
///
/// 依据 `handle_chat_message` (`0x473dbf`–`0x473df6`)：遍历它，逐个查"是否已在
/// `skip_votes` 里"，**全都在**才往下走（= 所有人都同意跳过）。
```

### `L339–L340` — `struct GraphwarGameStateManager`

```rust
/// `fire_functions` 产出的待执行结算项列表（原版 `GraphwarGameStateManager` 实例内 Vec 字段），
/// 在 `execute_results_on_container` 中被逐条取出并消费。
```

### `L342–L372` — `struct GraphwarGameStateManager`

```rust
/// 数据 **`+0x48`**（元素指针 `+0x50` / len `+0x58`）的 `Vec<u32>`：
/// **"已登记、还没开火的士兵 id"**（T114 落码时新增，见 `docs/06-verification.md` (6-161)）。
///
/// 四条独立证据（`观测`）：
/// * `request_fire_function` 把 `&mut self+0x48` 交给 `Vec::retain`（`0x4754eb lea rdi,[rbx+0x48]`
///   + `0x475514 call`），而 `Vec::retain` 的单态化体按 `+8` 取元素指针、按 `+0x10` 取 len
///   ⇒ 该 Vec 的 (ptr, len) 在 `+0x50` / `+0x58`；
/// * 同一函数随后读 `0x475519 cmp qword [rbx+0x58], 0`（= **len == 0**）作闸门 ⇒ `+0x58` 是 len；
/// * `fire_functions`（`0x470eb0`，F1）**消费并清空**它（arm64 `str xzr,[x25,#0x58]`）。
///   ⇒ 它装的就是"这一批要开火的士兵"，用完清空；
/// * 元素是**士兵 id**：retain 的谓词拿元素去查 `GraphwarSoldierManager` 那张
///   `soldier_id → owner_id` 表的 key（`docs/06-verification.md` (6-161.2) 的指令清单）。
///
/// **四个写点全部定名**（`docs/06-verification.md` (6-165)，T118 补齐）：
/// * **登记（整表替换）**：[`Self::set_state`]（`0x4780c0`）
///   在状态 **2 `WaitingForFunctions` / 4 `SynchronizingResults`** 两支里，把本表
///   **整表 ← `TurnManager::get_current_turn_soldiers()`**（旧缓冲区先 `__rust_dealloc`）；
/// * **摘除（按玩家）**：[`Self::request_fire_function`] 的 `Vec::retain`（`0x4754c0`）；
/// * **摘除（按 owner，摘空发 38）**：[`Self::handle_function_points`]（`0x4758b0`）；
/// * **摘除（单个，并广播 33）**：[`Self::report_fired_function`]（arm64 `0x4ab5dc`）；
/// * **清空**：`fire_functions`（`0x470eb0`，arm64 `0x4a7218` `str xzr,[x25,#0x58]`，
///   清之前先按表逐条广播 33）。
///
/// ⚠️ **T114（`docs/06-verification.md` (6-163.9) 遗留 3）的前提已被本轮证伪**：往这张表"登记"的代码
/// **不在** `request_update_function`（`0x475f50`）一族里 —— 那个函数整条（x86 `0x3c8` B /
/// arm64 `0x394` B，两个架构逐指令读完）只写 `GraphwarFunctionManager` 的函数表，
/// **一处都没有**写 `data+0x48/+0x50/+0x58`（见 §165.3 的负对照 N1）。
/// 所以登记路径**不需要**动 `src/game.rs`，本模块就是它的原版归属。
///
/// 三字偏移（`+0x48` cap / `+0x50` ptr / `+0x58` len）由 ≥4 个独立读写点互证，
/// 详见 [`Self::set_state`] 的文档。
```

### `L374–L390` — `struct GraphwarGameStateManager`

```rust
/// 数据 **`+0x60`**（cap）/ **`+0x68`**（ptr）/ **`+0x70`**（len）的 `Vec<u32>`：
/// **同步阶段还在等结果的连接 id 表**（T128 落码时新增，见 `docs/06-verification.md` (6-175)）。
///
/// 断线分支（`观测`）：`handle_connection_removed_event`（`0x477540`）末尾
/// ```text
/// 0x47780a  mov rax,[rbx+0x28] ...   ← 上一条 Vec（data+0x18 基 = players）的 retain
/// 0x477847  mov rax,[rbx+0x70]       ; len
/// 0x477854  mov rdx,[rbx+0x68]       ; ptr
/// 0x477860  cmp dword [rdx+rcx*4], ebp ; 线性找这个 connection_id
/// 0x4778c0  mov [rbx+0x70], rcx      ; 写回新 len（= Vec::retain 的压实写回）
/// 0x477913  test rcx,rcx / jne 0x477920
/// 0x477918  mov rdi,rbx / call 0x472470   ; ★ len == 0 ⇒ execute_results
/// ```
/// ⇒ (cap@`+0x60`, ptr@`+0x68`, len@`+0x70`)，元素 = **connection id**（拿来跟事件里的 id 比）。
///
/// 〔逐位〕双人房中连接 11、12 对应玩家 70、73。0x470eb0 写入 [11,12]，
/// 0x3dee00 处理来自 11 的两次确认后均剩 [12]，12 确认才进入执行阶段。
```

### `L392–L396` — `struct GraphwarGameStateManager`

```rust
/// 数据 **`+0x80`**（data ptr）/ **`+0x88`**（len）的一条 `Vec<u32>`：**敲过 `-skip` 的 entity id**。
///
/// 依据 `handle_chat_message` (`0x473d4d`–`0x473daf`)：先在表里线性找 `entity_id`
/// （4 字节步长），找不到就 `push`（`0x473daf mov %rbx,0x88(%rdi)` 写回长度）。
/// 容量那一格在 `+0x78`（`0x473d89 cmp %rbx,0x78(%rdi)`）。
```

### `L398–L409` — `struct GraphwarGameStateManager`

```rust
/// 数据 **+0x90**（cap）/ **+0x98**（ptr）/ **+0xa0**（len）的 `Vec<u32>`：
/// **"已请求移除的实体 id"表**，**只追加**。（T111 落码时新增；见 `docs/06-verification.md` (6-157.3)）
///
/// 三个写点（同一条 `push` 序列，逐条逐指令抄的）：
/// * `remove_all_players`（`0x4737a0`）：`0x473879`–`0x4738a4`，**每人一次**；
/// * `remove_soldier_from_player`（`0x476830`）：`0x4768e8`–`0x476913`，**只推最后那个士兵**；
/// * `request_remove_player`（`0x475590`）：`0x4757a8`–`0x4757d3`，**无条件**推
///   （连"找不到这个玩家"也推）。
///
/// ⚠️ **未证**：全 `.text` 里没有观测到读这个表的地方（本轮只做了三个写点的
/// `addr_probe dis`，没做全段 `0x90(%r..)` xref 扫描）⇒ **消费方未知**。
/// 所以它只被如实记录，不参与任何判决。
```

### `L411–L412` — `struct GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager` 断开连接原因（`Option<String>`，由 `set_disconnect_reason`
/// 与下行 `ConnectionRemoved` 臂写入，由 `get_disconnect_reason` 读取）。
```

### `L414–L417` — `struct GraphwarGameStateManager`

```rust
/// `EndingGame` 进入后排定的自动返回 `Setup` 截止 tick（数据偏移 192..200）。
///
/// 由 `queue_end_turn_trigger` 闭包在进入 `EndingGame` 时设为 `Some(current_tick + 300)`；
/// `handle_tick` 第 ③ 段在服务端侧判 `now_tick > target` 时清为 `None` 并回 `Setup`。
```

### `L425–L435` — `struct GraphwarGameStateManager`

```rust
/// 数据 **`+0x11c`**：**本管理器是不是"权威侧"（server）**（T114 落码时新增，见 `docs/06-verification.md` (6-161)）。
///
/// 证据链（`观测`，三段独立）：
/// * **唯一写点 = 构造器**：x86 `0x522d3e mov byte ptr [rbx+0x134], al`（对象口径；
///   `data = 对象 + 0x18` ⇒ 数据口径 `+0x11c`），arm64 同位置 `strb w22,[x19,#0x134]`；
///   全 `.text` 里**再没有**第二处写 `+0x11c`/对象 `+0x134` 的指令（两个架构都扫过）。
/// * **实参由两个 `new` 调用点给出**：`GraphwarGameClient::new` 传 **0**（`mov w3, wzr`）、
///   `game_server_thread` 传 **1**（`mov w3, #1`）⇒ 值 = "我是不是服务端"。
/// * **6 个读点全是只有服务端才做的事**：`handle_tick` 的自到点开火 ×2、
///   `request_fire_function` 的"全员到齐就开火"、`handle_chat_message` 的 `-skip` 计票、
///   `handle_entity_removed_event` ×1、`handle_connection_removed_event` ×2（arm64 符号表口径）。
```

### `L437–L439` — `struct GraphwarGameStateManager`

```rust
/// 靶子部分命中回合末全复原标志（数据偏移 285 / RcInner 偏移 309，C-04 三平台裁决）。
///
/// 构造默认 `false`；仅第 6 / 8 / 10 / 13 / 17 关由对应 `setup_level_*` 置为 `true`。
```

### `L441–L449` — `struct GraphwarGameStateManager`

```rust
/// 数据 **`+0x11e`**（对象 `+0x136`）：**房间已锁**。
///
/// * 写点**只有一处**：`set_lock` (`0x477fa5` `mov %sil,0x11e(%rdi)`)；
/// * 读点：`handle_new_connection_event` (`0x477172` `cmpb $0x0,0x11e(%rbx)`)、
///   `GamewarGameClient::request_lock_change` (`0x5174f0`，**取反**后发 `LockRequest`)、
///   以及经对象口径的两处 `0x3e29c5`（`handle_server_remote_event`，服务端下发的锁位落地）
///   与 `0x4520a7`（`game_server_thread`，线程收尾清零）。
///
/// 证据档：**观测**（写点/读点/信号 tag 三齐）。T84 §113.6 第 5 条把它记成"推断"，本轮升档。
```

### `L451–L461` — `struct GraphwarGameStateManager`

```rust
/// 数据 **`+0x11f`**（对象 `+0x137`）：**结局字节**。
///
/// * 取值语义见 [`GraphwarGameResult::from_alive`]（`0` = Team1 赢 / `1` = Team2 赢 /
///   `2` = 平局）；`3` = **未定**（`start_game` `0x46f761` `movb $0x3,0x11f(%r12)`）；
/// * 写点还有 `set_state` (`0x478236` `mov $0x2,%al; sub %dl,%al` ⇒ 写 `2-(x&1)` ∈ {1,2})
///   与 `queue_end_turn_trigger` 的闭包 (`0x475c14`)；
/// * 读点 `check_save_level` (`0x3afd95` `movzbl 0x137(%rax)` → `test bpl,bpl; jne ret`)：
///   **非 0 就不写战役存档** ⇒ 战役里只有 Team1（本地玩家）赢的那一局才写进度。
///
/// 证据档：**观测**（三处写点 + 两处读点）。`0x46be70` 的 TypeId 见 §140.6。
/// ELF 与 Windows 用 3 表示未定，macOS 用 0xff。源码只判断 None。
```

### `L496` — fn default() -> Self
- Scope: `impl Default for GraphwarGameStateManager`

```rust
/// 供独立探针使用。实际装配由 new 创建自弱引用并安装订阅。
```

### `L537` — fn new(
- Scope: `impl GraphwarGameStateManager`

```rust
/// Linux 0x477bc0，前七个注册点和按 id 排列的虚表见 game_client_truth。
```

### `L559` — `impl GraphwarGameStateManager > fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler)`

```rust
// 0x477ae0..0x477ba0。七个捕获各自独立，均只持自己的弱引用。
```

### `L583–L584` — fn get_alive_teams(&self) -> (bool, bool)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 0x473520。按生命表查队伍，靶子也能让该队留在场上。
/// 0x473591 先取全部 ID，再在每次循环里按存活位决定是否借用队伍表。
```

### `L593` — `impl GraphwarGameStateManager > fn get_alive_teams(&self) -> (bool, bool)`

```rust
// 0x47364a 查队期间保留当前的生命借用。两队均存活也继续遍历。
```

### `L602–L603` — fn handle_tick(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 0x470840。精确取出本 tick 的闭包。回调可再次排程或切换状态，
/// 后续两段分别在执行时读取回合截止时刻和回大厅截止时刻。
```

### `L629–L630` — fn request_start_game(&mut self)
- Scope: `impl GraphwarGameStateManager`

```rust
/// Windows 0x590b0。准备页的请求只在 Setup 转交给 0x59730。
/// 全员投票重新生成关卡则直接进入 setup_and_start_game。
```

### `L637–L638` — fn setup_and_start_game(&mut self)
- Scope: `impl GraphwarGameStateManager`

```rust
/// Linux 0x474490。0x474797 确认两队齐备且没有待移除记录后才创建生成器。
/// 0x474856 的两条闭包来自内联的 generate_level，Windows 0x59a22 仍有独立调用。
```

### `L651–L652` — fn start_game(&mut self)
- Scope: `impl GraphwarGameStateManager`

```rust
/// Linux 0x46f690。开局在同一次回合管理器可变借用里依次重排玩家、
/// 重建士兵列表并推进首回合，释放后才由 set_state 查询待提交名单。
```

### `L670` — `impl GraphwarGameStateManager > fn start_game(&mut self)`

```rust
// 0x46f7c8..0x46f894 遍历期间持有士兵的共享借用。
```

### `L705–L708` — fn set_function_calculated(&mut self, connection_id: u32) -> Option<ExecuteResultsPlan>
- Scope: `impl GraphwarGameStateManager`

```rust
/// 上行 38 的确认单位是连接。下行 37 的 owner 则由 `handle_function_points` 处理。
/// 〔观测〕macOS 2.0.57/60 的 Vec<u32>::retain 闭包带本方法名。
/// Linux 0x3dfe70 检查状态，0x3e1675 写回长度，原本为空也走 0x3e1688。
/// 返回值仅给宿主报告本次是否触发结算。
```

### `L752–L757` — const AXIS_MODE_CHANGE: [AxisMode; 4] = [

```rust
/// 轴档的**换档表**（`request_axis_mode_change`，`0x4764b0`）。
///
/// 逐位：`0x4764f8 movzx ecx,byte [rbx+0x31]` / `0x4764fc shl cl,3` /
/// `0x4764ff mov edx,0x2010003` / `0x476504 shr edx,cl` / `0x47651b mov [rbx+0x31],dl`
/// ⇒ 新值 = `(0x0201_0003 >> (8·旧值)) & 0xff` = 表中的 `[3,0,1,2][旧值]`
/// ⇒ **`EveryUnit → NoAxis → OnlyMain → EveryFive → EveryUnit`**（= 旧值 − 1 mod 4）。
```

### `L759` — inline: `AxisMode::EveryUnit,`

```rust
// 0 → 3
```

### `L760` — inline: `AxisMode::NoAxis,`

```rust
// 1 → 0
```

### `L761` — inline: `AxisMode::OnlyMain,`

```rust
// 2 → 1
```

### `L762` — inline: `AxisMode::EveryFive,`

```rust
// 3 → 2
```

### `L765–L770` — const TIME_MODE_CHANGE: [TimeMode; 6] = [

```rust
/// 时间档的**换档表**（`request_time_mode_change`，`0x4765f0`）。
///
/// 逐位：`0x476638 movzx ecx,byte [rbx+0x30]` / `0x47663c shl cl,3` /
/// `0x47663f movabs rdx,0x504030201` / `0x476649 shr rdx,cl` / `0x476661 mov [rbx+0x30],dl`
/// ⇒ 新值 = `(0x0504_0302_01 >> (8·旧值)) & 0xff` = `[1,2,3,4,5][旧值]`，
/// 旧值 5 时那一位读出来是 0 ⇒ **`Timer30s → Timer1m → Timer2m → Timer3m → Timer5m → TimerInf → Timer30s`**（+1 mod 6）。
```

### `L780` — enum SkipVote

```rust
/// 宿主用于观察 `-skip` 的分支。原版回调返回单元值，全员通过时尾调开局。
```

### `L783` — `enum SkipVote`

```rust
/// 不是 `-skip` / 闸门没过 —— 原版在这里 `ret`（`0x473e27` 那一组出口）。
```

### `L785` — `enum SkipVote`

```rust
/// 记了一票，但还有人没投 ⇒ 原版落到 `0x473e27` `ret`。
```

### `L787` — `enum SkipVote`

```rust
/// 全员都投过 ⇒ 原版尾跳 `setup_and_start_game`（`0x473e1e`/`0x473e22`）。
```

### `L796–L841` — fn set_state(&mut self, state: GraphwarGameState)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::set_state`（**`0x4780c0`**，`0x22d` = 557 B）里
/// **与待开火表（数据 `+0x48`）有关的那一段** —— 这就是 T114（`docs/06-verification.md` (6-163.9) 遗留 3）
/// 留下的"登记半边"：**进 `WaitingForFunctions` / `SynchronizingResults` 时，整表 ← 本回合的士兵表**。
///
/// 逐条指令（x86 `0x4780c0`；arm64 `0x4ae398` / `0x28c` = 652 B 逐段同形，符号名由未 strip
/// 的 arm64 `.symtab` 钉死为 `GraphwarGameStateManager::set_state`）：
///
/// ```text
/// 0x4780cc  mov byte [rdi+0x120], bpl      ; ① 先落状态字节（`GameState::index()`）
/// 0x4780fa  lea rdi,[r14+0x18] / 0x478111 call *[0x9bac80]=0x3d3530
///                                          ; ② add_event(tag `0x8000_0000_0000_001E` = 30 GameStateInfo{state})
/// 0x47811b  cmp bpl, 2   ; je 0x4781a0     ; ③-a 状态 2 = WaitingForFunctions ⇒ 走刷新
/// 0x478125  cmp eax, 4   ; je 0x47815c     ; ③-b 状态 4 = SynchronizingResults ⇒ 走刷新
/// 0x47812a  cmp eax, 6   ; jne 0x47823c    ; ③-c 状态 6 = EndingGame 是另一段（胜负字节 `+0x11f`，
///                                          ;      我方在 §7 的 `LevelRules` 一族里，不在本函数）
/// 0x4781a0  lea rdi,[rbx+0xe0] / 0x4781a7 call 0x46ce20
///                                          ; ④ get_module_wk::<GraphwarTurnManager>（wk 单态）
/// 0x4781dd  call 0x463460                  ; ⑤ TurnManager::get_current_turn_soldiers() -> Vec<u32>
///                                          ;    （x86 真名已由 `docs/02` §22.3 系列定过）
/// 0x4781e2  lea r15,[rbx+0x48]             ; ⑥ 表的三字结构体起点 = data+0x48
/// 0x4781e6  mov rsi,[rbx+0x48]             ;    旧 **cap**（三字第 1 个）
/// 0x4781ea  test rsi,rsi / je 0x478202     ;    cap == 0 ⇒ 没有缓冲区，不用释放
/// 0x4781ef  mov rdi,[rbx+0x50]             ;    旧 **ptr**（第 2 个）
/// 0x4781f3  shl rsi,2 / 0x4781f7 mov edx,4 ;    size = cap·4 / align = 4 ⇒ **元素是 u32**
/// 0x4781fc  call *[0x9ba5a0]=0x528070      ;    __rust_dealloc(旧 ptr, cap·4, 4)
/// 0x478202  mov rax,[rsp+0x20]             ; ⑦ 新 **len**
/// 0x478207  mov [r15+0x10], rax            ;    data+0x58 = len
/// 0x47820b  movups xmm0,[rsp+0x10]
/// 0x478210  movups [r15],xmm0              ;    data+0x48/+0x50 ← {cap,ptr}（16 字节整块搬）
/// ```
///
/// ⇒ 语义 = **"换到这两个状态时，待开火表 := `get_current_turn_soldiers()`"**；是**替换**
/// （旧缓冲区先 free），**不是** push/append，**不查重、不排序**（顺序 = 被调者返回的顺序）。
///
/// 表的三字偏移（`+0x48` cap / `+0x50` ptr / `+0x58` len）由 **≥4 个独立读写点互证**：
/// 本函数 ⑥⑦；`request_fire_function` 的 `lea rdi,[rbx+0x48]` + `cmp qword [rbx+0x58],0`；
/// `fire_functions`（arm64 `0x4a71c8` 读 `+0x58` / `0x4a71d0` 读 `+0x50` / `0x4a7218` 清 `+0x58`）；
/// `report_fired_function`（arm64 `0x4ab5ec` / `0x4ab5f4` / `0x4ab67c`）。
/// 同一形状在数据 `+0x78/+0x80/+0x88`（`skip_votes`，见 [`GraphwarGameStateManager::skip_votes`]）上重复出现
/// ⇒ 本构建的 `Vec` 三字次序是 **(cap, ptr, len)**（`retain` 的入口实参 `&data+0x48` 与它按 `+8` 取
/// ptr、按 `+0x10` 取 len 完全自洽）。
///
/// 证据档：**逐位**（两架构指令序列 + 五个立即数 `2 / 4 / 6 / 30 / (size=cap·4, align=4)`
/// + 三个被调者 `0x46ce20`(wk 单态) / `0x463460`(真名) / `0x528070`(`__rust_dealloc`) 全部定名）。
///
/// 0x4780cc 先写阶段，0x478111 发布 tag 30 并归还队列，随后才查回合或队伍。
```

### `L859` — fn set_disconnect_reason(&mut self, reason: Option<String>)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 对应原版 `GraphwarGameStateManager::set_disconnect_reason`：写入断开原因，不发事件。
```

### `L864` — fn get_disconnect_reason(&self) -> Option<&str>
- Scope: `impl GraphwarGameStateManager`

```rust
/// 对应原版 `GraphwarGameStateManager::get_disconnect_reason`：读取断开原因。
```

### `L869–L870` — fn set_turn_limit(&mut self, limit: Option<u32>)
- Scope: `impl GraphwarGameStateManager`

```rust
/// Linux `0x472400`，`0x472405/0x47240b` 保存 Option 的两字至 +0xc8/+0xcc，
/// `0x472433..0x472447` 发布 tag 57。None 和 Some(0) 产生不同的载荷。
```

### `L876` — fn turn_limit_opt(&self) -> Option<u32>
- Scope: `impl GraphwarGameStateManager`

```rust
/// 以 `Option<u32>` 口径读取当前回合上限。
```

### `L881` — fn set_turn_count(&mut self, count: u32)
- Scope: `impl GraphwarGameStateManager`

```rust
/// Windows 0x57900、Android 0x4a8460，Linux 0x46f914 内联入队。
```

### `L887` — fn turn_count_u32(&self) -> u32
- Scope: `impl GraphwarGameStateManager`

```rust
/// 以 `u32` 口径读取当前回合计数。
```

### `L892–L904` — fn set_lock(&mut self, lock: bool)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::set_lock`（**`0x477fa0`**，`0x68` 字节）。
///
/// 全函数只有三步（逐条指令）：
///
/// ```text
/// 0x477fa5  mov byte [rdi+0x11e], sil    ; ① 写房间锁位
/// 0x477fac  mov rbx, [rdi+0xd8]          ; ② 取事件队列 Rc
/// 0x477fcb  movabs rax, 0x8000000000000045 ; ③ tag word ⇒ 判别值 0x45 = 69 LockInfo
/// 0x477fc6  mov byte [rsp+0x10], sil     ;    载荷 = 1 字节（同一个布尔）
/// 0x477fdf  call [slot 0x9bac80] -> 0x3d3530   ; add_event（只一条）
/// ```
///
/// 写入锁定位，向共享队列发布 `LockInfo`。重复写相同值也会发布。
```

### `L910–L921` — fn set_name(&mut self, name: String)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::set_name`（**`0x478010`**，`0xae` 字节）。
///
/// ```text
/// 0x47801d  mov rsi, [rdi] / 0x478025 mov rdi, [rbx+8] / mov edx,1
/// 0x47802e  call [slot 0x9ba5a0] -> 0x528070   ; ① 先 __rust_dealloc 掉旧的 24 字节缓冲
/// 0x478034  mov rax,[r14+0x10] / movups …      ; ② 把入参的 24 字节 String 拷进 self+0x00
/// 0x47807f  movabs rax, 0x800000000000001d     ; ③ tag word ⇒ 判别值 0x1d = 29 GameNameInfo
/// 0x47805e  mov rsi, rbx / call [slot 0x9ba8f0] -> 0x91e260  ; ④ 载荷 = self+0x00 的克隆
/// 0x478093  call [slot 0x9bac80] -> 0x3d3530   ; add_event（只一条）
/// ```
///
/// 更新 +0 的游戏名，向共享队列发布 `GameNameInfo`。
```

### `L929–L933` — fn handle_graphics_info(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 完整 `GraphwarGameStateManager::handle_graphics_info`（订阅 6：`skin_graphics_info_event`，
/// 判别值 51；发布方向补齐判别值 56 `EntityEffectInfo`）。
///
/// 0x4741a0 先查前缀。士兵借用跨循环，每个实体单独借用特效管理器。
/// 0x474312 先将 56 入队，0x474328 再写表。
```

### `L953–L963` — fn handle_entity_removed_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 完整 `GraphwarGameStateManager::handle_entity_removed_event`（订阅 3：`entity_removed_event`，
/// 判别值 14；发布方向补齐判别值 44 `EffectInfo` 与 `removed_entities`/`pending_fire` 清理）。
///
/// 〔观测〕跨架构路径和入队顺序见 `tools/state_slot_oracle.py`。
/// 1. 从 `self.removed_entities` 中摘除 `entity_id`（闭合待移除表的消费点）；
/// 2. 取士兵、生命、效果、位置、时钟。附着效果表由其管理器的独立订阅清理。
/// 3. 枚举 `soldiers.get_soldiers_from_owner(entity_id)`：对每名仍存活（`get_alive & 1 != 0`，
///    跳过 `Dead=0` 与 `Missing=2`）且有位置记录的士兵，分配递增 `effect_id`，写入
///    `GraphwarEffectManager` 并广播 `EffectInfo`（判别值 44，`EffectType::Death`，`start_tick = current_tick`）；
/// 4. 从 `self.pending_fire` 中摘除 `entity_id`；若表变空且处于服务端 `WaitingForFunctions`，
///    直接调用 `fire_functions`。此时 0x476d6f 后的士兵借用已释放。
```

### `L995` — fn queue_end_turn_trigger(&mut self, trigger_tick: u32)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 0x472710 登记的闭包，虚表 0x959350，调用体 0x4759f0。
```

### `L1002` — `impl GraphwarGameStateManager > fn queue_end_turn_trigger(&mut self, trigger_tick: u32)`

```rust
// 0x475a5e..0x475a77 先算出上限比较位，达到上限仍调用 get_alive_teams。
```

### `L1007` — `impl GraphwarGameStateManager > fn queue_end_turn_trigger(&mut self, trigger_tick: u32)`

```rust
// 0x475c21 从时钟取值，不能以触发键替代该读数。
```

### `L1015` — `impl GraphwarGameStateManager > fn queue_end_turn_trigger(&mut self, trigger_tick: u32)`

```rust
// 0x475b83 逐个只读借用，找到首个活靶就释放靶表（0x475c7d）。
```

### `L1021–L1022` — `impl GraphwarGameStateManager > fn queue_end_turn_trigger(&mut self, trigger_tick: u32)`

```rust
// 0x475ca1 从头重扫。0x475d17..0x475d35 每个写入各自借用，
// 连原本活着的靶子也要重新发布 LifeInfo，清除实际死亡 tick。
```

### `L1033–L1105` — fn handle_new_connection_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::handle_new_connection_event`
/// （**`0x477140`**，FDE `0x477140..0x477407` = `0x2c7` = 711 字节，8 个 `panic::Location`）。
///
/// 订阅 2 的处理器（`new` 里 `0x477ce8` 以 `edx=0x14` 订阅 `new_connection_event`）。
/// 真值这一个函数回答的是**"有新连接进来时，这个房间接不接、接的话先给它补什么"**。
///
/// ## 全函数逐指令（`tools/addr_probe.py dis 0x477140`）
///
/// ```text
/// 477156  lea rax,[r15+5]                 ; r15 = 0x8000000000000000 ⇒ tag word = …005
/// 47715a  cmp qword [rsi], rax / jne panic; ① 只接 tag 5 NewConnection（否则 debug assert）
/// 477166  mov ebp,[rsi+8]                 ; ② 载荷 u32 = connection_id
/// 477169  cmp byte [rdi+0x120], 1         ; ③ 闸门 A：GameState == 1 (Setup) ?
/// 477170  jne 0x4771bc                    ;    否 ⇒ 分支 ②（拒绝）
/// 477172  cmp byte [rbx+0x11e], 0         ; ④ 闸门 B：房间已锁 ?
/// 477179  je  0x477208                    ;    未锁 ⇒ 分支 ③（重播局面）
/// ---- 分支 ①（0x47717f..0x4771f7）：Setup ∧ 已锁 ⇒ 发 tag 6 ConnectionRemoved{cid}
/// 47717f  mov r14,[rbx+0xd8]              ;   发件箱 = Rc<RefCell<EventQueue>>
/// 477186  cmp qword [r14+0x10],0 / jne panic   ; RefCell::borrow_mut 的借用检查
/// 477191  mov qword [r14+0x10],-1         ;   borrow = 独占哨兵
/// 47719d  mov qword [rsp+0x18],r15        ;   载荷 +0x00 = 0x8000…0 = reason:None 哨兵
/// 4771a2  mov dword [rsp+0x30],ebp        ;   载荷 +0x18 = connection_id（event+0x20）
/// 4771a6  add r15,6 / mov [rsp+0x10],r15  ;   tag word = 0x8000…6 = 6 ConnectionRemoved
/// 4771b4  call [slot 0x9bac80]->0x3d3530  ;   add_event（1 处）
/// 4771f7  inc qword [r14+0x10]            ;   释放借用（borrow 回 0）
/// ---- 分支 ②（0x4771bc..0x4771f7）：状态 ≠ Setup ⇒ **与本分支 ① 逐字节同形**，也发 tag 6
/// ---- 分支 ③（0x477208..0x477317）：Setup ∧ 未锁 ⇒ 补局面
/// 477208  lea rdi,[rbx+0xe0] / call 0x46d8c0   ; get_module_wk::<GraphwarPlayerManager>
/// 477214  test rax,rax / je panic             ;   None ⇒ Option::unwrap panic
/// 47723e  mov rcx,[r14+0x48]                  ; ★ 数据 +0x30 = 玩家表 items（见下）
/// 477249  shr rdx,0x20 / jne panic            ;   items 的 u32 上界断言
/// 477253  cmp rcx,0xa / jae 0x477314          ; ★ **满 10 人 ⇒ 什么也不发、直接返回**
/// 47727e  mov byte [rsp+0x18],1               ;   载荷 = 1 字节枚举判别值
/// 477283  lea rax,[r15+0x1e] / mov [rsp+0x10],rax ; tag word = …01e = 30 GameStateInfo
/// 477294  call add_event                      ;   ③-a 发 GameStateInfo{1}
/// 4772b6  call [slot 0x9ba8f0]->0x91e260      ;   ③-b 克隆 self+0x00 的 String（24 B）
/// 4772d0  add r15,0x1d / mov [rsp+0x10],r15   ; tag word = …01d = 29 GameNameInfo
/// 4772e1  call add_event                      ;   ③-c 发 GameNameInfo{game_name}
/// 4772ec  mov r14,[rbx+0x28]                  ;   ③-d data+0x18 基的 Vec<u32> 的 len
/// 4772f0  cmp r14,[rbx+0x18] / jne / call 0x82fe80 ; len == cap ⇒ 扩容
/// 477304  mov [rax+r14*4],ebp                 ;   push connection_id
/// 47730b  mov [rbx+0x28],r14                  ;   写回 len
/// ```
///
/// ## 三个"已知格"的出处（都不是推断）
///
/// * **`data+0x120` = `GameState`**（判别值 `1` = `Setup`）：写点 `set_state`（`0x4780cc`
///   `mov byte [rdi+0x120],bpl`）、读点 `request_axis_mode_change`（`0x4764b7 cmpb $0x1`）/
///   `request_time_mode_change`（`0x4765f7`）/ `request_function_mode_change`（`0x477417`）/
///   `handle_tick`（`0x470989 cmp byte [rbx+0x120],2`）；判别值序 = [`GameState::index`]。
/// * **`data+0x11e` = 房间已锁**：全 `.text` **唯一**写点 `set_lock`（`0x477fa5`），
///   并发 tag 69 `LockInfo`（见 [`Self::set_lock`] 的文档）。
/// * **`data+0x00` = 游戏名 / 房间名 `String`**：同一个字段被 [`Self::set_name`]（`0x478010`）
///   写、被本函数克隆进 tag 29 `GameNameInfo` 的载荷；`0x91e260` 是 `(out, src)` 形态的
///   **缓冲 clone**（读 `[src+0x10]` 当 len、`[src+8]` 当 ptr、空串写 `dangling=1`）。
/// * **`PlayerManager+0x30` = 玩家表 items（表内条目数 = 玩家数）**：
///   `0x46d8c0` 返回的是 `Rc<RefCell<PlayerManager>>`（`[ptr]` = strong、
///   `[ptr+0x10]` = RefCell borrow flag、实例数据从 `[ptr+0x18]` 起），所以代码里的
///   `[r14+0x48]` = **数据 `+0x30`**；而 `src/graphwar_player_manager.rs` §2 已把
///   `+0x18 ctrl / +0x20 bucket_mask / +0x28 growth_left / +0x30 items` 逐位钉住
///   ⇒ `+0x30` 就是 `HashMap<u32,u32>` 的 `items`。
///   `cmp rcx,0xa` 的**10** 与 `graphwar_team_manager.rs` 的"房间上限 10 人"
///   （`if player_count >= 10 { return None }`、`plVar7[9] < 10`）三方吻合。
///
/// ## 语义（一句话）
///
/// **只有在 `Setup` 态且房间没锁时才接纳新连接**：先给一条 `GameStateInfo{Setup}`、
/// 再把游戏名用 `GameNameInfo` 补上、最后把这个连接的 id 记账；**房间已锁或不在 `Setup` 态
/// 就替它发一条 `ConnectionRemoved`（= 踢掉）**；**已满 10 人就一条报文都不发**
/// （与 `graphwar_team_manager.rs` 的 D 行"D 满 10 人之后新连接的落点 = 直接放弃（无事件）"一致）。
///
/// 〔逐位〕`tools/state_callbacks_oracle.py` 覆盖锁定、9/10 名玩家和八种状态。
/// `players` 记的是连接号。对应的玩家实体号由第 4 项的映射查得。
```

### `L1132–L1177` — fn handle_connection_removed_event(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::handle_connection_removed_event`
/// （**`0x477540`**，FDE `0x477540..0x477adb` = `0x59b` = 1 435 字节，7 个 `panic::Location`）。
///
/// 订阅 4 的处理器（`new` 里 `0x477d94` 以 `edx=0x18` 订阅 `connection_removed_event`）。
/// 真值这一个函数回答的是**"一条连接断了之后，这个房间要替它做几件事"**。
///
/// ## 全函数逐指令（`tools/addr_probe.py dis 0x477540`）
///
/// ```text
/// 47755b  lea rax,[r12+7]                 ; r12 = 0x7fff…  ⇒ tag word = …006
/// 477560  cmp qword [rsi],rax / jne panic  ; ① 只接 tag 6 ConnectionRemoved
/// 47756c  mov ebp,[rsi+0x20]               ; ② 载荷 u32 = connection_id（消费者口径 event+0x20）
/// 47756f  lea r14,[rdi+0xe0] / call 0x46d8c0 ; ③ get_module_wk::<GraphwarPlayerManager>
/// 4775a1  mov rdx,[rax+0x48]               ; ④ 数据 +0x30 = 玩家数（items）
/// 4775ae..477603  遍历玩家表求 **value 的最小值**
///                                         ;    hashbrown 迭代 + `0x47762d cmovb r8d,r10d`
///                                         ;    （`[bucket-4]` = entry 的第二个 u32 = connection_id）
/// 47765c  test rdx,rdx / setne r15b        ; ⑤-a has_players = (items != 0)
/// 477663  cmp r8d,ebp / sete r13b          ; ⑤-b is_min = (min_connection == 本事件 id)
/// 477671  call 0x46d8c0（再取一次同一个模块）
/// 4776a9..4776e5  闭包环境 = {cid, cid, &cid}
/// 4776f9  call 0x3bf230                    ; ⑥ 单态化的 filter+collect：把"value == cid"的
///                                         ;    **key（player_id）**收成 Vec<u32>
/// 477740  …循环每个 player_id（步长 4）：
/// 477744  mov r12,[rbx+0xa0] / cmp [rbx+0x90] ;   往 data+0x90 基的 Vec 里 push
/// 47776c  mov [rbx+0xa0],r12                  ;   （`removed_entities`，已登记）
/// 477797  mov [rsp+0x58],r13d                 ;   载荷 +0x08 = player_id
/// 4777a1  mov [rsp+0x50],0x800000000000000e   ;   tag 14 = EntityRemoved
/// 4777ab  call add_event                      ; ⑦ **每个** player_id 发一条 EntityRemoved(14)
/// 47780a  mov rax,[rbx+0x28] / [rbx+0x18]     ; ⑧ data+0x18 基的 Vec<u32>（players）的 retain
/// 477820  cmp dword [rdx+rcx*4],ebp           ;    谓词 = 元素 != cid ⇒ 摘掉这条连接
/// 4778c0  mov [rbx+0x28],rcx                  ;    压实后写回 len
/// 477847  mov rax,[rbx+0x70]                  ; ⑨ data+0x60 基的 Vec<u32>（sync_waiting）的 retain
/// 477860  cmp dword [rdx+rcx*4],ebp           ;    同样摘掉 cid
/// 47790f  mov [rbx+0x70],rcx
/// 477913  test rcx,rcx / jne 0x477920
/// 477918  call 0x472470                       ; ★ **摘空 ⇒ execute_results**
/// 477920  and r14b,r12b / je 0x47795b         ; ⑩ `has_players & is_min`
/// 477943  add r15,0x4a                        ;    tag word = …049 = 73 ClearBansRequest
/// 477951  call add_event                      ;    发一条 **ClearBansRequest(73)**
/// ```
///
/// 〔观测〕记录并发布该连接所属玩家的 `EntityRemoved`，然后从 +24 清除连接。
/// 仅服务端且处于 `SynchronizingResults` 时同步清除 +96 的等待项，
/// 摘空就先执行 `0x472470`。移除前玩家表非空且此连接号最小时，最后发 73。
/// 〔逐位〕事件载荷和字段变化由 `tools/state_callbacks_oracle.py` 复核。
```

### `L1184` — `impl GraphwarGameStateManager > fn handle_connection_removed_event(&mut self, event: &GraphwarEvent)`

```rust
// 0x477579 和 0x477671 两次取模块。两处只读借用都在入队前结束。
```

### `L1205–L1209` — fn can_start(&self) -> bool
- Scope: `impl GraphwarGameStateManager`

```rust
/// 抽出开局条件供对拍宿主记录。Linux 0x4744ad、0x4744c3、0x4744d9
/// 依次取得队伍、士兵、靶子表。0x4745c9 和 0x4746b9 逐项查队伍，
/// 查不到就略过。两队都出现后仍遍历剩余实体。0x474732..0x47477c
/// 释放三个模块引用，0x474797 再检查待移除列表。
/// 生成地形和开局调用分别在 0x474856、0x474881。详见 docs/06 §128。
```

### `L1230–L1244` — fn request_axis_mode_change(&mut self)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 四个请求入口的状态、模块查找、写入、事件核对见 tools/mode_requests.py。
/// 原版 `GraphwarGameStateManager::request_axis_mode_change`（**`0x4764b0`**，`0x140` 字节）。
///
/// ```text
/// 0x4764b7  cmpb $0x1, [rdi+0x120]        ; ① 只在状态 = 1（GameState::Setup）里做
/// 0x4764c4  add rdi, 0xe0                 ; ② self+0xe0 = 模块容器
/// 0x4764cb  call 0x46e140                 ;    get_module_wk::<GraphwarModeManager>()（§22.3 的 wk 列）
/// 0x4764d0  test rax,rax / je panic       ;    None ⇒ unwrap panic
/// 0x4764f8  … 0x2010003 >> 8·[rbx+0x31]   ; ③ 换档：旧值 − 1 mod 4
/// 0x476539  add rax, 0x2e (rax=0x7fff…)   ; ④ tag word ⇒ 0x800000000000002d ⇒ 45 AxisModeInfo
/// 0x476547  call [slot 0x9bac80]          ;    add_event（载荷 1 字节 = 新档）
/// ```
///
/// ⇒ 轴档存在 **`GraphwarModeManager` 的数据 `+0x19`**（对象 `+0x31`）里，
/// 与 `docs/02` §22.3 记的 `+0x18` 那一字（`word 0x0301` = `time_mode`/`axis_mode` 两个字节）**对得上**。
```

### `L1254–L1264` — fn request_time_mode_change(&mut self)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::request_time_mode_change`（**`0x4765f0`**，`0x140` 字节）。
///
/// ```text
/// 0x4765f7  cmpb $0x1, [rdi+0x120]        ; ① 只在 Setup 里做
/// 0x47660b  call 0x46e140                 ; ② get_module_wk::<GraphwarModeManager>()
/// 0x476638  … 0x504030201 >> 8·[rbx+0x30] ; ③ 换档：旧值 + 1 mod 6
/// 0x47667f  add rax, 0x31 (rax=0x7fff…)   ; ④ 0x8000000000000030 ⇒ 48 TimeModeInfo
/// 0x47668d  call [slot 0x9bac80]          ;    add_event（载荷 1 字节）
/// ```
///
/// ⇒ 时间档在 `GraphwarModeManager` 的数据 **`+0x18`**（对象 `+0x30`）。
```

### `L1274–L1275` — fn request_turn_mode_change(&mut self)
- Scope: `impl GraphwarGameStateManager`

```rust
/// **观测**（x86 `0x476730`）：`0x476734` 限定 Setup，`0x476744` 取 TurnManager，
/// `0x476776` 读回合模式，`0x47678a` 异或 1，`0x47679b` 写回。
```

### `L1288–L1301` — fn request_function_mode_change(&mut self)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::request_function_mode_change`（**`0x477410`**，`0x130` 字节）。
///
/// ```text
/// 0x477417  cmpb $0x1, [rdi+0x120]        ; ① 只在 Setup 里做
/// 0x47742b  call 0x46e140                 ; ② get_module_wk::<GraphwarModeManager>()
/// 0x477461  movzx ecx,byte [rbx+0x32]     ; ③ 函数档 = 数据 +0x1a
/// 0x477465  xor cl, 1                     ;   ★ **异或 1**（2 态互翻，不是查表）
/// 0x477470  mov [rbx+0x32], cl
/// 0x47748e  add rax, 0x2f (rax=0x7fff…)   ; ④ 0x800000000000002e ⇒ 46 FunctionModeInfo
/// 0x47749c  call [slot 0x9bac80]          ;    add_event（载荷 1 字节）
/// ```
///
/// ⇒ `NormalFunction ⇄ DiffEqFunction`。注意它比另两条多一道
/// `0x477458 test rcx,rcx / jne panic`：先把借用标记当"必须空闲"检查（`try_borrow`）。
```

### `L1314–L1338` — fn handle_chat_message(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::handle_chat_message`（**`0x473d00`**，`0x150` 字节）——
/// **聊天框里的 `-skip` 是一条"全员同意就开局"的指令**（本轮新解出来的行为）。
///
/// 逐条指令（`0x473d00`–`0x473e22`）：
///
/// ```text
/// 0x473d12  cmp qword [rsi], 0x8000000000000047   ; ① 判别值 0x47 = 71 ChatMessage
/// 0x473d1b  cmp qword [rsi+0x18], 5 / jne ret     ; ② 文本长度必须 = 5
/// 0x473d2f  xor ecx,[rax] vs 0x696b732d           ; ③ 前 4 字节 = "-ski"
/// 0x473d35  movzx eax,[rax+4] xor 0x70            ;    第 5 字节 = 'p'  ⇒ 文本 == "-skip"
/// 0x473d40  cmpb $0x0, [rdi+0x11c] / je ret       ; ④ 本局"已武装"位（语义未定，见下）
/// 0x473d4d  … 线性找 [rdi+0x80][0..0x88] 里有没有 this_id（步长 4）
/// 0x473da9  mov [rax+rbx*4], ebp / mov [rdi+0x88],rbx+1  ; ⑤ 没有就投票（push 自己的 id）
/// 0x473dbf  … 遍历 [rdi+0x20][0..0x28]（玩家表），每个都必须已在上面那张表里
/// 0x473df8  cmpb $0x2, [rdi+0x120] / jne ret      ; ⑥ 状态必须 = 2（GameState::WaitingForFunctions）
/// 0x473e01  cmp qword [rdi+0x10], 5 / jb 0x473e1e  ; ⑦ 本局名字长度 < 5 ⇒ 直接开局
/// 0x473e0c  xor ecx,[rax] vs 0x6576654c           ;    否则比前 5 字节 "Level"
/// 0x473e17  xor eax,0x6c  (= 'l') / je ret        ;    以 "Level" 开头 ⇒ 不在这里开局
/// 0x473e1e  … 0x473e22 jmp <setup_and_start_game> ; ⑧ 尾调用（0x473e22 是那条 jmp 自己）
/// ```
///
/// 语义复述（**观测**）：**只有不在战役关卡里（局名不以 `Level` 开头）且所有玩家都发过
/// `-skip` 时才开局**；战役关卡靠 `setup_and_start_game` 走自己那条路。
///
/// 0x473d40 检查构造时写入的服务端角色，0x473e22 尾调 0x474490。
```

### `L1366–L1386` — impl GraphwarGameStateManager

```rust
// ---------------------------------------------------------------------------
// 8. **本轮（T111）落码的 4 条 F3「确证缺函数边界」**
//
// 判据 = [`fixtures/f3_boundary_plan.txt`](../../fixtures/f3_boundary_plan.txt)（**先提交，后落码**）
// + 清单 [`fixtures/f3_boundary_list.tsv`](../../fixtures/f3_boundary_list.tsv)。
// 每条都写 **vaddr**（ELF vaddr 口径）+ 真名（`fixtures/boundary_audit.tsv` 的 `name_src=v2唯一锚`）
// + 关键指令地址注释；单测期望值**全部来自反汇编**（tag word / 字段偏移 / 分支形状），
// 没有一条来自我方输出。
//
// 这 4 条的**共同形状**（与第 7 节那 6 条同源、`观测`+`逐位`）：
// **闸门（`[self+0x120]` 状态字节）→ `get_module_wk::<某 manager>(self+0xe0)` 取弱句柄并 upgrade →
// 在 manager 的表上做一次收集（hashbrown 的单态化，`0x3bea40` 全收 / `0x3bf230` 按 value 过滤）
// → 把 id 推进 `self+0x90` 那个 `Vec<u32>`（[`GraphwarGameStateManager::removed_entities`]）→ 经 `[self+0xd8]`
// 的队列 `add_event`**。
//
// 接线层通过模块容器取得管理器，下列函数显式传入对应借用。
// * 原版 `0x3bea40` / `0x3bf230` 是 **hashbrown 的 `drain`-形状单态化**（`pmovmskb`/`tzcnt` 扫控制字节），
//   它们**不写回**调用者的表（写回的是栈上的临时 view，见 `0x47380b`–`0x47381e` 的
//   `[rsp+0x38..0x58]` 组装）⇒ 这两个函数**只收集、不删表**。我方用
//   [`SoldierTable::get_soldiers_from_owner`] / [`GraphwarPlayerManager::players`] 的只读收集表达。
// ---------------------------------------------------------------------------
```

### `L1389–L1413` — fn remove_all_players(
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::remove_all_players`（**`0x4737a0`**，532 B）。
///
/// ```text
/// 0x4737b4  add rdi, 0xe0                 ; ① self+0xe0 = 模块容器
/// 0x4737bb  call 0x46d8c0                 ;    get_module_wk::<GraphwarPlayerManager>（docs/02 §22.3 的 x86 `wk` 列）
/// 0x4737c0  test rax,rax / je panic       ;    None ⇒ `Option::unwrap` panic（loc 554:26）
/// 0x4737db..0x4737eb 是否超 i64::MAX 再加引用计数（loc 486:56 的 overflow panic）
/// 0x4737ef  rax = [rbx+0x30]              ; ② PlayerManager 的 hashbrown：ctrl 指针
/// 0x4737f3  rcx = [rbx+0x38]              ;    bucket_mask
/// 0x4737fd  pmovmskb / not               ;    从第 0 个 bucket 开始的控制字节掩码
/// 0x473807  rsi = [rbx+0x48]              ;    items 计数
/// 0x473832  call 0x3bea40                 ; ③ 收集**全部**条目（不带 key ⇒ 全收）→ Vec<u32>
/// 0x473864  add rbp, 0xf                  ;    rbp = 0x7fff…ff + 0xf ⇒ tag word = 0x800000000000000e = **14 EntityRemoved**
/// 0x473870  r13d = [rax + r12]            ; ④ 逐个 player id
/// 0x473879..0x4738a4  push 到 [self+0x90] 那个 Vec<u32>（cap/ptr/len = +0x90/+0x98/+0xa0）
/// 0x4738c5  [rsp+0x68] = r13d             ;    载荷 = player id（u32）
/// 0x4738ca  [rsp+0x60] = rbp (tag word)
/// 0x4738d4  call [slot 0x9bac80] → 0x3d3530  ; add_event，**每个玩家一条**
/// ```
///
/// ⇒ **把玩家表里每一个人都当成"实体被移除"播一遍**（同时静默推进 `self+0x90` 那张表）。
/// 返回 `Vec<Event>` = 发出去报文的判别值列表。
///
/// 证据档：**逐位**（tag word `0x800000000000000e`、四个字段偏移 `+0xe0/+0x30/+0x38/+0x48`、
/// 三个 push 偏移 `+0x90/+0x98/+0xa0` 都是立即数）+ **观测**（"全部播出"是循环形状读出来的）。
```

### `L1418` — `impl GraphwarGameStateManager > fn remove_all_players(`

```rust
// ③ 0x3bea40 按原表桶序收集全部键，不额外排序。
```

### `L1429` — fn request_remove_soldier(&mut self, player_id: u32)
- Scope: `impl GraphwarGameStateManager`

```rust
/// Windows 0x5b140 → 0x5bad0。先检查状态，再读取士兵表。
```

### `L1436–L1459` — fn remove_soldier_from_player(&mut self, player_id: u32)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::remove_soldier_from_player`（**`0x476830`**，487 B）。
///
/// ```text
/// 0x476841  add rdi, 0xe0 / 0x476848 call 0x46e580   ; ① get_module_wk::<GraphwarSoldierManager>()
/// 0x476867  rax = [r14+0x10] / cmp i64::MAX / jae    ;    引用计数 +1（loc 559:26 的 overflow panic）
/// 0x47687f  rax = [r14+0x30] / rcx = [r14+0x38]      ; ② SoldierManager 的 hashbrown 视图
/// 0x4768ae  rax = [r14+0x48]                         ;    items 计数
/// 0x4768b7  rax = &[rsp+0xc] = &player_id            ;    ★ key 指针 = 入参 esi（**按 value 过滤**）
/// 0x4768cb  call 0x3bf230                            ; ③ 收集 **owner == player_id** 的士兵 id → Vec<u32>
/// 0x4768d4  rax = [rsp+0x20] = 收集到的条数
/// 0x4768e3  ebp = [r14 + rax*4 - 4]                  ; ④ 取**最后一个**
/// 0x4768e8..0x476913  push 到 [self+0x90] 那个 Vec<u32>
/// 0x476936  [rsp+0x30] = ebp；rbp = 0x7fff…ff + 0xf ;    tag word = 0x800000000000000e = **14 EntityRemoved**
/// 0x47694d  call [slot 0x9bac80] → 0x3d3530          ; add_event **只一条**
/// ```
///
/// ⚠️ **只播最后一条**（不是每条）—— 这是**逐指令读出来的形状**，不是笔误：
/// `0x4768e3` 一步就把 `ebp` 定成末元素，`0x47694d` 只有**一处** `add_event`，
/// 中间没有循环（`0x4768d0`–`0x476953` 是直线代码）。
/// 0x47009b 对同一收集函数的原版调用可取到多个元素（见 turn_start_truth.jsonl）。
/// 顺序由表的哈希键和插入历史决定，删除的是返回向量的末项。
///
/// 证据档：**逐位**（`+0xe0`/`+0x30`/`+0x38`/`+0x48` 四个偏移、tag word、
/// `[rsp+0x20]` 的 len 偏移、`-4` 的末元素偏移）+ **观测**（"按 value 过滤"由 key 指针来源钉住）。
```

### `L1469–L1491` — fn set_player_num_soldiers(&mut self, player_id: u32, want: u32)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::set_player_num_soldiers`（**`0x476320`**，398 B）。
///
/// ```text
/// 0x47632e  cmpb $0x1, [rdi+0x120]        ; ① 只在状态 1 = GameState::Setup 里做
/// 0x47633b  ebp = edx                     ;    入参 3 = 想要的士兵数（u32）
/// 0x47633d  ebx = esi                     ;    入参 2 = player id
/// 0x476349  call 0x46e580                 ; ② get_module_wk::<GraphwarSoldierManager>()
/// 0x476380  rax = [r15+0x30] / rcx = [r15+0x38] / 0x4763af rsi = [r15+0x48]
/// 0x4763c2  call 0x3bf230                 ; ③ 收集 owner == player_id 的士兵 → Vec<u32>
/// 0x4763d6  r12 = [rsp+0x20] = **现有士兵数**
/// 0x4763f8  r15d = ebp (want)
/// 0x4763fb  cmp r12, r15 / jae 0x476421   ; ④ 现有 < 想要 ⇒ 进"加"循环
/// 0x476403  r13 = want - have; inc r13    ;    循环计数 = want - have
/// 0x476410  dec r13 / je；0x47641a call 0x474a10   ; add_soldier_to_player
/// 0x476421  sub r12, r15 / jbe 0x476441   ; ⑤ 现有 > 想要 ⇒ 进"删"循环
/// 0x476426  inc r12；0x476430 dec r12 / je；0x47643a call 0x476830  ; **remove_soldier_from_player**（上面那一条）
/// ```
///
/// ⇒ 语义 = **把该玩家的士兵数调到 `want`：少了逐个加、多了逐个删、相等什么也不做**。
/// 两条循环的**次数都逐位来自反汇编**（`0x476403`/`0x476421` 的 `sub` + `inc/dec` 配对）。
///
/// 〔逐位〕0x476320 在调用循环前释放士兵表借用。增加立即写表，删除只排入事件。
/// 同一轮减员的每次调用都重新读桶序末项，队列处理前可重复排入同一个 id。
```

### `L1507–L1534` — fn request_remove_player(&mut self, player_id: u32)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::request_remove_player`（**`0x475590`**，790 B）。
///
/// ```text
/// 0x47559e  cmpb $0x1, [rdi+0x120]        ; ① 只在状态 1 = Setup 里做
/// 0x4755b7  call 0x46d8c0                 ; ② get_module_wk::<GraphwarPlayerManager>()
/// 0x4755f0  rbp = [r15+0x48]              ;    items 计数；**为 0 ⇒ 跳到 ⑦**（`0x4755f7 je 0x47569e`）
/// 0x475609  call 0x47dec0                 ; ③ 算 hash(player_id)
/// 0x475666  cmp ebx, [r10-8]              ;    SwissTable 查 key = player_id；命中 ⇒ `0x475692`
/// 0x475695  eax = [rcx + r8*8 - 4]        ;    eax = 该玩家的**连接 id**（表的 value）
/// 0x47569a  mov dl, 1                     ;    "找到了"标志
/// 0x47575e  cmp eax, r8d / setne cl       ; ④ r8d = 全表 value 的**最小值**（`0x47572c cmovb`）
/// 0x475764  test dl, cl / je 0x4757a8     ;    只在 **找到 且 value ≠ 最小值** 时发下面那条
/// 0x47578f  lea rax, [r12+0x49]           ;    tag word = 0x8000000000000048 = **72 BanConnectionRequest**
/// 0x475786  [rsp+0x18] = eax (连接 id)    ; 载荷 +8 = 自己的连接 id
/// 0x47578a  [rsp+0x1c] = r8d (最小 id)    ; 载荷 +12 = leader 的连接 id
/// 0x47579e  call [slot 0x9bac80]          ;    add_event（**条件**一条）
/// 0x4757a8..0x4757d3 push ebx 到 [self+0x90]  ; ⑤ **无条件**推进那张 Vec<u32>
/// 0x4757f8  r12 += 0xf ⇒ tag 0x800000000000000e = **14 EntityRemoved**
/// 0x475806  call [slot 0x9bac80]          ; ⑥ **无条件**再发一条 EntityRemoved{player_id}
/// ```
///
/// 先判断是否请求封禁，再无条件发布目标实体移除事件。
/// 与 `GraphwarRemoteEventHandler::is_leader` 一样，取玩家表中的最小连接号。
/// 多名玩家可以共用一个连接号。
///
/// 证据档：**逐位**（闸门 `1`、tag word `…0048`/`…000e`、两个载荷偏移 `+0x18`/`+0x1c`、
/// `+0x49`/`+0xf` 两个加数、`+0x90` 三格）+ **观测**（"最小值 = leader"由
/// `0x47572c cmovb` 的 min 扫描 + `BanConnectionRequest` 的线上字段名 `leader_connection_id` 两条独立对上）。
```

### `L1550` — `impl GraphwarGameStateManager > fn request_remove_player(&mut self, player_id: u32)`

```rust
// 0x4757a8。表为空、ID 缺失或属于房主都仍需排入待移除列表。
```

### `L1557–L1561` — fn request_fire_function(&mut self, player_id: u32) -> bool
- Scope: `impl GraphwarGameStateManager`

```rust
/// Linux 0x4754c0 / Android 0x4ab6c8。等待输入时，从原表摘掉这个玩家的士兵。
/// Linux 0x475514 调用 0x3caa20，Android 0x4ab718 调用 0x3bc2cc。
/// 两处都是 `Vec::retain` 的单态化，闭包捕获士兵管理器、玩家 ID 和事件队列。
/// 每次匹配立即发布 33。同一个 ID 可多次出现，未知归属保留。
/// 返回值只供宿主统计是否进入 `fire_functions`。见 docs/06 §37。
```

### `L1578` — `impl GraphwarGameStateManager > fn request_fire_function(&mut self, player_id: u32) -> bool`

```rust
// 0x475519..0x47552c。入口时已空也会计算，士兵表的借用已经释放。
```

### `L1587–L1622` — fn handle_function_points(&mut self, event: &GraphwarEvent)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::handle_function_points`（**`0x4758b0`**，arm64 `0x4abad4` /
/// `0x12c` = 300 B）—— **"某士兵的 `FunctionPoints`（tag 37）到了 ⇒ 把它从待开火表里摘掉；
/// 摘空就发 38 `FunctionsCalculated`"**。它是待开火表的**第 2 个摘除点**。
///
/// ⚠️ 这更正了 `src/game.rs:1135` 那条横幅里"`handle_function_points` 只做转发（无调用，锚 1129/1135）"
/// 的说法：它**不转发**，而是**读/写待开火表**。横幅那句是 T94 时期的推断，本轮逐指令否定
/// （`docs/06-verification.md` (6-165.4)）。
///
/// 逐条指令（arm64 `0x4abad4`；x86 `0x4758b0` 同段）：
///
/// ```text
/// 0x4abae4  ldr x9,[x1] / 0x4abae8 mov x8,#0x25 + movk 0x8000,lsl#48 / cmp / b.ne panic
///                                           ; ① 闸门：事件判别值必须 = 37 FunctionPoints
/// 0x4abaf8  ldrb w9,[x0,#0x120] / sub w9,w9,#3 / cmp w9,#2 / b.hs ret
///                                           ; ② 闸门：状态 ∈ {3,4}（否则整条 ret，表一格不动）
/// 0x4abb08  ldr x14,[x0,#0x58]  ; len       ; ③ 表长度
/// 0x4abb0c  cbz x14, 0x4abb68               ;    表本来空 ⇒ 直接去 ⑥ 发 38
/// 0x4abb10  ldr x10,[x0,#0x50]  ; ptr
/// 0x4abb14  ldr w11,[x1,#0x20]  ; event.owner_id（载荷里的 owner 字段，u32）
/// 0x4abb24..0x4abb40  线性扫：找**第一个** == owner_id 的元素
/// 0x4abbb4..0x4abbc8  继续比较每项，跳过全部相等者，只压实其余元素
/// 0x4abb60  str x9,[x0,#0x58]               ; ④ 写回新 len
/// 0x4abb64  cbnz x9, ret                    ;    新 len ≠ 0 ⇒ 什么都不发
/// 0x4abb68  ldr x19,[x0,#0xd8]              ; ⑤ 事件队列（`+0xd8`，与本模块其它函数一致）
/// 0x4abb78  add x8,x8,#0x1                  ;    tag 37 + 1 = `0x8000_0000_0000_0026` = 38
/// 0x4abb8c  bl GraphwarEventQueue::add_event ; ⑥ 发一条 38 `FunctionsCalculated`
/// ```
///
/// ⇒ 语义 = **"这批发完了：把它的 owner 从待开火表摘掉；摘空 ⇒ 宣布『函数都算完了』(38)"**。
///
/// 证据档：**逐位**（判别值 `37`/`38`、闸门 `3`/`2`、偏移 `+0x58`/`+0x50`、载荷字段 `+0x20`
/// 六个立即数全部读到；被调者 `0x3d7a40` = `GraphwarEventQueue::add_event` 由 arm64 符号名钉死）。
///
/// 〔逐位〕Linux 0x4758f0..0x47593d 与 arm64 的压实循环相符。
/// 含重复 owner 的输入见 `tools/state_callbacks_oracle.py`。
/// 0x4758b5 由处理器本身检查标签，在状态检查之前。
```

### `L1635–L1659` — fn report_fired_function(&mut self, soldier_id: u32) -> Vec<Event>
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::report_fired_function`（arm64 **`0x4ab5dc`** / `0xec` = 236 B；
/// 符号名由未 strip 的 arm64 `.symtab` 钉死）—— **"这个士兵开火了：从待开火表里摘掉他，
/// 并广播一条 33 `FunctionFire{soldier_id}`"**。它是待开火表的**第 3 个摘除点**。
///
/// 逐条指令（arm64 `0x4ab5dc`）：
///
/// ```text
/// 0x4ab5ec  ldr x12,[x0,#0x58]   ; len      ; ① 表长度（**没有状态闸门** —— 函数开头就地扫）
/// 0x4ab5f0  cbz x12, 0x4ab624               ;    空 ⇒ 直接去 ④ 发 33
/// 0x4ab5f4  ldr x9,[x0,#0x50]    ; ptr
/// 0x4ab604  ldur w13,[x11,#-0x4] / cmp w13,w1 / b.eq 命中
/// 0x4ab6a0..0x4ab6b4  命中后压实：`str w12,[x9,x8,lsl#2]`
/// 0x4ab67c  str x8,[x0,#0x58]               ; ② 写回新 len
/// 0x4ab624  ldr x19,[x0,#0xd8]              ; ③ 事件队列
/// 0x4ab630  mov x9,#0x21 + movk 0x8000,lsl#48  ; ④ tag `0x8000_0000_0000_0021` = 33 FunctionFire
/// 0x4ab638  str w1,[sp,#0x10]               ;    载荷 = **士兵 id**（入参 w1）
/// 0x4ab650  bl GraphwarEventQueue::add_event ;    发一条 33
/// ```
///
/// ⇒ 语义 = **"`soldier_id` 开火了：摘掉他（若还在表里），并且无论摘没摘到都广播一条 33"**。
/// 注意 ④ 是**无条件**的（表空那条分支 `0x4ab5f0` 直接跳到 0x4ab624），所以本函数**不是**幂等的：
/// 同一个 id 报两次就发两条 33（第二次表里已经没有他）。
///
/// 证据档：**逐位**（tag `0x21`/`movk 0x8000`、偏移 `+0x58`/`+0x50`、载荷寄存器 `w1`、
/// 被调者 `GraphwarEventQueue::add_event` 的符号名）。
```

### `L1661–L1662` — `impl GraphwarGameStateManager > fn report_fired_function(&mut self, soldier_id: u32) -> Vec<Event>`

```rust
// ①② 三向二进制（Linux / arm64 / Windows）均执行 `Vec::retain(|&x| x != soldier_id)`，
//      压实移除全部等于 `soldier_id` 的元素。
```

### `L1664` — `impl GraphwarGameStateManager > fn report_fired_function(&mut self, soldier_id: u32) -> Vec<Event>`

```rust
// ④ 无条件发一条 33（载荷 = 士兵 id）
```

### `L1669–L1697` — fn request_change_team(&mut self, player_id: u32)
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::request_change_team`（**`0x473e50`**，`0x343` = 835 B）
/// —— **"换边"= 玩家自己 + 名下每个士兵一起翻面，并给玩家换一套队色**。
///
/// 逐条指令（x86；arm64 `0x4a9f5c` / 936 B 逐段同形，被调者名由未 strip 的 `.symtab` 钉死）：
///
/// ```text
/// 0x473e5e  cmp byte [rdi+0x120], 1        ; ① 闸门：只在状态 1 = Setup 里换边
/// 0x473e65  jne 0x474073                   ;    否则直接 ret
/// 0x473e7b  call 0x46e7a0                  ; ② get_module_wk::<GraphwarTeamManager>()（F1 单态）
/// 0x473eae  call 0x3c2120                  ; ③ TeamManager::get_team(player_id) → 队字节
/// 0x473eb7  cmp al, 2 / 0x473eb9 je 0x47405e
///                                          ; ④ ★ 队字节 == 2（= 2 就是"没分队"，
///                                          ;    与 crate::graphwar_team_manager::MISSING_TEAM_BYTE
///                                          ;    同一条）⇒ **整条函数什么都不做**
/// 0x473ecf  xor al, 1                      ; ⑤ ★ 翻面：0 ↔ 1（`and ebp,1` 再截 1 位）
/// 0x473ee8  call 0x3c17d0                  ; ⑥ TeamManager::add_to_team(player_id, 新队)
///                                          ;    → 一条 24 TeamInfo
/// 0x473ef4  call 0x46dd00                  ; ⑦ get_module_wk::<GraphwarColorManager>()
/// 0x473f29  call 0x464d10                  ; ⑧ ColorManager::add_team_color(player_id, 新队)
///                                          ;    → 一条 61 ColorInfo
/// 0x473f35  call 0x46e580                  ; ⑨ get_module_wk::<GraphwarSoldierManager>()
/// 0x473fba  call 0x3bf230                  ; ⑩ 收集 owner == player_id 的士兵 → Vec<u32>
/// 0x474000  edx = ebp（新队）/ 0x474002 call 0x3c17d0
///                                          ; ⑪ **逐个士兵** TeamManager::add_to_team(士兵, 新队)
///                                          ;    → 每人一条 24 TeamInfo
/// ```
///
/// 〔观测〕0x473e9c 取队伍时也是独占借用。0x474030 在循环结束后才释放
/// 对士兵表的共享借用。原版逐次借用和发布顺序见 tools/roster_requests.py。
```

### `L1716–L1719` — fn request_new_player(&mut self, connection_id: u32) -> Option<u32>
- Scope: `impl GraphwarGameStateManager`

```rust
/// Linux 0x4739c0。只在准备阶段查玩家数，0x473a34 检查十人上限。
/// 满员不分配 ID。房间锁由新连接回调另查，同一连接可添加多名玩家。
/// 0x473a9e、0x473b0c、0x473b4c 依次发布玩家、队伍和颜色。
/// 0x473b87..0x473baa 用 eax 和 edx 返回是否分配成功和玩家 ID。
```

### `L1737` — fn request_add_soldier(&mut self, player_id: u32)
- Scope: `impl GraphwarGameStateManager`

```rust
/// Windows 0x59210 → 0x59b60。初始配兵和房主点加号都经过此入口。
```

### `L1744–L1745` — fn add_soldier_to_player(&mut self, player_id: u32)
- Scope: `impl GraphwarGameStateManager`

```rust
/// Linux 0x474a10。先取四个模块，查归属后在 0x474b07 检查每人五名上限。
/// 直接调用不检查阶段，不要求玩家已登记。生命状态由开局的 set_all_alive 写入。
```

### `L1755` — `impl GraphwarGameStateManager > fn add_soldier_to_player(&mut self, player_id: u32)`

```rust
// 0x474bd1 与 0x474bff 是两次独立的可变借用。
```

### `L1760` — `impl GraphwarGameStateManager > fn add_soldier_to_player(&mut self, player_id: u32)`

```rust
// 每次写回前已释放对应的读借用。缺一项不影响后续的外观。
```

### `L1773` — `impl GraphwarGameStateManager > fn add_soldier_to_player(&mut self, player_id: u32)`

```rust
// 0x47509c..0x4750d6 检查至少四个字节，并比较小端 0x5f746f62。
```

### `L1782–L1783` — fn request_update_function(&mut self, player_id: u32, function: &str)
- Scope: `impl GraphwarGameStateManager`

```rust
/// Linux 0x475f50。只看当轮名单与士兵归属，不读写待提交列表。
/// 0x4760c7 每命中一次才查询函数管理器。0x476106 原样传入文本与 None。
```

### `L1801` — fn add_target(&mut self, team: GraphwarTeam)
- Scope: `impl GraphwarGameStateManager`

```rust
/// Linux 0x46f310。0x46f3e3 取队伍表前已登记靶子并发布 TargetInfo。
```

### `L1813–L1814` — fn set_all_alive(&mut self)
- Scope: `impl GraphwarGameStateManager`

```rust
/// Linux 0x470b70。按士兵、靶子表各自的桶序遍历。0x470c5f、0x470d50
/// 每个实体单独借用一次生命管理器，目标表在士兵循环结束后才查找。
```

### `L1827–L1843` — fn execute_results_on_container(
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::execute_results` 容器驱动复原（Linux / Android arm64 /
/// Windows 2.0.60 三平台逐指令核验，证据档：**逐位**）。
///
/// 逐条步骤：
/// 1. 清空 `self.pending_tick_triggers`；
/// 2. 计算 `end_turn_tick = max(current_tick + 1, max_i(current_tick + 120 + points_i.len() / 30))`
///    并排入回合结束闭包；
/// 3. 按原序取出并消费 `self.shot_results`：
///    - `FunctionResult`：写入 `active_tick = current_tick + 60`（发 tag 36 `FunctionActive`）；
///      点列非空时取末点并在 `active_tick + points.len() / 30` 分配新 `effect_id` 写入
///      `EffectType::Explosion`（发 tag 44 `EffectInfo`）；
///    - `ObstacleDestroyed`：在 `current_tick + step_index / 30 + 60` 排入半径 `0.5` 的障碍销毁
///      （发 tag 42 `QueueDestroyObstacle`）；
///    - `EntityHit`：在 `current_tick + step_index / 30 + 60` 写入 `LifeState::set_queued_death`
///      （发 tag 28 `LifeQueuedDeath`）；仅当位置表与实体特效表均有登记时分配 `effect_id` 并写入
///      对应死亡特效（无回退默认值，发 tag 44 `EffectInfo`）；
/// 4. 切换状态至 `GameState::ExecutingResults` 并广播 `GameStateInfo`(30)。
```

### `L1978–L1991` — fn fire_functions_on_container(
- Scope: `impl GraphwarGameStateManager`

```rust
/// 原版 `GraphwarGameStateManager::fire_functions` 容器驱动复原（Linux / Android arm64 /
/// Windows 2.0.60 三平台逐指令核验，证据档：**逐位**）。
///
/// 逐条步骤：
/// 1. 切入 `GameState::CalculatingResults` 并广播 `GameStateInfo`(30)；
/// 2. 将 `self.pending_fire` 中剩余士兵逐个广播 `FunctionFire`(33) 后清空；
/// 3. 对 `turns.get_current_turn_soldiers()` 中的每名士兵生成修正函数并写回
///    `GraphwarFunctionManager::set_function`（`DiffEqFunction` 直接复写原文，
///    `NormalFunction` 调用 `GraphwarShotCalculator::calculate_corrected_function`）；
/// 4. 按步长 `0.01` 计算，原样保存截断、命中、未命中距离和点列到 `self.shot_results`；
/// 5. 若 `self.shot_results` 为空则直接调用 [`Self::execute_results_on_container`]；
///    否则对每条 `Path` 调用 `functions.set_function_points`（广播 tag 37 `FunctionPoints`），
///    将当前连接列表 `self.players` 克隆到 `self.sync_waiting`，最后调用
///    `set_state(GameState::SynchronizingResults)`（刷新 `self.pending_fire` 并广播 tag 30）。
```

### `L2008` — `impl GraphwarGameStateManager > fn fire_functions_on_container(`

```rust
// 0x470f1f..0x470fa8 逐项广播，然后只清 len，保留原分配。
```

### `L2037–L2038` — `impl GraphwarGameStateManager > fn fire_functions_on_container(`

```rust
// 0x470eb0 → 0x3c2bc0。只在网格副本上即时挖洞，画面与主网格等到
// QueueDestroyObstacle 到期才变化。其余五个表沿用房间管理器的 Arc。
```

### `L2097` — struct QueuedObstacleDestruction

```rust
/// `execute_results_on_container` 排入的障碍销毁记录。
```

### `L2106` — struct QueuedLifeDeath

```rust
/// `execute_results_on_container` 排入的实体死亡记录。
```

### `L2113` — struct ExecuteResultsPlan

```rust
/// [`GraphwarGameStateManager::execute_results_on_container`] 的执行回执。
```

### `L2125` — struct FireFunctionsPlan

```rust
/// [`GraphwarGameStateManager::fire_functions_on_container`] 的执行回执。
```

### `L2150–L2151` — fn the_seven_subscriptions_are_the_ones_in_the_binary()
- Scope: `mod inline_tests`

```rust
/// 7 条订阅逐条钉死：名字、长度（`docs/07` §7.2 的 10/20/20/24/21/24/18）、判别值、
/// 处理器入口、体内 `add_event` 处数。
```

### `L2168` — `mod inline_tests > fn the_seven_subscriptions_are_the_ones_in_the_binary()`

```rust
// 订阅点处 `mov edx, 长度` 的立即数（`0x477c87` … `0x477e8b`）
```

### `L2181` — `mod inline_tests > fn the_seven_subscriptions_are_the_ones_in_the_binary()`

```rust
// 体内 add_event 合计 10 处（`dispatch/86` 与本轮复跑同为 10）
```

### `L2187` — `mod inline_tests > fn the_seven_subscriptions_are_the_ones_in_the_binary()`

```rust
// 处理器名（arm64 `.symtab` → x86 vaddr，`fixtures/sym_match.tsv`；等级 观测）
```

### `L2202` — `mod inline_tests > fn the_seven_subscriptions_are_the_ones_in_the_binary()`

```rust
// 判别值必须与 `events.rs` 的枚举同名同值
```

### `L2212–L2213` — fn all_seven_handlers_register_and_drop_with_the_manager()
- Scope: `mod inline_tests`

```rust
/// 7 条订阅的处理器我方都有函数体（模块文档 §4）；**入方向**每个处理器被调到时都记一条
/// `delivered`，所以"订阅了 7 条"与"7 条都能收到"在这里一一对应。
```

### `L2240–L2241` — fn handle_tick_records_delivery_and_publishes_nothing_when_nothing_is_due()
- Scope: `mod inline_tests`

```rust
/// `tick` 处理器：**入方向**记一条 `TickEvent`；没有到期对象时**发件箱为空**
/// （原版体内那 1 处 `add_event` 属未落地的第 ③ 段）。
```

### `L2254` — fn the_two_registration_handlers_publish_nothing()
- Scope: `mod inline_tests`

```rust
/// 两个登记表处理器：**只写登记表、不发报文**（发方向缺口照实记成 0）。
```

### `L2262` — `mod inline_tests > fn the_two_registration_handlers_publish_nothing()`

```rust
// 原版这两处体内各有 1 处 add_event（56 / 44），我方一条都不发
```

### `L2271–L2282`

```rust
// ---------------------------------------------------------------------------
// 6. 弹道生命周期：交给 **game_state_manager**（2026-11-26 按证据搬家）
// ---------------------------------------------------------------------------
//
// 这一段**原来**在 `graphwar_play_screen_control.rs`。搬家的依据（`docs/02` §17.4 原登记项）：
// 它对应的原版逻辑是 `graphwar_game_state_manager::handle_tick`（`0x470840`）
// + `execute_results`（`0x472470`）的状态推进 —— 两个函数的 `panic::Location` 都落在
// `src/graphwar_game_state_manager.rs`（`tools/class_probe.py func 0x472470` / `0x470840`，
// 输出里两条 `rdi, [rip+…]  'src/graphwar_game_state_manager.rs'`）。
// ⇒ 按 `AGENTS.md` 铁律「文件名就是证据」，它该住在 GSM 里，不该住在播放屏控制器里。
//
// 档位与逐条指令依据见下面每个类型/方法的注释（**观测**为主，标了"推断"的不要当结论）。
```

### `L2284–L2288` — enum ShotPhase

```rust
/// 一发弹道的阶段。
///
/// 对应原版状态机里的两段（`docs/14` §2）：
/// * [`ShotPhase::Idle`] ≈ `WaitingForFunctions`（没有弹道在飞）；
/// * [`ShotPhase::InFlight`] ≈ `ExecutingResults`（弹道在飞，服务端也不收新开火）。
```

### `L2295` — enum KillKind

```rust
/// 命中类别（原版死亡块里 `+0x18` 那个判别字段的两档之一）。
```

### `L2298` — `enum KillKind`

```rust
/// 士兵阵亡（`LifeQueuedDeath` + `LifeInfo{alive:false}`）。
```

### `L2300` — `enum KillKind`

```rust
/// 靶子被打掉（`docs/150` §Q1：靶子也是**生命表**里的实体）。
```

### `L2304–L2307` — struct PlannedKill

```rust
/// 一条**已计划、未落地**的命中（原版 `LifeQueuedDeath{entity_id, tick}` 的本地对应物）。
///
/// `point` = **弹道点序号**：弹道揭示到这个点，这条命中才落地。这就是 `0x472814`
/// 那个死亡块记录里的 `+0x10` 字段（`shl $0x4` 后当 16 字节/点的下标用）。
```

### `L2310` — `struct PlannedKill`

```rust
/// 弹道点序号（从 0 起）。
```

### `L2313` — `struct PlannedKill`

```rust
/// [`KillKind::Soldier`] 时是**士兵下标**；靶子时无意义（`-1`）。
```

### `L2315` — `struct PlannedKill`

```rust
/// [`KillKind::Target`] 时是**靶子 id**；士兵时无意义（`-1`）。
```

### `L2317` — `struct PlannedKill`

```rust
/// 死者站位 —— **不是**弹道停点（`docs/15` §1.2 观测）。
```

### `L2322` — fn soldier(point: usize, index: i64, pos: (f64, f64)) -> Self
- Scope: `impl PlannedKill`

```rust
/// 士兵阵亡。
```

### `L2327` — fn target(point: usize, target_id: i64, pos: (f64, f64)) -> Self
- Scope: `impl PlannedKill`

```rust
/// 靶子被打掉。
```

### `L2333` — enum ShotEvent

```rust
/// 推进一帧（或一次结算）时吐出的事件。**顺序即弹道先后**。
```

### `L2336` — `enum ShotEvent`

```rust
/// 一名士兵阵亡（视图层据此置 `alive=false` + 摆死亡特效）。
```

### `L2338` — `enum ShotEvent`

```rust
/// 一个靶子被打掉（视图层据此销毁实体 + 摆火花）。
```

### `L2340` — `enum ShotEvent`

```rust
/// 弹道飞完（视图层据此在**停止点**炸、清曲线、并在 `settle` 为真时收回合）。
```

### `L2344` — struct SettleOutcome

```rust
/// [`ShotLifecycle::settle`] 的结论。
```

### `L2347` — `struct SettleOutcome`

```rust
/// 这一次调用**真的**结算了一个回合（`false` = 这一发已经结算过 ⇒ 不重复算）。
```

### `L2349` — `struct SettleOutcome`

```rust
/// 累计已结算的回合数（`TurnCountInfo.turn_count` 的本地对应物）。
```

### `L2353–L2356` — struct ShotLifecycle

```rust
/// 一发弹道的生命周期（= 播放屏那 6 个函数的"决定"部分）。
///
/// 视图层只做三件不再判断的事：把数据递进来（[`ShotLifecycle::begin`]）、
/// 把"画到第几个点"递进来（[`ShotLifecycle::advance`]）、执行吐回来的事件。
```

### `L2360` — `struct ShotLifecycle`

```rust
/// 这条弹道的总点数（`FunctionPoints.points.len()`）。
```

### `L2362` — `struct ShotLifecycle`

```rust
/// 已经揭示到的点数（由视图层从真 `Line2D` 读出来喂进来）。
```

### `L2364` — `struct ShotLifecycle`

```rust
/// 还没落地的命中，**按点序号升序**。
```

### `L2366` — `struct ShotLifecycle`

```rust
/// 弹道停止点（爆炸点，`docs/14` §12.1：503/503 与爆炸点相同）。
```

### `L2368` — `struct ShotLifecycle`

```rust
/// 这一发**是否已经结算过**（旧 `.gd` 的 `_logic_settled`）。
```

### `L2371` — `struct ShotLifecycle`

```rust
/// 本发已经落地的士兵下标 / 靶子 id（同一发内同一受害者只落一次）。
```

### `L2385` — fn new() -> Self
- Scope: `impl ShotLifecycle`

```rust
/// 空状态：没有弹道在飞、回合数 0。
```

### `L2402` — fn reset(&mut self)
- Scope: `impl ShotLifecycle`

```rust
/// 换局 / 退出对局：连回合数一起归零（旧 `.gd` 的 `_reset_shot_state`）。
```

### `L2407–L2412` — fn begin(
- Scope: `impl ShotLifecycle`

```rust
/// 开始放一发。
///
/// * `total_points` —— 这条弹道**画上去的**总点数（截断后的那条，不是采样全量）；
/// * `kills` / `target_kills` —— 已算好的命中表（顺序无要求，本层按点序号排并合并）；
/// * `stop` —— 弹道停止点（爆炸点）；
/// * `already_settled` —— 压平模式（automation）/ 联机：本地不再结算，到达时只收尾。
```

### `L2431` — `impl ShotLifecycle > fn begin(`

```rust
// 按点序号升序 —— 先被打到的先落地（`docs/14` §7.3：106/106 按 `start_tick` 升序）。
```

### `L2437` — fn total_points(&self) -> usize
- Scope: `impl ShotLifecycle`

```rust
/// 这一发一共多少点。
```

### `L2442–L2443` — fn arrived(&self) -> bool
- Scope: `impl ShotLifecycle`

```rust
/// "飞完了" —— 与旧 `.gd` 的 `_curve_finished()` **逐字对应**：
/// 点数 < 2 直接算完（一条线都没有），否则揭示点数 >= 总点数。
```

### `L2448–L2450` — fn advance(&mut self, reveal: usize) -> Vec<ShotEvent>
- Scope: `impl ShotLifecycle`

```rust
/// 推进"画到第几个点"，吐回这一帧该执行的事件。
///
/// 已经不在飞（或已飞完）⇒ 空表（幂等，视图层不需要自己判重复）。
```

### `L2459` — `impl ShotLifecycle > fn advance(&mut self, reveal: usize) -> Vec<ShotEvent>`

```rust
// ① 落地"弹道已经走到的那一段"里的命中。
```

### `L2461` — `impl ShotLifecycle > fn advance(&mut self, reveal: usize) -> Vec<ShotEvent>`

```rust
// ② 飞完了没有（到达事件只吐一次）。
```

### `L2463–L2464` — `impl ShotLifecycle > fn advance(&mut self, reveal: usize) -> Vec<ShotEvent>`

```rust
// 到达前先把**剩下的全部**落完 —— 旧 `.gd` 的 `_on_shot_arrived()` 里
// 那句 `_apply_kills_up_to(1 << 30)`（越界的命中不会因为它排在弹道之外就丢掉）。
```

### `L2473` — fn land_until(&mut self, upto: usize, out: &mut Vec<ShotEvent>)
- Scope: `impl ShotLifecycle`

```rust
/// 把点序号 `<= upto` 的命中落地，按队列顺序（已按点序号升序）。
```

### `L2480–L2481` — `impl ShotLifecycle > fn land_until(&mut self, upto: usize, out: &mut Vec<ShotEvent>)`

```rust
// 同一发里同一受害者只落一次（原版 `if alive` 守卫的等价物：
// 命中表是**开火那一刻**对着存活表算的，所以陈旧只可能来自同一发内部的重复）。
```

### `L2507` — fn flush(&mut self) -> Vec<ShotEvent>
- Scope: `impl ShotLifecycle`

```rust
/// 把在飞的那一发**直接跑完**（旧 `.gd` 的 `flush_shot()`：自检/诊断用）。
```

### `L2512–L2519` — fn land_all(&mut self) -> Vec<ShotEvent>
- Scope: `impl ShotLifecycle`

```rust
/// 把还没落地的命中**全部**落地，**不吐到达事件**，阶段仍是 InFlight。
///
/// 两条路用它：
/// * **压平模式**（automation）：开火当刻落地，但曲线照放 —— 到达与收尾仍由
///   后面每帧的 [`ShotLifecycle::advance`] 给（旧 `.gd` 的 `_logic_settled` 口径）；
/// * **整批结算**（同时回合攒齐 / 外部来弹）：那一批里没有单条弹道在飞，
///   既没有"到达"也没有爆炸与清线（旧 `.gd` 的 `_resolve_shots()`），
///   调用方接 [`ShotLifecycle::abort`] 收尾。
```

### `L2529` — fn settle(&mut self) -> SettleOutcome
- Scope: `impl ShotLifecycle`

```rust
/// 收一个回合。**同一发只收一次**（`settled` 闩，旧 `.gd` 的 `_logic_settled`）。
```

### `L2539` — fn abort(&mut self)
- Scope: `impl ShotLifecycle`

```rust
/// 半路丢弃（换局 / 联机断线）。
```

### `L2557` — fn pending_count(&self) -> usize
- Scope: `impl ShotLifecycle`

```rust
/// 还没落地的命中条数（士兵 + 靶子）。
```

### `L2562` — fn pending_soldiers(&self) -> usize
- Scope: `impl ShotLifecycle`

```rust
/// 还没落地的**士兵**命中条数（`level_state()["pending_kills"]`）。
```

### `L2567` — fn pending_targets(&self) -> usize
- Scope: `impl ShotLifecycle`

```rust
/// 还没落地的**靶子**命中条数。
```

### `L2588` — fn snapshot(&self) -> LifecycleSnapshot
- Scope: `impl ShotLifecycle`

```rust
/// 只读快照（自检/诊断）。
```

### `L2604` — fn kind_index(&self) -> u8
- Scope: `impl PlannedKill`

```rust
/// 排序用的类别序号（同点序号时士兵先于靶子 —— 原版死亡块在前、靶子块在后）。
```

### `L2613` — struct LifecycleSnapshot

```rust
/// [`ShotLifecycle::snapshot`] 的只读形状。
```

### `L2626–L2675`

```rust
// ---------------------------------------------------------------------------
// 7. 胜负判据：`LevelRules` 家族（`0x473520` + `0x4759f0` + `0x4780c0`）
// ---------------------------------------------------------------------------
//
// # 为什么这一段在 `graphwar_game_state_manager.rs` 里
//
// **2026-11-26 按 `panic::Location` 证据从 `graphwar_play_screen_control.rs` 搬来**
// （本模块就是 `GraphwarGameStateManager`；三个判据函数的 Location 一个都不落播放屏模块）。
// 证据逐条可复跑（`tools/boundary_audit.py`，台账 `fixtures/boundary_audit.tsv` 的 527 行里
// 这三行是 `match`，`loc_main_file` 全是 `src/graphwar_game_state_manager.rs`）：
//
// | 函数 | Location 行号 | 锚点数 | 符号名（三向匹配） |
// |---|---|---|---|
// | `0x473520` | `:867 :868 :869 :875 :876` | 5 | `GraphwarGameStateManager::get_alive_teams` |
// | `0x4759f0` | `:191 :256 :839 :840 :847 :848 :851 :852 :859 :860 :905 :906` | 12 | `GraphwarGameStateManager::queue_end_turn_trigger::{{closure}}` |
// | `0x4780c0` | `:223 :224 :230 :231 :256` | 5 | `GraphwarGameStateManager::set_state` |
//
// 复跑：`$PY tools/addr_probe.py locs 0x473520`（同理 `0x4759f0` / `0x4780c0`）；
//       `$PY tools/boundary_audit.py --check`（台账里这三行的 `loc_main_file`）。
//
// 原版的胜负**不在界面控制器里算**：判据是
//
// ```text
// 0x473520  GraphwarGameStateManager::get_alive_teams  -> (Team1 有活体, Team2 有活体)
// 0x4759f0  queue_end_turn_trigger（回合末）
//   0x475a64  cmp turn_count, turn_limit   ; ① 上限用尽
//   0x475a80  test al,1 / je END           ; ② Team1 没人
//   0x475a88  test dl,1 / je END           ; ③ Team2 没人
//   0x475bac  mov BYTE [self+0x120],6      ; EndingGame
// 0x4780c0  set_state(EndingGame) 分支里算胜方字节
//   0x478133..0x478236                     ; -> [self+0x11f]，表见 turnstate::winner_byte
// ```
//
// 实际战役走本模块的 queue_end_turn_trigger、get_alive_teams 和 set_state。
// 由内嵌服务端裁决。服务端和客户端根据各自的存活表计算胜方字节，
// GameStateInfo 的线上载荷仅含状态名，不带胜方。原版轨迹见 campaign_cycle_oracle.py。
//
// LevelRules 是供离线评估和早期界面测试使用的兼容视图，保留历史原因标签。
// graphwar_play_screen_control::LevelRules 继续公开再导出。
//
// # 档位
//
// | 项 | 档位 | 依据 |
// |---|---|---|
// | 胜方字节 `(Team1 活, Team2 活, 设过上限)` -> `0/1/2` | **逐位** | `0x478133`–`0x478236`，见 [`crate::turnstate::winner_byte`] 的表 |
// | 两个结束入口（上限 / 某队没人）与 `EndingGame` 出口 | **逐位** | `0x475a64` / `0x475a80` / `0x475a88` → `0x475bac` |
// | 靶子算 **Team2** 的存活实体（于是"靶子全清" == "Team2 全灭"） | **观测** | `docs/150` §Q1：111 份回放 / 127 个靶子全是 `TeamInfo{Team2}`、0 个 `SoldierInfo` |
// | **哪个入口先判**（本节把 wipe 放前、上限放后） | **我方选择** | 二进制是上限在前（`0x475a64` < `0x475a80`）；**胜方**由存活位算，与入口顺序无关 ⚠️ 见 [`LevelRules::evaluate`] |
// | `mutual_wipe` 时的 `winner_team` | **我方选择** | 真值写字节 `2`（没人赢），界面需要一个队伍号去排版文案 |
// | 每关的 `turn_limit` / 靶子数 / 有没有 Bot | **逐位 + 运行时** | `graphwar_level_manager::SETUPS`（`docs/118` §7.1，21/21 与 385 份回放一致） |
```

### `L2677–L2681` — const TARGET_TEAM: i64 = 1

```rust
/// 靶子所在的队伍（`docs/150` §Q1）。**观测**：127/127 个靶子都收到 `TeamInfo{Team2}`。
///
/// 队伍编号用**界面侧**的 0 基约定（`0 = Team1`、`1 = Team2`），与
/// `graphwar_turn_manager::Team::One.id()`（1 基）差一 —— 换算在
/// [`crate::turnstate::winner_byte`] 的调用处做一次，别在这条链上重复换。
```

### `L2684` — enum LevelKind

```rust
/// 关卡类型。**只是标签**（`docs/150` §3：判定只有一条，标签给状态行/文档看）。
```

### `L2687` — `enum LevelKind`

```rust
/// 对战关：有对手、无靶子（8 关：5/9/11/14/15/18/19/20）。
```

### `L2689` — `enum LevelKind`

```rust
/// 打靶关：有靶子、无对手（13 关）。
```

### `L2691` — `enum LevelKind`

```rust
/// 两者都有：21 关数据里不存在，但规则要定义。
```

### `L2696` — fn as_str(self) -> &'static str
- Scope: `impl LevelKind`

```rust
/// 状态行/文档里的名字（与删掉的 `level_rules.gd` 逐字一致，便于对照旧断言）。
```

### `L2714–L2716` — struct MatchState

```rust
/// 判一局要用的**输入**（全部由调用方给：界面/回放各自知道自己的局面）。
///
/// 注意它**不含**"谁的回合"：回合与胜负是两件事（`0x4759f0` 只在回合末判）。
```

### `L2719` — `struct MatchState`

```rust
/// 每队**存活士兵**数（键固定 0/1，缺省 0）。
```

### `L2722` — `struct MatchState`

```rust
/// **开局时**就有士兵的队伍（含已全灭的队 —— 否则它一灭就从表里消失，判不出"这队没了"）。
```

### `L2724` — `struct MatchState`

```rust
/// 靶子集合的规模与存活数（靶子算 [`TARGET_TEAM`] 的存活实体）。
```

### `L2727` — `struct MatchState`

```rust
/// 已经结算过的回合数（与 `turn_limit` 比）。
```

### `L2732` — fn alive_of(&self, team: i64) -> i64
- Scope: `impl MatchState`

```rust
/// `alive_by_team` 取某个键（缺省 0）。
```

### `L2741–L2744` — fn survivors_of(&self, team: i64) -> i64
- Scope: `impl MatchState`

```rust
/// 某队**存活实体**数 = 士兵 + （该队是 [`TARGET_TEAM] 时的）存活靶子。
///
/// 这就是 `0x473520` 数的那个量（它枚举**生命表**：士兵与靶子都有 `LifeInfo`，
/// 玩家实体没有 ⇒ 不数，`docs/150` §Q2）。
```

### `L2754` — struct Verdict

```rust
/// 判定结论（界面只读这四项）。
```

### `L2759` — `struct Verdict`

```rust
/// 界面展示用的胜方队伍号（真值"没人赢"时由本层给一个，见 [`LevelRules::evaluate`]）。
```

### `L2761` — `struct Verdict`

```rust
/// **给状态行/自检看的标签**，不参与任何分支。
```

### `L2765` — struct LevelRules

```rust
/// 一局的规则（关卡类型 + 人类队伍 + 回合上限）。
```

### `L2770` — `struct LevelRules`

```rust
/// 回合上限；`0` = **无上限**（原版此时压根不发 `TurnLimitInfo`，`docs/123` §5.1 #4）。
```

### `L2772` — `struct LevelRules`

```rust
/// 关卡号（`-1` = 非战役对局，只为状态行/文档可追溯）。
```

### `L2774` — `struct LevelRules`

```rust
/// 关卡表里写的目标数（只做一致性自检，判定用实际靶子集合）。
```

### `L2779` — fn for_campaign(
- Scope: `impl LevelRules`

```rust
/// 战役关：类型由"有没有靶子 / 有没有对手"两列决定（`docs/118` §7.1，**只是标签**）。
```

### `L2796` — fn for_versus(human_team: i64) -> Self
- Scope: `impl LevelRules`

```rust
/// 非战役对局（LAN / 回放）：没有靶子、没有回合上限。
```

### `L2807` — fn for_match(
- Scope: `impl LevelRules`

```rust
/// 通用构造（类型由"有没有靶子 / 有没有对手"决定，**只是标签**）。
```

### `L2835–L2849` — fn evaluate(&self, st: &MatchState) -> Verdict
- Scope: `impl LevelRules`

```rust
/// **判一局的胜负。**
///
/// 唯一判据（`0x473520` + `0x4759f0` ②③）：**某队没有存活实体 ⇒ 结束**，
/// 还有活实体的那队赢；两队都没人 ⇒ 真值写字节 `2`（没人赢）。
/// 回合上限（`0x475a64`）是**独立的**第二个结束入口，胜方同样由
/// [`crate::turnstate::winner_byte`] 从存活位算（两边都还有人 + 设过上限 ⇒ Team2）。
///
/// # 与二进制的两处差异（都是**我方选择**，写在这里别当结论）
///
/// 1. **入口顺序**：二进制先判上限（`0x475a64`）、后判 wipe（`0x475a80`/`0x475a88`）；
///    本层先判 wipe。**判定结果不变**（胜方由存活位算，与谁先跳无关），
///    只有"最后一回合清空靶子"时的 `reason` 标签不同：二进制那条路也会进 END，
///    但胜方字节是 `0`（Team1）⇒ 人类照样赢。本层把这个收场标成 `targets_cleared`。
/// 2. **`mutual_wipe` 的 `winner_team`**：真值写 `2`（没人赢），界面必须有队伍号去
///    排版文案，所以本层填"人类以外的那一队"。`human_won` 仍是 `false`。
```

### `L2851` — `impl LevelRules > fn evaluate(&self, st: &MatchState) -> Verdict`

```rust
// 参评的队伍 = 有士兵的队 ∪ 靶子所在的队（靶子有队伍，`docs/150` §Q1）。
```

### `L2861` — `impl LevelRules > fn evaluate(&self, st: &MatchState) -> Verdict`

```rust
// 什么都没有（例如回放模式没有玩家表）⇒ 明确说"判不了"，**不猜**胜负。
```

### `L2889–L2890` — `impl LevelRules > fn evaluate(&self, st: &MatchState) -> Verdict`

```rust
// 胜方字节：**逐位**那张表（`0x478133`–`0x478236`）。
// `turn_limit_set` 是 "set_turn_limit 被调过"（`[+0xc8] == 1`），**不是**"上限用尽"。
```

### `L2892` — `impl LevelRules > fn evaluate(&self, st: &MatchState) -> Verdict`

```rust
// 字节 -> 界面队伍号：0 = Team1、1 = Team2、2 = 没人赢。
```

### `L2904–L2906` — `impl LevelRules > fn evaluate(&self, st: &MatchState) -> Verdict`

```rust
// 对手方（打靶关 = 靶子所在的 Team2）全灭 ⇒ 人类胜（`0x475a88`）。
// 两队都没有士兵、清空它的只能是靶子 ⇒ 标签换成 targets_cleared。
// ⚠️ 这是**同一个判据**的两种标签，不是两条规则。
```

### `L2918` — `impl LevelRules > fn evaluate(&self, st: &MatchState) -> Verdict`

```rust
// 上限用尽（`0x475a64`）：两边都还有人 ⇒ 胜方字节写死 `1`（Team2）。
```

### `L2923` — `impl LevelRules > fn evaluate(&self, st: &MatchState) -> Verdict`

```rust
// 真值"没人赢"（字节 2）：界面给一个可排版的队伍号（我方选择）。
```

### `L2934–L2939` — mod gap_f3_tests

```rust
// ---------------------------------------------------------------------------
// 8. `docs/06-verification.md` (6-140) 落码函数的**单测**（期望值全部来自反汇编，不是来自我方输出）
//
// 每条测试的注释都写了"期望值从哪条指令来"。凡是判据只有一半证据的，
// 测试只钉**有证据的那一半**，另一半在函数文档里标 `缺：…`。
// ---------------------------------------------------------------------------
```

### `L2958` — `mod gap_f3_tests > fn set_lock_writes_the_bit_and_emits_exactly_one_lock_info()`

```rust
// 再置一次同一值：原版也照样写位 + 发信（没有"值没变就不发"的分支）
```

### `L2961` — `mod gap_f3_tests > fn set_lock_writes_the_bit_and_emits_exactly_one_lock_info()`

```rust
// 解锁
```

### `L2967–L2969` — fn set_name_replaces_the_name_and_emits_one_game_name_info()
- Scope: `mod gap_f3_tests`

```rust
/// `set_name`（`0x478010`）：换名字 + 发一条 `GameNameInfo`（tag 29）。
///
/// 期望值来源：`0x47807f movabs rax,0x800000000000001d` ⇒ 判别值 `0x1d = 29`。
```

### `L2981–L2990` — fn chat_skip_starts_the_game_only_when_every_player_voted()
- Scope: `mod gap_f3_tests`

```rust
/// `handle_chat_message`（`0x473d00`）：`-skip` 全员投票 ⇒ 尾跳 `setup_and_start_game`。
///
/// 期望值来源（逐条指令见函数文档）：
/// * `0x473d1b cmp qword [rsi+0x18],5` ⇒ 长度必须 **5**；
/// * `0x473d2f/…35` 比对 `"-ski"` + `'p'` ⇒ 文本必须 **`-skip`**；
/// * `0x473df8 cmpb $0x2,[rdi+0x120]` ⇒ 状态必须 **`WaitingForFunctions`**；
/// * `0x473e0c xor ecx,0x6576654c`（`"Leve"`）+ `xor eax,0x6c`（`'l'`）⇒ 局名以
///   **`Level`** 开头就不开局。
///
/// 正/反面对照都在这一条里：每条闸门各给一个"过"和一个"不过"。
```

### `L2997` — `mod gap_f3_tests > fn chat_skip_starts_the_game_only_when_every_player_voted()`

```rust
// ① 文本不是 "-skip"：长度对但不是这 5 个字节 / 字节对但长度不对，都不算
```

### `L3018` — `mod gap_f3_tests > fn chat_skip_starts_the_game_only_when_every_player_voted()`

```rust
// ② is_server 位（+0x11c）为 0 ⇒ 不算（0x473d40 的闸门）
```

### `L3027` — `mod gap_f3_tests > fn chat_skip_starts_the_game_only_when_every_player_voted()`

```rust
// ③ 玩家 10 先投：只记一票，玩家 11 还没投 ⇒ Recorded
```

### `L3035` — `mod gap_f3_tests > fn chat_skip_starts_the_game_only_when_every_player_voted()`

```rust
// 幂等：同一个人再发一次不重复记（0x473d70 的线性查表）
```

### `L3044` — `mod gap_f3_tests > fn chat_skip_starts_the_game_only_when_every_player_voted()`

```rust
// ④ 玩家 11 也投 ⇒ 全票
```

### `L3053` — `mod gap_f3_tests > fn chat_skip_starts_the_game_only_when_every_player_voted()`

```rust
// ⑤ 全票但状态不是 WaitingForFunctions ⇒ 不开局
```

### `L3064` — `mod gap_f3_tests > fn chat_skip_starts_the_game_only_when_every_player_voted()`

```rust
// ⑥ 全票 + 状态对，但局名以 "Level" 开头 ⇒ 战役关卡，不开局
```

### `L3073` — `mod gap_f3_tests > fn chat_skip_starts_the_game_only_when_every_player_voted()`

```rust
// ⑦ 局名短于 5（`0x473e01 jb`）⇒ 直接开局，不比对 "Level"
```

### `L3082` — `mod gap_f3_tests > fn chat_skip_starts_the_game_only_when_every_player_voted()`

```rust
// 反向对照：把同一个短名字改成 "Level 7" 之后判决翻转
```

### `L3093–L3103` — fn request_fire_function_drops_the_players_soldiers_and_fires_only_when_armed()
- Scope: `mod gap_f3_tests`

```rust
/// `request_fire_function`（`0x4754c0`）：**闸门 2 → 摘掉该玩家的士兵 → 表空 ∧ 服务端就开火**。
///
/// 期望值来源（逐条指到指令）：
/// * `0x4754c9 cmp byte [rdi+0x120], 2` + `jne 0x47553b` ⇒ 非 `WaitingForFunctions` 时
///   **一个字节都不改、一条都不发**；
/// * `0x4754eb lea rdi,[rbx+0x48]` + `0x475514 call`（`Vec::retain` 的单态化）⇒ 只摘
///   "士兵表[元素] == player_id"那些元素（谓词见函数文档），其余保留；
/// * tag word `0x8000_0000_0000_0021`（arm64 `mov x9,#0x21` + `movk x9,#0x8000,lsl#48`；
///   x86 侧同一常量以 `0x7fff…ff + 0x22` 的形式出现）⇒ 每条命中发 1 条**判别值 33**；
/// * `0x475519 cmp qword [rbx+0x58], 0`（len）+ `0x475520 cmp byte [rbx+0x11c], 0`
///   （is_server）⇒ `auto_fire = 表空 ∧ 服务端`。
```

### `L3126` — `mod gap_f3_tests > fn request_fire_function_drops_the_players_soldiers_and_fires_only_when_armed()`

```rust
// 非等待状态直接返回，甚至不需要借用士兵管理器。
```

### `L3172–L3173` — fn set_state_replaces_pending_fire_only_in_the_two_gated_states()
- Scope: `mod gap_f3_tests`

```rust
// Inspect the published event rather than a second return value. Insert
// duplicate soldiers under different players to detect sorting or dedup.
```

### `L3209–L3217` — fn handle_function_points_removes_the_owner_and_announces_when_the_table_empties()
- Scope: `mod gap_f3_tests`

```rust
/// `handle_function_points`（`0x4758b0` / arm64 `0x4abad4`）：**摘 owner，摘空发 38**。
///
/// 期望值来源（逐条指到指令）：
/// * `0x4abae8 mov x8,#0x25 + movk 0x8000,lsl#48` ⇒ 事件判别值 **37 `FunctionPoints`**；
/// * `0x4abafc sub w9,w9,#3 / cmp w9,#2 / b.hs ret` ⇒ 状态 ∈ **{3 , 4}**
///   （`CalculatingResults` / `SynchronizingResults`，判别值来自 `GameState::index()`）；
/// * `0x4abb78 add x8,x8,#0x1` + `0x4abb8c bl add_event` ⇒ 表空时发 **38 `FunctionsCalculated`**；
/// * `0x4abb0c cbz x14`（len==0）**直接跳**到发 38 那一支 ⇒ **表本来空也发**；
/// * `0x4abb24..0x4abb40` 首次命中后继续比较，`0x4abbb4..0x4abbc8` 保留所有不相等项。
```

### `L3250–L3256` — fn report_fired_function_drops_one_soldier_and_always_announces()
- Scope: `mod gap_f3_tests`

```rust
/// `report_fired_function`（arm64 `0x4ab5dc`）：**摘这个士兵，并且无条件广播一条 33**。
///
/// 期望值来源（逐条指到指令）：
/// * `0x4ab630 mov x9,#0x21 + movk 0x8000,lsl#48` ⇒ 判别值 **33 `FunctionFire`**；
/// * `0x4ab638 str w1,[sp,#0x10]` ⇒ 载荷 = **入参里的士兵 id**；
/// * `0x4ab5f0 cbz x12, 0x4ab624` ⇒ **表空也照样**发 33（所以 ④ 是无条件的、函数**不幂等**）；
/// * 函数开头**没有** `ldrb [#0x120]` ⇒ **没有状态闸门**（对比 `request_fire_function` 的第一步）。
```

### `L3262` — `mod gap_f3_tests > fn report_fired_function_drops_one_soldier_and_always_announces()`

```rust
// ① 命中：摘掉 + 发一条 33
```

### `L3268` — `mod gap_f3_tests > fn report_fired_function_drops_one_soldier_and_always_announces()`

```rust
// ② 不在表里：表不动，但 33 **照发**（`0x4ab5f0` 那条空/扫完分支直达 add_event）
```

### `L3273–L3274` — `mod gap_f3_tests > fn report_fired_function_drops_one_soldier_and_always_announces()`

```rust
// ③ 重复项：三向二进制均为 `Vec::retain(|&x| x != soldier_id)`，一次摘除全部重复项；
//    但再次上报仍无条件发一条 33（不幂等）
```

### `L3282` — `mod gap_f3_tests > fn report_fired_function_drops_one_soldier_and_always_announces()`

```rust
// ④ 空表：表仍是空，33 照发
```

### `L3289–L3298` — fn request_change_team_flips_the_player_colors_him_and_flips_his_soldiers()
- Scope: `mod gap_f3_tests`

```rust
/// `request_change_team`（`0x473e50`）：**玩家翻面 + 换队色 + 名下士兵跟着翻面**，
/// 队字节 = 2（没分队）时**整条函数什么都不做**。
///
/// 期望值来源（逐条指到指令）：
/// * `0x473e5e cmp byte [rdi+0x120], 1` + `jne` ⇒ 只在 `GameState::Setup` 里换边；
/// * `0x473eb7 cmp al,2` + `0x473eb9 je` ⇒ 查不到队（字节 2）直接收尾 ⇒ 一条事件都不发；
/// * `0x473ecf xor al,1` + `and ebp,1` ⇒ 队字节 **0 ↔ 1 翻转**；
/// * 事件顺序 = `add_to_team`(0x473ee8) → `add_team_color`(0x473f29) → 循环 `add_to_team`
///   (0x474002) ⇒ `24(玩家) → 61(玩家) → 24(士兵)×N`；
/// * `0x473fb6` 收的 key 是 `&player_id`（`[rsp+0x2c] = r14d`）⇒ 只有**该玩家名下**的士兵。
```

### `L3321` — `mod gap_f3_tests > fn request_change_team_flips_the_player_colors_him_and_flips_his_soldiers()`

```rust
// 0x473eb9 找不到队伍时，连颜色和士兵管理器也没有借用。
```

### `L3349–L3352` — fn the_two_change_tables_are_the_little_endian_bytes_of_the_two_immediates()
- Scope: `mod gap_f3_tests`

```rust
/// 换档表本身钉死（`0x02010003` / `0x0504030201` 两个立即数的**逐字节展开**）。
///
/// 这条是 §139 表里"立即数 ⇒ 表"的独立复算：即使函数的调用形态变了，
/// 表错了这条也会红。
```

### `L3355` — `mod gap_f3_tests > fn the_two_change_tables_are_the_little_endian_bytes_of_the_two_immediates()`

```rust
// 0x0201_0003 的 LE 字节 = [0x03, 0x00, 0x01, 0x02]
```

### `L3358–L3359` — `mod gap_f3_tests > fn the_two_change_tables_are_the_little_endian_bytes_of_the_two_immediates()`

```rust
// 0x05_0403_0201 的 LE 字节 = [0x01, 0x02, 0x03, 0x04, 0x05, 0x00]
// （立即数只有 5 个非 0 字节 ⇒ 第 6 次 `shr` 读到的是 0 = Timer30s）
```

### `L3365–L3368` — mod f3_boundary_tests

```rust
/// T111 落码的 4 条 F3 边界函数的单测。
///
/// **期望值来源**（每条都写在断言旁）：全部是反汇编里的立即数 / 表偏移 / 分支形状，
/// 没有一条来自我方输出（`fixtures/f3_boundary_plan.txt` §1 第 4 条）。
```

### `L3390` — `mod f3_boundary_tests > fn remove_all_players_emits_one_entity_removed_per_player()`

```rust
// 3 个玩家 ⇒ 3 条（循环形状），且判别值都是 14
```

### `L3393` — `mod f3_boundary_tests > fn remove_all_players_emits_one_entity_removed_per_player()`

```rust
// `+0x90` 那张 `Vec<u32>` 也推进了 3 条（`0x473879..0x4738a4` 的 push）
```

### `L3399` — `mod f3_boundary_tests > fn remove_all_players_emits_one_entity_removed_per_player()`

```rust
// 空表 ⇒ 收集长度 0 ⇒ `0x473857 je 0x4738e7` 跳过整段循环（一条都不发）
```

### `L3406–L3412` — fn remove_soldier_from_player_emits_only_the_last_owned_soldier()
- Scope: `mod f3_boundary_tests`

```rust
/// `remove_soldier_from_player`（`0x476830`）：**只播最后一条**，且收集为空时一条不发。
///
/// 期望值来源：
/// * `0x4768e3 ebp = [r14 + rax*4 - 4]` ⇒ 取**末**元素（不是第一个、不是全部）；
/// * `0x4768d9 test rax,rax / je 0x476958` ⇒ 收集长度 0 时整段跳过；
/// * `0x476948` 只有**一处** `add_event`（`call [slot 0x9bac80]`），中间无循环
///   （`0x4768d0`–`0x476953` 是直线代码）⇒ 报文条数 ≤ 1。
```

### `L3441–L3445` — fn set_player_num_soldiers_is_setup_gated_and_counts_both_directions()
- Scope: `mod f3_boundary_tests`

```rust
/// `set_player_num_soldiers`（`0x476320`）：闸门是**状态 1 = Setup**，两个方向都要对。
///
/// 期望值来源：`0x47632e cmpb $0x1,[rdi+0x120] / jne 0x476453` ⇒ 非 Setup 直接 ret；
/// `0x4763fb cmp r12,r15 / jae` + `0x476403 r13 = want - have` ⇒ 加的次数 = `want − have`；
/// `0x476421 sub r12,r15 / jbe` ⇒ 删的次数 = `have − want`。
```

### `L3473` — `mod f3_boundary_tests > fn set_player_num_soldiers_is_setup_gated_and_counts_both_directions()`

```rust
// 借用冲突可以捕捉非 Setup 时过早读取士兵表。
```

### `L3485–L3493` — fn request_remove_player_bans_only_non_leaders_and_always_announces()
- Scope: `mod f3_boundary_tests`

```rust
/// `request_remove_player`（`0x475590`）：tag 72 只在"找到 ∧ 不是 leader"时发，
/// tag 14 **无条件**发。
///
/// 期望值来源：
/// * `0x475764 test dl,cl / je 0x4757a8` ⇒ 72 是**条件**发的（dl = 找到，cl = conn ≠ min）；
/// * `0x47572c cmovb` 扫的是**最小值** ⇒ leader = 连接 id 最小者；
/// * `0x47578f lea rax,[r12+0x49]` ⇒ 72（`0x7fffffffffffffff + 0x49 = 0x8000000000000048`）；
/// * `0x475786/0x47578a` 载荷 = **两个 u32**（`+0x18`/`+0x1c`），顺序 = (自己的 conn, 最小的 conn)；
/// * `0x4757f8 add r12,0xf` ⇒ 14 且这条在 `0x4757a8` 之后**无条件**执行。
```

### `L3527–L3533` — fn room_with_players(n: u32) -> crate::graphwar_game_client::GraphwarGameClient
- Scope: `mod f3_boundary_tests`

```rust
/// `handle_new_connection_event`（`0x477140`）的三条分支 + 10 人闸门。
///
/// 期望值来源**全部是反汇编**，不是我方输出：
/// * `0x477283 lea rax,[r15+0x1e]`（r15 = `0x8000000000000000`）⇒ tag `0x1e` = 30 `GameStateInfo`；
/// * `0x4772d0 add r15,0x1d` ⇒ tag `0x1d` = 29 `GameNameInfo`；
/// * `0x4771a6 add r15,6` ⇒ tag `6` = `ConnectionRemoved`；
/// * `0x477253 cmp rcx,0xa / jae` ⇒ **`>= 10` 才跳过**，所以 9 人必须要发。
```

### `L3564` — `mod f3_boundary_tests > fn new_connection_in_setup_locked_is_rejected()`

```rust
// The rejection path must work even without a module container.
```

### `L3660` — fn setup_and_start_game_needs_both_teams_and_an_empty_removal_table()
- Scope: `mod f3_boundary_tests`

```rust
/// tools/start_conditions.py 在生成地形入口停止。两侧均实际遍历士兵和靶子。
```

### `L3709` — fn setup_and_start_game_requires_live_modules()
- Scope: `mod f3_boundary_tests`

```rust
/// 原版 0x4748ea / 0x4748f7 / 0x474906 为容器查找失败的 panic 臂。
```
