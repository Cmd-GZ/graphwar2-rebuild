//! `graphwar_remote_event_handler.rs`：客户端侧 / 服务端侧的**远端事件处理器**
//! （原版 `GraphwarRemoteEventHandler`）。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **ELF vaddr**（= 模块内偏移 = RVA；Ghidra/REA 的反编译地址 = 本地址 + `0x100000`）。
//!
//! # 1. 为什么这个文件存在（边界证据）
//!
//! 本模块此前**没有同名文件**，内容混在 `src/events.rs`。T24 的逐函数边界审计
//! （[`docs/06-verification.md`](../../docs/06-verification.md) (6-74)、`fixtures/boundary_audit.tsv`，
//! 判据 = `panic::Location` 硬归属）判出两条 `mismatch`：
//!
//! | 地址 | 符号名（三向真名，`fixtures/name_to_addr_v2.tsv`） | `panic::Location` 主文件 | 首锚 `(line:col)` | 锚点行数 | 判定 |
//! |---|---|---|---|---|---|
//! | `0x3dee00` | `GraphwarRemoteEventHandler::handle_client_remote_event` | `src/graphwar_remote_event_handler.rs` | `143:99` | **80** | `mismatch`（原 `ours=src/events.rs`） |
//! | `0x3e5910` | `GraphwarRemoteEventHandler::is_leader` | 同上 | `135:103` | 2（`:135` `:136`） | 同上 |
//!
//! 两条都单模块、一边倒 ⇒ `AGENTS.md` §4「**文件名就是证据**」：原版有这个模块，
//! 我们就要有这个同名 `.rs`。本文件即按该证据建立（T30 / `task-27`，2026-11-26）。
//!
//! ⚠️ **本文件的成立只说明"布局/文件名对上"，不代表这两个函数的行为复原了。**
//! 这与 `docs/06-verification.md` (6-74.3) 对台账 `match` 的口径一致（`match` 数的是"能被 Location 钉住的
//! 函数里原版文件与我方布局同名"，不是"复原了多少行为"）。
//!
//! # 2. 我方现状（诚实清单）
//!
//! | 原版函数 | 我方状态 | 说明 |
//! |---|---|---|
//! | `0x3dee00` `handle_client_remote_event`（处理客户端上行请求） | **已落码（全 25 显式臂 + 49 默认臂）** | 三向（Linux / Android arm64 / Windows 2.0.60）与 Unicorn 机器码对拍（`tools/client_remote_dispatch_oracle.py`、`fixtures/client_remote_dispatch_truth.jsonl` 177 例，含 `is_leader` 16 例 + 全 74 判别值 + 3 组 `GameInfo` niche）逐位验收，见 [`GraphwarRemoteEventHandler::handle_client_remote_event`]；对象图接线经 [`ClientRemoteHost`] 与 [`ModuleContainerClientRemoteHost`] 抽象 |
//! | `0x3e5910` `is_leader` | **已落码（T114 + Unicorn 逐位验收）** | 见 §3 的逐条证据 + `impl GraphwarRemoteEventHandler::is_leader`（单测在 `mod leader_tests`，机器码对拍在 `tests/client_remote_dispatch_truth.rs`）；语义 = **"连接 id 最小的那个玩家是 leader"** |
//! | `0x3e2830` `handle_server_remote_event`（处理服务端广播） | **已落码（全 41 显式臂 + 33 默认臂）** | 三向（Linux / Android arm64 / Windows 2.0.60）与 Unicorn 机器码对拍（`tools/remote_dispatch_oracle.py`、`fixtures/remote_dispatch_truth.jsonl` 133 例）逐位验收，见 [`GraphwarRemoteEventHandler::handle_server_remote_event`]；对象图接线经 [`ServerRemoteHost`] 抽象，另有若干跨模块 manager 方法缺口留待后续波次补齐 |
//!
//! ⚠️ **T49 更正**：这段派发层的**语义**已经搬回本文件（§5）——`WireEvent` / `dispatch` /
//! `parse_*` / `is_bot_skin` 现在住在这里，`_scaffold/net_events_class.rs` 只剩 GDExtension 外壳。
//!
//! 我方现在能指到"远端事件"这条链路的只有**自造桥接**，按 §4 不进复原层：
//! `src/_scaffold/net_events_class.rs`（`GwNetEvents`：线上事件 → 复原 manager 的派发桥，
//! 文件头自述"**不是复原物**"，该桥已有局部实现，但不等于原版完整处理器）。
//! 枚举/判别值侧的证据在 `src/events.rs`（`enum Event`，74 变体）与
//! `src/graphwar_event_handler.rs`（`DISPATCH_NAME_TAGS`，72 条名字→判别值）。
//!
//! # 3. `is_leader` 的指令级观测（`tools/addr_probe.py dis 0x3e5910`，**观测**）
//!
//! ```text
//! 0x3e5910  push rbp / r14 / rbx ; sub rsp,0x10
//! 0x3e5918  mov  ebx, esi                     ; 第二参数（u32）留着后面用
//! 0x3e591a  call 0x46d8c0                     ; module_container::get_module_wk 的单态化族
//! 0x3e591f  test rax,rax ; je -> panic        ; Rc 为空 ⇒ unwrap 失败路径
//! 0x3e592d  mov  rcx,[rax+0x10]               ; Rc 强计数
//! 0x3e5931  movabs rdx,0x7fffffffffffffff ; cmp rcx,rdx ; jae -> panic   ; Rc 溢出检查
//! 0x3e5944  lea  rdx,[rcx+1] ; mov [rax+0x10],rdx                          ; 计数 +1
//! 0x3e594c  mov  r14,[rax+0x48] ; test r14,r14 ; je -> 尾部                ; 表长度/桶数
//! 0x3e5959  mov  rdx,[rax+0x30]                                            ; hashbrown 控制字节块
//! 0x3e595d  movdqa xmm0,[rdx] ; pmovmskb r9d,xmm0 ; xor r9d,0xffff
//! 0x3e5980  ... add rdx,-0x80 / add rsi,0x10 / pmovmskb ...（0x80 字节一组扫）
//! 0x3e599a  tzcnt edi,r9d ; shl edi,3 ; sub r8,rdi                          ; 命中槽地址
//! 0x3e59a8  mov  ebp,[r8-4]                                                ; 槽里的键（u32）
//! ```
//!
//! **观测**：形状是 `is_leader(u32) -> bool`（取第二个参数）；先 `get_module_wk` 拿一个
//! `Rc` 对象（强计数 +0x10，`Rc` 溢出检查在 `0x7fff…`），再对 `+0x30`/`+0x48` 那对字段做
//! **hashbrown** 查表（`pmovmskb`/`tzcnt` 是标准库 `HashMap` 的控制字节扫描），键是 4 字节。
//!
//! ## 3.1 T114 把三条缺口一次补齐（`docs/06-verification.md` (6-161.5)）
//!
//! | 缺口（本节旧文） | 补法 | 结论 | 档位 |
//! |---|---|---|---|
//! | 缺 arm64 对照 | 未 strip 版 `.symtab`：`0x3e995c` / 360 B，同名 `GraphwarRemoteEventHandler::is_leader`；逐指令与 x86 一一对应（含 `lsr #0x39` 的 h2 与 `csel ... lo` 的取小） | 两侧同形 | **观测** |
//! | `0x46d8c0` 是哪个单态化 | `docs/02` §22.3 的 `wk` 列：`0x46d8c0` = `get_module_wk::<`**`GraphwarPlayerManager`**`>`（arm64 同列 `0x4a3c50`） | 查的是**玩家表** | **观测** |
//! | 谁判 leader / 传入的是什么 | 表 = `player_id → connection_id`（`src/graphwar_player_manager.rs` 已复原：key = player_id、value = connection_id）；函数取的是桶的**第 2 个 u32**（x86 `0x3e59a8 mov ebp,[r8-4]`、arm64 `ldur w21,[x11,#-4]`）⇒ 比的是 **connection_id**；循环里 `cmovb`/`csel lo` 取**最小值** | 语义 = `items != 0 && min(connection_id) == 入参` | **观测** |
//!
//! 末尾两条指令是判决本体（x86 `0x3e5a20`–`0x3e5a2b`）：
//! `test r14,r14 / setne cl`（表非空）∧ `cmp ebp,ebx / sete al`（最小值 == 入参）⇒ `and al,cl`。
//! arm64 同一条以 `cmp x20,#0` + `ccmp w21,w19,#0,ne` + `cset w0,eq` 表达。
//!
//! ⇒ **leader = 连接 id 最小的那个玩家**（服务器给连接发号，房主拿最小号）。这与
//! [`crate::graphwar_game_state_manager::Match::request_remove_player`] 里那段
//! `min(connection_id)` 扫描**同一语义**（T111 落那条时把它记成"同源"，本轮把源头这条落了）。
//!
//! # 4. 公开路径
//!
//! 本文件包含全部三个原版远端分派函数实现：[`GraphwarRemoteEventHandler::is_leader`]、
//! [`GraphwarRemoteEventHandler::handle_client_remote_event`]（上行 25 显式臂 + 49 默认臂）与
//! [`GraphwarRemoteEventHandler::handle_server_remote_event`]（下行 41 显式臂 + 33 默认臂）。原 `src/events.rs` 里
//! 属于本模块的只是"枚举 + 名字表"，那两样按 `panic::Location` 分别归
//! `graphwar_event.rs`（留在 `events.rs`）与 `graphwar_event_handler.rs`（T30 同日切出）。

/// 原版模块名（arm64 `.symtab` 里的 `graphwarrust::graphwar_remote_event_handler`）。
pub const MODULE: &str = "graphwar_remote_event_handler";

/// `panic::Location` 里逐字节出现的源文件名 —— 与上面 `MODULE` 同名，这就是
/// `AGENTS.md` §4 说的"文件名就是证据"的物证侧（台账判据直接读这个字面量）。
pub const SOURCE_FILE: &str = "src/graphwar_remote_event_handler.rs";

/// 与真二进制对照的锚定强度。分级沿用 `fixtures/name_to_addr.tsv` 的判据：
/// 同一个 `(file, line, col)` 在两条架构上都**只被这一个函数引用**才叫 `Unique`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Link {
    /// 双向唯一 `(file,line,col)` 锚。
    Unique,
    /// 无直接一对一锚，但按「一个名字只对应一个地址」消去后只剩一个候选。
    DeducedByElimination,
    /// 该函数不引用任何 `Location`，名字无法落地（纯胶水/纯内联）。
    NoAnchor,
}

/// 一个已归属的函数（证据行，不是行为实现）。
///
/// 本表只记录 Linux 的可归属函数及锚点；Android 交叉命名见
/// `fixtures/naming_android.tsv`，并不表示本机缺少 Android 原版二进制。

#[derive(Debug, Clone, Copy)]
pub struct Func {
    pub name: &'static str,
    /// x86 steam 2026-08-28 构建的 ELF vaddr（RVA）。
    pub x86: u64,
    /// `fixtures/name_to_addr_v2.tsv` 记的第一个 `(line, col)` 锚（真名的落地键）。
    pub loc_first: (u32, u32),
    /// `fixtures/boundary_audit.tsv` 里该函数落在本文件的**锚点行数**（不是"行号个数"以外的口径）。
    pub loc_lines: u32,
    pub link: Link,
}

/// 本模块**这两条**（= 台账里判 `mismatch` 的那两条）函数的证据行。
///
/// 另一个处理器 `handle_server_remote_event`（`0x3e2830`，主文件 88 锚 + 另 8 个模块各 1–5 锚）
/// 台账判 `multi`（内联引用多个文件）；本简表未列该行，完整入口矩阵另见分派台账。
pub const FUNCTIONS: &[Func] = &[
    Func {
        name: "GraphwarRemoteEventHandler::handle_client_remote_event",
        x86: 0x3d_ee00,
        loc_first: (143, 99),
        loc_lines: 80,
        link: Link::Unique,
    },
    Func {
        name: "GraphwarRemoteEventHandler::is_leader",
        x86: 0x3e_5910,
        loc_first: (135, 103),
        loc_lines: 2,
        link: Link::Unique,
    },
];

// ---------------------------------------------------------------------------
// 4.5 已落码的实现函数（T114）
// ---------------------------------------------------------------------------

/// 原版 `GraphwarRemoteEventHandler` 这个类本身 = **8 字节**：只有一个
/// `Weak<RefCell<GraphwarModuleContainer>>`（`is_leader` 把 `self` 直接当 `&Weak` 交给
/// 弱句柄取值 —— x86 `0x3e591a call 0x46d8c0` 之前**没有**任何 `add rdi, offset`；
/// arm64 `0x3e9970 bl 0x4a3c50` 同样直接传 `x0`）。
///
/// 本类型尚未持有模块容器弱句柄 ⇒ 暂为零大小类型，所需 manager 由**入参**给出
/// （与 T94 §140、T111 §159、T114 对 `GraphwarLevelGenerator` 的处理同款）。
/// 尺寸差异是**架构差异**，已登记在 `docs/06-verification.md` (6-161.5)。
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
pub struct GraphwarRemoteEventHandler;

impl GraphwarRemoteEventHandler {
    /// 原版 `GraphwarRemoteEventHandler::is_leader`（**`0x3e5910`**，360 B）：
    /// **这个连接是不是 leader（= 连接 id 最小的那个玩家）**。
    ///
    /// 逐条指令（x86 `0x3e5910`–`0x3e5a35`；arm64 `0x3e995c`–`0x3e9a90` 同形）：
    ///
    /// ```text
    /// 0x3e5918  mov ebx, esi               ; 入参 = connection_id（留着最后比）
    /// 0x3e591a  call 0x46d8c0              ; get_module_wk::<GraphwarPlayerManager>()（F1 单态）
    /// 0x3e591f  test rax,rax / je panic    ; None ⇒ Option::unwrap panic（loc 135:103）
    /// 0x3e594c  mov r14,[rax+0x48]         ; 表的 items 计数（data+0x30）
    /// 0x3e5959  mov rdx,[rax+0x30]         ; hashbrown 控制字节块（data+0x18）
    /// 0x3e5966  xor r9d,0xffff             ; 筛"占用"的控制字节
    /// 0x3e59a8  mov ebp,[r8-4]             ; 槽的**第 2 个 u32** = connection_id（key 是 player_id）
    /// 0x3e59dd  cmovb ebp,r8d              ; ★ 扫全表取**最小值**
    /// 0x3e5a20  test r14,r14 / setne cl    ; 表非空
    /// 0x3e5a26  cmp ebp,ebx / sete al      ; 最小值 == 入参
    /// 0x3e5a2b  and al,cl                  ; ⇒ 返回值
    /// ```
    ///
    /// ⇒ `items != 0 && min(table.values()) == connection_id`。
    /// **表空 ⇒ 恒 `false`**（`setne cl` 为 0；arm64 那条 `ccmp ...,#0,ne` 在表空时
    /// 把标志强制成"不等"）。
    ///
    /// 证据档：**观测**（arm64 同名符号 + `docs/02` §22.3 的 `wk` 列钉死被查的型 +
    /// 桶偏移 `-4`/`+0x48`/`+0x30` + 末尾三条判决指令 + 表的 (key,value) 语义已在
    /// `src/graphwar_player_manager.rs` 复原）。
    ///
    /// ⚠️ 顺序无关性：取最小值与遍历顺序无关 ⇒ 原版 `RandomState` 序**不影响**本函数结果
    /// （这与本文件 §5 那些"顺序不可复现"的登记不同，这里可以逐值断言）。
    pub fn is_leader(&self, players: &crate::graphwar_player_manager::GraphwarPlayerManager, connection_id: u32) -> bool {
        // 0x3e59dd 的取小（`cmovb` ⇒ 无符号比）+ 0x3e5a20 的表非空判决。
        // 表空时 `min()` = None ≠ Some(_) ⇒ false，与 `test r14,r14 / setne cl` 同结果。
        players.players.values().copied().min() == Some(connection_id)
    }

    /// 原版 `GraphwarRemoteEventHandler::handle_server_remote_event`（服务端 → 客户端下行分派）：
    /// 覆盖全部 **41 条显式事件臂** 与 **33 条默认诊断臂**（总计 74 个 `GraphwarEvent` 判别值）。
    ///
    /// 证据档：**逐位**（全部 41 显式臂 + 全部守卫条件 + 全部 33 默认臂及 `GameInfo` niche 编码均由
    /// `tools/remote_dispatch_oracle.py` 直接在 Unicorn 中执行 Linux 机器码产生
    /// `fixtures/remote_dispatch_truth.jsonl` 133 条真值，并与 Android arm64 `.symtab` 与
    /// Windows 2.0.60 COFF 符号三向核对一致）。
    ///
    /// # 与旧桥接 `dispatch(&WireEvent)` 的关键更正（二进制真值）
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
    /// 本实现通过 [`ServerRemoteHost`] 抽象容器查找、队列写入与诊断输出，保证无引擎依赖下可与真值逐位对拍。
    pub fn handle_server_remote_event<H: ServerRemoteHost>(event: ServerRemoteEvent, host: &mut H) {
        match event {
            ServerRemoteEvent::TickReply { current_tick } => {
                let state = host.gsm_get_state();
                if tick_reply_updates_tick(state) {
                    host.tick_handler_set_current_tick(current_tick);
                }
            }
            ServerRemoteEvent::NewConnection { connection_id } => {
                host.push_event(QueuedRemoteEvent::ConnectedToServer { connection_id });
            }
            ServerRemoteEvent::ConnectionRemoved { connection_id: _, reason } => {
                host.gsm_set_state(GameState::Disconnected);
                host.log_connection_removed(reason.as_deref());
                host.gsm_set_disconnection_reason(reason);
            }
            ServerRemoteEvent::BotAdded { connection_id: _, player_id, level } => {
                let (elite_count, per_slot_individuals, limit) = bot_difficulty_params(level);
                host.computer_player_add(player_id, level, elite_count, per_slot_individuals, limit);
            }
            ServerRemoteEvent::PlayerInfo { player_id, connection_id } => {
                host.player_add(player_id, connection_id);
            }
            ServerRemoteEvent::EntityRemoved { entity_id } => {
                host.push_event(QueuedRemoteEvent::EntityRemoved { entity_id });
            }
            ServerRemoteEvent::SoldierInfo { soldier_id, player_id } => {
                host.soldier_add(soldier_id, player_id);
            }
            ServerRemoteEvent::TargetInfo { target_id } => {
                host.target_add(target_id);
            }
            ServerRemoteEvent::TeamInfo { entity_id, team } => {
                host.team_add(entity_id, team);
            }
            ServerRemoteEvent::RemoveTeam { entity_id } => {
                host.team_remove(entity_id);
            }
            ServerRemoteEvent::PosInfo { entity_id, pos_x, pos_y, radius } => {
                host.plane_pos_set(entity_id, [pos_x, pos_y, radius]);
            }
            ServerRemoteEvent::LifeInfo { entity_id, alive } => {
                if !host.life_has_pending_death(entity_id) {
                    let current_tick = host.tick_handler_get_current_tick();
                    let death_tick = if alive { None } else { Some(current_tick) };
                    host.life_set_alive(entity_id, alive, death_tick);
                }
            }
            ServerRemoteEvent::LifeQueuedDeath { entity_id, tick } => {
                host.life_set_queued_death(entity_id, tick);
            }
            ServerRemoteEvent::GameNameInfo { game_name } => {
                host.gsm_set_name(game_name);
            }
            ServerRemoteEvent::GameStateInfo { game_state } => {
                host.gsm_set_state(game_state);
            }
            ServerRemoteEvent::FunctionFire { soldier_id } => {
                host.gsm_report_fired_function(soldier_id);
            }
            ServerRemoteEvent::FunctionInfo { owner_id, function, corrected_function } => {
                host.function_set(owner_id, &function, corrected_function.as_deref());
            }
            ServerRemoteEvent::FunctionActive { owner_id, active_tick } => {
                host.function_set_active_tick(owner_id, Some(active_tick));
            }
            ServerRemoteEvent::FunctionPoints { owner_id, start_x, start_y, end_x } => {
                let func = host.function_get(owner_id);
                let team = host.team_get(owner_id);
                if let (Some(team), Some(tokens)) = (team, func) {
                    let mode = host.mode_get_function();
                    let mut points = host.calculate_function(
                        &tokens,
                        team,
                        mode,
                        start_x,
                        start_y,
                        FUNCTION_POINTS_STEP,
                    );
                    clip_function_points(&mut points, team, start_x, end_x);
                    host.function_set_points(owner_id, points);
                }
            }
            ServerRemoteEvent::ClearObstacles => {
                host.obstacle_clear();
            }
            ServerRemoteEvent::AddObstacle { pos_x, pos_y, radius } => {
                host.obstacle_add(pos_x, pos_y, radius);
            }
            ServerRemoteEvent::DestroyObstacle { pos_x, pos_y, radius } => {
                if !host.obstacle_has_queued_destruction(pos_x, pos_y, radius) {
                    host.obstacle_destroy(pos_x, pos_y, radius);
                }
            }
            ServerRemoteEvent::QueueDestroyObstacle { pos_x, pos_y, radius, tick } => {
                host.obstacle_queue_destroy(pos_x, pos_y, radius, tick);
            }
            ServerRemoteEvent::TurnInfo { player_id, soldier_id } => {
                host.turn_set(player_id, soldier_id);
            }
            ServerRemoteEvent::EffectInfo {
                effect_id,
                pos_x,
                pos_y,
                effect_type,
                start_tick,
            } => {
                host.effect_add(effect_id, (pos_x, pos_y), effect_type, start_tick);
            }
            ServerRemoteEvent::AxisModeInfo { axis_mode } => {
                host.mode_set_axis(axis_mode);
            }
            ServerRemoteEvent::FunctionModeInfo { function_mode } => {
                host.mode_set_function(function_mode);
            }
            ServerRemoteEvent::TurnModeInfo { turn_mode } => {
                host.turn_set_mode(turn_mode);
            }
            ServerRemoteEvent::TimeModeInfo { time_mode } => {
                host.mode_set_time(time_mode);
            }
            ServerRemoteEvent::EndOfTurnInfo { end_of_turn_tick, time_mode } => {
                let tick = if time_mode == TimeMode::TimerInf {
                    None
                } else {
                    Some(end_of_turn_tick)
                };
                host.turn_set_end_of_turn_tick(tick);
            }
            ServerRemoteEvent::SkinGraphicsInfo { entity_id, graphics_str } => {
                host.graphics_set_skin(entity_id, graphics_str);
            }
            ServerRemoteEvent::FaceGraphicsInfo { entity_id, graphics_str } => {
                host.graphics_set_face(entity_id, graphics_str);
            }
            ServerRemoteEvent::HatGraphicsInfo { entity_id, graphics_str } => {
                host.graphics_set_hat(entity_id, graphics_str);
            }
            ServerRemoteEvent::EntityEffectInfo { entity_id, effect_type } => {
                host.entity_effect_set(entity_id, effect_type);
            }
            ServerRemoteEvent::TurnLimitInfo { turn_limit } => {
                host.gsm_set_turn_limit(turn_limit);
            }
            ServerRemoteEvent::TurnCountInfo { turn_count } => {
                host.gsm_set_turn_count(turn_count);
            }
            ServerRemoteEvent::NameInfo { entity_id, name } => {
                host.name_set(entity_id, name);
            }
            ServerRemoteEvent::ColorInfo { entity_id, color } => {
                host.color_set(entity_id, color);
            }
            ServerRemoteEvent::RankInfo { entity_id, rank } => {
                host.rank_set(entity_id, rank);
            }
            ServerRemoteEvent::LockInfo { lock } => {
                host.gsm_set_lock(lock);
            }
            ServerRemoteEvent::ChatMessage { entity_id, message } => {
                host.push_event(QueuedRemoteEvent::ChatMessage { entity_id, message });
            }
            ServerRemoteEvent::Unhandled(ev) => {
                host.log_unhandled_event(ev);
            }
        }
    }

