# Reverse-Engineering Annotations: `src/graphwar_remote_event_handler.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_remote_event_handler.rs`)
- **Current location**: `src/graphwar_remote_event_handler.rs`
- **Migrated comment lines**: 213 full-line comments (85 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L66`

```rust
//! `graphwar_remote_event_handler.rs`：客户端侧 / 服务端侧的**远端事件处理器**
//! （原版 `GraphwarRemoteEventHandler`）。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **ELF vaddr**（= 模块内偏移 = RVA；Ghidra/REA 的反编译地址 = 本地址 + `0x100000`）。
//!
//! # 1. 为什么这个文件存在（边界证据）
//!
//! 本模块此前**没有同名文件**，内容混在 `src/events.rs`。T24 的逐函数边界审计
//! （[`docs/06-verification.md`](../docs/06-verification.md) (6-74)、`fixtures/boundary_audit.tsv`，
//! 判据 = `panic::Location` 硬归属）判出两条 `mismatch`：
//!
//! | 地址 | 符号名（三向真名，`fixtures/name_to_addr_v2.tsv`） | `panic::Location` 主文件 | 首锚 `(line:col)` | 锚点行数 | 判定 |
//! |---|---|---|---|---|---|
//! | `0x3dee00` | `GraphwarRemoteEventHandler::handle_client_remote_event` | `src/graphwar_remote_event_handler.rs` | `143:99` | **80** | `mismatch`（原 `ours=src/events.rs`） |
//! | `0x3e5910` | `GraphwarRemoteEventHandler::is_leader` | 同上 | `135:103` | 2（`:135` `:136`） | 同上 |
//!
//! 两条都单模块、一边倒 ⇒ `AGENTS.md` §1.4「**文件名就是证据**」：原版有这个模块，
//! 我们就要有这个同名 `.rs`。本文件即按该证据建立（T30 / `task-27`，2026-11-26）。
//!
//! ⚠️ **本文件的成立只说明"布局/文件名对上"，不代表这两个函数的行为复原了。**
//! 这与 `docs/06-verification.md` (6-74.3) 对台账 `match` 的口径一致（`match` 数的是"能被 Location 钉住的
//! 函数里原版文件与我方布局同名"，不是"复原了多少行为"）。
//!
//! # 2. 处理器与证据范围
//!
//! Linux `0x3dee00` 处理客户端上行请求（25 种专用、49 种诊断），`0x3e2830`
//! 处理服务端下行事件（41 种专用、33 种诊断）。二者均直接接收 `GraphwarEvent`。
//! `0x3e5910` 判断发送连接是否为房主。Linux 分支与调用记录见
//! `tools/{client_remote_dispatch,remote_dispatch}_oracle.py`。四端实测范围见
//! `tools/remote_platforms.py` 与 `docs/06-verification.md` §110。
//!
//! 套接字与回放注入均借用客户端的队列和模块弱引用。离线测试宿主在
//! `src/_scaffold/remote.rs`。联机、回放与下行测试使用同一张分派表。
//!
//! # 3. `is_leader` 的指令级观测（`tools/addr_probe.py dis 0x3e5910`，**观测**）
//!
//! ```text
//! 0x3e5910  push rbp / r14 / rbx ; sub rsp,0x10
//! 0x3e5918  mov  ebx, esi                     ; 第二参数（u32）留着后面用
//! 0x3e591a  call 0x46d8c0                     ; module_container::get_module_wk 的单态化族
//! 0x3e591f  test rax,rax ; je -> panic        ; Rc 为空 ⇒ unwrap 失败路径
//! 0x3e592d  mov  rcx,[rax+0x10]               ; RefCell 共享借用计数
//! 0x3e5931  movabs rdx,0x7fffffffffffffff ; cmp rcx,rdx ; jae -> panic   ; 独占或借用溢出检查
//! 0x3e5944  lea  rdx,[rcx+1] ; mov [rax+0x10],rdx                          ; 计数 +1
//! 0x3e594c  mov  r14,[rax+0x48] ; test r14,r14 ; je -> 尾部                ; 表长度/桶数
//! 0x3e5959  mov  rdx,[rax+0x30]                                            ; hashbrown 控制字节块
//! 0x3e595d  movdqa xmm0,[rdx] ; pmovmskb r9d,xmm0 ; xor r9d,0xffff
//! 0x3e5980  ... add rdx,-0x80 / add rsi,0x10 / pmovmskb ...（0x80 字节一组扫）
//! 0x3e599a  tzcnt edi,r9d ; shl edi,3 ; sub r8,rdi                          ; 命中槽地址
//! 0x3e59a8  mov  ebp,[r8-4]                                                ; 槽里的值（u32）
//! ```
//!
//! 〔观测〕`+0x10` 是 `RefCell` 的借用计数。返回的玩家管理器在 `+0x30` 存控制
//! 字节指针，`+0x48` 存元素数。`[r8-4]` 取第二个 u32，即连接号。
//!
//! 〔观测〕Linux `0x46d8c0` 和 Android `0x4a3c50` 均取得 `GraphwarPlayerManager`。
//! macOS 的具名 `get_module_wk::<GraphwarPlayerManager>` 也接收同一弱引用地址。
//! `test r14,r14 / setne cl`、`cmp ebp,ebx / sete al`、`and al,cl` 检查表非空且
//! 连接号为最小值。多个玩家可共用一个连接。空表直接返回 false。
//!
//! # 4. 公开路径
//!
//! [`GraphwarRemoteEventHandler::handle_client_remote_event`] 和
//! [`GraphwarRemoteEventHandler::handle_server_remote_event`] 为收包入口。
//! [`GraphwarRemoteEventHandler::is_leader`] 在上行请求中通过容器取玩家表。
```

## Item & Inline Reverse-Engineering Comments

### `L89` — const MODULE: &str = "graphwar_remote_event_handler"

```rust
/// 原版模块名（arm64 `.symtab` 里的 `graphwarrust::graphwar_remote_event_handler`）。
```

### `L92–L93` — const SOURCE_FILE: &str = "src/graphwar_remote_event_handler.rs"

```rust
/// `panic::Location` 里逐字节出现的源文件名 —— 与上面 `MODULE` 同名，这就是
/// `AGENTS.md` §1.4 说的"文件名就是证据"的物证侧（台账判据直接读这个字面量）。
```

### `L96–L97` — enum Link

```rust
/// 与真二进制对照的锚定强度。分级沿用 `fixtures/name_to_addr.tsv` 的判据：
/// 同一个 `(file, line, col)` 在两条架构上都**只被这一个函数引用**才叫 `Unique`。
```

### `L100` — `enum Link`

```rust
/// 双向唯一 `(file,line,col)` 锚。
```

### `L102` — `enum Link`

```rust
/// 无直接一对一锚，但按「一个名字只对应一个地址」消去后只剩一个候选。
```

### `L104` — `enum Link`

```rust
/// 该函数不引用任何 `Location`，名字无法落地（纯胶水/纯内联）。
```

### `L108–L111` — struct Func

```rust
/// 一个已归属的函数（证据行，不是行为实现）。
///
/// 本表只记录 Linux 的可归属函数及锚点；Android 交叉命名见
/// `fixtures/naming_android.tsv`，并不表示本机缺少 Android 原版二进制。
```

### `L116` — `struct Func`

```rust
/// x86 steam 2026-08-28 构建的 ELF vaddr（RVA）。
```

### `L118` — `struct Func`

```rust
/// `fixtures/name_to_addr_v2.tsv` 记的第一个 `(line, col)` 锚（真名的落地键）。
```

### `L120` — `struct Func`

```rust
/// `fixtures/boundary_audit.tsv` 里该函数落在本文件的**锚点行数**（不是"行号个数"以外的口径）。
```

### `L125–L128` — const FUNCTIONS: &[Func] = &[

```rust
/// 本模块**这两条**（= 台账里判 `mismatch` 的那两条）函数的证据行。
///
/// 另一个处理器 `handle_server_remote_event`（`0x3e2830`，主文件 88 锚 + 另 8 个模块各 1–5 锚）
/// 台账判 `multi`（内联引用多个文件）；本简表未列该行，完整入口矩阵另见分派台账。
```

### `L146–L148`

```rust
// ---------------------------------------------------------------------------
// 4.5 已落码的实现函数（T114）
// ---------------------------------------------------------------------------
```

### `L150–L151` — struct GraphwarRemoteEventHandler

```rust
/// 〔观测〕LockRequest 把最后一个参数原样传给 is_leader，再转给 get_module_wk。
/// 〔推断〕以关联函数表达。仅凭调用形态无法断定原源码有独立的 8 字节对象。
```

### `L155–L156` — fn is_leader(modules: &Weak<RefCell<GraphwarModuleContainer>>, connection_id: u32) -> bool
- Scope: `impl GraphwarRemoteEventHandler`

```rust
/// Linux 0x3e5910。0x3e591a 调用 0x46d8c0，失败在 135:103 unwrap。
/// 136:40 共享借用玩家表。0x3e59dd 用无符号比较取最小连接号，空表没有房主。
```

### `L163–L189` — fn handle_server_remote_event(
- Scope: `impl GraphwarRemoteEventHandler`

```rust
/// 原版 `GraphwarRemoteEventHandler::handle_server_remote_event`（服务端 → 客户端下行分派）：
/// 覆盖全部 **41 条显式事件臂** 与 **33 条默认诊断臂**（总计 74 个 `GraphwarEvent` 判别值）。
///
/// 〔观测〕Linux 133 个场景记录在 `fixtures/remote_dispatch_truth.jsonl`。
/// 各端默认诊断逐字节复核见 `tools/remote_platforms.py`。
///
/// # 下行分派中的复合处理
///
/// 1. `NewConnection`(5) **不是空操作**：转为 `ConnectedToServer`(7) 并直接入本地 `GraphwarEventQueue`；
/// 2. `EntityRemoved`(14) 与 `ChatMessage`(71) 直接入本地 `GraphwarEventQueue`，不由本函数直接扇出；
/// 3. `TickReply`(2) 先读 `GraphwarGameStateManager` 状态，仅在非 `SynchronizingResults`(4) 且非
///    `ExecutingResults`(5) 时更新 `GraphwarTickHandler::current_tick`；
/// 4. `ConnectionRemoved`(6) 置状态为 `Disconnected`(7)、记录日志、并写入断开原因；
/// 5. `BotAdded`(10) 忽略 `connection_id`，按 6 档 `level` 计算 `(elite_count, 5, limit)` 后调用
///    `GraphwarComputerPlayerManager::add_computer_player`（键为 `player_id`）；
/// 6. `LifeInfo`(27) 先查 `GraphwarLifeManager` 待死亡表，命中则跳过；未命中再取当前 tick 调
///    `set_alive(entity_id, alive, if alive { None } else { Some(current_tick) })`；
/// 7. `DestroyObstacle`(41) 先按三 `f64` 精确相等扫待销毁表，命中则跳过，未命中才调 `destroy_obstacle`；
/// 8. `FunctionFire`(33) 并非未知：调用 `GraphwarGameStateManager::report_fired_function(soldier_id)`；
/// 9. `FunctionPoints`(37) 并非只存起点：先取 `get_function` 与 `get_team`，两者均 `Some` 时取
///    `function_mode`、以步长 `0.01` 调 `GraphwarShotCalculator::calculate_function`，按队伍方向裁剪
///    （`Team1` 保留 `[start_x, end_x]`，`Team2` 保留 `[end_x, start_x]`），再交 `set_function_points`；
/// 10. `EndOfTurnInfo`(49) 在 `TimeMode::TimerInf` 时传 `None`，其余传 `Some(end_of_turn_tick)`；
/// 11. `SkinGraphicsInfo`(51) 仅调 `GraphwarGraphicsManager::set_skin_graphics`（不直接写 `EntityEffectManager`）。
///
/// 架构差异：原版函数签名为 `(GraphwarEvent, &Rc<RefCell<GraphwarEventQueue>>, &Weak<RefCell<GraphwarModuleContainer>>)`，
/// Linux 0x3e2830 接收完整事件、共享队列与模块弱引用，Windows 0x131011 同形。
```

### `L199` — fn dispatch_server_response<H: ServerRemoteHost>(event: GraphwarEvent, host: &mut H)
- Scope: `impl GraphwarRemoteEventHandler`

```rust
/// 共享同一张分派表，离线宿主可观察管理器调用和输出事件。
```

### `L353–L355` — fn handle_function_points_event<H: ServerRemoteHost>(
- Scope: `impl GraphwarRemoteEventHandler`

```rust
/// 〔观测〕macOS 四版双架构的两个 retain 闭包同属此方法。
/// Linux 0x3e2d5a / 0x3e44aa 交换端点引用后调用同一个 0x3cae50。
/// 两次查询在缺少函数时也都执行。参数组织为推断。
```

### `L376–L418` — fn handle_client_remote_event<S: std::io::Write>(
- Scope: `impl GraphwarRemoteEventHandler`

```rust
/// 原版 `GraphwarRemoteEventHandler::handle_client_remote_event`（服务端接收客户端上行请求分派）：
/// 覆盖全部 **25 条显式请求臂** 与 **49 条诊断默认臂**（总计 74 个 `GraphwarEvent` 判别值）。
///
/// 〔观测〕Linux 的 161 个请求场景和 16 次房主判定见
/// `fixtures/client_remote_dispatch_truth.jsonl`。跨端核对另见 §110。
///
/// # 二进制真值要点
///
/// 1. `TickRequest`(1)：读 `GraphwarTickHandler::current_tick`，构造 `TickReply`(2) 直接写回发送方
///    `GraphwarStreamBuffer::write_event`，忽略写入错误（不经 `GraphwarEventQueue`）；
/// 2. `NewConnectionRequest`(4)：先校验 `major_version == "2.0"`（忽略 `minor_version`），不符则打日志并向
///    队列推入 `ConnectionRemoved{connection_id, reason: Some("Incompatible version.")}`（不查封禁表）；
///    版本相符再查 `GraphwarBanList::is_connection_banned(connection_id)`，被封则推入
///    `ConnectionRemoved{connection_id, reason: Some("You have been kicked.")}`（不打日志），
///    否则推入 `NewConnection{connection_id}`；
/// 3. `ConnectionRemoved`(6)：忽略报文里的 `connection_id` 与 `reason`，强制使用真实发送方连接号且
///    `reason = None` 推入队列（防客户端伪造他人断线或原因）；
/// 4. `NewPlayerRequest`(8)：校验报文 `connection_id == 发送方连接号`（不符则打 `incorrect id` 日志）；
///    相符则调 `GSM::request_new_player(connection_id)`，返回 `Some(player_id)` 时
///    连续调用两次 `GSM::request_add_soldier(player_id)`。
/// 5. `NewBotRequest`(9)：先验 `is_leader`（非房主静默忽略，即使 id 不符也不打日志），再验报文
///    `connection_id == 发送方连接号`（不符则打 `incorrect id` 日志）；相符则调 `request_new_player`，
///    返回 `Some(player_id)` 时调用两次 `request_add_soldier`，随后向队列推入
///    `BotAdded{connection_id, player_id, level}`；
/// 6. `ChangeTeamRequest`(11)、`RemovePlayerRequest`(12)、`AddSoldierRequest`(16)、
///    `RemoveSoldierRequest`(17)、四种模式(18..=21)、`GameStartRequest`(31) 和
///    `LockRequest`(68) 在此检查房主权限。增减士兵与开局的 Setup 检查在
///    Linux 这三处内联，Windows 保留状态管理器的三个 `request_*` 入口。
/// 7. `GameNameRequest`(22)：验 `is_leader` 后按 Unicode 标量值（`char_indices().nth(12)`）截断至最多
///    12 个字符，再调 `GSM::set_name`；
/// 8. 7 条玩家归属门控臂：`FunctionFireRequest`(32)、`FunctionUpdateRequest`(34)、`NameRequest`(59)、
///    `RankRequest`(66) 及 `{Skin,Face,Hat}GraphicsRequest`(50/52/54) 先查 `GraphwarPlayerManager`；
///    查不到玩家时**静默返回（不打日志）**；查到但归属连接号不符时打 `incorrect player id` 日志；
///    归属相符时执行对应管理器操作，其中 3 条外观请求还会经 `GraphwarSoldierManager::get_soldiers_from_owner`
///    同步写入该玩家名下全部士兵；
/// 9. `FunctionsCalculated`(38)：交给 `GSM::set_function_calculated`，仅当 `game_state == GameState::SynchronizingResults` 时对
///    `sync_waiting` 执行 `Vec::retain(|&c| c != connection_id)`，若结果为空（含原本即空）则立即调
///    `GSM::execute_results()`；
/// 10. `ChatMessageRequest`(70)：不查 `PlayerManager`，直接比对 `entity_id == 发送方连接号`，不符则打
///     `incorrect id` 日志，相符则推入 `ChatMessage{entity_id: connection_id, message}`。
///
/// Linux 0x45b480 和 0x45b4fd 均传入连接号、完整事件、当前流与连接管理器
/// +104 / +112 的两个引用。直接写回不占用队列，流与容器引用只在本次调用有效。
```

### `L430` — fn dispatch_client_request<H: ClientRemoteHost>(
- Scope: `impl GraphwarRemoteEventHandler`

```rust
/// 同一张分派表也用于隔离管理器的单臂对拍。
```

### `L678–L680` — const EXPLICIT_CLIENT_TAGS: [u16; 25] = [

```rust
/// `handle_client_remote_event` 跳表中的全部 25 个显式上行事件判别值（按升序）。
///
/// 其余 49 个 `GraphwarEvent` 判别值全部落入诊断默认臂（入口见 `fixtures/remote_dispatch_entries.tsv`，跨端诊断见 §110）。
```

### `L685` — const REQUIRED_MAJOR_VERSION: &str = "2.0"

```rust
/// `NewConnectionRequest`(4) 强制校验的主版本号字面量（Linux / arm64 / Windows 三向逐位一致）。
```

### `L688` — const REASON_INCOMPATIBLE_VERSION: &str = "Incompatible version."

```rust
/// `NewConnectionRequest`(4) 主版本不符时写入 `ConnectionRemoved.reason` 的 21 字节字面量。
```

### `L691` — const REASON_KICKED: &str = "You have been kicked."

```rust
/// `NewConnectionRequest`(4) 命中封禁表时写入 `ConnectionRemoved.reason` 的 21 字节字面量。
```

### `L694` — const GAME_NAME_MAX_CHARS: usize = 12

```rust
/// `GameNameRequest`(22) 按 Unicode 标量值截断的房名上限（12 个 `char`）。
```

### `L697` — const INITIAL_PLAYER_SOLDIERS: usize = 2

```rust
/// `NewPlayerRequest`(8) 与 `NewBotRequest`(9) 在 `Setup` 态下默认添加的初始士兵数。
```

### `L700–L701` — fn truncate_game_name(name: &str) -> String

```rust
/// 原版 `GameNameRequest`(22) 的房名截断规则：按 Unicode 标量值最多保留 12 个 `char`
/// （等价 `if let Some((idx, _)) = s.char_indices().nth(12) { s.truncate(idx); }`，逐位对拍）。
```

### `L710–L712` — const EXPLICIT_SERVER_TAGS: [u16; 41] = [

```rust
/// `handle_server_remote_event` 跳表中的全部 41 个显式下行事件判别值（按升序）。
///
/// 其余 33 个 `GraphwarEvent` 判别值全部落入诊断默认臂（入口见 `fixtures/remote_dispatch_entries.tsv`，跨端诊断见 §110）。
```

### `L718` — const FUNCTION_POINTS_STEP: f64 = crate::SERVER_STEP

```rust
/// `FunctionPoints`(37) 调用 `GraphwarShotCalculator::calculate_function` 时传入的固定步长。
```

### `L721–L724` — fn tick_reply_updates_tick(state: GameState) -> bool

```rust
/// `TickReply`(2) 的状态守卫：仅当状态既不是 `SynchronizingResults`(4) 也不是
/// `ExecutingResults`(5) 时允许写回 `GraphwarTickHandler::current_tick`。
///
/// 逐位等价于原版 `(game_state & 6) != 4`（见 `fixtures/remote_dispatch_truth.jsonl` 全部 8 态对拍）。
```

### `L739–L741` — fn bot_difficulty_params(level: u32) -> (u32, u32, u32)

```rust
/// `BotAdded`(10) 的 6 档难度参数映射：`level -> (elite_count, per_slot_individuals, limit)`。
///
/// `fixtures/remote_dispatch_truth.jsonl` 已按 12 个边界值与原版 Linux 机器码逐位对拍。
```

### `L1025–L1027`

```rust
// ---------------------------------------------------------------------------
// 4.9 客户端 → 服务端上行远端事件类型、宿主 trait 与容器接线
// ---------------------------------------------------------------------------
```

### `L1029` — enum ServerRemoteLog<'a>

```rust
/// 下行 `0x3e3a9e`、`0x3e42f7` 的两个 _print 调用。见 tools/remote_output_oracle.py。
```

### `L1048` — enum ClientRemoteLog

```rust
/// `handle_client_remote_event` 的 12 处原版 `_print` 诊断日志分类。
```

### `L1051` — `enum ClientRemoteLog`

```rust
/// 默认诊断臂（原版第 77 行）：`Client event handler can't handle event "<Event>".`
```

### `L1053` — `enum ClientRemoteLog`

```rust
/// `NewConnectionRequest` 版本不匹配（原版第 155 行）。
```

### `L1055` — `enum ClientRemoteLog`

```rust
/// `NewPlayerRequest`(175) / `NewBotRequest`(193) / `ChatMessageRequest`(437) 中 id 与连接号不符。
```

### `L1061–L1062` — `enum ClientRemoteLog`

```rust
/// `FunctionFireRequest`(216) / `FunctionUpdateRequest`(233) / `NameRequest`(326) /
/// `{Skin,Face,Hat}GraphicsRequest`(349/372/395) / `RankRequest`(417) 中玩家归属连接号不符。
```

### `L1071–L1072` — fn format_line(&self, utc: &str) -> String
- Scope: `impl ClientRemoteLog`

```rust
/// 0x3dee00 的 _print 模板。155 行没有消息参数，默认臂输出判别值的 Debug。
/// Linux 实际格式化的字节见 tools/server_tick_oracle.py。
```

### `L1090` — fn source_line(&self) -> u32
- Scope: `impl ClientRemoteLog`

```rust
/// 对应原版 `src/graphwar_remote_event_handler.rs` 中的日志源码行号（Linux / arm64 / Windows 核对）。
```

### `L1319–L1320` — fn an_empty_player_table_has_no_leader()
- Scope: `mod leader_tests`

```rust
/// 空表：**恒 false** —— 这是原版 `test r14,r14 / setne cl`（x86 `0x3e5a20`）那一条，
/// arm64 同一条是 `cmp x20,#0` + `ccmp w21,w19,#0,ne` + `cset w0,eq`。
```

### `L1330` — fn a_single_player_is_the_leader()
- Scope: `mod leader_tests`

```rust
/// 单人局：那个人就是 leader（`cmovb` 的初值就是第一个命中的槽）。
```

### `L1342–L1346` — fn only_the_smallest_connection_id_is_the_leader()
- Scope: `mod leader_tests`

```rust
/// 多人局：**只有连接 id 最小的那个是 leader**（`0x3e59dd cmovb` 的取小）。
///
/// 注意入参是 **connection_id（表的 value）**，不是 player_id（表的 key）：
/// 桶里取的是第 2 个 u32（x86 `[r8-4]`），而表的 (key,value) 次序已在
/// `src/graphwar_player_manager.rs` 复原为 `(player_id, connection_id)`。
```

### `L1351` — inline: `mgr.borrow_mut().add_player(233, 704);`

```rust
// player 233 → conn 704
```

### `L1355` — `mod leader_tests > fn only_the_smallest_connection_id_is_the_leader()`

```rust
// 最小值 5 那条
```

### `L1357` — `mod leader_tests > fn only_the_smallest_connection_id_is_the_leader()`

```rust
// 其它连接都不是（即使是别的玩家自己的 connection_id）
```

### `L1361` — `mod leader_tests > fn only_the_smallest_connection_id_is_the_leader()`

```rust
// 反面对照：把 player_id 当入参也不行（704 是 conn 但也可能是别人的 player id 量级）
```

### `L1362` — inline: `mgr.borrow_mut().add_player(704, 3);`

```rust
// 现在最小 conn = 3
```

### `L1369` — fn agrees_with_request_remove_player_min_scan()
- Scope: `mod leader_tests`

```rust
/// 使用同一个玩家表和队列，交叉核对 0x3e59dd 与 0x47572c 两处 min 扫描。
```