    /// 原版 `GraphwarRemoteEventHandler::handle_client_remote_event`（服务端接收客户端上行请求分派）：
    /// 覆盖全部 **25 条显式请求臂** 与 **49 条诊断默认臂**（总计 74 个 `GraphwarEvent` 判别值）。
    ///
    /// 证据档：**逐位**（全部 25 显式臂、全部权限/归属/状态守卫、12 字符 UTF-8 房名截断、
    /// `FunctionsCalculated` 同步等待表 `Vec::retain` 与空表触发、全部 49 默认臂及 `GameInfo`
    /// niche 编码，以及 `is_leader` 均由 `tools/client_remote_dispatch_oracle.py` 直接在 Unicorn 中
    /// 执行原版 Linux 机器码产生 `fixtures/client_remote_dispatch_truth.jsonl` 177 条真值，并与
    /// Android arm64 `.symtab` 与 Windows 2.0.60 COFF 符号三向核对一致）。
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
    ///    相符则调 `GSM::request_new_player(connection_id)`，返回 `Some(player_id)` 时循环 2 次在
    ///    `GameState::Setup` 守卫下调 `GSM::add_soldier_to_player(player_id)`；
    /// 5. `NewBotRequest`(9)：先验 `is_leader`（非房主静默忽略，即使 id 不符也不打日志），再验报文
    ///    `connection_id == 发送方连接号`（不符则打 `incorrect id` 日志）；相符则调 `request_new_player`，
    ///    返回 `Some(player_id)` 时循环 2 次在 `Setup` 守卫下 `add_soldier_to_player`，随后无条件向队列推入
    ///    `BotAdded{connection_id, player_id, level}`；
    /// 6. 10 条纯房主门控臂：`ChangeTeamRequest`(11)、`RemovePlayerRequest`(12)、
    ///    `Axis/Function/Turn/TimeModeChangeRequest`(18..=21)、`LockRequest`(68) 仅验 `is_leader` 后直调 GSM；
    ///    `AddSoldierRequest`(16)、`RemoveSoldierRequest`(17)、`GameStartRequest`(31) 额外内联检查
    ///    `game_state == GameState::Setup`；
    /// 7. `GameNameRequest`(22)：验 `is_leader` 后按 Unicode 标量值（`char_indices().nth(12)`）截断至最多
    ///    12 个字符，再调 `GSM::set_name`；
    /// 8. 7 条玩家归属门控臂：`FunctionFireRequest`(32)、`FunctionUpdateRequest`(34)、`NameRequest`(59)、
    ///    `RankRequest`(66) 及 `{Skin,Face,Hat}GraphicsRequest`(50/52/54) 先查 `GraphwarPlayerManager`；
    ///    查不到玩家时**静默返回（不打日志）**；查到但归属连接号不符时打 `incorrect player id` 日志；
    ///    归属相符时执行对应管理器操作，其中 3 条外观请求还会经 `GraphwarSoldierManager::get_soldiers_from_owner`
    ///    同步写入该玩家名下全部士兵；
    /// 9. `FunctionsCalculated`(38)：仅当 `game_state == GameState::SynchronizingResults` 时对
    ///    `sync_waiting` 执行 `Vec::retain(|&c| c != connection_id)`，若结果为空（含原本即空）则立即调
    ///    `GSM::execute_results()`；
    /// 10. `ChatMessageRequest`(70)：不查 `PlayerManager`，直接比对 `entity_id == 发送方连接号`，不符则打
    ///     `incorrect id` 日志，相符则推入 `ChatMessage{entity_id: connection_id, message}`。
    ///
    /// 架构差异：原版函数签名为 `(u32, GraphwarEvent, &mut GraphwarStreamBuffer, &Rc<RefCell<GraphwarEventQueue>>,
    /// &Weak<RefCell<GraphwarModuleContainer>>)`，本实现通过 [`ClientRemoteHost`] 抽象流写入、队列写入、
    /// 管理器查找与诊断输出，保证无引擎依赖下可与真值逐位对拍。
    pub fn handle_client_remote_event<H: ClientRemoteHost>(
        connection_id: u32,
        event: ClientRemoteEvent,
        host: &mut H,
    ) {
        match event {
            ClientRemoteEvent::TickRequest => {
                let current_tick = host.tick_handler_get_current_tick();
                host.stream_write_tick_reply(current_tick);
            }
            ClientRemoteEvent::NewConnectionRequest {
                major_version,
                minor_version: _,
            } => {
                if major_version != REQUIRED_MAJOR_VERSION {
                    host.log_diagnostic(ClientRemoteLog::IncompatibleVersion);
                    host.push_event(ClientQueuedRemoteEvent::ConnectionRemoved {
                        connection_id,
                        reason: Some(REASON_INCOMPATIBLE_VERSION.to_string()),
                    });
                } else if host.ban_list_is_connection_banned(connection_id) {
                    host.push_event(ClientQueuedRemoteEvent::ConnectionRemoved {
                        connection_id,
                        reason: Some(REASON_KICKED.to_string()),
                    });
                } else {
                    host.push_event(ClientQueuedRemoteEvent::NewConnection { connection_id });
                }
            }
            ClientRemoteEvent::ConnectionRemoved {
                connection_id: _,
                reason: _,
            } => {
                host.push_event(ClientQueuedRemoteEvent::ConnectionRemoved {
                    connection_id,
                    reason: None,
                });
            }
            ClientRemoteEvent::NewPlayerRequest {
                connection_id: requested_id,
            } => {
                if requested_id != connection_id {
                    host.log_diagnostic(ClientRemoteLog::IncorrectId {
                        event: Event::NewPlayerRequest,
                        connection_id,
                        requested_id,
                    });
                } else if let Some(player_id) = host.gsm_request_new_player(connection_id) {
                    for _ in 0..INITIAL_PLAYER_SOLDIERS {
                        if host.gsm_get_state() == GameState::Setup {
                            host.gsm_add_soldier_to_player(player_id);
                        }
                    }
                }
            }
            ClientRemoteEvent::NewBotRequest {
                connection_id: requested_id,
                level,
            } => {
                if host.is_leader(connection_id) {
                    if requested_id != connection_id {
                        host.log_diagnostic(ClientRemoteLog::IncorrectId {
                            event: Event::NewBotRequest,
                            connection_id,
                            requested_id,
                        });
                    } else if let Some(player_id) = host.gsm_request_new_player(connection_id) {
                        for _ in 0..INITIAL_PLAYER_SOLDIERS {
                            if host.gsm_get_state() == GameState::Setup {
                                host.gsm_add_soldier_to_player(player_id);
                            }
                        }
                        host.push_event(ClientQueuedRemoteEvent::BotAdded {
                            connection_id,
                            player_id,
                            level,
                        });
                    }
                }
            }
            ClientRemoteEvent::ChangeTeamRequest { player_id } => {
                if host.is_leader(connection_id) {
                    host.gsm_request_change_team(player_id);
                }
            }
            ClientRemoteEvent::RemovePlayerRequest { player_id } => {
                if host.is_leader(connection_id) {
                    host.gsm_request_remove_player(player_id);
                }
            }
            ClientRemoteEvent::AddSoldierRequest { player_id } => {
                if host.is_leader(connection_id) && host.gsm_get_state() == GameState::Setup {
                    host.gsm_add_soldier_to_player(player_id);
                }
            }
            ClientRemoteEvent::RemoveSoldierRequest { player_id } => {
                if host.is_leader(connection_id) && host.gsm_get_state() == GameState::Setup {
                    host.gsm_remove_soldier_from_player(player_id);
                }
            }
            ClientRemoteEvent::AxisModeChangeRequest => {
                if host.is_leader(connection_id) {
                    host.gsm_request_axis_mode_change();
                }
            }
            ClientRemoteEvent::FunctionModeChangeRequest => {
                if host.is_leader(connection_id) {
                    host.gsm_request_function_mode_change();
                }
            }
            ClientRemoteEvent::TurnModeChangeRequest => {
                if host.is_leader(connection_id) {
                    host.gsm_request_turn_mode_change();
                }
            }
            ClientRemoteEvent::TimeModeChangeRequest => {
                if host.is_leader(connection_id) {
                    host.gsm_request_time_mode_change();
                }
            }
            ClientRemoteEvent::GameNameRequest { game_name } => {
                if host.is_leader(connection_id) {
                    host.gsm_set_name(truncate_game_name(&game_name));
                }
            }
            ClientRemoteEvent::GameStartRequest => {
                if host.is_leader(connection_id) && host.gsm_get_state() == GameState::Setup {
                    host.gsm_setup_and_start_game();
                }
            }
            ClientRemoteEvent::FunctionFireRequest { player_id } => {
                if let Some(owner_conn) = host.player_get_connection(player_id) {
                    if owner_conn == connection_id {
                        host.gsm_request_fire_function(player_id);
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::FunctionFireRequest,
                            connection_id,
                            player_id,
                        });
                    }
                }
            }
            ClientRemoteEvent::FunctionUpdateRequest {
                player_id,
                function,
            } => {
                if let Some(owner_conn) = host.player_get_connection(player_id) {
                    if owner_conn == connection_id {
                        host.gsm_request_update_function(player_id, &function);
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::FunctionUpdateRequest,
                            connection_id,
                            player_id,
                        });
                    }
                }
            }
            ClientRemoteEvent::FunctionsCalculated => {
                if host.gsm_get_state() == GameState::SynchronizingResults
                    && host.gsm_sync_waiting_retain_and_is_empty(connection_id)
                {
                    host.gsm_execute_results();
                }
            }
            ClientRemoteEvent::SkinGraphicsRequest {
                entity_id,
                graphics_str,
            } => {
                if let Some(owner_conn) = host.player_get_connection(entity_id) {
                    if owner_conn == connection_id {
                        host.graphics_set_skin(entity_id, graphics_str.clone());
                        for soldier_id in host.soldier_get_by_owner(entity_id) {
                            host.graphics_set_skin(soldier_id, graphics_str.clone());
                        }
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::SkinGraphicsRequest,
                            connection_id,
                            player_id: entity_id,
                        });
                    }
                }
            }
            ClientRemoteEvent::FaceGraphicsRequest {
                entity_id,
                graphics_str,
            } => {
                if let Some(owner_conn) = host.player_get_connection(entity_id) {
                    if owner_conn == connection_id {
                        host.graphics_set_face(entity_id, graphics_str.clone());
                        for soldier_id in host.soldier_get_by_owner(entity_id) {
                            host.graphics_set_face(soldier_id, graphics_str.clone());
                        }
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::FaceGraphicsRequest,
                            connection_id,
                            player_id: entity_id,
                        });
                    }
                }
            }
            ClientRemoteEvent::HatGraphicsRequest {
                entity_id,
                graphics_str,
            } => {
                if let Some(owner_conn) = host.player_get_connection(entity_id) {
                    if owner_conn == connection_id {
                        host.graphics_set_hat(entity_id, graphics_str.clone());
                        for soldier_id in host.soldier_get_by_owner(entity_id) {
                            host.graphics_set_hat(soldier_id, graphics_str.clone());
                        }
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::HatGraphicsRequest,
                            connection_id,
                            player_id: entity_id,
                        });
                    }
                }
            }
            ClientRemoteEvent::NameRequest { entity_id, name } => {
                if let Some(owner_conn) = host.player_get_connection(entity_id) {
                    if owner_conn == connection_id {
                        host.name_set(entity_id, name);
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::NameRequest,
                            connection_id,
                            player_id: entity_id,
                        });
                    }
                }
            }
            ClientRemoteEvent::RankRequest { entity_id, rank } => {
                if let Some(owner_conn) = host.player_get_connection(entity_id) {
                    if owner_conn == connection_id {
                        host.rank_set(entity_id, rank);
                    } else {
                        host.log_diagnostic(ClientRemoteLog::IncorrectPlayerId {
                            event: Event::RankRequest,
                            connection_id,
                            player_id: entity_id,
                        });
                    }
                }
            }
            ClientRemoteEvent::LockRequest { lock } => {
                if host.is_leader(connection_id) {
                    host.gsm_set_lock(lock);
                }
            }
            ClientRemoteEvent::ChatMessageRequest { entity_id, message } => {
                if entity_id != connection_id {
                    host.log_diagnostic(ClientRemoteLog::IncorrectId {
                        event: Event::ChatMessageRequest,
                        connection_id,
                        requested_id: entity_id,
                    });
                } else {
                    host.push_event(ClientQueuedRemoteEvent::ChatMessage {
                        entity_id: connection_id,
                        message,
                    });
                }
            }
            ClientRemoteEvent::Unhandled(ev) => {
                host.log_diagnostic(ClientRemoteLog::UnhandledEvent { event: ev });
            }
        }
    }
}

/// `handle_client_remote_event` 跳表中的全部 25 个显式上行事件判别值（按升序）。
///
/// 其余 49 个 `GraphwarEvent` 判别值全部落入诊断默认臂（三向二进制 + `fixtures/remote_dispatch_entries.tsv` 逐位确认）。
pub const EXPLICIT_CLIENT_TAGS: [u16; 25] = [
    1, 4, 6, 8, 9, 11, 12, 16, 17, 18, 19, 20, 21, 22, 31, 32, 34, 38, 50, 52, 54, 59, 66, 68, 70,
];

/// `NewConnectionRequest`(4) 强制校验的主版本号字面量（Linux / arm64 / Windows 三向逐位一致）。
pub const REQUIRED_MAJOR_VERSION: &str = "2.0";

/// `NewConnectionRequest`(4) 主版本不符时写入 `ConnectionRemoved.reason` 的 21 字节字面量。
pub const REASON_INCOMPATIBLE_VERSION: &str = "Incompatible version.";

/// `NewConnectionRequest`(4) 命中封禁表时写入 `ConnectionRemoved.reason` 的 21 字节字面量。
pub const REASON_KICKED: &str = "You have been kicked.";

/// `GameNameRequest`(22) 按 Unicode 标量值截断的房名上限（12 个 `char`）。
pub const GAME_NAME_MAX_CHARS: usize = 12;

/// `NewPlayerRequest`(8) 与 `NewBotRequest`(9) 在 `Setup` 态下默认添加的初始士兵数。
pub const INITIAL_PLAYER_SOLDIERS: usize = 2;

/// 原版 `GameNameRequest`(22) 的房名截断规则：按 Unicode 标量值最多保留 12 个 `char`
/// （等价 `if let Some((idx, _)) = s.char_indices().nth(12) { s.truncate(idx); }`，逐位对拍）。
pub fn truncate_game_name(name: &str) -> String {
    let mut out = name.to_string();
    if let Some((byte_idx, _)) = out.char_indices().nth(GAME_NAME_MAX_CHARS) {
        out.truncate(byte_idx);
    }
    out
}

/// `handle_server_remote_event` 跳表中的全部 41 个显式下行事件判别值（按升序）。
///
/// 其余 33 个 `GraphwarEvent` 判别值全部落入诊断默认臂（三向二进制 + `fixtures/remote_dispatch_entries.tsv` 逐位确认）。
pub const EXPLICIT_SERVER_TAGS: [u16; 41] = [
    2, 5, 6, 10, 13, 14, 15, 23, 24, 25, 26, 27, 28, 29, 30, 33, 35, 36, 37, 39, 40, 41, 42, 43,
    44, 45, 46, 47, 48, 49, 51, 53, 55, 56, 57, 58, 60, 61, 67, 69, 71,
];

/// `FunctionPoints`(37) 调用 `GraphwarShotCalculator::calculate_function` 时传入的固定步长。
pub const FUNCTION_POINTS_STEP: f64 = crate::SERVER_STEP;

/// `TickReply`(2) 的状态守卫：仅当状态既不是 `SynchronizingResults`(4) 也不是
/// `ExecutingResults`(5) 时允许写回 `GraphwarTickHandler::current_tick`。
///
/// 逐位等价于原版 `(game_state & 6) != 4`（见 `fixtures/remote_dispatch_truth.jsonl` 全部 8 态对拍）。
pub const fn tick_reply_updates_tick(state: GameState) -> bool {
    let disc = match state {
        GameState::Connecting => 0u8,
        GameState::Setup => 1,
        GameState::WaitingForFunctions => 2,
        GameState::CalculatingResults => 3,
        GameState::SynchronizingResults => 4,
        GameState::ExecutingResults => 5,
        GameState::EndingGame => 6,
        GameState::Disconnected => 7,
    };
    (disc & 6) != 4
}

/// `BotAdded`(10) 的 6 档难度参数映射：`level -> (elite_count, per_slot_individuals, limit)`。
///
/// `fixtures/remote_dispatch_truth.jsonl` 已按 12 个边界值与原版 Linux 机器码逐位对拍。
pub const fn bot_difficulty_params(level: u32) -> (u32, u32, u32) {
    (
        crate::graphwar_computer_player_manager::elite_for_level(level),
        crate::graphwar_computer_player_manager::PER_SLOT_INDIVIDUALS,
        crate::graphwar_computer_player_manager::limit_for_level(level),
    )
}

/// `FunctionPoints`(37) 的按队方向点裁剪（原版 `Vec::retain`）：
/// - `Team1`（从左向右）：保留 `start_x <= p.x && p.x <= end_x`；
/// - `Team2`（从右向左）：保留 `end_x <= p.x && p.x <= start_x`；
/// - `NaN` 坐标因比较为假而被剔除（与原版 `ucomisd` 一致）。
pub fn clip_function_points(
    points: &mut Vec<(f64, f64)>,
    team: GraphwarTeam,
    start_x: f64,
    end_x: f64,
) {
    let (lo, hi) = match team {
        GraphwarTeam::Team1 => (start_x, end_x),
        GraphwarTeam::Team2 => (end_x, start_x),
    };
    points.retain(|&(x, _)| lo <= x && x <= hi);
}

/// `handle_server_remote_event` 直接推入本地 `GraphwarEventQueue` 的三条事件。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum QueuedRemoteEvent {
    /// tag 7：由下行 `NewConnection`(5) 转换生成。
    ConnectedToServer { connection_id: u32 },
    /// tag 14：原样转发，由订阅该事件的各 manager 在 `process_events` 消费。
    EntityRemoved { entity_id: u32 },
    /// tag 71：原样转发，供 `GraphwarGameStateManager::handle_chat_message` 与界面消费。
    ChatMessage { entity_id: u32, message: String },
}

impl QueuedRemoteEvent {
    /// 对应 `GraphwarEvent` 判别值。
    pub const fn tag(&self) -> u16 {
        match self {
            QueuedRemoteEvent::ConnectedToServer { .. } => 7,
            QueuedRemoteEvent::EntityRemoved { .. } => 14,
            QueuedRemoteEvent::ChatMessage { .. } => 71,
        }
    }

    /// 对应 `Event` 枚举值。
    pub const fn event(&self) -> Event {
        match self {
            QueuedRemoteEvent::ConnectedToServer { .. } => Event::ConnectedToServer,
            QueuedRemoteEvent::EntityRemoved { .. } => Event::EntityRemoved,
            QueuedRemoteEvent::ChatMessage { .. } => Event::ChatMessage,
        }
    }

    /// 转换为队列载荷事件 [`crate::graphwar_event_queue::QueuedEvent`]。
    pub fn into_queued_event(self) -> crate::graphwar_event_queue::QueuedEvent {
        use crate::graphwar_event_queue::QueuedEvent;
        match self {
            QueuedRemoteEvent::ConnectedToServer { connection_id } => {
                QueuedEvent::ConnectedToServer { connection_id }
            }
            QueuedRemoteEvent::EntityRemoved { entity_id } => {
                QueuedEvent::EntityRemoved { entity_id }
            }
            QueuedRemoteEvent::ChatMessage { entity_id, message } => {
                QueuedEvent::ChatMessage { entity_id, message }
            }
        }
    }

    /// 转换为携带完整载荷的 [`crate::graphwar_event::GraphwarEvent`]。
    pub fn into_graphwar_event(self) -> crate::graphwar_event::GraphwarEvent {
        use crate::graphwar_event::{
            ChatMessageEvent, ConnectedToServerEvent, EntityRemovedEvent, GraphwarEvent,
        };
        match self {
            QueuedRemoteEvent::ConnectedToServer { connection_id } => {
                GraphwarEvent::ConnectedToServer(ConnectedToServerEvent {
                    connection_id: i64::from(connection_id),
                })
            }
            QueuedRemoteEvent::EntityRemoved { entity_id } => {
                GraphwarEvent::EntityRemoved(EntityRemovedEvent {
                    entity_id: i64::from(entity_id),
                })
            }
            QueuedRemoteEvent::ChatMessage { entity_id, message } => {
                GraphwarEvent::ChatMessage(ChatMessageEvent {
                    entity_id: i64::from(entity_id),
                    message,
                })
            }
        }
    }
}

/// 原版 `GraphwarRemoteEventHandler::handle_server_remote_event` 的完整类型化下行事件入参。
///
/// 41 个显式下行变体（字段名与类型与二进制载荷逐位一致）+ `Unhandled(Event)`（覆盖其余 33 个判别值）。
#[derive(Debug, Clone, PartialEq)]
pub enum ServerRemoteEvent {
    /// tag 2
    TickReply { current_tick: u32 },
    /// tag 5
    NewConnection { connection_id: u32 },
    /// tag 6
    ConnectionRemoved { connection_id: u32, reason: Option<String> },
    /// tag 10
    BotAdded { connection_id: u32, player_id: u32, level: u32 },
    /// tag 13
    PlayerInfo { player_id: u32, connection_id: u32 },
    /// tag 14
    EntityRemoved { entity_id: u32 },
    /// tag 15
    SoldierInfo { soldier_id: u32, player_id: u32 },
    /// tag 23
    TargetInfo { target_id: u32 },
    /// tag 24
    TeamInfo { entity_id: u32, team: GraphwarTeam },
    /// tag 25
    RemoveTeam { entity_id: u32 },
    /// tag 26
    PosInfo { entity_id: u32, pos_x: f64, pos_y: f64, radius: f64 },
    /// tag 27
    LifeInfo { entity_id: u32, alive: bool },
    /// tag 28
    LifeQueuedDeath { entity_id: u32, tick: u32 },
    /// tag 29
    GameNameInfo { game_name: String },
    /// tag 30
    GameStateInfo { game_state: GameState },
    /// tag 33
    FunctionFire { soldier_id: u32 },
    /// tag 35
    FunctionInfo { owner_id: u32, function: String, corrected_function: Option<String> },
    /// tag 36
    FunctionActive { owner_id: u32, active_tick: u32 },
    /// tag 37
    FunctionPoints { owner_id: u32, start_x: f64, start_y: f64, end_x: f64 },
    /// tag 39
    ClearObstacles,
    /// tag 40
    AddObstacle { pos_x: f64, pos_y: f64, radius: f64 },
    /// tag 41
    DestroyObstacle { pos_x: f64, pos_y: f64, radius: f64 },
    /// tag 42
    QueueDestroyObstacle { pos_x: f64, pos_y: f64, radius: f64, tick: u32 },
    /// tag 43
    TurnInfo { player_id: u32, soldier_id: u32 },
    /// tag 44
    EffectInfo {
        effect_id: u32,
        pos_x: f64,
        pos_y: f64,
        effect_type: EffectType,
        start_tick: u32,
    },
    /// tag 45
    AxisModeInfo { axis_mode: AxisMode },
    /// tag 46
    FunctionModeInfo { function_mode: FunctionMode },
    /// tag 47
    TurnModeInfo { turn_mode: TurnMode },
    /// tag 48
    TimeModeInfo { time_mode: TimeMode },
    /// tag 49
    EndOfTurnInfo { end_of_turn_tick: u32, time_mode: TimeMode },
    /// tag 51
    SkinGraphicsInfo { entity_id: u32, graphics_str: String },
    /// tag 53
    FaceGraphicsInfo { entity_id: u32, graphics_str: String },
    /// tag 55
    HatGraphicsInfo { entity_id: u32, graphics_str: String },
    /// tag 56
    EntityEffectInfo { entity_id: u32, effect_type: EffectType },
    /// tag 57
    TurnLimitInfo { turn_limit: Option<u32> },
    /// tag 58
    TurnCountInfo { turn_count: u32 },
    /// tag 60
    NameInfo { entity_id: u32, name: String },
    /// tag 61
    ColorInfo { entity_id: u32, color: GraphwarColor },
    /// tag 67
    RankInfo { entity_id: u32, rank: Option<u32> },
    /// tag 69
    LockInfo { lock: bool },
    /// tag 71
    ChatMessage { entity_id: u32, message: String },
    /// 其余 33 个非下行 `GraphwarEvent` 判别值（进入诊断默认臂）。
    Unhandled(Event),
}

impl ServerRemoteEvent {
    /// 对应的 `Event` 枚举值。
    pub const fn event(&self) -> Event {
        match self {
            ServerRemoteEvent::TickReply { .. } => Event::TickReply,
            ServerRemoteEvent::NewConnection { .. } => Event::NewConnection,
            ServerRemoteEvent::ConnectionRemoved { .. } => Event::ConnectionRemoved,
            ServerRemoteEvent::BotAdded { .. } => Event::BotAdded,
            ServerRemoteEvent::PlayerInfo { .. } => Event::PlayerInfo,
            ServerRemoteEvent::EntityRemoved { .. } => Event::EntityRemoved,
            ServerRemoteEvent::SoldierInfo { .. } => Event::SoldierInfo,
            ServerRemoteEvent::TargetInfo { .. } => Event::TargetInfo,
            ServerRemoteEvent::TeamInfo { .. } => Event::TeamInfo,
            ServerRemoteEvent::RemoveTeam { .. } => Event::RemoveTeam,
            ServerRemoteEvent::PosInfo { .. } => Event::PosInfo,
            ServerRemoteEvent::LifeInfo { .. } => Event::LifeInfo,
            ServerRemoteEvent::LifeQueuedDeath { .. } => Event::LifeQueuedDeath,
            ServerRemoteEvent::GameNameInfo { .. } => Event::GameNameInfo,
            ServerRemoteEvent::GameStateInfo { .. } => Event::GameStateInfo,
            ServerRemoteEvent::FunctionFire { .. } => Event::FunctionFire,
            ServerRemoteEvent::FunctionInfo { .. } => Event::FunctionInfo,
            ServerRemoteEvent::FunctionActive { .. } => Event::FunctionActive,
            ServerRemoteEvent::FunctionPoints { .. } => Event::FunctionPoints,
            ServerRemoteEvent::ClearObstacles => Event::ClearObstacles,
            ServerRemoteEvent::AddObstacle { .. } => Event::AddObstacle,
            ServerRemoteEvent::DestroyObstacle { .. } => Event::DestroyObstacle,
            ServerRemoteEvent::QueueDestroyObstacle { .. } => Event::QueueDestroyObstacle,
            ServerRemoteEvent::TurnInfo { .. } => Event::TurnInfo,
            ServerRemoteEvent::EffectInfo { .. } => Event::EffectInfo,
            ServerRemoteEvent::AxisModeInfo { .. } => Event::AxisModeInfo,
            ServerRemoteEvent::FunctionModeInfo { .. } => Event::FunctionModeInfo,
            ServerRemoteEvent::TurnModeInfo { .. } => Event::TurnModeInfo,
            ServerRemoteEvent::TimeModeInfo { .. } => Event::TimeModeInfo,
            ServerRemoteEvent::EndOfTurnInfo { .. } => Event::EndOfTurnInfo,
            ServerRemoteEvent::SkinGraphicsInfo { .. } => Event::SkinGraphicsInfo,
            ServerRemoteEvent::FaceGraphicsInfo { .. } => Event::FaceGraphicsInfo,
            ServerRemoteEvent::HatGraphicsInfo { .. } => Event::HatGraphicsInfo,
            ServerRemoteEvent::EntityEffectInfo { .. } => Event::EntityEffectInfo,
            ServerRemoteEvent::TurnLimitInfo { .. } => Event::TurnLimitInfo,
            ServerRemoteEvent::TurnCountInfo { .. } => Event::TurnCountInfo,
            ServerRemoteEvent::NameInfo { .. } => Event::NameInfo,
            ServerRemoteEvent::ColorInfo { .. } => Event::ColorInfo,
            ServerRemoteEvent::RankInfo { .. } => Event::RankInfo,
            ServerRemoteEvent::LockInfo { .. } => Event::LockInfo,
            ServerRemoteEvent::ChatMessage { .. } => Event::ChatMessage,
            ServerRemoteEvent::Unhandled(ev) => *ev,
        }
    }

    /// 对应的 `GraphwarEvent` 线上判别值（`0..=73`）。
    pub const fn tag(&self) -> u16 {
        self.event().wire_tag()
    }

    /// 将完整线格式 [`crate::graphwar_event::GraphwarEvent`] 解包为类型化的下行 [`ServerRemoteEvent`]。
    ///
    /// 41 个显式下行判别值转换为对应变体；其余 33 个判别值转换为 `ServerRemoteEvent::Unhandled`。
    pub fn from_graphwar_event(
        event: crate::graphwar_event::GraphwarEvent,
    ) -> Result<Self, &'static str> {
        use crate::graphwar_event::GraphwarEvent;

        fn to_u32(v: i64) -> Result<u32, &'static str> {
            u32::try_from(v).map_err(|_| "integer field out of u32 range")
        }

        match event {
            GraphwarEvent::TickReply(e) => Ok(ServerRemoteEvent::TickReply {
                current_tick: to_u32(e.current_tick)?,
            }),
            GraphwarEvent::NewConnection(e) => Ok(ServerRemoteEvent::NewConnection {
                connection_id: to_u32(e.connection_id)?,
            }),
            GraphwarEvent::ConnectionRemoved(e) => Ok(ServerRemoteEvent::ConnectionRemoved {
                connection_id: to_u32(e.connection_id)?,
                reason: e.reason,
            }),
            GraphwarEvent::BotAdded(e) => Ok(ServerRemoteEvent::BotAdded {
                connection_id: to_u32(e.connection_id)?,
                player_id: to_u32(e.player_id)?,
                level: to_u32(e.level)?,
            }),
            GraphwarEvent::PlayerInfo(e) => Ok(ServerRemoteEvent::PlayerInfo {
                player_id: to_u32(e.player_id)?,
                connection_id: to_u32(e.connection_id)?,
            }),
            GraphwarEvent::EntityRemoved(e) => Ok(ServerRemoteEvent::EntityRemoved {
                entity_id: to_u32(e.entity_id)?,
            }),
            GraphwarEvent::SoldierInfo(e) => Ok(ServerRemoteEvent::SoldierInfo {
                soldier_id: to_u32(e.soldier_id)?,
                player_id: to_u32(e.player_id)?,
            }),
            GraphwarEvent::TargetInfo(e) => Ok(ServerRemoteEvent::TargetInfo {
                target_id: to_u32(e.target_id)?,
            }),
            GraphwarEvent::TeamInfo(e) => Ok(ServerRemoteEvent::TeamInfo {
                entity_id: to_u32(e.entity_id)?,
                team: parse_team(&e.team).ok_or("unknown TeamInfo.team variant")?,
            }),
            GraphwarEvent::RemoveTeam(e) => Ok(ServerRemoteEvent::RemoveTeam {
                entity_id: to_u32(e.entity_id)?,
            }),
            GraphwarEvent::PosInfo(e) => Ok(ServerRemoteEvent::PosInfo {
                entity_id: to_u32(e.entity_id)?,
                pos_x: e.pos_x,
                pos_y: e.pos_y,
                radius: e.radius,
            }),
            GraphwarEvent::LifeInfo(e) => Ok(ServerRemoteEvent::LifeInfo {
                entity_id: to_u32(e.entity_id)?,
                alive: e.alive,
            }),
            GraphwarEvent::LifeQueuedDeath(e) => Ok(ServerRemoteEvent::LifeQueuedDeath {
                entity_id: to_u32(e.entity_id)?,
                tick: to_u32(e.tick)?,
            }),
            GraphwarEvent::GameNameInfo(e) => Ok(ServerRemoteEvent::GameNameInfo {
                game_name: e.game_name,
            }),
            GraphwarEvent::GameStateInfo(e) => Ok(ServerRemoteEvent::GameStateInfo {
                game_state: parse_game_state(&e.game_state)
                    .ok_or("unknown GameStateInfo.game_state variant")?,
            }),
            GraphwarEvent::FunctionFire(e) => Ok(ServerRemoteEvent::FunctionFire {
                soldier_id: to_u32(e.soldier_id)?,
            }),
            GraphwarEvent::FunctionInfo(e) => Ok(ServerRemoteEvent::FunctionInfo {
                owner_id: to_u32(e.owner_id)?,
                function: e.function,
                corrected_function: e.corrected_function,
            }),
            GraphwarEvent::FunctionActive(e) => Ok(ServerRemoteEvent::FunctionActive {
                owner_id: to_u32(e.owner_id)?,
                active_tick: to_u32(e.active_tick)?,
            }),
            GraphwarEvent::FunctionPoints(e) => Ok(ServerRemoteEvent::FunctionPoints {
                owner_id: to_u32(e.owner_id)?,
                start_x: e.start_x,
                start_y: e.start_y,
                end_x: e.end_x,
            }),
            GraphwarEvent::ClearObstacles(_) => Ok(ServerRemoteEvent::ClearObstacles),
            GraphwarEvent::AddObstacle(e) => Ok(ServerRemoteEvent::AddObstacle {
                pos_x: e.pos_x,
                pos_y: e.pos_y,
                radius: e.radius,
            }),
            GraphwarEvent::DestroyObstacle(e) => Ok(ServerRemoteEvent::DestroyObstacle {
                pos_x: e.pos_x,
                pos_y: e.pos_y,
                radius: e.radius,
            }),
            GraphwarEvent::QueueDestroyObstacle(e) => Ok(ServerRemoteEvent::QueueDestroyObstacle {
                pos_x: e.pos_x,
                pos_y: e.pos_y,
                radius: e.radius,
                tick: to_u32(e.tick)?,
            }),
            GraphwarEvent::TurnInfo(e) => Ok(ServerRemoteEvent::TurnInfo {
                player_id: to_u32(e.player_id)?,
                soldier_id: to_u32(e.soldier_id)?,
            }),
            GraphwarEvent::EffectInfo(e) => Ok(ServerRemoteEvent::EffectInfo {
                effect_id: to_u32(e.effect_id)?,
                pos_x: e.pos_x,
                pos_y: e.pos_y,
                effect_type: parse_effect_type(&e.effect_type)
                    .ok_or("unknown EffectInfo.effect_type variant")?,
                start_tick: to_u32(e.start_tick)?,
            }),
            GraphwarEvent::AxisModeInfo(e) => Ok(ServerRemoteEvent::AxisModeInfo {
                axis_mode: parse_axis_mode(&e.axis_mode)
                    .ok_or("unknown AxisModeInfo.axis_mode variant")?,
            }),
            GraphwarEvent::FunctionModeInfo(e) => Ok(ServerRemoteEvent::FunctionModeInfo {
                function_mode: parse_function_mode(&e.function_mode)
                    .ok_or("unknown FunctionModeInfo.function_mode variant")?,
            }),
            GraphwarEvent::TurnModeInfo(e) => Ok(ServerRemoteEvent::TurnModeInfo {
                turn_mode: parse_turn_mode(&e.turn_mode)
                    .ok_or("unknown TurnModeInfo.turn_mode variant")?,
            }),
            GraphwarEvent::TimeModeInfo(e) => Ok(ServerRemoteEvent::TimeModeInfo {
                time_mode: parse_time_mode(&e.time_mode)
                    .ok_or("unknown TimeModeInfo.time_mode variant")?,
            }),
            GraphwarEvent::EndOfTurnInfo(e) => Ok(ServerRemoteEvent::EndOfTurnInfo {
                end_of_turn_tick: to_u32(e.end_of_turn_tick)?,
                time_mode: parse_time_mode(&e.time_mode)
                    .ok_or("unknown EndOfTurnInfo.time_mode variant")?,
            }),
            GraphwarEvent::SkinGraphicsInfo(e) => Ok(ServerRemoteEvent::SkinGraphicsInfo {
                entity_id: to_u32(e.entity_id)?,
                graphics_str: e.graphics_str,
            }),
            GraphwarEvent::FaceGraphicsInfo(e) => Ok(ServerRemoteEvent::FaceGraphicsInfo {
                entity_id: to_u32(e.entity_id)?,
                graphics_str: e.graphics_str,
            }),
            GraphwarEvent::HatGraphicsInfo(e) => Ok(ServerRemoteEvent::HatGraphicsInfo {
                entity_id: to_u32(e.entity_id)?,
                graphics_str: e.graphics_str,
            }),
            GraphwarEvent::EntityEffectInfo(e) => Ok(ServerRemoteEvent::EntityEffectInfo {
                entity_id: to_u32(e.entity_id)?,
                effect_type: parse_effect_type(&e.effect_type)
                    .ok_or("unknown EntityEffectInfo.effect_type variant")?,
            }),
            GraphwarEvent::TurnLimitInfo(e) => Ok(ServerRemoteEvent::TurnLimitInfo {
                turn_limit: match e.turn_limit {
                    Some(v) => Some(to_u32(v)?),
                    None => None,
                },
            }),
            GraphwarEvent::TurnCountInfo(e) => Ok(ServerRemoteEvent::TurnCountInfo {
                turn_count: to_u32(e.turn_count)?,
            }),
            GraphwarEvent::NameInfo(e) => Ok(ServerRemoteEvent::NameInfo {
                entity_id: to_u32(e.entity_id)?,
                name: e.name,
            }),
            GraphwarEvent::ColorInfo(e) => Ok(ServerRemoteEvent::ColorInfo {
                entity_id: to_u32(e.entity_id)?,
                color: GraphwarColor::new(e.color.r, e.color.g, e.color.b),
            }),
            GraphwarEvent::RankInfo(e) => Ok(ServerRemoteEvent::RankInfo {
                entity_id: to_u32(e.entity_id)?,
                rank: match e.rank {
                    Some(v) => Some(to_u32(v)?),
                    None => None,
                },
            }),
            GraphwarEvent::LockInfo(e) => Ok(ServerRemoteEvent::LockInfo { lock: e.lock }),
            GraphwarEvent::ChatMessage(e) => Ok(ServerRemoteEvent::ChatMessage {
                entity_id: to_u32(e.entity_id)?,
                message: e.message,
            }),
            other => Ok(ServerRemoteEvent::Unhandled(graphwar_event_to_event(&other))),
        }
    }
}

/// 将完整 74 变体 [`crate::graphwar_event::GraphwarEvent`] 映射为判别值 [`Event`]。
pub const fn graphwar_event_to_event(event: &crate::graphwar_event::GraphwarEvent) -> Event {
    use crate::graphwar_event::GraphwarEvent;
    match event {
        GraphwarEvent::Tick(_) => Event::TickEvent,
        GraphwarEvent::TickRequest(_) => Event::TickRequest,
        GraphwarEvent::TickReply(_) => Event::TickReply,
        GraphwarEvent::Subscribe(_) => Event::Subscribe,
        GraphwarEvent::NewConnectionRequest(_) => Event::NewConnectionRequest,
        GraphwarEvent::NewConnection(_) => Event::NewConnection,
        GraphwarEvent::ConnectionRemoved(_) => Event::ConnectionRemoved,
        GraphwarEvent::ConnectedToServer(_) => Event::ConnectedToServer,
        GraphwarEvent::NewPlayerRequest(_) => Event::NewPlayerRequest,
        GraphwarEvent::NewBotRequest(_) => Event::NewBotRequest,
        GraphwarEvent::BotAdded(_) => Event::BotAdded,
        GraphwarEvent::ChangeTeamRequest(_) => Event::ChangeTeamRequest,
        GraphwarEvent::RemovePlayerRequest(_) => Event::RemovePlayerRequest,
        GraphwarEvent::PlayerInfo(_) => Event::PlayerInfo,
        GraphwarEvent::EntityRemoved(_) => Event::EntityRemoved,
        GraphwarEvent::SoldierInfo(_) => Event::SoldierInfo,
        GraphwarEvent::AddSoldierRequest(_) => Event::AddSoldierRequest,
        GraphwarEvent::RemoveSoldierRequest(_) => Event::RemoveSoldierRequest,
        GraphwarEvent::AxisModeChangeRequest(_) => Event::AxisModeChangeRequest,
        GraphwarEvent::FunctionModeChangeRequest(_) => Event::FunctionModeChangeRequest,
        GraphwarEvent::TurnModeChangeRequest(_) => Event::TurnModeChangeRequest,
        GraphwarEvent::TimeModeChangeRequest(_) => Event::TimeModeChangeRequest,
        GraphwarEvent::GameNameRequest(_) => Event::GameNameRequest,
        GraphwarEvent::TargetInfo(_) => Event::TargetInfo,
        GraphwarEvent::TeamInfo(_) => Event::TeamInfo,
        GraphwarEvent::RemoveTeam(_) => Event::RemoveTeam,
        GraphwarEvent::PosInfo(_) => Event::PosInfo,
        GraphwarEvent::LifeInfo(_) => Event::LifeInfo,
        GraphwarEvent::LifeQueuedDeath(_) => Event::LifeQueuedDeath,
        GraphwarEvent::GameNameInfo(_) => Event::GameNameInfo,
        GraphwarEvent::GameStateInfo(_) => Event::GameStateInfo,
        GraphwarEvent::GameStartRequest(_) => Event::GameStartRequest,
        GraphwarEvent::FunctionFireRequest(_) => Event::FunctionFireRequest,
        GraphwarEvent::FunctionFire(_) => Event::FunctionFire,
        GraphwarEvent::FunctionUpdateRequest(_) => Event::FunctionUpdateRequest,
        GraphwarEvent::FunctionInfo(_) => Event::FunctionInfo,
        GraphwarEvent::FunctionActive(_) => Event::FunctionActive,
        GraphwarEvent::FunctionPoints(_) => Event::FunctionPoints,
        GraphwarEvent::FunctionsCalculated(_) => Event::FunctionsCalculated,
        GraphwarEvent::ClearObstacles(_) => Event::ClearObstacles,
        GraphwarEvent::AddObstacle(_) => Event::AddObstacle,
        GraphwarEvent::DestroyObstacle(_) => Event::DestroyObstacle,
        GraphwarEvent::QueueDestroyObstacle(_) => Event::QueueDestroyObstacle,
        GraphwarEvent::TurnInfo(_) => Event::TurnInfo,
        GraphwarEvent::EffectInfo(_) => Event::EffectInfo,
        GraphwarEvent::AxisModeInfo(_) => Event::AxisModeInfo,
        GraphwarEvent::FunctionModeInfo(_) => Event::FunctionModeInfo,
        GraphwarEvent::TurnModeInfo(_) => Event::TurnModeInfo,
        GraphwarEvent::TimeModeInfo(_) => Event::TimeModeInfo,
        GraphwarEvent::EndOfTurnInfo(_) => Event::EndOfTurnInfo,
        GraphwarEvent::SkinGraphicsRequest(_) => Event::SkinGraphicsRequest,
        GraphwarEvent::SkinGraphicsInfo(_) => Event::SkinGraphicsInfo,
        GraphwarEvent::FaceGraphicsRequest(_) => Event::FaceGraphicsRequest,
        GraphwarEvent::FaceGraphicsInfo(_) => Event::FaceGraphicsInfo,
        GraphwarEvent::HatGraphicsRequest(_) => Event::HatGraphicsRequest,
        GraphwarEvent::HatGraphicsInfo(_) => Event::HatGraphicsInfo,
        GraphwarEvent::EntityEffectInfo(_) => Event::EntityEffectInfo,
        GraphwarEvent::TurnLimitInfo(_) => Event::TurnLimitInfo,
        GraphwarEvent::TurnCountInfo(_) => Event::TurnCountInfo,
        GraphwarEvent::NameRequest(_) => Event::NameRequest,
        GraphwarEvent::NameInfo(_) => Event::NameInfo,
        GraphwarEvent::ColorInfo(_) => Event::ColorInfo,
        GraphwarEvent::GameInfo(_) => Event::GameInfo,
        GraphwarEvent::GameHeartbeat(_) => Event::GameHeartbeat,
        GraphwarEvent::GameRemoved(_) => Event::GameRemoved,
        GraphwarEvent::VersionInfo(_) => Event::VersionInfo,
        GraphwarEvent::RankRequest(_) => Event::RankRequest,
        GraphwarEvent::RankInfo(_) => Event::RankInfo,
        GraphwarEvent::LockRequest(_) => Event::LockRequest,
        GraphwarEvent::LockInfo(_) => Event::LockInfo,
        GraphwarEvent::ChatMessageRequest(_) => Event::ChatMessageRequest,
        GraphwarEvent::ChatMessage(_) => Event::ChatMessage,
        GraphwarEvent::BanConnectionRequest(_) => Event::BanConnectionRequest,
        GraphwarEvent::ClearBansRequest(_) => Event::ClearBansRequest,
    }
}

/// 将队列中的 [`crate::graphwar_event_queue::QueuedEvent`] 转换为完整线格式 [`crate::graphwar_event::GraphwarEvent`]。
///
/// 仅当输入为 [`crate::graphwar_event_queue::QueuedEvent::TagOnly`] 时返回 `None`。
pub fn queued_event_to_graphwar_event(
    event: &crate::graphwar_event_queue::QueuedEvent,
) -> Option<crate::graphwar_event::GraphwarEvent> {
    use crate::graphwar_event::*;
    use crate::graphwar_event_queue::QueuedEvent;

    Some(match event {
        QueuedEvent::TagOnly(_) => return None,
        QueuedEvent::TickEvent { current_tick } => {
            GraphwarEvent::Tick(TickEvent { current_tick: i64::from(*current_tick) })
        }
        QueuedEvent::TickRequest => GraphwarEvent::TickRequest(TickRequestEvent {}),
        QueuedEvent::NewConnection { connection_id } => {
            GraphwarEvent::NewConnection(NewConnectionEvent {
                connection_id: i64::from(*connection_id),
            })
        }
        QueuedEvent::ConnectionRemoved { connection_id, reason } => {
            GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                connection_id: i64::from(*connection_id),
                reason: reason.clone(),
            })
        }
        QueuedEvent::ConnectedToServer { connection_id } => {
            GraphwarEvent::ConnectedToServer(ConnectedToServerEvent {
                connection_id: i64::from(*connection_id),
            })
        }
        QueuedEvent::BotAdded { connection_id, player_id, level } => {
            GraphwarEvent::BotAdded(BotAddedEvent {
                connection_id: i64::from(*connection_id),
                player_id: i64::from(*player_id),
                level: i64::from(*level),
            })
        }
        QueuedEvent::PlayerInfo { player_id, connection_id } => {
            GraphwarEvent::PlayerInfo(PlayerInfoEvent {
                player_id: i64::from(*player_id),
                connection_id: i64::from(*connection_id),
            })
        }
        QueuedEvent::EntityRemoved { entity_id } => {
            GraphwarEvent::EntityRemoved(EntityRemovedEvent { entity_id: i64::from(*entity_id) })
        }
        QueuedEvent::SoldierInfo { soldier_id, player_id } => {
            GraphwarEvent::SoldierInfo(SoldierInfoEvent {
                soldier_id: i64::from(*soldier_id),
                player_id: i64::from(*player_id),
            })
        }
        QueuedEvent::TargetInfo { target_id } => {
            GraphwarEvent::TargetInfo(TargetInfoEvent { target_id: i64::from(*target_id) })
        }
        QueuedEvent::TeamInfo { entity_id, team } => GraphwarEvent::TeamInfo(TeamInfoEvent {
            entity_id: i64::from(*entity_id),
            team: team.clone(),
        }),
        QueuedEvent::RemoveTeam { entity_id } => {
            GraphwarEvent::RemoveTeam(RemoveTeamEvent { entity_id: i64::from(*entity_id) })
        }
        QueuedEvent::PosInfo { entity_id, pos_x, pos_y, radius } => {
            GraphwarEvent::PosInfo(PosInfoEvent {
                entity_id: i64::from(*entity_id),
                pos_x: *pos_x,
                pos_y: *pos_y,
                radius: *radius,
            })
        }
        QueuedEvent::LifeInfo { entity_id, alive } => GraphwarEvent::LifeInfo(LifeInfoEvent {
            entity_id: i64::from(*entity_id),
            alive: *alive,
        }),
        QueuedEvent::LifeQueuedDeath { entity_id, tick } => {
            GraphwarEvent::LifeQueuedDeath(LifeQueuedDeathEvent {
                entity_id: i64::from(*entity_id),
                tick: i64::from(*tick),
            })
        }
        QueuedEvent::GameNameInfo { game_name } => {
            GraphwarEvent::GameNameInfo(GameNameInfoEvent { game_name: game_name.clone() })
        }
        QueuedEvent::GameStateInfo { game_state } => {
            GraphwarEvent::GameStateInfo(GameStateInfoEvent { game_state: game_state.clone() })
        }
        QueuedEvent::FunctionFire { soldier_id } => {
            GraphwarEvent::FunctionFire(FunctionFireEvent { soldier_id: i64::from(*soldier_id) })
        }
        QueuedEvent::FunctionInfo { owner_id, function, corrected_function } => {
            GraphwarEvent::FunctionInfo(FunctionInfoEvent {
                owner_id: i64::from(*owner_id),
                function: function.clone(),
                corrected_function: corrected_function.clone(),
            })
        }
        QueuedEvent::FunctionActive { owner_id, active_tick } => {
            GraphwarEvent::FunctionActive(FunctionActiveEvent {
                owner_id: i64::from(*owner_id),
                active_tick: i64::from(*active_tick),
            })
        }
        QueuedEvent::FunctionPoints { owner_id, start_x, start_y, end_x } => {
            GraphwarEvent::FunctionPoints(FunctionPointsEvent {
                owner_id: i64::from(*owner_id),
                start_x: *start_x,
                start_y: *start_y,
                end_x: *end_x,
            })
        }
        QueuedEvent::FunctionsCalculated => {
            GraphwarEvent::FunctionsCalculated(FunctionsCalculatedEvent {})
        }
        QueuedEvent::ClearObstacles => GraphwarEvent::ClearObstacles(ClearObstaclesEvent {}),
        QueuedEvent::AddObstacle { pos_x, pos_y, radius } => {
            GraphwarEvent::AddObstacle(AddObstacleEvent {
                pos_x: *pos_x,
                pos_y: *pos_y,
                radius: *radius,
            })
        }
        QueuedEvent::DestroyObstacle { pos_x, pos_y, radius } => {
            GraphwarEvent::DestroyObstacle(DestroyObstacleEvent {
                pos_x: *pos_x,
                pos_y: *pos_y,
                radius: *radius,
            })
        }
        QueuedEvent::QueueDestroyObstacle { pos_x, pos_y, radius, tick } => {
            GraphwarEvent::QueueDestroyObstacle(QueueDestroyObstacleEvent {
                pos_x: *pos_x,
                pos_y: *pos_y,
                radius: *radius,
                tick: i64::from(*tick),
            })
        }
        QueuedEvent::TurnInfo { player_id, soldier_id } => GraphwarEvent::TurnInfo(TurnInfoEvent {
            player_id: i64::from(*player_id),
            soldier_id: i64::from(*soldier_id),
        }),
        QueuedEvent::EffectInfo { effect_id, pos_x, pos_y, effect_type, start_tick } => {
            GraphwarEvent::EffectInfo(EffectInfoEvent {
                effect_id: i64::from(*effect_id),
                pos_x: *pos_x,
                pos_y: *pos_y,
                effect_type: effect_type.clone(),
                start_tick: i64::from(*start_tick),
            })
        }
        QueuedEvent::AxisModeInfo { axis_mode } => {
            GraphwarEvent::AxisModeInfo(AxisModeInfoEvent { axis_mode: axis_mode.clone() })
        }
        QueuedEvent::FunctionModeInfo { function_mode } => {
            GraphwarEvent::FunctionModeInfo(FunctionModeInfoEvent {
                function_mode: function_mode.clone(),
            })
        }
        QueuedEvent::TurnModeInfo { turn_mode } => {
            GraphwarEvent::TurnModeInfo(TurnModeInfoEvent { turn_mode: turn_mode.clone() })
        }
        QueuedEvent::TimeModeInfo { time_mode } => {
            GraphwarEvent::TimeModeInfo(TimeModeInfoEvent { time_mode: time_mode.clone() })
        }
        QueuedEvent::EndOfTurnInfo { end_of_turn_tick, time_mode } => {
            GraphwarEvent::EndOfTurnInfo(EndOfTurnInfoEvent {
                end_of_turn_tick: i64::from(*end_of_turn_tick),
                time_mode: time_mode.clone(),
            })
        }
        QueuedEvent::SkinGraphicsRequest { entity_id, graphics_str } => {
            GraphwarEvent::SkinGraphicsRequest(SkinGraphicsRequestEvent {
                entity_id: i64::from(*entity_id),
                graphics_str: graphics_str.clone(),
            })
        }
        QueuedEvent::SkinGraphicsInfo { entity_id, graphics_str } => {
            GraphwarEvent::SkinGraphicsInfo(SkinGraphicsInfoEvent {
                entity_id: i64::from(*entity_id),
                graphics_str: graphics_str.clone(),
            })
        }
        QueuedEvent::FaceGraphicsRequest { entity_id, graphics_str } => {
            GraphwarEvent::FaceGraphicsRequest(FaceGraphicsRequestEvent {
                entity_id: i64::from(*entity_id),
                graphics_str: graphics_str.clone(),
            })
        }
        QueuedEvent::FaceGraphicsInfo { entity_id, graphics_str } => {
            GraphwarEvent::FaceGraphicsInfo(FaceGraphicsInfoEvent {
                entity_id: i64::from(*entity_id),
                graphics_str: graphics_str.clone(),
            })
        }
        QueuedEvent::HatGraphicsRequest { entity_id, graphics_str } => {
            GraphwarEvent::HatGraphicsRequest(HatGraphicsRequestEvent {
                entity_id: i64::from(*entity_id),
                graphics_str: graphics_str.clone(),
            })
        }
        QueuedEvent::HatGraphicsInfo { entity_id, graphics_str } => {
            GraphwarEvent::HatGraphicsInfo(HatGraphicsInfoEvent {
                entity_id: i64::from(*entity_id),
                graphics_str: graphics_str.clone(),
            })
        }
        QueuedEvent::EntityEffectInfo { entity_id, effect_type } => {
            GraphwarEvent::EntityEffectInfo(EntityEffectInfoEvent {
                entity_id: i64::from(*entity_id),
                effect_type: effect_type.clone(),
            })
        }
        QueuedEvent::TurnLimitInfo { turn_limit } => {
            GraphwarEvent::TurnLimitInfo(TurnLimitInfoEvent {
                turn_limit: turn_limit.map(i64::from),
            })
        }
        QueuedEvent::TurnCountInfo { turn_count } => {
            GraphwarEvent::TurnCountInfo(TurnCountInfoEvent {
                turn_count: i64::from(*turn_count),
            })
        }
        QueuedEvent::NameRequest { entity_id, name } => {
            GraphwarEvent::NameRequest(NameRequestEvent {
                entity_id: i64::from(*entity_id),
                name: name.clone(),
            })
        }
        QueuedEvent::NameInfo { entity_id, name } => GraphwarEvent::NameInfo(NameInfoEvent {
            entity_id: i64::from(*entity_id),
            name: name.clone(),
        }),
        QueuedEvent::ColorInfo { entity_id, r, g, b } => GraphwarEvent::ColorInfo(ColorInfoEvent {
            entity_id: i64::from(*entity_id),
            color: crate::graphwar_event::GraphwarColor { r: *r, g: *g, b: *b },
        }),
        QueuedEvent::RankRequest { entity_id, rank } => {
            GraphwarEvent::RankRequest(RankRequestEvent {
                entity_id: i64::from(*entity_id),
                rank: rank.map(i64::from),
            })
        }
        QueuedEvent::RankInfo { entity_id, rank } => GraphwarEvent::RankInfo(RankInfoEvent {
            entity_id: i64::from(*entity_id),
            rank: rank.map(i64::from),
        }),
        QueuedEvent::LockInfo { lock } => GraphwarEvent::LockInfo(LockInfoEvent { lock: *lock }),
        QueuedEvent::ChatMessage { entity_id, message } => {
            GraphwarEvent::ChatMessage(ChatMessageEvent {
                entity_id: i64::from(*entity_id),
                message: message.clone(),
            })
        }
    })
}

/// `GraphwarRemoteEventHandler::handle_server_remote_event` 所需的模块容器与事件队列接缝。
///
/// 每个方法严格对应原版 `handle_server_remote_event` 中通过 `get_module_wk::<M>()` 或
/// `GraphwarEventQueue` 参数调用的一个操作（不引入原版不存在的旁路）。
pub trait ServerRemoteHost {
    fn push_event(&mut self, event: QueuedRemoteEvent);
    fn log_connection_removed(&mut self, reason: Option<&str>);
    fn log_unhandled_event(&mut self, event: Event);

    fn tick_handler_get_current_tick(&mut self) -> u32;
    fn tick_handler_set_current_tick(&mut self, tick: u32);

    fn gsm_get_state(&mut self) -> GameState;
    fn gsm_set_state(&mut self, state: GameState);
    fn gsm_set_disconnection_reason(&mut self, reason: Option<String>);
    fn gsm_set_name(&mut self, name: String);
    fn gsm_report_fired_function(&mut self, soldier_id: u32);
    fn gsm_set_turn_limit(&mut self, turn_limit: Option<u32>);
    fn gsm_set_turn_count(&mut self, turn_count: u32);
    fn gsm_set_lock(&mut self, lock: bool);

    fn computer_player_add(
        &mut self,
        player_id: u32,
        level: u32,
        elite_count: u32,
        per_slot_individuals: u32,
        limit: u32,
    );
    fn player_add(&mut self, player_id: u32, connection_id: u32);
    fn soldier_add(&mut self, soldier_id: u32, player_id: u32);
    fn target_add(&mut self, target_id: u32);

    fn team_add(&mut self, entity_id: u32, team: GraphwarTeam);
    fn team_remove(&mut self, entity_id: u32);
    fn team_get(&mut self, entity_id: u32) -> Option<GraphwarTeam>;

    fn plane_pos_set(&mut self, entity_id: u32, pos: [f64; 3]);

    fn life_has_pending_death(&mut self, entity_id: u32) -> bool;
    fn life_set_alive(&mut self, entity_id: u32, alive: bool, death_tick: Option<u32>);
    fn life_set_queued_death(&mut self, entity_id: u32, tick: u32);

    fn function_set(&mut self, owner_id: u32, function: &str, corrected_function: Option<&str>);
    fn function_get(&mut self, owner_id: u32) -> Option<Vec<crate::Token>>;
    fn function_set_active_tick(&mut self, owner_id: u32, active_tick: Option<u32>);
    fn function_set_points(&mut self, owner_id: u32, points: Vec<(f64, f64)>);

    /// 默认直接调用已逐位复原的 `GraphwarShotCalculator::calculate_function`。
    fn calculate_function(
        &mut self,
        tokens: &[crate::Token],
        team: GraphwarTeam,
        mode: FunctionMode,
        start_x: f64,
        start_y: f64,
        step: f64,
    ) -> Vec<(f64, f64)> {
        let calc_mode = match mode {
            FunctionMode::NormalFunction => crate::graphwar_path_calculator::Mode::Normal,
            FunctionMode::DiffEqFunction => crate::graphwar_path_calculator::Mode::Ode,
        };
        crate::graphwar_shot_calculator::GraphwarShotCalculator::calculate_function(
            tokens,
            team == GraphwarTeam::Team2,
            calc_mode,
            start_x,
            start_y,
            step,
        )
    }

    fn obstacle_clear(&mut self);
    fn obstacle_add(&mut self, pos_x: f64, pos_y: f64, radius: f64);
    fn obstacle_has_queued_destruction(&mut self, pos_x: f64, pos_y: f64, radius: f64) -> bool;
    fn obstacle_destroy(&mut self, pos_x: f64, pos_y: f64, radius: f64);
    fn obstacle_queue_destroy(&mut self, pos_x: f64, pos_y: f64, radius: f64, tick: u32);

    fn turn_set(&mut self, player_id: u32, soldier_id: u32);
    fn turn_set_mode(&mut self, mode: TurnMode);
    fn turn_set_end_of_turn_tick(&mut self, end_of_turn_tick: Option<u32>);

    fn effect_add(
        &mut self,
        effect_id: u32,
        pos: (f64, f64),
        effect_type: EffectType,
        start_tick: u32,
    );

    fn mode_set_axis(&mut self, mode: AxisMode);
    fn mode_set_function(&mut self, mode: FunctionMode);
    fn mode_get_function(&mut self) -> FunctionMode;
    fn mode_set_time(&mut self, mode: TimeMode);

    fn graphics_set_skin(&mut self, entity_id: u32, graphics_str: String);
    fn graphics_set_face(&mut self, entity_id: u32, graphics_str: String);
    fn graphics_set_hat(&mut self, entity_id: u32, graphics_str: String);

    fn entity_effect_set(&mut self, entity_id: u32, effect_type: EffectType);
    fn name_set(&mut self, entity_id: u32, name: String);
    fn color_set(&mut self, entity_id: u32, color: GraphwarColor);
    fn rank_set(&mut self, entity_id: u32, rank: Option<u32>);
}

// ---------------------------------------------------------------------------
// 4.8 真实模块容器与事件队列宿主：`ModuleContainerRemoteHost`
// ---------------------------------------------------------------------------

/// 将全部 19 个被下行远端分派访问的真实 Rust 管理器注册进一个 [`crate::graphwar_module_container::GraphwarModuleContainer`]。
///
/// 共享同一份 `Rc<RefCell<GraphwarEventQueue>>`（对齐原版 `GraphwarGameClient::new` 的对象图）；
/// `GraphwarFunctionManager` 持有容器的弱引用以读取 `GraphwarTickHandler::current_tick`。
pub fn assemble_remote_modules(
    event_queue: std::rc::Rc<std::cell::RefCell<crate::graphwar_event_queue::GraphwarEventQueue>>,
) -> std::rc::Rc<std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>> {
    use std::cell::RefCell;
    use std::rc::Rc;

    use crate::game::GraphwarGameStateManager;
    use crate::graphwar_color_manager::GraphwarColorManager;
    use crate::graphwar_computer_player_manager::ComputerPlayers;
    use crate::graphwar_effect_manager::GraphwarEffectManager;
    use crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
    use crate::graphwar_function_manager::GraphwarFunctionManager;
    use crate::graphwar_graphics_manager::GraphwarGraphicsManager;
    use crate::graphwar_life_manager::LifeState;
    use crate::graphwar_mode_manager::GraphwarModeManager;
    use crate::graphwar_module_container::GraphwarModuleContainer;
    use crate::graphwar_name_manager::GraphwarNameManager;
    use crate::graphwar_obstacle_manager::ObstacleTable;
    use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use crate::graphwar_player_manager::GraphwarPlayerManager;
    use crate::graphwar_rank_manager::GraphwarRankManager;
    use crate::graphwar_soldier_manager::SoldierTable;
    use crate::graphwar_target_manager::GraphwarTargetManager;
    use crate::graphwar_team_manager::GraphwarTeamManager;
    use crate::graphwar_tick_handler::GraphwarTickHandler;
    use crate::graphwar_turn_manager::GraphwarTurnManager;
    use crate::server::RoomState;

    let container = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
    let weak_container = Rc::downgrade(&container);

    let default_room = RoomState {
        room_name: String::new(),
        game_state: GameState::Connecting.as_str().to_string(),
        axis_mode: AxisMode::NoAxis.as_str().to_string(),
        function_mode: FunctionMode::NormalFunction.as_str().to_string(),
        turn_mode: TurnMode::SequentialTurns.as_str().to_string(),
        time_mode: TimeMode::Timer30s.as_str().to_string(),
    };

    let func_mgr = GraphwarFunctionManager::new(Rc::clone(&event_queue), weak_container);
    let pos_mgr = GraphwarPlanePosManager::new(Rc::clone(&event_queue));

    {
        let mut c = container.borrow_mut();
        c.add_module(Rc::new(RefCell::new(GraphwarTickHandler::new(0, 0))));
        c.add_module(Rc::new(RefCell::new(GraphwarGameStateManager::new(
            default_room,
            Vec::new(),
            Vec::new(),
            (0, 0),
        ))));
        c.add_module(Rc::new(RefCell::new(ComputerPlayers::new())));
        c.add_module(Rc::new(RefCell::new(GraphwarPlayerManager::new())));
        c.add_module(Rc::new(RefCell::new(SoldierTable::new())));
        c.add_module(Rc::new(RefCell::new(GraphwarTargetManager::new())));
        c.add_module(Rc::new(RefCell::new(GraphwarTeamManager::new())));
        c.add_module(pos_mgr);
        c.add_module(Rc::new(RefCell::new(LifeState::new())));
        c.add_module(func_mgr);
        c.add_module(Rc::new(RefCell::new(ObstacleTable::new())));
        c.add_module(Rc::new(RefCell::new(GraphwarTurnManager::new())));
        c.add_module(Rc::new(RefCell::new(GraphwarEffectManager::new())));
        c.add_module(Rc::new(RefCell::new(GraphwarModeManager::default())));
        c.add_module(Rc::new(RefCell::new(GraphwarGraphicsManager::new())));
        c.add_module(Rc::new(RefCell::new(GraphwarEntityEffectManager::new())));
        c.add_module(Rc::new(RefCell::new(GraphwarNameManager::new())));
        c.add_module(Rc::new(RefCell::new(GraphwarColorManager::new())));
        c.add_module(Rc::new(RefCell::new(GraphwarRankManager::new())));
    }

    container
}

/// 绑定真实 [`crate::graphwar_module_container::GraphwarModuleContainer`] 与
/// [`crate::graphwar_event_queue::GraphwarEventQueue`] 的 [`ServerRemoteHost`] 实现。
///
/// 每次分派都通过 `GraphwarModuleContainer::get_module_wk::<M>(&self.modules)` 查找真实管理器，
/// 并把所有直接事件与管理器广播事件以完整 [`crate::graphwar_event::GraphwarEvent`] 载荷写入共享事件队列。
pub struct ModuleContainerRemoteHost {
    event_queue: std::rc::Rc<std::cell::RefCell<crate::graphwar_event_queue::GraphwarEventQueue>>,
    modules: std::rc::Weak<std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>>,
    gsm_bits: crate::graphwar_game_state_manager::ManagerBytes,
    bot_name_index: u64,
    pub connection_removed_logs: Vec<Option<String>>,
    pub unhandled_events: Vec<Event>,
}

impl ModuleContainerRemoteHost {
    /// 绑定既有共享事件队列与模块容器弱句柄。
    pub fn new(
        event_queue: std::rc::Rc<std::cell::RefCell<crate::graphwar_event_queue::GraphwarEventQueue>>,
        modules: std::rc::Weak<
            std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>,
        >,
    ) -> Self {
        Self {
            event_queue,
            modules,
            gsm_bits: crate::graphwar_game_state_manager::ManagerBytes::default(),
            bot_name_index: 0,
            connection_removed_logs: Vec::new(),
            unhandled_events: Vec::new(),
        }
    }

    /// 构造默认共享事件队列 + 装配全部 19 个真实管理器的容器 + 对应的 [`Self`]。
    ///
    /// 返回 `(container, host)`：调用方持有容器强引用，宿主按原版对象图仅持有弱引用。
    pub fn with_default_modules() -> (
        std::rc::Rc<std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>>,
        Self,
    ) {
        use std::cell::RefCell;
        use std::rc::Rc;

        let event_queue = Rc::new(RefCell::new(
            crate::graphwar_event_queue::GraphwarEventQueue::new(),
        ));
        let container = assemble_remote_modules(Rc::clone(&event_queue));
        let host = Self::new(event_queue, Rc::downgrade(&container));
        (container, host)
    }

    /// 获取共享事件队列引用。
    pub fn event_queue(
        &self,
    ) -> &std::rc::Rc<std::cell::RefCell<crate::graphwar_event_queue::GraphwarEventQueue>> {
        &self.event_queue
    }

    /// 获取模块容器弱引用。
    pub fn modules(
        &self,
    ) -> &std::rc::Weak<
        std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>,
    > {
        &self.modules
    }

    /// 只读访问 `GraphwarGameStateManager` 控制位块（锁位、胜方字节、断开原因、`pending_fire` 等）。
    pub fn gsm_bits(&self) -> &crate::graphwar_game_state_manager::ManagerBytes {
        &self.gsm_bits
    }

    /// 可变访问 `GraphwarGameStateManager` 控制位块。
    pub fn gsm_bits_mut(&mut self) -> &mut crate::graphwar_game_state_manager::ManagerBytes {
        &mut self.gsm_bits
    }

    /// 设定 Bot 建档时的确定性名字池索引（默认 `0`）。
    pub fn set_bot_name_index(&mut self, index: u64) {
        self.bot_name_index = index;
    }

    /// 直接把线格式 [`crate::graphwar_event::GraphwarEvent`] 解包并交给
    /// [`GraphwarRemoteEventHandler::handle_server_remote_event`] 处理。
    pub fn dispatch_graphwar_event(
        &mut self,
        event: crate::graphwar_event::GraphwarEvent,
    ) -> Result<(), &'static str> {
        let typed = ServerRemoteEvent::from_graphwar_event(event)?;
        GraphwarRemoteEventHandler::handle_server_remote_event(typed, self);
        Ok(())
    }

    fn get_module<M: 'static>(&self) -> std::rc::Rc<std::cell::RefCell<M>> {
        crate::graphwar_module_container::GraphwarModuleContainer::get_module_wk::<M>(&self.modules)
            .and_then(|wk| wk.upgrade())
            .expect("required manager module missing from GraphwarModuleContainer")
    }

    fn emit(&self, event: crate::graphwar_event_queue::QueuedEvent) {
        self.event_queue.borrow_mut().add_payload_event(event);
    }
}

fn team_wire_name(team: GraphwarTeam) -> &'static str {
    match team {
        GraphwarTeam::Team1 => "Team1",
        GraphwarTeam::Team2 => "Team2",
    }
}

impl ServerRemoteHost for ModuleContainerRemoteHost {
    fn push_event(&mut self, event: QueuedRemoteEvent) {
        self.emit(event.into_queued_event());
    }

    fn log_connection_removed(&mut self, reason: Option<&str>) {
        self.connection_removed_logs.push(reason.map(str::to_string));
    }

    fn log_unhandled_event(&mut self, event: Event) {
        self.unhandled_events.push(event);
    }

    fn tick_handler_get_current_tick(&mut self) -> u32 {
        let m = self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>();
        let tick = m.borrow().current_tick();
        tick
    }

    fn tick_handler_set_current_tick(&mut self, tick: u32) {
        let m = self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>();
        m.borrow_mut().set_tick(tick);
    }

    fn gsm_get_state(&mut self) -> GameState {
        let m = self.get_module::<crate::game::GraphwarGameStateManager>();
        let state = m.borrow().game_state();
        state
    }

    fn gsm_set_state(&mut self, state: GameState) {
        let turn_soldiers: Vec<u32> = if matches!(
            state,
            GameState::WaitingForFunctions | GameState::SynchronizingResults
        ) {
            let tm = self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>();
            let soldiers = tm
                .borrow()
                .get_current_turn_soldiers()
                .into_iter()
                .filter_map(|id| u32::try_from(id).ok())
                .collect();
            soldiers
        } else {
            Vec::new()
        };
        let alive_teams = if state == GameState::EndingGame {
            let lm = self.get_module::<crate::graphwar_life_manager::LifeState>();
            let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
            let life = lm.borrow();
            let team_mgr = tm.borrow();
            let mut t1_alive = false;
            let mut t2_alive = false;
            for entity_id in life.get_all_entities() {
                if crate::graphwar_life_manager::is_alive_byte(life.get_alive(entity_id)) {
                    match team_mgr.get_team(entity_id) {
                        Some(GraphwarTeam::Team1) => t1_alive = true,
                        Some(GraphwarTeam::Team2) => t2_alive = true,
                        None => {}
                    }
                }
            }
            (t1_alive, t2_alive)
        } else {
            (false, false)
        };
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        {
            let mut g = gsm.borrow_mut();
            let _ =
                g.set_state_with_alive_teams(&mut self.gsm_bits, state, &turn_soldiers, alive_teams);
            let _ = g.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::GameStateInfo {
            game_state: state.as_str().to_string(),
        });
    }

    fn gsm_set_disconnection_reason(&mut self, reason: Option<String>) {
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        gsm.borrow_mut()
            .set_disconnect_reason(&mut self.gsm_bits, reason);
    }

    fn gsm_set_name(&mut self, name: String) {
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        {
            let mut g = gsm.borrow_mut();
            let _ = g.set_name(&name);
            let _ = g.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::GameNameInfo { game_name: name });
    }

    fn gsm_report_fired_function(&mut self, soldier_id: u32) {
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        {
            let mut g = gsm.borrow_mut();
            let _ = g.report_fired_function(&mut self.gsm_bits, soldier_id);
            let _ = g.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::FunctionFire { soldier_id });
    }

    fn gsm_set_turn_limit(&mut self, turn_limit: Option<u32>) {
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        {
            let mut g = gsm.borrow_mut();
            let _ = g.set_turn_limit_opt(turn_limit);
            let _ = g.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::TurnLimitInfo { turn_limit });
    }

    fn gsm_set_turn_count(&mut self, turn_count: u32) {
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        {
            let mut g = gsm.borrow_mut();
            let _ = g.set_turn_count_u32(turn_count);
            let _ = g.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::TurnCountInfo { turn_count });
    }

    fn gsm_set_lock(&mut self, lock: bool) {
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        {
            let mut g = gsm.borrow_mut();
            let _ = g.set_lock(&mut self.gsm_bits, lock);
            let _ = g.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::LockInfo { lock });
    }

    fn computer_player_add(
        &mut self,
        player_id: u32,
        level: u32,
        elite_count: u32,
        per_slot_individuals: u32,
        limit: u32,
    ) {
        use crate::graphwar_computer_player_manager::{
            add_computer_player_events, BotEvent, BotProfile, ComputerPlayers,
        };
        use crate::graphwar_event_queue::QueuedEvent;

        let bots = self.get_module::<ComputerPlayers>();
        bots.borrow_mut().add_computer_player_params(
            player_id,
            level,
            elite_count,
            per_slot_individuals,
            limit,
        );
        let profile = BotProfile::new(level, self.bot_name_index);
        for ev in add_computer_player_events(player_id, &profile) {
            let queued = match ev {
                BotEvent::NameRequest { player_id, name } => QueuedEvent::NameRequest {
                    entity_id: player_id,
                    name: name.to_string(),
                },
                BotEvent::SkinGraphicsRequest { player_id, graphics } => {
                    QueuedEvent::SkinGraphicsRequest {
                        entity_id: player_id,
                        graphics_str: graphics.to_string(),
                    }
                }
                BotEvent::FaceGraphicsRequest { player_id, graphics } => {
                    QueuedEvent::FaceGraphicsRequest {
                        entity_id: player_id,
                        graphics_str: graphics.to_string(),
                    }
                }
                BotEvent::HatGraphicsRequest { player_id, graphics } => {
                    QueuedEvent::HatGraphicsRequest {
                        entity_id: player_id,
                        graphics_str: graphics.to_string(),
                    }
                }
                BotEvent::RankRequest { player_id } => QueuedEvent::RankRequest {
                    entity_id: player_id,
                    rank: None,
                },
            };
            self.emit(queued);
        }
    }

    fn player_add(&mut self, player_id: u32, connection_id: u32) {
        let pm = self.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
        {
            let mut m = pm.borrow_mut();
            let _ = m.add_player(player_id, connection_id);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::PlayerInfo {
            player_id,
            connection_id,
        });
    }

    fn soldier_add(&mut self, soldier_id: u32, player_id: u32) {
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        {
            let mut m = sm.borrow_mut();
            let _ = m.add_soldier(soldier_id, player_id);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::SoldierInfo {
            soldier_id,
            player_id,
        });
    }

    fn target_add(&mut self, target_id: u32) {
        let tm = self.get_module::<crate::graphwar_target_manager::GraphwarTargetManager>();
        {
            let mut m = tm.borrow_mut();
            m.add_target(target_id);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::TargetInfo { target_id });
    }

    fn team_add(&mut self, entity_id: u32, team: GraphwarTeam) {
        let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
        {
            let mut m = tm.borrow_mut();
            let _ = m.add_to_team(entity_id, team);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::TeamInfo {
            entity_id,
            team: team_wire_name(team).to_string(),
        });
    }

    fn team_remove(&mut self, entity_id: u32) {
        let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
        let removed = {
            let mut m = tm.borrow_mut();
            let r = m.remove_from_team(entity_id);
            let _ = m.take_outbox();
            !r.is_empty()
        };
        if removed {
            self.emit(crate::graphwar_event_queue::QueuedEvent::RemoveTeam { entity_id });
        }
    }

    fn team_get(&mut self, entity_id: u32) -> Option<GraphwarTeam> {
        let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
        let team = tm.borrow().get_team(entity_id);
        team
    }

    fn plane_pos_set(&mut self, entity_id: u32, pos: [f64; 3]) {
        let pm = self.get_module::<crate::graphwar_plane_pos_manager::GraphwarPlanePosManager>();
        pm.borrow().set_position(entity_id, pos);
        let payload = crate::graphwar_event_queue::QueuedEvent::PosInfo {
            entity_id,
            pos_x: pos[0],
            pos_y: pos[1],
            radius: pos[2],
        };
        let mut q = self.event_queue.borrow_mut();
        if !q.upgrade_last_tag_only(Event::PosInfo, payload.clone()) {
            q.add_payload_event(payload);
        }
    }

    fn life_has_pending_death(&mut self, entity_id: u32) -> bool {
        let lm = self.get_module::<crate::graphwar_life_manager::LifeState>();
        let queued = lm.borrow().has_pending_entity(entity_id);
        queued
    }

    fn life_set_alive(&mut self, entity_id: u32, alive: bool, death_tick: Option<u32>) {
        let lm = self.get_module::<crate::graphwar_life_manager::LifeState>();
        {
            let mut m = lm.borrow_mut();
            m.set_alive_with_death_tick(entity_id, alive, death_tick);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::LifeInfo { entity_id, alive });
    }

    fn life_set_queued_death(&mut self, entity_id: u32, tick: u32) {
        let lm = self.get_module::<crate::graphwar_life_manager::LifeState>();
        {
            let mut m = lm.borrow_mut();
            m.set_queued_death(entity_id, tick);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::LifeQueuedDeath { entity_id, tick });
    }

    fn function_set(&mut self, owner_id: u32, function: &str, corrected_function: Option<&str>) {
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        fm.borrow_mut()
            .set_function(owner_id, function, corrected_function);
    }

    fn function_get(&mut self, owner_id: u32) -> Option<Vec<crate::Token>> {
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        let tokens = fm.borrow().get_function(owner_id);
        tokens
    }

    fn function_set_active_tick(&mut self, owner_id: u32, active_tick: Option<u32>) {
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        fm.borrow_mut()
            .set_function_active_tick(owner_id, active_tick);
    }

    fn function_set_points(&mut self, owner_id: u32, points: Vec<(f64, f64)>) {
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        fm.borrow_mut().set_function_points(owner_id, Some(points));
    }

    fn obstacle_clear(&mut self) {
        let om = self.get_module::<crate::graphwar_obstacle_manager::ObstacleTable>();
        {
            let mut m = om.borrow_mut();
            m.clear_obstacles();
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::ClearObstacles);
    }

    fn obstacle_add(&mut self, pos_x: f64, pos_y: f64, radius: f64) {
        let om = self.get_module::<crate::graphwar_obstacle_manager::ObstacleTable>();
        {
            let mut m = om.borrow_mut();
            m.add_obstacle(pos_x, pos_y, radius);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::AddObstacle {
            pos_x,
            pos_y,
            radius,
        });
    }

    fn obstacle_has_queued_destruction(&mut self, pos_x: f64, pos_y: f64, radius: f64) -> bool {
        let om = self.get_module::<crate::graphwar_obstacle_manager::ObstacleTable>();
        let queued = om.borrow().has_queued_destruction(pos_x, pos_y, radius);
        queued
    }

    fn obstacle_destroy(&mut self, pos_x: f64, pos_y: f64, radius: f64) {
        let om = self.get_module::<crate::graphwar_obstacle_manager::ObstacleTable>();
        {
            let mut m = om.borrow_mut();
            m.destroy_obstacle(pos_x, pos_y, radius);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::DestroyObstacle {
            pos_x,
            pos_y,
            radius,
        });
    }

    fn obstacle_queue_destroy(&mut self, pos_x: f64, pos_y: f64, radius: f64, tick: u32) {
        let om = self.get_module::<crate::graphwar_obstacle_manager::ObstacleTable>();
        {
            let mut m = om.borrow_mut();
            m.queue_destroy_obstacle(tick, pos_x, pos_y, radius);
            let _ = m.take_outbox();
        }
        self.emit(
            crate::graphwar_event_queue::QueuedEvent::QueueDestroyObstacle {
                pos_x,
                pos_y,
                radius,
                tick,
            },
        );
    }

    fn turn_set(&mut self, player_id: u32, soldier_id: u32) {
        let tm = self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>();
        {
            let mut m = tm.borrow_mut();
            m.set_turn(i64::from(player_id), i64::from(soldier_id));
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::TurnInfo {
            player_id,
            soldier_id,
        });
    }

    fn turn_set_mode(&mut self, mode: TurnMode) {
        let tm = self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>();
        {
            let mut m = tm.borrow_mut();
            m.set_turn_mode(mode);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::TurnModeInfo {
            turn_mode: mode.as_str().to_string(),
        });
    }

    fn turn_set_end_of_turn_tick(&mut self, end_of_turn_tick: Option<u32>) {
        let tm = self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>();
        let (payload_tick, mode_code) = {
            let mut m = tm.borrow_mut();
            match end_of_turn_tick {
                Some(t) => m.set_end_of_turn_tick(1, t),
                None => m.set_end_of_turn_tick(0, 0),
            }
            let _ = m.take_outbox();
            m.end_of_turn_payload()
        };
        let time_mode = if mode_code == TimeMode::TimerInf as u8 {
            TimeMode::TimerInf
        } else {
            TimeMode::Timer1m
        };
        self.emit(crate::graphwar_event_queue::QueuedEvent::EndOfTurnInfo {
            end_of_turn_tick: payload_tick,
            time_mode: time_mode.as_str().to_string(),
        });
    }

    fn effect_add(
        &mut self,
        effect_id: u32,
        pos: (f64, f64),
        effect_type: EffectType,
        start_tick: u32,
    ) {
        let em = self.get_module::<crate::graphwar_effect_manager::GraphwarEffectManager>();
        {
            let mut m = em.borrow_mut();
            m.add_effect(effect_id, pos, effect_type, start_tick);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::EffectInfo {
            effect_id,
            pos_x: pos.0,
            pos_y: pos.1,
            effect_type: effect_type.name().to_string(),
            start_tick,
        });
    }

    fn mode_set_axis(&mut self, mode: AxisMode) {
        let mm = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        {
            let mut m = mm.borrow_mut();
            let _ = m.set_axis_mode(mode);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::AxisModeInfo {
            axis_mode: mode.as_str().to_string(),
        });
    }

    fn mode_set_function(&mut self, mode: FunctionMode) {
        let mm = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        {
            let mut m = mm.borrow_mut();
            let _ = m.set_function_mode(mode);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::FunctionModeInfo {
            function_mode: mode.as_str().to_string(),
        });
    }

    fn mode_get_function(&mut self) -> FunctionMode {
        let mm = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        let mode = mm.borrow().get_function_mode();
        mode
    }

    fn mode_set_time(&mut self, mode: TimeMode) {
        let mm = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        {
            let mut m = mm.borrow_mut();
            let _ = m.set_time_mode(mode);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::TimeModeInfo {
            time_mode: mode.as_str().to_string(),
        });
    }

    fn graphics_set_skin(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        {
            let mut m = gm.borrow_mut();
            let _ = m.set_skin_graphics(entity_id, &graphics_str);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::SkinGraphicsInfo {
            entity_id,
            graphics_str,
        });
    }

    fn graphics_set_face(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        {
            let mut m = gm.borrow_mut();
            let _ = m.set_face_graphics(entity_id, &graphics_str);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::FaceGraphicsInfo {
            entity_id,
            graphics_str,
        });
    }

    fn graphics_set_hat(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        {
            let mut m = gm.borrow_mut();
            let _ = m.set_hat_graphics(entity_id, &graphics_str);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::HatGraphicsInfo {
            entity_id,
            graphics_str,
        });
    }

    fn entity_effect_set(&mut self, entity_id: u32, effect_type: EffectType) {
        let eem =
            self.get_module::<crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager>();
        {
            let mut m = eem.borrow_mut();
            m.set_entity_effect(entity_id, effect_type);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::EntityEffectInfo {
            entity_id,
            effect_type: effect_type.name().to_string(),
        });
    }

    fn name_set(&mut self, entity_id: u32, name: String) {
        let nm = self.get_module::<crate::graphwar_name_manager::GraphwarNameManager>();
        {
            let mut m = nm.borrow_mut();
            let _ = m.set_name(entity_id, &name);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::NameInfo { entity_id, name });
    }

    fn color_set(&mut self, entity_id: u32, color: GraphwarColor) {
        let cm = self.get_module::<crate::graphwar_color_manager::GraphwarColorManager>();
        {
            let mut m = cm.borrow_mut();
            let _ = m.set_color(entity_id, color);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::ColorInfo {
            entity_id,
            r: color.r,
            g: color.g,
            b: color.b,
        });
    }

    fn rank_set(&mut self, entity_id: u32, rank: Option<u32>) {
        use crate::graphwar_rank_manager::{GraphwarRankManager, SET_RANK_INSERT};

        let rm = self.get_module::<GraphwarRankManager>();
        {
            let mut m = rm.borrow_mut();
            match rank {
                Some(r) => {
                    let _ = m.set_rank(entity_id, SET_RANK_INSERT, r);
                }
                None => {
                    let _ = m.set_rank(entity_id, 0, 0);
                }
            }
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::RankInfo { entity_id, rank });
    }
}

// ---------------------------------------------------------------------------
// 4.9 客户端 → 服务端上行远端事件类型、宿主 trait 与容器接线
// ---------------------------------------------------------------------------

/// `handle_client_remote_event` 直接推入服务端 `GraphwarEventQueue` 的四条事件。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ClientQueuedRemoteEvent {
    /// tag 5：由 `NewConnectionRequest`(4) 通过版本与封禁校验后生成。
    NewConnection { connection_id: u32 },
    /// tag 6：由 `NewConnectionRequest`(4) 拒绝路径或 `ConnectionRemoved`(6)（强制 `reason = None`）生成。
    ConnectionRemoved { connection_id: u32, reason: Option<String> },
    /// tag 10：由 `NewBotRequest`(9) 在 `request_new_player` 返回 `Some(player_id)` 后生成。
    BotAdded { connection_id: u32, player_id: u32, level: u32 },
    /// tag 71：由 `ChatMessageRequest`(70) 在 `entity_id == connection_id` 通过后生成。
    ChatMessage { entity_id: u32, message: String },
}

impl ClientQueuedRemoteEvent {
    /// 对应 `GraphwarEvent` 判别值。
    pub const fn tag(&self) -> u16 {
        match self {
            ClientQueuedRemoteEvent::NewConnection { .. } => 5,
            ClientQueuedRemoteEvent::ConnectionRemoved { .. } => 6,
            ClientQueuedRemoteEvent::BotAdded { .. } => 10,
            ClientQueuedRemoteEvent::ChatMessage { .. } => 71,
        }
    }

    /// 对应 `Event` 枚举值。
    pub const fn event(&self) -> Event {
        match self {
            ClientQueuedRemoteEvent::NewConnection { .. } => Event::NewConnection,
            ClientQueuedRemoteEvent::ConnectionRemoved { .. } => Event::ConnectionRemoved,
            ClientQueuedRemoteEvent::BotAdded { .. } => Event::BotAdded,
            ClientQueuedRemoteEvent::ChatMessage { .. } => Event::ChatMessage,
        }
    }

    /// 转换为携带完整载荷的队列事件 [`crate::graphwar_event_queue::QueuedEvent`]（覆盖全部 4 类：
    /// tag 5 `NewConnection`、tag 6 `ConnectionRemoved`、tag 10 `BotAdded`、tag 71 `ChatMessage`）。
    pub fn to_queued_event(&self) -> crate::graphwar_event_queue::QueuedEvent {
        use crate::graphwar_event_queue::QueuedEvent;
        match self {
            ClientQueuedRemoteEvent::NewConnection { connection_id } => {
                QueuedEvent::NewConnection {
                    connection_id: *connection_id,
                }
            }
            ClientQueuedRemoteEvent::ConnectionRemoved {
                connection_id,
                reason,
            } => QueuedEvent::ConnectionRemoved {
                connection_id: *connection_id,
                reason: reason.clone(),
            },
            ClientQueuedRemoteEvent::BotAdded {
                connection_id,
                player_id,
                level,
            } => QueuedEvent::BotAdded {
                connection_id: *connection_id,
                player_id: *player_id,
                level: *level,
            },
            ClientQueuedRemoteEvent::ChatMessage { entity_id, message } => {
                QueuedEvent::ChatMessage {
                    entity_id: *entity_id,
                    message: message.clone(),
                }
            }
        }
    }

    /// 转换为携带完整载荷的 [`crate::graphwar_event::GraphwarEvent`]。
    pub fn into_graphwar_event(self) -> crate::graphwar_event::GraphwarEvent {
        use crate::graphwar_event::{
            BotAddedEvent, ChatMessageEvent, ConnectionRemovedEvent, GraphwarEvent,
            NewConnectionEvent,
        };
        match self {
            ClientQueuedRemoteEvent::NewConnection { connection_id } => {
                GraphwarEvent::NewConnection(NewConnectionEvent {
                    connection_id: i64::from(connection_id),
                })
            }
            ClientQueuedRemoteEvent::ConnectionRemoved {
                connection_id,
                reason,
            } => GraphwarEvent::ConnectionRemoved(ConnectionRemovedEvent {
                connection_id: i64::from(connection_id),
                reason,
            }),
            ClientQueuedRemoteEvent::BotAdded {
                connection_id,
                player_id,
                level,
            } => GraphwarEvent::BotAdded(BotAddedEvent {
                connection_id: i64::from(connection_id),
                player_id: i64::from(player_id),
                level: i64::from(level),
            }),
            ClientQueuedRemoteEvent::ChatMessage { entity_id, message } => {
                GraphwarEvent::ChatMessage(ChatMessageEvent {
                    entity_id: i64::from(entity_id),
                    message,
                })
            }
        }
    }
}

/// `handle_client_remote_event` 的 12 处原版 `_print` 诊断日志分类。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ClientRemoteLog {
    /// 默认诊断臂（原版第 77 行）：`Client event handler can't handle event "<Event>".`
    UnhandledEvent { event: Event },
    /// `NewConnectionRequest` 版本不匹配（原版第 155 行）。
    IncompatibleVersion,
    /// `NewPlayerRequest`(175) / `NewBotRequest`(193) / `ChatMessageRequest`(437) 中 id 与连接号不符。
    IncorrectId {
        event: Event,
        connection_id: u32,
        requested_id: u32,
    },
    /// `FunctionFireRequest`(216) / `FunctionUpdateRequest`(233) / `NameRequest`(326) /
    /// `{Skin,Face,Hat}GraphicsRequest`(349/372/395) / `RankRequest`(417) 中玩家归属连接号不符。
    IncorrectPlayerId {
        event: Event,
        connection_id: u32,
        player_id: u32,
    },
}

impl ClientRemoteLog {
    /// 对应原版 `src/graphwar_remote_event_handler.rs` 中的日志源码行号（Linux / arm64 / Windows 核对）。
    pub const fn source_line(&self) -> u32 {
        match self {
            ClientRemoteLog::UnhandledEvent { .. } => 77,
            ClientRemoteLog::IncompatibleVersion => 155,
            ClientRemoteLog::IncorrectId { event, .. } => match event {
                Event::NewPlayerRequest => 175,
                Event::NewBotRequest => 193,
                Event::ChatMessageRequest => 437,
                _ => 0,
            },
            ClientRemoteLog::IncorrectPlayerId { event, .. } => match event {
                Event::FunctionFireRequest => 216,
                Event::FunctionUpdateRequest => 233,
                Event::NameRequest => 326,
                Event::SkinGraphicsRequest => 349,
                Event::FaceGraphicsRequest => 372,
                Event::HatGraphicsRequest => 395,
                Event::RankRequest => 417,
                _ => 0,
            },
        }
    }
}

/// 原版 `GraphwarRemoteEventHandler::handle_client_remote_event` 的完整类型化上行事件入参。
///
/// 25 个显式上行变体（字段名与类型与二进制载荷逐位一致）+ `Unhandled(Event)`（覆盖其余 49 个判别值）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ClientRemoteEvent {
    /// tag 1
    TickRequest,
    /// tag 4
    NewConnectionRequest {
        major_version: String,
        minor_version: String,
    },
    /// tag 6
    ConnectionRemoved {
        connection_id: u32,
        reason: Option<String>,
    },
    /// tag 8
    NewPlayerRequest { connection_id: u32 },
    /// tag 9
    NewBotRequest { connection_id: u32, level: u32 },
    /// tag 11
    ChangeTeamRequest { player_id: u32 },
    /// tag 12
    RemovePlayerRequest { player_id: u32 },
    /// tag 16
    AddSoldierRequest { player_id: u32 },
    /// tag 17
    RemoveSoldierRequest { player_id: u32 },
    /// tag 18
    AxisModeChangeRequest,
    /// tag 19
    FunctionModeChangeRequest,
    /// tag 20
    TurnModeChangeRequest,
    /// tag 21
    TimeModeChangeRequest,
    /// tag 22
    GameNameRequest { game_name: String },
    /// tag 31
    GameStartRequest,
    /// tag 32
    FunctionFireRequest { player_id: u32 },
    /// tag 34
    FunctionUpdateRequest { player_id: u32, function: String },
    /// tag 38
    FunctionsCalculated,
    /// tag 50
    SkinGraphicsRequest {
        entity_id: u32,
        graphics_str: String,
    },
    /// tag 52
    FaceGraphicsRequest {
        entity_id: u32,
        graphics_str: String,
    },
    /// tag 54
    HatGraphicsRequest {
        entity_id: u32,
        graphics_str: String,
    },
    /// tag 59
    NameRequest { entity_id: u32, name: String },
    /// tag 66
    RankRequest { entity_id: u32, rank: Option<u32> },
    /// tag 68
    LockRequest { lock: bool },
    /// tag 70
    ChatMessageRequest { entity_id: u32, message: String },
    /// 其余 49 个非上行 `GraphwarEvent` 判别值（进入诊断默认臂）。
    Unhandled(Event),
}

impl ClientRemoteEvent {
    /// 对应的 `Event` 枚举值。
    pub const fn event(&self) -> Event {
        match self {
            ClientRemoteEvent::TickRequest => Event::TickRequest,
            ClientRemoteEvent::NewConnectionRequest { .. } => Event::NewConnectionRequest,
            ClientRemoteEvent::ConnectionRemoved { .. } => Event::ConnectionRemoved,
            ClientRemoteEvent::NewPlayerRequest { .. } => Event::NewPlayerRequest,
            ClientRemoteEvent::NewBotRequest { .. } => Event::NewBotRequest,
            ClientRemoteEvent::ChangeTeamRequest { .. } => Event::ChangeTeamRequest,
            ClientRemoteEvent::RemovePlayerRequest { .. } => Event::RemovePlayerRequest,
            ClientRemoteEvent::AddSoldierRequest { .. } => Event::AddSoldierRequest,
            ClientRemoteEvent::RemoveSoldierRequest { .. } => Event::RemoveSoldierRequest,
            ClientRemoteEvent::AxisModeChangeRequest => Event::AxisModeChangeRequest,
            ClientRemoteEvent::FunctionModeChangeRequest => Event::FunctionModeChangeRequest,
            ClientRemoteEvent::TurnModeChangeRequest => Event::TurnModeChangeRequest,
            ClientRemoteEvent::TimeModeChangeRequest => Event::TimeModeChangeRequest,
            ClientRemoteEvent::GameNameRequest { .. } => Event::GameNameRequest,
            ClientRemoteEvent::GameStartRequest => Event::GameStartRequest,
            ClientRemoteEvent::FunctionFireRequest { .. } => Event::FunctionFireRequest,
            ClientRemoteEvent::FunctionUpdateRequest { .. } => Event::FunctionUpdateRequest,
            ClientRemoteEvent::FunctionsCalculated => Event::FunctionsCalculated,
            ClientRemoteEvent::SkinGraphicsRequest { .. } => Event::SkinGraphicsRequest,
            ClientRemoteEvent::FaceGraphicsRequest { .. } => Event::FaceGraphicsRequest,
            ClientRemoteEvent::HatGraphicsRequest { .. } => Event::HatGraphicsRequest,
            ClientRemoteEvent::NameRequest { .. } => Event::NameRequest,
            ClientRemoteEvent::RankRequest { .. } => Event::RankRequest,
            ClientRemoteEvent::LockRequest { .. } => Event::LockRequest,
            ClientRemoteEvent::ChatMessageRequest { .. } => Event::ChatMessageRequest,
            ClientRemoteEvent::Unhandled(ev) => *ev,
        }
    }

    /// 对应的 `GraphwarEvent` 线上判别值（`0..=73`）。
    pub const fn tag(&self) -> u16 {
        self.event().wire_tag()
    }

    /// 将完整线格式 [`crate::graphwar_event::GraphwarEvent`] 解包为类型化的上行 [`ClientRemoteEvent`]。
    ///
    /// 25 个显式上行判别值转换为对应变体；其余 49 个判别值转换为 `ClientRemoteEvent::Unhandled`。
    pub fn from_graphwar_event(
        event: crate::graphwar_event::GraphwarEvent,
    ) -> Result<Self, &'static str> {
        use crate::graphwar_event::GraphwarEvent;

        fn to_u32(v: i64) -> Result<u32, &'static str> {
            u32::try_from(v).map_err(|_| "integer field out of u32 range")
        }

        match event {
            GraphwarEvent::TickRequest(_) => Ok(ClientRemoteEvent::TickRequest),
            GraphwarEvent::NewConnectionRequest(e) => Ok(ClientRemoteEvent::NewConnectionRequest {
                major_version: e.major_version,
                minor_version: e.minor_version,
            }),
            GraphwarEvent::ConnectionRemoved(e) => Ok(ClientRemoteEvent::ConnectionRemoved {
                connection_id: to_u32(e.connection_id)?,
                reason: e.reason,
            }),
            GraphwarEvent::NewPlayerRequest(e) => Ok(ClientRemoteEvent::NewPlayerRequest {
                connection_id: to_u32(e.connection_id)?,
            }),
            GraphwarEvent::NewBotRequest(e) => Ok(ClientRemoteEvent::NewBotRequest {
                connection_id: to_u32(e.connection_id)?,
                level: to_u32(e.level)?,
            }),
            GraphwarEvent::ChangeTeamRequest(e) => Ok(ClientRemoteEvent::ChangeTeamRequest {
                player_id: to_u32(e.player_id)?,
            }),
            GraphwarEvent::RemovePlayerRequest(e) => Ok(ClientRemoteEvent::RemovePlayerRequest {
                player_id: to_u32(e.player_id)?,
            }),
            GraphwarEvent::AddSoldierRequest(e) => Ok(ClientRemoteEvent::AddSoldierRequest {
                player_id: to_u32(e.player_id)?,
            }),
            GraphwarEvent::RemoveSoldierRequest(e) => Ok(ClientRemoteEvent::RemoveSoldierRequest {
                player_id: to_u32(e.player_id)?,
            }),
            GraphwarEvent::AxisModeChangeRequest(_) => Ok(ClientRemoteEvent::AxisModeChangeRequest),
            GraphwarEvent::FunctionModeChangeRequest(_) => {
                Ok(ClientRemoteEvent::FunctionModeChangeRequest)
            }
            GraphwarEvent::TurnModeChangeRequest(_) => Ok(ClientRemoteEvent::TurnModeChangeRequest),
            GraphwarEvent::TimeModeChangeRequest(_) => Ok(ClientRemoteEvent::TimeModeChangeRequest),
            GraphwarEvent::GameNameRequest(e) => Ok(ClientRemoteEvent::GameNameRequest {
                game_name: e.game_name,
            }),
            GraphwarEvent::GameStartRequest(_) => Ok(ClientRemoteEvent::GameStartRequest),
            GraphwarEvent::FunctionFireRequest(e) => Ok(ClientRemoteEvent::FunctionFireRequest {
                player_id: to_u32(e.player_id)?,
            }),
            GraphwarEvent::FunctionUpdateRequest(e) => {
                Ok(ClientRemoteEvent::FunctionUpdateRequest {
                    player_id: to_u32(e.player_id)?,
                    function: e.function,
                })
            }
            GraphwarEvent::FunctionsCalculated(_) => Ok(ClientRemoteEvent::FunctionsCalculated),
            GraphwarEvent::SkinGraphicsRequest(e) => Ok(ClientRemoteEvent::SkinGraphicsRequest {
                entity_id: to_u32(e.entity_id)?,
                graphics_str: e.graphics_str,
            }),
            GraphwarEvent::FaceGraphicsRequest(e) => Ok(ClientRemoteEvent::FaceGraphicsRequest {
                entity_id: to_u32(e.entity_id)?,
                graphics_str: e.graphics_str,
            }),
            GraphwarEvent::HatGraphicsRequest(e) => Ok(ClientRemoteEvent::HatGraphicsRequest {
                entity_id: to_u32(e.entity_id)?,
                graphics_str: e.graphics_str,
            }),
            GraphwarEvent::NameRequest(e) => Ok(ClientRemoteEvent::NameRequest {
                entity_id: to_u32(e.entity_id)?,
                name: e.name,
            }),
            GraphwarEvent::RankRequest(e) => Ok(ClientRemoteEvent::RankRequest {
                entity_id: to_u32(e.entity_id)?,
                rank: match e.rank {
                    Some(v) => Some(to_u32(v)?),
                    None => None,
                },
            }),
            GraphwarEvent::LockRequest(e) => Ok(ClientRemoteEvent::LockRequest { lock: e.lock }),
            GraphwarEvent::ChatMessageRequest(e) => Ok(ClientRemoteEvent::ChatMessageRequest {
                entity_id: to_u32(e.entity_id)?,
                message: e.message,
            }),
            other => Ok(ClientRemoteEvent::Unhandled(graphwar_event_to_event(&other))),
        }
    }
}

/// `GraphwarRemoteEventHandler::handle_client_remote_event` 所需的服务端流、模块容器与事件队列接缝。
///
/// 每个方法严格对应原版 `handle_client_remote_event` 中通过 `GraphwarStreamBuffer`、
/// `GraphwarEventQueue` 或 `get_module_wk::<M>()` 调用的一个操作（不引入原版不存在的旁路）。
pub trait ClientRemoteHost {
    fn stream_write_tick_reply(&mut self, current_tick: u32);
    fn push_event(&mut self, event: ClientQueuedRemoteEvent);
    fn log_diagnostic(&mut self, log: ClientRemoteLog);

    fn is_leader(&mut self, connection_id: u32) -> bool;

    fn tick_handler_get_current_tick(&mut self) -> u32;
    fn ban_list_is_connection_banned(&mut self, connection_id: u32) -> bool;
    fn player_get_connection(&mut self, player_id: u32) -> Option<u32>;
    fn soldier_get_by_owner(&mut self, owner_id: u32) -> Vec<u32>;

    fn gsm_get_state(&mut self) -> GameState;
    fn gsm_request_new_player(&mut self, connection_id: u32) -> Option<u32>;
    fn gsm_add_soldier_to_player(&mut self, player_id: u32);
    fn gsm_request_change_team(&mut self, player_id: u32);
    fn gsm_request_remove_player(&mut self, player_id: u32);
    fn gsm_remove_soldier_from_player(&mut self, player_id: u32);
    fn gsm_request_axis_mode_change(&mut self);
    fn gsm_request_function_mode_change(&mut self);
    fn gsm_request_turn_mode_change(&mut self);
    fn gsm_request_time_mode_change(&mut self);
    fn gsm_set_name(&mut self, game_name: String);
    fn gsm_setup_and_start_game(&mut self);
    fn gsm_request_fire_function(&mut self, player_id: u32);
    fn gsm_request_update_function(&mut self, player_id: u32, function: &str);
    fn gsm_sync_waiting_retain_and_is_empty(&mut self, connection_id: u32) -> bool;
    fn gsm_execute_results(&mut self);
    fn gsm_set_lock(&mut self, lock: bool);

    fn graphics_set_skin(&mut self, entity_id: u32, graphics_str: String);
    fn graphics_set_face(&mut self, entity_id: u32, graphics_str: String);
    fn graphics_set_hat(&mut self, entity_id: u32, graphics_str: String);
    fn name_set(&mut self, entity_id: u32, name: String);
    fn rank_set(&mut self, entity_id: u32, rank: Option<u32>);
}

/// 装配服务端全部 20 个真实管理器（[`assemble_remote_modules`] 的 19 个 + [`crate::graphwar_ban_list::GraphwarBanList`]）。
pub fn assemble_server_remote_modules(
    event_queue: std::rc::Rc<std::cell::RefCell<crate::graphwar_event_queue::GraphwarEventQueue>>,
) -> std::rc::Rc<std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>> {
    use std::cell::RefCell;
    use std::rc::Rc;

    let container = assemble_remote_modules(event_queue);
    container
        .borrow_mut()
        .add_module(Rc::new(RefCell::new(crate::graphwar_ban_list::GraphwarBanList::new())));
    container
}

/// 绑定真实 [`crate::graphwar_module_container::GraphwarModuleContainer`] 与
/// [`crate::graphwar_event_queue::GraphwarEventQueue`] 的服务端上行 [`ClientRemoteHost`] 实现。
///
/// 全部 25 个上行 C2S 请求均经 `GraphwarModuleContainer::get_module_wk::<M>` 直接驱动真实管理器
/// （包括 `GraphwarGameStateManager` 的 `request_new_player`、`add_soldier_to_player`、
/// `request_update_function`、`execute_results_on_container`、`start_game` 与
/// `fire_functions_on_container`），并将包含 tag 5 / 6 / 10 / 71 在内的完整载荷事件写入共享
/// [`crate::graphwar_event_queue::GraphwarEventQueue`]。
///
/// 开启完整自动对局生命周期（`GameStartRequest` 自动生成关卡并 `start_game`、`FunctionFireRequest`
/// 齐射自动进入 `fire_functions`）请使用 [`Self::with_live_server_modules`] 或
/// [`Self::set_live_lifecycle`]；[`Self::with_default_modules`] 保留仅记录门控结果的默认模式以兼容
/// 逐臂单元测试。
pub struct ModuleContainerClientRemoteHost {
    event_queue: std::rc::Rc<std::cell::RefCell<crate::graphwar_event_queue::GraphwarEventQueue>>,
    modules: std::rc::Weak<std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>>,
    gsm_bits: crate::graphwar_game_state_manager::ManagerBytes,
    color_rng: crate::graphwar_color_manager::SeqRng,
    level_rng: crate::_scaffold::rng::ChaCha12,
    next_new_player_id: Option<u32>,
    live_lifecycle: bool,
    /// 由 `TickRequest` 直接写回发送方流的 `TickReply.current_tick` 记录。
    pub stream_tick_replies: Vec<u32>,
    /// 直接推入服务端队列的 4 类事件（完整载荷拷贝）。
    pub pushed_client_events: Vec<ClientQueuedRemoteEvent>,
    /// 触发的诊断日志记录。
    pub diagnostics: Vec<ClientRemoteLog>,
    /// `request_new_player(connection_id)` 调用记录（同时已直接执行真实 GSM 创建流程）。
    pub pending_new_player_requests: Vec<u32>,
    /// `add_soldier_to_player(player_id)` 调用记录（同时已直接执行真实 GSM 增兵流程）。
    pub pending_add_soldier_requests: Vec<u32>,
    /// `request_update_function(player_id, function)` 调用记录（同时已直接执行真实 GSM 写函数流程）。
    pub pending_function_updates: Vec<(u32, String)>,
    /// `setup_and_start_game` 门控判定结果记录（`true` = 可进入关卡生成与开局）。
    pub setup_and_start_results: Vec<bool>,
    /// `request_fire_function` 返回 `auto_fire == true` 的次数。
    pub auto_fire_triggers: usize,
    /// `FunctionsCalculated` 清空 `sync_waiting` 后触发 `execute_results` 的次数。
    pub execute_results_triggers: usize,
}

impl ModuleContainerClientRemoteHost {
    /// 绑定既有共享事件队列与模块容器弱句柄（`live_lifecycle` 默认 `false`，兼容单臂测试）。
    pub fn new(
        event_queue: std::rc::Rc<std::cell::RefCell<crate::graphwar_event_queue::GraphwarEventQueue>>,
        modules: std::rc::Weak<
            std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>,
        >,
    ) -> Self {
        let mut gsm_bits = crate::graphwar_game_state_manager::ManagerBytes::default();
        gsm_bits.is_server = true;
        Self {
            event_queue,
            modules,
            gsm_bits,
            color_rng: crate::graphwar_color_manager::SeqRng::default(),
            level_rng: crate::_scaffold::rng::ChaCha12::from_seed(&[1u8; 32]),
            next_new_player_id: None,
            live_lifecycle: false,
            stream_tick_replies: Vec::new(),
            pushed_client_events: Vec::new(),
            diagnostics: Vec::new(),
            pending_new_player_requests: Vec::new(),
            pending_add_soldier_requests: Vec::new(),
            pending_function_updates: Vec::new(),
            setup_and_start_results: Vec::new(),
            auto_fire_triggers: 0,
            execute_results_triggers: 0,
        }
    }

    /// 构造默认共享事件队列 + 装配全部 20 个服务端真实管理器的容器 + 对应的 [`Self`]。
    pub fn with_default_modules() -> (
        std::rc::Rc<std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>>,
        Self,
    ) {
        use std::cell::RefCell;
        use std::rc::Rc;

        let event_queue = Rc::new(RefCell::new(
            crate::graphwar_event_queue::GraphwarEventQueue::new(),
        ));
        let container = assemble_server_remote_modules(Rc::clone(&event_queue));
        let host = Self::new(event_queue, Rc::downgrade(&container));
        (container, host)
    }

    /// 构造面向完整对局生命周期的服务端宿主：装配全部 20 个真实管理器、将房间初始状态置于
    /// `GameState::Setup` 并开启 `live_lifecycle = true`（`GameStartRequest` 自动生成地形并开局，
    /// `FunctionFireRequest` 齐射自动计算并进入 `SynchronizingResults`，`FunctionsCalculated`
    /// 清空等待表自动进入 `ExecutingResults`）。
    pub fn with_live_server_modules() -> (
        std::rc::Rc<std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>>,
        Self,
    ) {
        let (container, mut host) = Self::with_default_modules();
        {
            let gsm = host.get_module::<crate::game::GraphwarGameStateManager>();
            let mut g = gsm.borrow_mut();
            let _ = g.set_game_state_only(GameState::Setup);
            let _ = g.take_outbox();
        }
        host.live_lifecycle = true;
        (container, host)
    }

    /// 链式设置是否启用完整自动对局生命周期（`start_game` / `fire_functions` 自动串联）。
    pub fn with_live_lifecycle(mut self, enabled: bool) -> Self {
        self.live_lifecycle = enabled;
        self
    }

    /// 切换是否启用完整自动对局生命周期。
    pub fn set_live_lifecycle(&mut self, enabled: bool) {
        self.live_lifecycle = enabled;
    }

    /// 查询当前是否启用完整自动对局生命周期。
    pub fn is_live_lifecycle(&self) -> bool {
        self.live_lifecycle
    }

    /// 设置关卡生成使用的确定性 `ChaCha12` 随机种子。
    pub fn set_level_rng_seed(&mut self, seed: [u8; 32]) {
        self.level_rng = crate::_scaffold::rng::ChaCha12::from_seed(&seed);
    }

    /// 获取共享事件队列引用。
    pub fn event_queue(
        &self,
    ) -> &std::rc::Rc<std::cell::RefCell<crate::graphwar_event_queue::GraphwarEventQueue>> {
        &self.event_queue
    }

    /// 获取模块容器弱引用。
    pub fn modules(
        &self,
    ) -> &std::rc::Weak<
        std::cell::RefCell<crate::graphwar_module_container::GraphwarModuleContainer>,
    > {
        &self.modules
    }

    /// 只读访问 `GraphwarGameStateManager` 控制位块（`sync_waiting` / `pending_fire` / `lock` 等）。
    pub fn gsm_bits(&self) -> &crate::graphwar_game_state_manager::ManagerBytes {
        &self.gsm_bits
    }

    /// 可变访问 `GraphwarGameStateManager` 控制位块。
    pub fn gsm_bits_mut(&mut self) -> &mut crate::graphwar_game_state_manager::ManagerBytes {
        &mut self.gsm_bits
    }

    /// 预设下一次 `gsm_request_new_player` 的外部指定 `player_id`（`None` 时走 GSM 递增计数器）。
    pub fn set_next_new_player_id(&mut self, next_id: Option<u32>) {
        self.next_new_player_id = next_id;
    }

    /// 直接把线格式 [`crate::graphwar_event::GraphwarEvent`] 解包并交给
    /// [`GraphwarRemoteEventHandler::handle_client_remote_event`] 处理。
    pub fn dispatch_graphwar_event(
        &mut self,
        connection_id: u32,
        event: crate::graphwar_event::GraphwarEvent,
    ) -> Result<(), &'static str> {
        let typed = ClientRemoteEvent::from_graphwar_event(event)?;
        GraphwarRemoteEventHandler::handle_client_remote_event(connection_id, typed, self);
        Ok(())
    }

    /// 服务端消费一条 `NewConnection(connection_id)` 事件并驱动 `GraphwarGameStateManager::handle_new_connection_event`。
    ///
    /// - 在 `Setup` 且未锁且人数未满 10 时：记账连接 id 进 `gsm_bits.players`，广播完整载荷
    ///   `GameStateInfo("Setup")` 与 `GameNameInfo`；
    /// - 在非 `Setup` 或房间已锁时：广播 `ConnectionRemoved { connection_id, reason: None }`。
    pub fn handle_server_new_connection(&mut self, connection_id: u32) -> Vec<Event> {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let pm = self.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
        let (events, game_name) = {
            let mut g = gsm.borrow_mut();
            let p = pm.borrow();
            let evs = g.handle_new_connection_event(&mut self.gsm_bits, state, &p, connection_id);
            let _ = g.take_outbox();
            (evs, g.room.room_name.clone())
        };
        for &ev in &events {
            match ev {
                Event::GameStateInfo => {
                    self.emit(crate::graphwar_event_queue::QueuedEvent::GameStateInfo {
                        game_state: state.as_str().to_string(),
                    });
                }
                Event::GameNameInfo => {
                    self.emit(crate::graphwar_event_queue::QueuedEvent::GameNameInfo {
                        game_name: game_name.clone(),
                    });
                }
                Event::ConnectionRemoved => {
                    self.emit(crate::graphwar_event_queue::QueuedEvent::ConnectionRemoved {
                        connection_id,
                        reason: None,
                    });
                }
                _ => {}
            }
        }
        events
    }

    /// 服务端消费一条 `ConnectionRemoved(connection_id)` 事件并驱动
    /// `GraphwarGameStateManager::handle_connection_removed_event`。
    ///
    /// 为该连接名下全部玩家广播 `EntityRemoved`、摘除 `gsm_bits.players` 与 `gsm_bits.sync_waiting`；
    /// 若在 `live_lifecycle` 且处于 `SynchronizingResults` 时摘空 `sync_waiting`，自动执行 `execute_results`。
    pub fn handle_server_connection_removed(
        &mut self,
        connection_id: u32,
    ) -> crate::graphwar_game_state_manager::ConnectionRemovedPlan {
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let pm = self.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
        let (owned_players, plan) = {
            let mut g = gsm.borrow_mut();
            let p = pm.borrow();
            let owned = p.players_of_connection(connection_id);
            let plan = g.handle_connection_removed_event(&mut self.gsm_bits, &p, connection_id);
            let _ = g.take_outbox();
            (owned, plan)
        };
        for player_id in owned_players {
            self.emit(crate::graphwar_event_queue::QueuedEvent::EntityRemoved {
                entity_id: player_id,
            });
        }
        if plan.events.contains(&Event::ClearBansRequest) {
            self.emit(crate::graphwar_event_queue::QueuedEvent::TagOnly(
                Event::ClearBansRequest,
            ));
        }
        if plan.settle
            && self.live_lifecycle
            && self.gsm_get_state() == GameState::SynchronizingResults
        {
            self.gsm_execute_results();
        }
        plan
    }

    /// 服务端消费一条 `SkinGraphicsInfo(entity_id, graphics_str)` 事件并驱动
    /// `GraphwarGameStateManager::handle_graphics_info`（`bot_*` 皮肤把名下士兵死亡特效改写为 `AshEffect`）。
    pub fn handle_server_skin_graphics_info(
        &mut self,
        entity_id: u32,
        graphics_str: &str,
    ) -> Vec<crate::graphwar_entity_effect_manager::EntityEffectInfo> {
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        let eem =
            self.get_module::<crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager>();
        let emitted = {
            let mut g = gsm.borrow_mut();
            let s = sm.borrow();
            let out = g.handle_graphics_info(&s, entity_id, graphics_str);
            let _ = g.take_outbox();
            let mut e = eem.borrow_mut();
            for item in &out {
                e.set_entity_effect(item.entity_id, item.effect_type);
                let _ = e.take_outbox();
            }
            out
        };
        for item in &emitted {
            self.emit(crate::graphwar_event_queue::QueuedEvent::EntityEffectInfo {
                entity_id: item.entity_id,
                effect_type: item.effect_type.name().to_string(),
            });
        }
        emitted
    }

    /// 服务端消费一条 `ChatMessage(entity_id, message)` 事件并驱动 `-skip` 计票。
    /// 若全员投票通过且启用 `live_lifecycle`，立即重新生成关卡并开局。
    pub fn handle_server_chat_message(
        &mut self,
        entity_id: u32,
        message: &str,
    ) -> crate::graphwar_game_state_manager::SkipVote {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let is_server = self.gsm_bits.is_server;
        let vote = {
            let mut g = gsm.borrow_mut();
            let v = g.handle_chat_message(&mut self.gsm_bits, state, is_server, entity_id, message);
            let _ = g.take_outbox();
            v
        };
        if vote == crate::graphwar_game_state_manager::SkipVote::AllVoted && self.live_lifecycle {
            self.gsm_setup_and_start_game();
        }
        vote
    }

    /// 使用默认地形与可达性验收条件生成关卡，写入障碍与位置表（并补发完整载荷
    /// `ClearObstacles` / `AddObstacle` / `PosInfo`），随后调用 [`Self::execute_start_game`]。
    pub fn generate_level_and_start_game(
        &mut self,
    ) -> crate::graphwar_game_state_manager::StartGamePlan {
        use std::cell::RefCell;
        use std::rc::Rc;

        use crate::graphwar_event_queue::{GraphwarEventQueue, QueuedEvent};
        use crate::graphwar_level_generator::{GraphwarLevelGenerator, Obstacle};
        use crate::graphwar_obstacle_manager::ObstacleTable;
        use crate::graphwar_path_calculator::GraphwarPathCalculator;
        use crate::graphwar_plane_pos_manager::GraphwarPlanePosManager;
        use crate::graphwar_soldier_manager::{SoldierEvent, SoldierTable};
        use crate::graphwar_target_manager::GraphwarTargetManager;
        use crate::graphwar_team_manager::GraphwarTeamManager;

        let sm = self.get_module::<SoldierTable>();
        let tgt = self.get_module::<GraphwarTargetManager>();
        let tm = self.get_module::<GraphwarTeamManager>();
        let om = self.get_module::<ObstacleTable>();
        let pm = self.get_module::<GraphwarPlanePosManager>();

        let mut soldier_ids: Vec<u32> = sm
            .borrow()
            .send_all_info_events()
            .into_iter()
            .filter_map(|ev| match ev {
                SoldierEvent::SoldierInfo { first, .. } => Some(first),
                SoldierEvent::EntityRemoved { .. } => None,
            })
            .collect();
        soldier_ids.sort_unstable();
        let mut target_ids: Vec<u32> = tgt.borrow().targets().collect();
        target_ids.sort_unstable();

        let scratch_queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let scratch_pos = GraphwarPlanePosManager::new(scratch_queue);
        let mut generated_obstacles: Vec<Obstacle> = Vec::new();
        {
            let teams = tm.borrow();
            let mut obstacles = om.borrow_mut();
            let scratch_pos_ref = scratch_pos.borrow();
            let mut next_u64 = || self.level_rng.next_u64();
            let _ = GraphwarLevelGenerator.generate_level_custom(
                &soldier_ids,
                &target_ids,
                &teams,
                &scratch_pos_ref,
                &mut obstacles,
                &mut next_u64,
                |obs, next| {
                    obs.clear_obstacles();
                    let terrain = GraphwarLevelGenerator.generate_terrain(next, 5);
                    for o in &terrain {
                        obs.add_obstacle(o.x, o.y, o.r);
                    }
                    generated_obstacles = terrain;
                },
                |pos, obs| {
                    let paths = GraphwarPathCalculator::calculate_paths(pos, obs);
                    let team1: Vec<u32> = soldier_ids
                        .iter()
                        .copied()
                        .filter(|&id| teams.get_team(id) == Some(GraphwarTeam::Team1))
                        .collect();
                    let team2: Vec<u32> = soldier_ids
                        .iter()
                        .copied()
                        .filter(|&id| teams.get_team(id) == Some(GraphwarTeam::Team2))
                        .collect();
                    for (&id, reachable) in &paths {
                        let opponents = match teams.get_team(id) {
                            Some(GraphwarTeam::Team1) => &team2,
                            Some(GraphwarTeam::Team2) => &team1,
                            None => continue,
                        };
                        if opponents.iter().any(|other| !reachable.contains(other)) {
                            return false;
                        }
                    }
                    if team1.len() == team2.len() {
                        let count = |ids: &[u32]| -> u32 {
                            ids.iter()
                                .filter_map(|id| paths.get(id))
                                .map(|reachable| {
                                    ids.iter().filter(|id| reachable.contains(id)).count() as u32
                                })
                                .fold(0u32, u32::wrapping_add)
                        };
                        let a = count(&team1);
                        let b = count(&team2);
                        if a.abs_diff(b) > a.max(b) / 100 {
                            return false;
                        }
                    }
                    true
                },
            );
            let _ = obstacles.take_outbox();
        }

        self.emit(QueuedEvent::ClearObstacles);
        for o in &generated_obstacles {
            self.emit(QueuedEvent::AddObstacle {
                pos_x: o.x,
                pos_y: o.y,
                radius: o.r,
            });
        }

        let placed = scratch_pos.borrow().positions_sorted();
        {
            let pos_mgr = pm.borrow();
            pos_mgr
                .data
                .lock()
                .expect("position data poisoned")
                .positions
                .clear();
            for (entity_id, coords) in placed {
                pos_mgr.set_position(entity_id, coords);
                let payload = QueuedEvent::PosInfo {
                    entity_id,
                    pos_x: coords[0],
                    pos_y: coords[1],
                    radius: coords[2],
                };
                let mut q = self.event_queue.borrow_mut();
                if !q.upgrade_last_tag_only(Event::PosInfo, payload.clone()) {
                    q.add_payload_event(payload);
                }
            }
        }

        self.execute_start_game()
    }

    /// 在容器全部真实管理器上执行 [`crate::game::GraphwarGameStateManager::start_game`]，
    /// 并按原版顺序向共享 `GraphwarEventQueue` 发布完整载荷事件流。
    pub fn execute_start_game(&mut self) -> crate::graphwar_game_state_manager::StartGamePlan {
        use crate::graphwar_event_queue::QueuedEvent;

        let current_tick = self.tick_handler_get_current_tick();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let pm = self.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        let tgt = self.get_module::<crate::graphwar_target_manager::GraphwarTargetManager>();
        let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
        let lm = self.get_module::<crate::graphwar_life_manager::LifeState>();
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        let mm = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        let turns = self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>();

        // 暂存 `GraphwarFunctionManager::set_function` 的直推事件，保持与二进制一致的发射顺序。
        let prev_buffering = self.event_queue.borrow().is_buffering();
        self.event_queue.borrow_mut().set_buffering(true);
        let plan = {
            let mut g = gsm.borrow_mut();
            let p = pm.borrow();
            let s = sm.borrow();
            let tg = tgt.borrow();
            let t = tm.borrow();
            let mut l = lm.borrow_mut();
            let mut f = fm.borrow_mut();
            let m = mm.borrow();
            let mut tr = turns.borrow_mut();
            let plan = g.start_game(
                &mut self.gsm_bits,
                &p,
                &s,
                &tg,
                &t,
                &mut l,
                &mut f,
                &m,
                &mut tr,
                current_tick,
            );
            let _ = g.take_outbox();
            plan
        };
        self.event_queue.borrow_mut().set_buffering(prev_buffering);

        self.emit(QueuedEvent::NewConnection {
            connection_id: plan.sync_connection_id,
        });
        self.emit(QueuedEvent::ConnectionRemoved {
            connection_id: plan.sync_connection_id,
            reason: None,
        });
        for &entity_id in &plan.alive_entities {
            self.emit(QueuedEvent::LifeInfo {
                entity_id,
                alive: true,
            });
        }
        self.event_queue.borrow_mut().flush_staged();
        self.emit(QueuedEvent::TurnCountInfo { turn_count: 0 });
        self.emit(QueuedEvent::GameNameInfo {
            game_name: plan.game_name.clone(),
        });
        for &(player_id, soldier_id) in &plan.announced_turns {
            self.emit(QueuedEvent::TurnInfo {
                player_id,
                soldier_id,
            });
        }
        self.emit(QueuedEvent::EndOfTurnInfo {
            end_of_turn_tick: plan.end_of_turn_tick.unwrap_or(0),
            time_mode: plan.time_mode.as_str().to_string(),
        });
        self.emit(QueuedEvent::GameStateInfo {
            game_state: GameState::WaitingForFunctions.as_str().to_string(),
        });

        plan
    }

    /// 在容器全部真实管理器上执行 [`crate::game::GraphwarGameStateManager::fire_functions_on_container`]，
    /// 按原版顺序发布 `GameStateInfo(CalculatingResults)`、`FunctionFire`、`FunctionInfo`、
    /// `FunctionPoints` 及 `GameStateInfo(SynchronizingResults)`（或空结算时直推 `execute_results` 事件）。
    pub fn execute_fire_functions(
        &mut self,
    ) -> crate::graphwar_game_state_manager::FireFunctionsPlan {
        use crate::graphwar_event_queue::QueuedEvent;

        let current_tick = self.tick_handler_get_current_tick();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let turns = self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>();
        let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
        let pos = self.get_module::<crate::graphwar_plane_pos_manager::GraphwarPlanePosManager>();
        let om = self.get_module::<crate::graphwar_obstacle_manager::ObstacleTable>();
        let lm = self.get_module::<crate::graphwar_life_manager::LifeState>();
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        let mm = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        let eem =
            self.get_module::<crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager>();
        let em = self.get_module::<crate::graphwar_effect_manager::GraphwarEffectManager>();

        let prev_buffering = self.event_queue.borrow().is_buffering();
        self.event_queue.borrow_mut().set_buffering(true);
        let plan = {
            let mut g = gsm.borrow_mut();
            let tr = turns.borrow();
            let t = tm.borrow();
            let p = pos.borrow();
            let mut o = om.borrow_mut();
            let mut l = lm.borrow_mut();
            let mut f = fm.borrow_mut();
            let m = mm.borrow();
            let ee = eem.borrow();
            let mut e = em.borrow_mut();
            let plan = g.fire_functions_on_container(
                &mut self.gsm_bits,
                current_tick,
                &tr,
                &t,
                &p,
                &mut o,
                &mut l,
                &mut f,
                &m,
                &ee,
                &mut e,
            );
            let _ = g.take_outbox();
            plan
        };
        self.event_queue.borrow_mut().set_buffering(prev_buffering);

        self.emit(QueuedEvent::GameStateInfo {
            game_state: GameState::CalculatingResults.as_str().to_string(),
        });
        for &soldier_id in &plan.flushed_fires {
            self.emit(QueuedEvent::FunctionFire { soldier_id });
        }
        self.event_queue.borrow_mut().flush_staged();

        if let Some(ref exec) = plan.executed_immediately {
            self.emit_execute_results_plan(exec);
        } else {
            self.emit(QueuedEvent::GameStateInfo {
                game_state: GameState::SynchronizingResults.as_str().to_string(),
            });
        }

        plan
    }

    /// 在容器全部真实管理器上执行 [`crate::game::GraphwarGameStateManager::execute_results_on_container`]，
    /// 消费 `gsm_bits.shot_results` 并广播 `FunctionActive`、`EffectInfo`、`QueueDestroyObstacle`、
    /// `LifeQueuedDeath` 与 `GameStateInfo(ExecutingResults)`。
    pub fn execute_results_now(
        &mut self,
    ) -> crate::graphwar_game_state_manager::ExecuteResultsPlan {
        let current_tick = self.tick_handler_get_current_tick();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        let om = self.get_module::<crate::graphwar_obstacle_manager::ObstacleTable>();
        let lm = self.get_module::<crate::graphwar_life_manager::LifeState>();
        let pos = self.get_module::<crate::graphwar_plane_pos_manager::GraphwarPlanePosManager>();
        let eem =
            self.get_module::<crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager>();
        let em = self.get_module::<crate::graphwar_effect_manager::GraphwarEffectManager>();

        let plan = {
            let mut g = gsm.borrow_mut();
            let mut f = fm.borrow_mut();
            let mut o = om.borrow_mut();
            let mut l = lm.borrow_mut();
            let p = pos.borrow();
            let ee = eem.borrow();
            let mut e = em.borrow_mut();
            let plan = g.execute_results_on_container(
                &mut self.gsm_bits,
                current_tick,
                &mut f,
                &mut o,
                &mut l,
                &p,
                &ee,
                &mut e,
            );
            let _ = g.take_outbox();
            plan
        };
        self.emit_execute_results_plan(&plan);
        plan
    }

    fn emit_execute_results_plan(
        &self,
        plan: &crate::graphwar_game_state_manager::ExecuteResultsPlan,
    ) {
        use crate::graphwar_event_queue::QueuedEvent;

        for eff in &plan.effects {
            self.emit(QueuedEvent::EffectInfo {
                effect_id: eff.effect_id,
                pos_x: eff.pos_x,
                pos_y: eff.pos_y,
                effect_type: eff.effect_type.name().to_string(),
                start_tick: eff.start_tick,
            });
        }
        for obs in &plan.destroyed_obstacles {
            self.emit(QueuedEvent::QueueDestroyObstacle {
                pos_x: obs.pos_x,
                pos_y: obs.pos_y,
                radius: obs.radius,
                tick: obs.tick,
            });
        }
        for death in &plan.queued_deaths {
            self.emit(QueuedEvent::LifeQueuedDeath {
                entity_id: death.entity_id,
                tick: death.tick,
            });
        }
        self.emit(QueuedEvent::GameStateInfo {
            game_state: GameState::ExecutingResults.as_str().to_string(),
        });
    }

    fn get_module<M: 'static>(&self) -> std::rc::Rc<std::cell::RefCell<M>> {
        crate::graphwar_module_container::GraphwarModuleContainer::get_module_wk::<M>(&self.modules)
            .and_then(|wk| wk.upgrade())
            .expect("required manager module missing from GraphwarModuleContainer")
    }

    fn emit(&self, event: crate::graphwar_event_queue::QueuedEvent) {
        self.event_queue.borrow_mut().add_payload_event(event);
    }
}

impl ClientRemoteHost for ModuleContainerClientRemoteHost {
    fn stream_write_tick_reply(&mut self, current_tick: u32) {
        self.stream_tick_replies.push(current_tick);
    }

    fn push_event(&mut self, event: ClientQueuedRemoteEvent) {
        let queued = event.to_queued_event();
        self.pushed_client_events.push(event);
        self.emit(queued);
    }

    fn log_diagnostic(&mut self, log: ClientRemoteLog) {
        self.diagnostics.push(log);
    }

    fn is_leader(&mut self, connection_id: u32) -> bool {
        let pm = self.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
        let leader = GraphwarRemoteEventHandler.is_leader(&pm.borrow(), connection_id);
        leader
    }

    fn tick_handler_get_current_tick(&mut self) -> u32 {
        let th = self.get_module::<crate::graphwar_tick_handler::GraphwarTickHandler>();
        let tick = th.borrow().current_tick();
        tick
    }

    fn ban_list_is_connection_banned(&mut self, connection_id: u32) -> bool {
        let bl = self.get_module::<crate::graphwar_ban_list::GraphwarBanList>();
        let banned = bl.borrow().is_connection_banned(connection_id);
        banned
    }

    fn player_get_connection(&mut self, player_id: u32) -> Option<u32> {
        let pm = self.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
        let conn = pm.borrow().connection_of(player_id);
        conn
    }

    fn soldier_get_by_owner(&mut self, owner_id: u32) -> Vec<u32> {
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        let owned = sm.borrow().get_soldiers_from_owner(owner_id);
        owned
    }

    fn gsm_get_state(&mut self) -> GameState {
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let state = gsm.borrow().game_state();
        state
    }

    fn gsm_request_new_player(&mut self, connection_id: u32) -> Option<u32> {
        use crate::graphwar_event_queue::QueuedEvent;

        self.pending_new_player_requests.push(connection_id);
        let state = self.gsm_get_state();
        let forced_id = self.next_new_player_id.take();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let pm = self.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
        let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
        let cm = self.get_module::<crate::graphwar_color_manager::GraphwarColorManager>();
        let plan = {
            let mut g = gsm.borrow_mut();
            let mut p = pm.borrow_mut();
            let mut t = tm.borrow_mut();
            let mut c = cm.borrow_mut();
            let plan = g.request_new_player_with_id(
                &mut self.gsm_bits,
                state,
                &mut p,
                &mut t,
                &mut c,
                connection_id,
                forced_id,
                &mut self.color_rng,
            );
            let _ = g.take_outbox();
            let _ = p.take_outbox();
            let _ = t.take_outbox();
            let _ = c.take_outbox();
            plan
        };
        let plan = plan?;
        self.emit(QueuedEvent::PlayerInfo {
            player_id: plan.player_id,
            connection_id: plan.connection_id,
        });
        self.emit(QueuedEvent::TeamInfo {
            entity_id: plan.player_id,
            team: team_wire_name(plan.team).to_string(),
        });
        self.emit(QueuedEvent::ColorInfo {
            entity_id: plan.player_id,
            r: plan.color.color.r,
            g: plan.color.color.g,
            b: plan.color.color.b,
        });
        Some(plan.player_id)
    }

    fn gsm_add_soldier_to_player(&mut self, player_id: u32) {
        use crate::graphwar_event_queue::QueuedEvent;

        self.pending_add_soldier_requests.push(player_id);
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        let eem =
            self.get_module::<crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager>();
        let plan = {
            let mut g = gsm.borrow_mut();
            let mut s = sm.borrow_mut();
            let mut t = tm.borrow_mut();
            let mut gr = gm.borrow_mut();
            let mut ee = eem.borrow_mut();
            let plan = g.add_soldier_to_player(
                &mut self.gsm_bits,
                &mut s,
                &mut t,
                &mut gr,
                &mut ee,
                player_id,
            );
            let _ = g.take_outbox();
            let _ = s.take_outbox();
            let _ = t.take_outbox();
            let _ = gr.take_outbox();
            let _ = ee.take_outbox();
            plan
        };
        let Some(plan) = plan else {
            return;
        };
        self.emit(QueuedEvent::SoldierInfo {
            soldier_id: plan.soldier_id,
            player_id: plan.player_id,
        });
        if let Some(team) = plan.team {
            self.emit(QueuedEvent::TeamInfo {
                entity_id: plan.soldier_id,
                team: team_wire_name(team).to_string(),
            });
        }
        if let Some(skin) = plan.skin {
            self.emit(QueuedEvent::SkinGraphicsInfo {
                entity_id: plan.soldier_id,
                graphics_str: skin,
            });
        }
        if let Some(face) = plan.face {
            self.emit(QueuedEvent::FaceGraphicsInfo {
                entity_id: plan.soldier_id,
                graphics_str: face,
            });
        }
        if let Some(hat) = plan.hat {
            self.emit(QueuedEvent::HatGraphicsInfo {
                entity_id: plan.soldier_id,
                graphics_str: hat,
            });
        }
        self.emit(QueuedEvent::EntityEffectInfo {
            entity_id: plan.soldier_id,
            effect_type: plan.entity_effect.name().to_string(),
        });
    }

    fn gsm_request_change_team(&mut self, player_id: u32) {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
        let cm = self.get_module::<crate::graphwar_color_manager::GraphwarColorManager>();
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        let plan = {
            let mut g = gsm.borrow_mut();
            let mut t = tm.borrow_mut();
            let mut c = cm.borrow_mut();
            let s = sm.borrow();
            let plan = g.request_change_team(state, &mut t, &mut c, &s, player_id, &mut self.color_rng);
            let _ = g.take_outbox();
            let _ = t.take_outbox();
            let _ = c.take_outbox();
            plan
        };
        if let Some(to) = plan.to {
            let team_name = team_wire_name(to).to_string();
            self.emit(crate::graphwar_event_queue::QueuedEvent::TeamInfo {
                entity_id: player_id,
                team: team_name.clone(),
            });
            if let Some(color_info) = plan.color {
                self.emit(crate::graphwar_event_queue::QueuedEvent::ColorInfo {
                    entity_id: player_id,
                    r: color_info.color.r,
                    g: color_info.color.g,
                    b: color_info.color.b,
                });
            }
            for soldier_id in plan.soldiers {
                self.emit(crate::graphwar_event_queue::QueuedEvent::TeamInfo {
                    entity_id: soldier_id,
                    team: team_name.clone(),
                });
            }
        }
    }

    fn gsm_request_remove_player(&mut self, player_id: u32) {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let pm = self.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
        let outcome = {
            let mut g = gsm.borrow_mut();
            let p = pm.borrow();
            let out = g.request_remove_player(&mut self.gsm_bits, state, &p, player_id);
            let _ = g.take_outbox();
            out
        };
        if outcome.ban.is_some() {
            self.emit(crate::graphwar_event_queue::QueuedEvent::TagOnly(
                Event::BanConnectionRequest,
            ));
        }
        if outcome.events.contains(&Event::EntityRemoved) {
            self.emit(crate::graphwar_event_queue::QueuedEvent::EntityRemoved {
                entity_id: player_id,
            });
        }
    }

    fn gsm_remove_soldier_from_player(&mut self, player_id: u32) {
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        let removed_id = {
            let mut g = gsm.borrow_mut();
            let s = sm.borrow();
            let before = self.gsm_bits.removed_entities.len();
            let _ = g.remove_soldier_from_player(&mut self.gsm_bits, &s, player_id);
            let _ = g.take_outbox();
            if self.gsm_bits.removed_entities.len() > before {
                self.gsm_bits.removed_entities.last().copied()
            } else {
                None
            }
        };
        if let Some(entity_id) = removed_id {
            self.emit(crate::graphwar_event_queue::QueuedEvent::EntityRemoved { entity_id });
        }
    }

    fn gsm_request_axis_mode_change(&mut self) {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let mm = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        let next = {
            let mut g = gsm.borrow_mut();
            let mut m = mm.borrow_mut();
            let evs = g.request_axis_mode_change(state, &mut m);
            let _ = g.take_outbox();
            (!evs.is_empty()).then_some(m.axis_mode)
        };
        if let Some(mode) = next {
            self.emit(crate::graphwar_event_queue::QueuedEvent::AxisModeInfo {
                axis_mode: mode.as_str().to_string(),
            });
        }
    }

    fn gsm_request_function_mode_change(&mut self) {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let mm = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        let next = {
            let mut g = gsm.borrow_mut();
            let mut m = mm.borrow_mut();
            let evs = g.request_function_mode_change(state, &mut m);
            let _ = g.take_outbox();
            (!evs.is_empty()).then_some(m.function_mode)
        };
        if let Some(mode) = next {
            self.emit(crate::graphwar_event_queue::QueuedEvent::FunctionModeInfo {
                function_mode: mode.as_str().to_string(),
            });
        }
    }

    fn gsm_request_turn_mode_change(&mut self) {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let tm = self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>();
        let next = {
            let mut g = gsm.borrow_mut();
            let mut t = tm.borrow_mut();
            let evs = g.request_turn_mode_change(state, &mut t);
            let _ = g.take_outbox();
            let _ = t.take_outbox();
            (!evs.is_empty()).then_some(t.get_turn_mode())
        };
        if let Some(mode) = next {
            self.emit(crate::graphwar_event_queue::QueuedEvent::TurnModeInfo {
                turn_mode: mode.as_str().to_string(),
            });
        }
    }

    fn gsm_request_time_mode_change(&mut self) {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let mm = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        let next = {
            let mut g = gsm.borrow_mut();
            let mut m = mm.borrow_mut();
            let evs = g.request_time_mode_change(state, &mut m);
            let _ = g.take_outbox();
            (!evs.is_empty()).then_some(m.time_mode)
        };
        if let Some(mode) = next {
            self.emit(crate::graphwar_event_queue::QueuedEvent::TimeModeInfo {
                time_mode: mode.as_str().to_string(),
            });
        }
    }

    fn gsm_set_name(&mut self, game_name: String) {
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        {
            let mut g = gsm.borrow_mut();
            let _ = g.set_name(&game_name);
            let _ = g.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::GameNameInfo { game_name });
    }

    fn gsm_setup_and_start_game(&mut self) {
        use crate::graphwar_soldier_manager::SoldierEvent;

        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        let tgt = self.get_module::<crate::graphwar_target_manager::GraphwarTargetManager>();
        let soldier_ids: Vec<u32> = sm
            .borrow()
            .send_all_info_events()
            .into_iter()
            .filter_map(|ev| match ev {
                SoldierEvent::SoldierInfo { first, .. } => Some(first),
                SoldierEvent::EntityRemoved { .. } => None,
            })
            .collect();
        let target_ids: Vec<u32> = tgt.borrow().targets().collect();
        let ok = gsm.borrow().setup_and_start_game(
            &self.gsm_bits,
            &tm.borrow(),
            &soldier_ids,
            &target_ids,
        );
        self.setup_and_start_results.push(ok);
        if ok && self.live_lifecycle {
            let _ = self.generate_level_and_start_game();
        }
    }

    fn gsm_request_fire_function(&mut self, player_id: u32) {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        let plan = {
            let mut g = gsm.borrow_mut();
            let s = sm.borrow();
            let p = g.request_fire_function(&mut self.gsm_bits, state, &s, player_id);
            let _ = g.take_outbox();
            p
        };
        for soldier_id in plan.fired {
            self.emit(crate::graphwar_event_queue::QueuedEvent::FunctionFire { soldier_id });
        }
        if plan.auto_fire {
            self.auto_fire_triggers += 1;
            if self.live_lifecycle {
                let _ = self.execute_fire_functions();
            }
        }
    }

    fn gsm_request_update_function(&mut self, player_id: u32, function: &str) {
        self.pending_function_updates
            .push((player_id, function.to_string()));
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let turns = self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>();
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        let mut g = gsm.borrow_mut();
        let tr = turns.borrow();
        let s = sm.borrow();
        let mut f = fm.borrow_mut();
        let _ = g.request_update_function(state, &tr, &s, &mut f, player_id, function);
        let _ = g.take_outbox();
    }

    fn gsm_sync_waiting_retain_and_is_empty(&mut self, connection_id: u32) -> bool {
        self.gsm_bits.sync_waiting.retain(|&c| c != connection_id);
        self.gsm_bits.sync_waiting.is_empty()
    }

    fn gsm_execute_results(&mut self) {
        self.execute_results_triggers += 1;
        let _ = self.execute_results_now();
    }

    fn gsm_set_lock(&mut self, lock: bool) {
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        {
            let mut g = gsm.borrow_mut();
            let _ = g.set_lock(&mut self.gsm_bits, lock);
            let _ = g.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::LockInfo { lock });
    }

    fn graphics_set_skin(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        {
            let mut m = gm.borrow_mut();
            let _ = m.set_skin_graphics(entity_id, &graphics_str);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::SkinGraphicsInfo {
            entity_id,
            graphics_str,
        });
    }

    fn graphics_set_face(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        {
            let mut m = gm.borrow_mut();
            let _ = m.set_face_graphics(entity_id, &graphics_str);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::FaceGraphicsInfo {
            entity_id,
            graphics_str,
        });
    }

    fn graphics_set_hat(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        {
            let mut m = gm.borrow_mut();
            let _ = m.set_hat_graphics(entity_id, &graphics_str);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::HatGraphicsInfo {
            entity_id,
            graphics_str,
        });
    }

    fn name_set(&mut self, entity_id: u32, name: String) {
        let nm = self.get_module::<crate::graphwar_name_manager::GraphwarNameManager>();
        {
            let mut m = nm.borrow_mut();
            let _ = m.set_name(entity_id, &name);
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::NameInfo { entity_id, name });
    }

    fn rank_set(&mut self, entity_id: u32, rank: Option<u32>) {
        use crate::graphwar_rank_manager::{GraphwarRankManager, SET_RANK_INSERT};

        let rm = self.get_module::<GraphwarRankManager>();
        {
            let mut m = rm.borrow_mut();
            match rank {
                Some(r) => {
                    let _ = m.set_rank(entity_id, SET_RANK_INSERT, r);
                }
                None => {
                    let _ = m.set_rank(entity_id, 0, 0);
                }
            }
            let _ = m.take_outbox();
        }
        self.emit(crate::graphwar_event_queue::QueuedEvent::RankInfo { entity_id, rank });
    }
}

// ---------------------------------------------------------------------------
// 5. 派发层（T49：从 `src/_scaffold/net_events_class.rs` 搬回本模块）
// ---------------------------------------------------------------------------
//
// # 为什么这段属于本模块
//
// 原版客户端收到服务端广播后进入 `handle_server_remote_event`（Linux `0x3e2830`）。
// `handle_client_remote_event`（Linux `0x3dee00`）反而在服务端处理客户端请求；
// 两侧逐 tag 跳表与真实机器码前缀验收见 `fixtures/remote_dispatch_entries.tsv`。
// 我方历史上把下行广播的局部分派——"一条线上事件落到哪个 manager 的哪个方法"
// ——写在了 `src/_scaffold/net_events_class.rs`（文件头自述"**不是复原物**"），
// 违反 `AGENTS.md` §4「文件名就是证据」。T36 审计（`docs/06-verification.md` (6-86.4)）把这列为第 ④ 处。
//
// # 搬的是什么、没搬什么
//
// * **搬**：[`WireEvent`]（30 个线上变体）、[`WireEvent::tag`] / [`WireEvent::name`]、
//   [`Calls`]、[`dispatch`]（逐事件落点表）、[`parse_team`] 等 6 个"线上字符串 → 判别值"
//   解析器、[`is_bot_skin`]，以及三个接线小工具 `manager` / `drain` / `set_graphics`；
// * **没搬**（留在 scaffold，见台账 `a-*` / `n-05`）：`GwNetEvents` 的 40 个 `#[func]`
//   ——那是 **GDExtension 外壳，原版没有**；`ensure_installed` / `dispatch_installed`
//   ——那是本仓的 thread-local 通道（原版的对象图是 节点→backend→容器，本层没有）。
//
// # 形态差异（诚实登记，别当成逐位复原）
//
// 1. 原版分派体吃 **0x48 字节的 tagged union `Event`**，并在体内内联了大量 setter；
//    本层吃的是解析后的字段（[`WireEvent`]），再调复原 manager 的同名 setter。
// 2. 判别值 → 落点这张表**逐事件档位不同**：`PosInfo` / `NameInfo` / `Skin|Face|HatGraphics` /
//    `EntityEffect` / `EffectInfo` / `EntityRemoved` / `TeamInfo` / `RemoveTeam` / `ColorInfo` /
//    `SoldierInfo` / 三个 `*_mode_info` 是 **观测**（每个 manager 的模块文档都记着自己那几个
//    调用点地址）；`TargetInfo` / `LifeInfo` / `PlayerInfo` / `Function*` 是 **推断**
//    （客户端侧入口没有直接证据）；`FunctionFire` 是 **未知**（有意识不接）。
// 3. 本层用 `KernelBus`（thread-local）取 manager，原版是 `GraphwarBackend +0x220` 的容器
//    ⇒ 本文件**依赖 scaffold 的接线层**（`crate::_scaffold::root_wiring`）。这不是"复原"，
//    是把语义放回它该在的文件之后仍然缺少的对象图（登记在 `docs/06-verification.md` (6-99) 遗留）。

use crate::events::Event;
use crate::graphwar_color_manager::GraphwarColor;
use crate::graphwar_effect_manager::EffectType;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_team_manager::GraphwarTeam;
use crate::graphwar_turn_manager::TurnMode;
use crate::turnstate::GameState;

// ⚠️ 下面这几个只在客户端特性下存在：派发体要取 22 个 manager，靠的是 scaffold 的容器接线
// （原版的对象图是 节点→backend→容器 `GraphwarBackend +0x220`，本层没有）⇒ 这部分是**接线**，
// 不是复原物；关掉 `gdext-bindings` 时本文件的**纯语义**（`WireEvent` / `dispatch_name` 类表 /
// 解析器）照旧可用，`dispatch` 本体不编译。
#[cfg(feature = "gdext-bindings")]
use std::cell::RefCell;
#[cfg(feature = "gdext-bindings")]
use std::rc::Rc;
#[cfg(feature = "gdext-bindings")]
use crate::_scaffold::root_wiring::{kernel_bus, KernelBus, RootWiring};
#[cfg(feature = "gdext-bindings")]
use crate::graphwar_graphics_manager::GraphicsKind;

// ---------------------------------------------------------------------------
// 1. 线上事件（纯 Rust 形态：字段名/顺序照 `protocol.rs::WIRE_SPEC`）
// ---------------------------------------------------------------------------

/// 一条**客户端可能收到**的线上事件。
///
/// 只放客户端真会收到的那一半（服务端 → 客户端）；上行请求（`*Request`）不在这里。
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum WireEvent<'a> {
    /// 5 `{connection_id}`。
    NewConnection { connection_id: i64 },
    /// 13 `{player_id, connection_id}`。
    PlayerInfo { player_id: i64, connection_id: i64 },
    /// 15 `{soldier_id, player_id}`。
    SoldierInfo { soldier_id: i64, player_id: i64 },
    /// 23 `{target_id}`。
    TargetInfo { target_id: i64 },
    /// 24 `{entity_id, team}`。
    TeamInfo { entity_id: i64, team: &'a str },
    /// 25 `{entity_id}`。
    RemoveTeam { entity_id: i64 },
    /// 14 `{entity_id}`。
    EntityRemoved { entity_id: i64 },
    /// 26 `{entity_id, pos_x, pos_y, radius}`。
    PosInfo { entity_id: i64, x: f64, y: f64, radius: f64 },
    /// 27 `{entity_id, alive}`。
    LifeInfo { entity_id: i64, alive: bool },
    /// 28 `{entity_id, tick}`。
    LifeQueuedDeath { entity_id: i64, tick: u32 },
    /// 40 `{pos_x, pos_y, radius}`。
    AddObstacle { x: f64, y: f64, radius: f64 },
    /// 39 `{}`。
    ClearObstacles,
    /// 42 `{pos_x, pos_y, radius, tick}`。
    QueueDestroyObstacle { x: f64, y: f64, radius: f64, tick: i64 },
    /// 41 `{pos_x, pos_y, radius}`。
    DestroyObstacle { x: f64, y: f64, radius: f64 },
    /// 43 `{player_id, soldier_id}`。
    TurnInfo { player_id: i64, soldier_id: i64 },
    /// 47 `{turn_mode}`。
    TurnModeInfo { turn_mode: &'a str },
    /// 45 `{axis_mode}`。
    AxisModeInfo { axis_mode: &'a str },
    /// 46 `{function_mode}`。
    FunctionModeInfo { function_mode: &'a str },
    /// 48 `{time_mode}`。
    TimeModeInfo { time_mode: &'a str },
    /// 51 `{entity_id, graphics_str}`。
    SkinGraphicsInfo { entity_id: i64, graphics_str: &'a str },
    /// 53 `{entity_id, graphics_str}`。
    FaceGraphicsInfo { entity_id: i64, graphics_str: &'a str },
    /// 55 `{entity_id, graphics_str}`。
    HatGraphicsInfo { entity_id: i64, graphics_str: &'a str },
    /// 56 `{entity_id, effect_type}`。
    EntityEffectInfo { entity_id: i64, effect_type: &'a str },
    /// 60 `{entity_id, name}`。
    NameInfo { entity_id: i64, name: &'a str },
    /// 61 `{entity_id, color:{r,g,b}}`。
    ColorInfo { entity_id: i64, r: u8, g: u8, b: u8 },
    /// 33 `{soldier_id}`。
    FunctionFire { soldier_id: i64 },
    /// 35 `{owner_id, function, corrected_function}`。
    FunctionInfo { owner_id: i64, function: &'a str, corrected: &'a str },
    /// 36 `{owner_id, active_tick}`。
    FunctionActive { owner_id: i64, active_tick: i64 },
    /// 37 `{owner_id, start_x, start_y, end_x}`。
    FunctionPoints { owner_id: i64, start_x: f64, start_y: f64, end_x: f64 },
    /// 44 `{effect_id, pos_x, pos_y, effect_type, start_tick}`。
    EffectInfo { effect_id: i64, x: f64, y: f64, effect_type: &'a str, start_tick: i64 },
}

impl WireEvent<'_> {
    /// 线上判别值（`Event::wire_tag()`；`protocol.rs::WIRE_SPEC` 74/74 逐位）。
    pub fn tag(&self) -> u16 {
        match self {
            WireEvent::NewConnection { .. } => Event::NewConnection.wire_tag(),
            WireEvent::PlayerInfo { .. } => Event::PlayerInfo.wire_tag(),
            WireEvent::SoldierInfo { .. } => Event::SoldierInfo.wire_tag(),
            WireEvent::TargetInfo { .. } => Event::TargetInfo.wire_tag(),
            WireEvent::TeamInfo { .. } => Event::TeamInfo.wire_tag(),
            WireEvent::RemoveTeam { .. } => Event::RemoveTeam.wire_tag(),
            WireEvent::EntityRemoved { .. } => Event::EntityRemoved.wire_tag(),
            WireEvent::PosInfo { .. } => Event::PosInfo.wire_tag(),
            WireEvent::LifeInfo { .. } => Event::LifeInfo.wire_tag(),
            WireEvent::LifeQueuedDeath { .. } => Event::LifeQueuedDeath.wire_tag(),
            WireEvent::AddObstacle { .. } => Event::AddObstacle.wire_tag(),
            WireEvent::ClearObstacles => Event::ClearObstacles.wire_tag(),
            WireEvent::QueueDestroyObstacle { .. } => Event::QueueDestroyObstacle.wire_tag(),
            WireEvent::DestroyObstacle { .. } => Event::DestroyObstacle.wire_tag(),
            WireEvent::TurnInfo { .. } => Event::TurnInfo.wire_tag(),
            WireEvent::TurnModeInfo { .. } => Event::TurnModeInfo.wire_tag(),
            WireEvent::AxisModeInfo { .. } => Event::AxisModeInfo.wire_tag(),
            WireEvent::FunctionModeInfo { .. } => Event::FunctionModeInfo.wire_tag(),
            WireEvent::TimeModeInfo { .. } => Event::TimeModeInfo.wire_tag(),
            WireEvent::SkinGraphicsInfo { .. } => Event::SkinGraphicsInfo.wire_tag(),
            WireEvent::FaceGraphicsInfo { .. } => Event::FaceGraphicsInfo.wire_tag(),
            WireEvent::HatGraphicsInfo { .. } => Event::HatGraphicsInfo.wire_tag(),
            WireEvent::EntityEffectInfo { .. } => Event::EntityEffectInfo.wire_tag(),
            WireEvent::NameInfo { .. } => Event::NameInfo.wire_tag(),
            WireEvent::ColorInfo { .. } => Event::ColorInfo.wire_tag(),
            WireEvent::FunctionFire { .. } => Event::FunctionFire.wire_tag(),
            WireEvent::FunctionInfo { .. } => Event::FunctionInfo.wire_tag(),
            WireEvent::FunctionActive { .. } => Event::FunctionActive.wire_tag(),
            WireEvent::FunctionPoints { .. } => Event::FunctionPoints.wire_tag(),
            WireEvent::EffectInfo { .. } => Event::EffectInfo.wire_tag(),
        }
    }

    /// 线上事件名（= `WIRE_SPEC` 的 `name`）。
    pub fn name(&self) -> &'static str {
        match self {
            WireEvent::NewConnection { .. } => "NewConnection",
            WireEvent::PlayerInfo { .. } => "PlayerInfo",
            WireEvent::SoldierInfo { .. } => "SoldierInfo",
            WireEvent::TargetInfo { .. } => "TargetInfo",
            WireEvent::TeamInfo { .. } => "TeamInfo",
            WireEvent::RemoveTeam { .. } => "RemoveTeam",
            WireEvent::EntityRemoved { .. } => "EntityRemoved",
            WireEvent::PosInfo { .. } => "PosInfo",
            WireEvent::LifeInfo { .. } => "LifeInfo",
            WireEvent::LifeQueuedDeath { .. } => "LifeQueuedDeath",
            WireEvent::AddObstacle { .. } => "AddObstacle",
            WireEvent::ClearObstacles => "ClearObstacles",
            WireEvent::QueueDestroyObstacle { .. } => "QueueDestroyObstacle",
            WireEvent::DestroyObstacle { .. } => "DestroyObstacle",
            WireEvent::TurnInfo { .. } => "TurnInfo",
            WireEvent::TurnModeInfo { .. } => "TurnModeInfo",
            WireEvent::AxisModeInfo { .. } => "AxisModeInfo",
            WireEvent::FunctionModeInfo { .. } => "FunctionModeInfo",
            WireEvent::TimeModeInfo { .. } => "TimeModeInfo",
            WireEvent::SkinGraphicsInfo { .. } => "SkinGraphicsInfo",
            WireEvent::FaceGraphicsInfo { .. } => "FaceGraphicsInfo",
            WireEvent::HatGraphicsInfo { .. } => "HatGraphicsInfo",
            WireEvent::EntityEffectInfo { .. } => "EntityEffectInfo",
            WireEvent::NameInfo { .. } => "NameInfo",
            WireEvent::ColorInfo { .. } => "ColorInfo",
            WireEvent::FunctionFire { .. } => "FunctionFire",
            WireEvent::FunctionInfo { .. } => "FunctionInfo",
            WireEvent::FunctionActive { .. } => "FunctionActive",
            WireEvent::FunctionPoints { .. } => "FunctionPoints",
            WireEvent::EffectInfo { .. } => "EffectInfo",
        }
    }
}

// ---------------------------------------------------------------------------
// 2. 分派（纯逻辑、零引擎依赖 —— 单测直接调这里）
// ---------------------------------------------------------------------------

/// 一条事件分派后**实际调到的** manager 方法（按调用顺序，形如 `"name_manager::set_name"`）。
///
/// 这是**自检口**：GDScript 侧拿它证明"事件真的进了哪个 manager 的哪个方法"，不用相信注释；
/// Rust 侧的单测也用它钉住映射表。
pub type Calls = Vec<&'static str>;

/// 把一条事件派发给复原出来的 manager，返回**调到的 manager 方法**。
///
/// 返回空表有两种原因：① 这条事件本来就没有落点（`FunctionFire` / `NewConnection`，见文件头）；
/// ② 内核通道没装（先调 [`ensure_installed`]）。
#[cfg(feature = "gdext-bindings")]
pub fn dispatch(ev: &WireEvent<'_>) -> Calls {
    let Some(bus) = kernel_bus() else {
        return Calls::new();
    };
    let mut calls = Calls::new();
    match *ev {
        WireEvent::NewConnection { .. } => {
            // 原版各 manager 的 `handle_new_connection_event` 是**服务端**侧"整表重播"，
            // 客户端收到这条只记 `connection_id`（界面层 `session.gd` 自己管）。
        }
        WireEvent::PlayerInfo { player_id, connection_id } => {
            if let (Ok(pid), Ok(cid)) = (u32::try_from(player_id), u32::try_from(connection_id)) {
                if let Some(m) = manager(&bus, |w| w.player_manager()) {
                    m.borrow_mut().add_player(pid, cid);
                    drain(&bus, m.borrow_mut().take_outbox());
                    calls.push("player_manager::add_player");
                }
            }
        }
        WireEvent::SoldierInfo { soldier_id, player_id } => {
            if let (Ok(sid), Ok(pid)) = (u32::try_from(soldier_id), u32::try_from(player_id)) {
                if let Some(m) = manager(&bus, |w| w.soldier_manager()) {
                    m.borrow_mut().add_soldier(sid, pid);
                    calls.push("soldier_manager::add_soldier");
                }
            }
        }
        WireEvent::TargetInfo { target_id } => {
            if let Ok(id) = u32::try_from(target_id) {
                if let Some(m) = manager(&bus, |w| w.target_manager()) {
                    m.borrow_mut().add_target(id);
                    calls.push("target_manager::add_target");
                }
            }
        }
        WireEvent::TeamInfo { entity_id, team } => {
            if let (Ok(id), Some(team)) = (u32::try_from(entity_id), parse_team(team)) {
                if let Some(m) = manager(&bus, |w| w.team_manager()) {
                    m.borrow_mut().add_to_team(id, team);
                    calls.push("team_manager::add_to_team");
                }
            }
        }
        WireEvent::RemoveTeam { entity_id } => {
            if let Ok(id) = u32::try_from(entity_id) {
                if let Some(m) = manager(&bus, |w| w.team_manager()) {
                    m.borrow_mut().remove_from_team(id);
                    calls.push("team_manager::remove_from_team");
                }
            }
        }
        WireEvent::EntityRemoved { entity_id } => {
            let Ok(id) = u32::try_from(entity_id) else { return calls };
            let tag = Event::EntityRemoved.wire_tag();
            // 每个 manager 自己都订了 `entity_removed_event`（逐 manager 证据见文件头表）。
            if let Some(slot) = manager(&bus, |w| w.plane_pos_manager()) {
                let inner = Rc::clone(&slot.borrow().0);
                let _ = inner.borrow().handle_entity_removed_event(tag, id);
                calls.push("plane_pos_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.name_manager()) {
                m.borrow_mut().handle_entity_removed_event(id);
                drain(&bus, m.borrow_mut().take_outbox());
                calls.push("name_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.graphics_manager()) {
                m.borrow_mut().handle_entity_removed_event(id);
                drain(&bus, m.borrow_mut().take_outbox());
                calls.push("graphics_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.target_manager()) {
                let _ = m.borrow_mut().handle_entity_removed_event(tag, id);
                calls.push("target_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.entity_effect_manager()) {
                let _ = m.borrow_mut().handle_entity_removed_event(tag, id);
                drain(&bus, m.borrow_mut().take_outbox());
                calls.push("entity_effect_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.life_manager()) {
                let _ = m.borrow_mut().handle_entity_removed_event(tag, id);
                drain(&bus, m.borrow_mut().take_outbox());
                calls.push("life_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.color_manager()) {
                m.borrow_mut().handle_entity_removed_event(id);
                drain(&bus, m.borrow_mut().take_outbox());
                calls.push("color_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.team_manager()) {
                m.borrow_mut().handle_entity_removed_event(id);
                calls.push("team_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.turn_manager()) {
                m.borrow_mut().handle_entity_removed_event(i64::from(id));
                drain(&bus, m.borrow_mut().take_outbox());
                calls.push("turn_manager::handle_entity_removed_event");
            }
        }
        WireEvent::PosInfo { entity_id, x, y, radius } => {
            if let Ok(id) = u32::try_from(entity_id) {
                // `KernelBus::set_position` = `GraphwarPlanePosManager::set_position`（`0x3c64c0`）
                if bus.borrow().set_position(id, [x, y, radius]) {
                    calls.push("plane_pos_manager::set_position");
                }
            }
        }
        WireEvent::LifeInfo { entity_id, alive } => {
            if let Ok(id) = u32::try_from(entity_id) {
                if let Some(m) = manager(&bus, |w| w.life_manager()) {
                    // 原版守卫：实体已在待死亡表时跳过（见 `handle_server_remote_event`）。
                    if !m.borrow().has_pending_entity(id) {
                        m.borrow_mut().set_alive(id, alive);
                        drain(&bus, m.borrow_mut().take_outbox());
                        calls.push("life_manager::set_alive");
                    }
                }
            }
        }
        WireEvent::LifeQueuedDeath { entity_id, tick } => {
            if let Ok(id) = u32::try_from(entity_id) {
                if let Some(m) = manager(&bus, |w| w.life_manager()) {
                    m.borrow_mut().set_queued_death(id, tick);
                    drain(&bus, m.borrow_mut().take_outbox());
                    calls.push("life_manager::set_queued_death");
                }
            }
        }
        WireEvent::AddObstacle { x, y, radius } => {
            if let Some(m) = manager(&bus, |w| w.obstacle_manager()) {
                m.borrow_mut().table.add_obstacle(x, y, radius);
                calls.push("obstacle_manager::add_obstacle");
            }
        }
        WireEvent::ClearObstacles => {
            if let Some(m) = manager(&bus, |w| w.obstacle_manager()) {
                m.borrow_mut().table.clear_obstacles();
                calls.push("obstacle_manager::clear_obstacles");
            }
        }
        WireEvent::QueueDestroyObstacle { x, y, radius, tick } => {
            // T49：原版 `queue_destroy_obstacle`（`0x3f20f0`）的**键就是线上载荷里的 tick**
            // （`0x3f20fe mov ebx,edx`，体内没有 `now + delay`）⇒ 这里把 tick 直接当键传；
            // 负数 tick（线上不会出现）按 0 处理，不 panic。
            let tick = u32::try_from(tick).unwrap_or(0);
            if let Some(m) = manager(&bus, |w| w.obstacle_manager()) {
                m.borrow_mut().table.queue_destroy_obstacle(tick, x, y, radius);
                calls.push("obstacle_manager::queue_destroy_obstacle");
            }
        }
        WireEvent::DestroyObstacle { x, y, radius } => {
            if let Some(m) = manager(&bus, |w| w.obstacle_manager()) {
                m.borrow_mut().table.destroy_obstacle(x, y, radius);
                calls.push("obstacle_manager::destroy_obstacle");
            }
        }
        WireEvent::TurnInfo { player_id, soldier_id } => {
            if let Some(m) = manager(&bus, |w| w.turn_manager()) {
                m.borrow_mut().set_turn(player_id, soldier_id);
                drain(&bus, m.borrow_mut().take_outbox());
                calls.push("turn_manager::set_turn");
            }
        }
        WireEvent::TurnModeInfo { turn_mode } => {
            if let Some(mode) = parse_turn_mode(turn_mode) {
                if let Some(m) = manager(&bus, |w| w.turn_manager()) {
                    m.borrow_mut().set_turn_mode(mode);
                    drain(&bus, m.borrow_mut().take_outbox());
                    calls.push("turn_manager::set_turn_mode");
                }
            }
        }
        WireEvent::AxisModeInfo { axis_mode } => {
            if let Some(mode) = parse_axis_mode(axis_mode) {
                if let Some(m) = manager(&bus, |w| w.mode_manager()) {
                    m.borrow_mut().set_axis_mode(mode);
                    drain(&bus, m.borrow_mut().take_outbox());
                    calls.push("mode_manager::set_axis_mode");
                }
            }
        }
        WireEvent::FunctionModeInfo { function_mode } => {
            if let Some(mode) = parse_function_mode(function_mode) {
                if let Some(m) = manager(&bus, |w| w.mode_manager()) {
                    m.borrow_mut().set_function_mode(mode);
                    drain(&bus, m.borrow_mut().take_outbox());
                    calls.push("mode_manager::set_function_mode");
                }
            }
        }
        WireEvent::TimeModeInfo { time_mode } => {
            if let Some(mode) = parse_time_mode(time_mode) {
                if let Some(m) = manager(&bus, |w| w.mode_manager()) {
                    m.borrow_mut().set_time_mode(mode);
                    drain(&bus, m.borrow_mut().take_outbox());
                    calls.push("mode_manager::set_time_mode");
                }
            }
        }
        WireEvent::SkinGraphicsInfo { entity_id, graphics_str } => {
            if set_graphics(&bus, GraphicsKind::Skin, entity_id, graphics_str) {
                calls.push("graphics_manager::set_skin_graphics");
            }
            // `GraphwarGameStateManager::handle_graphics_info`（`0x4741a0`）的副作用：
            // `SkinGraphicsInfo{bot_*}` ⇒ 登记 `AshEffect`（`0x4aa464`，判别值 3）。
            if is_bot_skin(graphics_str) {
                if let (Ok(id), Some(m)) =
                    (u32::try_from(entity_id), manager(&bus, |w| w.entity_effect_manager()))
                {
                    m.borrow_mut().add_entity_effect(id, EffectType::Ash);
                    drain(&bus, m.borrow_mut().take_outbox());
                    calls.push("entity_effect_manager::add_entity_effect(Ash)");
                }
            }
        }
        WireEvent::FaceGraphicsInfo { entity_id, graphics_str } => {
            if set_graphics(&bus, GraphicsKind::Face, entity_id, graphics_str) {
                calls.push("graphics_manager::set_face_graphics");
            }
        }
        WireEvent::HatGraphicsInfo { entity_id, graphics_str } => {
            if set_graphics(&bus, GraphicsKind::Hat, entity_id, graphics_str) {
                calls.push("graphics_manager::set_hat_graphics");
            }
        }
        WireEvent::EntityEffectInfo { entity_id, effect_type } => {
            if let (Ok(id), Some(kind)) = (u32::try_from(entity_id), parse_effect_type(effect_type))
            {
                if let Some(m) = manager(&bus, |w| w.entity_effect_manager()) {
                    m.borrow_mut().add_entity_effect(id, kind);
                    drain(&bus, m.borrow_mut().take_outbox());
                    calls.push("entity_effect_manager::add_entity_effect");
                }
            }
        }
        WireEvent::NameInfo { entity_id, name } => {
            if let Ok(id) = u32::try_from(entity_id) {
                if let Some(m) = manager(&bus, |w| w.name_manager()) {
                    m.borrow_mut().set_name(id, name);
                    drain(&bus, m.borrow_mut().take_outbox());
                    calls.push("name_manager::set_name");
                }
            }
        }
        WireEvent::ColorInfo { entity_id, r, g, b } => {
            if let Ok(id) = u32::try_from(entity_id) {
                if let Some(m) = manager(&bus, |w| w.color_manager()) {
                    m.borrow_mut().set_color(id, GraphwarColor::new(r, g, b));
                    drain(&bus, m.borrow_mut().take_outbox());
                    calls.push("color_manager::set_color");
                }
            }
        }
        WireEvent::FunctionFire { .. } => {
            // **没有落点**（证据缺口，见文件头"为什么 FunctionFire 不硬接"）：不猜。
        }
        WireEvent::FunctionInfo { owner_id, function, corrected } => {
            let _ = corrected; // 修正文本只做交叉证据；token 槽存的是**原始**函数
            if let (Ok(id), Some(m)) =
                (u32::try_from(owner_id), manager(&bus, |w| w.function_manager()))
            {
                let tokens = crate::math_function::parse(function);
                m.borrow_mut().table.set_function(id, tokens);
                drain(&bus, m.borrow_mut().table.take_outbox());
                calls.push("function_manager::set_function");
            }
        }
        WireEvent::FunctionActive { owner_id, active_tick } => {
            if let (Ok(id), Ok(tick)) = (u32::try_from(owner_id), u32::try_from(active_tick)) {
                if let Some(m) = manager(&bus, |w| w.function_manager()) {
                    m.borrow_mut().table.set_function_active_tick(id, tick);
                    drain(&bus, m.borrow_mut().table.take_outbox());
                    calls.push("function_manager::set_function_active_tick");
                }
            }
        }
        WireEvent::FunctionPoints { owner_id, start_x, start_y, end_x } => {
            let _ = end_x; // 终点只给界面画"落点标记"；表里存的是**起点**
            if let Ok(id) = u32::try_from(owner_id) {
                if let Some(m) = manager(&bus, |w| w.function_manager()) {
                    m.borrow_mut().table.set_function_points(id, start_x, start_y);
                    drain(&bus, m.borrow_mut().table.take_outbox());
                    calls.push("function_manager::set_function_points");
                }
            }
        }
        WireEvent::EffectInfo { effect_id, x, y, effect_type, start_tick } => {
            if let (Ok(eid), Some(kind), Ok(tick)) = (
                u32::try_from(effect_id),
                parse_effect_type(effect_type),
                u32::try_from(start_tick),
            ) {
                if let Some(m) = manager(&bus, |w| w.effect_manager()) {
                    m.borrow_mut().add_effect(eid, (x, y), kind, tick);
                    drain(&bus, m.borrow_mut().take_outbox());
                    calls.push("effect_manager::add_effect");
                }
            }
        }
    }
    calls
}

// ---------------------------------------------------------------------------
// 3. 线上字符串 → 判别值（只认**观测到过的**拼写，其余一律 `None`，不猜）
// ---------------------------------------------------------------------------

/// `TeamInfo.team`：`"Team1"` / `"Team2"`（`GraphwarTeam::deserialize` 的变体名，`观测`）。
pub fn parse_team(s: &str) -> Option<GraphwarTeam> {
    match s {
        "Team1" => Some(GraphwarTeam::Team1),
        "Team2" => Some(GraphwarTeam::Team2),
        _ => None,
    }
}

/// `TurnModeInfo.turn_mode`：`"SequentialTurns"` / `"SimultaneousTurns"`（抓包观测到的两个）。
pub fn parse_turn_mode(s: &str) -> Option<TurnMode> {
    match s {
        "SequentialTurns" => Some(TurnMode::SequentialTurns),
        "SimultaneousTurns" => Some(TurnMode::SimultaneousTurns),
        _ => None,
    }
}

/// `AxisModeInfo.axis_mode`：全部 4 个变体由 `tools/wire_enums.py --verify` 逐位确认。
pub fn parse_axis_mode(s: &str) -> Option<AxisMode> {
    match s {
        "NoAxis" => Some(AxisMode::NoAxis),
        "OnlyMain" => Some(AxisMode::OnlyMain),
        "EveryFive" => Some(AxisMode::EveryFive),
        "EveryUnit" => Some(AxisMode::EveryUnit),
        _ => None,
    }
}

/// `FunctionModeInfo.function_mode`：全部 2 个变体由 `tools/wire_enums.py --verify` 逐位确认。
pub fn parse_function_mode(s: &str) -> Option<FunctionMode> {
    match s {
        "NormalFunction" => Some(FunctionMode::NormalFunction),
        "DiffEqFunction" => Some(FunctionMode::DiffEqFunction),
        _ => None,
    }
}

/// `GameStateInfo.game_state`：全部 8 个变体由 `tools/wire_enums.py --verify` 逐位确认。
pub fn parse_game_state(s: &str) -> Option<GameState> {
    GameState::from_str(s)
}

/// `TimeModeInfo.time_mode`：`Timer30s` / `Timer1m` / `Timer2m` / `Timer3m` / `Timer5m` / `TimerInf`
/// （抓包里出现过后四个里的 1m/2m/3m/Inf；30s 与 5m 按 `graphwar_mode_manager::TimeMode` 的变体名补全）。
pub fn parse_time_mode(s: &str) -> Option<TimeMode> {
    match s {
        "Timer30s" => Some(TimeMode::Timer30s),
        "Timer1m" => Some(TimeMode::Timer1m),
        "Timer2m" => Some(TimeMode::Timer2m),
        "Timer3m" => Some(TimeMode::Timer3m),
        "Timer5m" => Some(TimeMode::Timer5m),
        "TimerInf" => Some(TimeMode::TimerInf),
        _ => None,
    }
}

/// `*EffectInfo.effect_type`：serde 变体名 = `EffectType` 变体名 + `Effect`
/// （判别值见 `graphwar_effect_manager` §2；四个名字在抓包/回放里都出现过）。
pub fn parse_effect_type(s: &str) -> Option<EffectType> {
    match s {
        "ExplosionEffect" => Some(EffectType::Explosion),
        "DeathEffect" => Some(EffectType::Death),
        "SparkEffect" => Some(EffectType::Spark),
        "AshEffect" => Some(EffectType::Ash),
        _ => None,
    }
}

/// `bot_` 前缀的皮肤 ⇒ 登记 `AshEffect`（`graphwar_entity_effect_manager` §6.1，**逐位**）。
pub fn is_bot_skin(s: &str) -> bool {
    s.len() > 4 && s.starts_with("bot_")
}

// ---------------------------------------------------------------------------
// 4. 小工具（取 manager / 搬 outbox）
// ---------------------------------------------------------------------------

/// 从内核通道里按类型取一个 manager（`Rc` 克隆出来，借用只活在这一次调用里）。
#[cfg(feature = "gdext-bindings")]
fn manager<T: 'static, F>(bus: &Rc<RefCell<KernelBus>>, get: F) -> Option<Rc<RefCell<T>>>
where
    F: Fn(&RootWiring) -> Option<Rc<RefCell<T>>>,
{
    let borrowed = bus.borrow();
    get(borrowed.wiring())
}

/// 把 manager 发出的事件搬进那条**共享队列**（原版 manager 拿到的就是同一个 `Rc`）。
#[cfg(feature = "gdext-bindings")]
fn drain(bus: &Rc<RefCell<KernelBus>>, events: Vec<Event>) {
    if events.is_empty() {
        return;
    }
    let queue = bus.borrow().queue();
    let mut q = queue.borrow_mut();
    for ev in events {
        q.add_event(ev);
    }
}

#[cfg(feature = "gdext-bindings")]
fn set_graphics(
    bus: &Rc<RefCell<KernelBus>>,
    kind: GraphicsKind,
    entity_id: i64,
    name: &str,
) -> bool {
    let Ok(id) = u32::try_from(entity_id) else { return false };
    bus.borrow().set_graphics(kind, id, name)
}

// ---------------------------------------------------------------------------
// 6. 单测（T114）
// ---------------------------------------------------------------------------

#[cfg(test)]
mod leader_tests {
    use super::*;
    use crate::graphwar_player_manager::GraphwarPlayerManager;

    /// 空表：**恒 false** —— 这是原版 `test r14,r14 / setne cl`（x86 `0x3e5a20`）那一条，
    /// arm64 同一条是 `cmp x20,#0` + `ccmp w21,w19,#0,ne` + `cset w0,eq`。
    #[test]
    fn an_empty_player_table_has_no_leader() {
        let mgr = GraphwarPlayerManager::new();
        for conn in [0u32, 1, 7, u32::MAX] {
            assert!(!GraphwarRemoteEventHandler.is_leader(&mgr, conn), "conn = {conn}");
        }
    }

    /// 单人局：那个人就是 leader（`cmovb` 的初值就是第一个命中的槽）。
    #[test]
    fn a_single_player_is_the_leader() {
        let mut mgr = GraphwarPlayerManager::new();
        let _ = mgr.add_player(233, 7042);
        assert!(GraphwarRemoteEventHandler.is_leader(&mgr, 7042));
        assert!(!GraphwarRemoteEventHandler.is_leader(&mgr, 7041));
        assert!(!GraphwarRemoteEventHandler.is_leader(&mgr, 7043));
        let _ = mgr.take_outbox();
    }

    /// 多人局：**只有连接 id 最小的那个是 leader**（`0x3e59dd cmovb` 的取小）。
    ///
    /// 注意入参是 **connection_id（表的 value）**，不是 player_id（表的 key）：
    /// 桶里取的是第 2 个 u32（x86 `[r8-4]`），而表的 (key,value) 次序已在
    /// `src/graphwar_player_manager.rs` 复原为 `(player_id, connection_id)`。
    #[test]
    fn only_the_smallest_connection_id_is_the_leader() {
        let mut mgr = GraphwarPlayerManager::new();
        let _ = mgr.add_player(233, 704); // player 233 → conn 704
        mgr.add_player(11, 5);
        mgr.add_player(7, 900);
        let _ = mgr.take_outbox();
        // 最小值 5 那条
        assert!(GraphwarRemoteEventHandler.is_leader(&mgr, 5));
        // 其它连接都不是（即使是别的玩家自己的 connection_id）
        for conn in [704u32, 900, 4, 6, 901] {
            assert!(!GraphwarRemoteEventHandler.is_leader(&mgr, conn), "conn = {conn}");
        }
        // 反面对照：把 player_id 当入参也不行（704 是 conn 但也可能是别人的 player id 量级）
        let _ = mgr.add_player(704, 3); // 现在最小 conn = 3
        let _ = mgr.take_outbox();
        assert!(GraphwarRemoteEventHandler.is_leader(&mgr, 3));
        assert!(!GraphwarRemoteEventHandler.is_leader(&mgr, 5), "被 3 顶掉了");
        assert!(!GraphwarRemoteEventHandler.is_leader(&mgr, 704), "704 是 player id 不是最小 conn");
    }

    /// 与 `Match::request_remove_player` 里那段 min 扫描**同一语义**（交叉对照）。
    ///
    /// T111 落 `0x475590` 时的注释写着"最小值 = leader"，但当时 `is_leader` 只有登记、
    /// 没有函数体 ⇒ 那条只能算"同源推断"。本轮两条都在，可以真的对一次：
    /// 同表同连接 id 下，`is_leader` 为真 ⟺ `request_remove_player` **不发**那条 72。
    #[test]
    fn agrees_with_request_remove_player_min_scan() {
        use crate::events::Event;
        use crate::game::Match;
        use crate::graphwar_game_state_manager::ManagerBytes;
        use crate::server::RoomState;
        use crate::turnstate::GameState;

        fn room(name: &str) -> RoomState {
            RoomState {
                room_name: name.into(),
                game_state: "Setup".into(),
                axis_mode: "XY".into(),
                function_mode: "NormalFunction".into(),
                turn_mode: "SequentialTurns".into(),
                time_mode: "Timer1m".into(),
            }
        }
        let mut mgr = GraphwarPlayerManager::new();
        let _ = mgr.add_player(1, 10); // player 1 → conn 10
        let _ = mgr.add_player(2, 20);
        let _ = mgr.add_player(3, 30);
        let _ = mgr.take_outbox();
        let min_conn = *mgr.players.values().min().unwrap();
        assert_eq!(min_conn, 10, "最小值 10 落在连接 10 上");

        // leader 那一方：is_leader 真 ⇒ request_remove_player **不发** 72
        assert!(GraphwarRemoteEventHandler.is_leader(&mgr, 10));
        let mut m = Match::new(room("gw2"), vec![], vec![], (0, 0));
        let mut bits = ManagerBytes::default();
        let req = m.request_remove_player(&mut bits, GameState::Setup, &mgr, 1);
        assert!(req.ban.is_none(), "leader 不该被踢");
        assert_eq!(req.events, vec![Event::EntityRemoved], "但 14 照发（无条件）");

        // 非 leader：is_leader 假 ⇒ request_remove_player 发 72 且载荷 = (自己的 conn, 最小 conn)
        assert!(!GraphwarRemoteEventHandler.is_leader(&mgr, 20));
        let mut m2 = Match::new(room("gw2"), vec![], vec![], (0, 0));
        let mut bits2 = ManagerBytes::default();
        let req2 = m2.request_remove_player(&mut bits2, GameState::Setup, &mgr, 2);
        assert_eq!(req2.ban, Some((20, 10)));
        assert_eq!(req2.events, vec![Event::BanConnectionRequest, Event::EntityRemoved]);
    }
}
