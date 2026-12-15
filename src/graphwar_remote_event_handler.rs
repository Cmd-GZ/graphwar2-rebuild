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
//! `src/_scaffold/remote.rs`。演示用的 `WireEvent` 仅承载调试界面字段。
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

use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use std::rc::Weak;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::_scaffold::remote::{
    ClientRequestContext, ServerResponse, ServerResponseContext, StreamRequest,
};
pub use crate::_scaffold::remote::{
    assemble_remote_modules, assemble_server_remote_modules, ClientRemoteHost,
    ModuleContainerClientRemoteHost, ModuleContainerRemoteHost, ServerRemoteHost,
};

/// 原版模块名（arm64 `.symtab` 里的 `graphwarrust::graphwar_remote_event_handler`）。
pub const MODULE: &str = "graphwar_remote_event_handler";

/// `panic::Location` 里逐字节出现的源文件名 —— 与上面 `MODULE` 同名，这就是
/// `AGENTS.md` §1.4 说的"文件名就是证据"的物证侧（台账判据直接读这个字面量）。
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

/// 〔观测〕LockRequest 把最后一个参数原样传给 is_leader，再转给 get_module_wk。
/// 〔推断〕以关联函数表达。仅凭调用形态无法断定原源码有独立的 8 字节对象。
pub struct GraphwarRemoteEventHandler;

impl GraphwarRemoteEventHandler {
    /// Linux 0x3e5910。0x3e591a 调用 0x46d8c0，失败在 135:103 unwrap。
    /// 136:40 共享借用玩家表。0x3e59dd 用无符号比较取最小连接号，空表没有房主。
    pub fn is_leader(modules: &Weak<RefCell<GraphwarModuleContainer>>, connection_id: u32) -> bool {
        let manager = GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(modules).unwrap();
        let manager = manager.borrow();
        manager.players.values().copied().min() == Some(connection_id)
    }

    /// 原版 `GraphwarRemoteEventHandler::handle_server_remote_event`（服务端 → 客户端下行分派）：
    /// 覆盖全部 **41 条显式事件臂** 与 **33 条默认诊断臂**（总计 74 个 `GraphwarEvent` 判别值）。
    ///
    /// 〔观测〕Linux 133 个场景记录在 `fixtures/remote_dispatch_truth.jsonl`。
    /// 各端默认诊断逐字节复核见 `tools/remote_platforms.py`。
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
    /// Linux 0x3e2830 接收完整事件、共享队列与模块弱引用，Windows 0x131011 同形。
    pub fn handle_server_remote_event(
        event: GraphwarEvent,
        event_queue: &Rc<RefCell<crate::graphwar_event_queue::GraphwarEventQueue>>,
        modules: &Weak<RefCell<GraphwarModuleContainer>>,
    ) {
        let mut host = ServerResponse { event_queue, modules };
        Self::dispatch_server_response(event, &mut host);
    }

    /// 实时与离线共用这张表。返回值只供演示入口判断是否写入函数或障碍。
    pub fn dispatch_server_response<H: ServerRemoteHost>(event: GraphwarEvent, host: &mut H) -> bool {
        match event {
            GraphwarEvent::TickReply(ge::TickReplyEvent { current_tick }) => {
                let state = host.gsm_get_state();
                if tick_reply_updates_tick(state) {
                    host.tick_handler_set_current_tick(current_tick);
                }
            }
            GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id }) => {
                host.push_event(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent {
                    connection_id,
                }));
            }
            GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent { connection_id: _, reason }) => {
                host.gsm_set_state(GameState::Disconnected);
                host.log_connection_removed(reason.as_deref());
                host.gsm_set_disconnection_reason(reason);
            }
            GraphwarEvent::BotAdded(ge::BotAddedEvent { connection_id: _, player_id, level }) => {
                let (elite_count, per_slot_individuals, limit) = bot_difficulty_params(level);
                host.computer_player_add(player_id, level, elite_count, per_slot_individuals, limit);
            }
            GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent { player_id, connection_id }) => {
                host.player_add(player_id, connection_id);
            }
            GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) => {
                host.push_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }));
            }
            GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent { soldier_id, player_id }) => {
                host.soldier_add(soldier_id, player_id);
            }
            GraphwarEvent::TargetInfo(ge::TargetInfoEvent { target_id }) => {
                host.target_add(target_id);
            }
            GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id, team }) => {
                host.team_add(entity_id, team);
            }
            GraphwarEvent::RemoveTeam(ge::RemoveTeamEvent { entity_id }) => {
                host.team_remove(entity_id);
            }
            GraphwarEvent::PosInfo(ge::PosInfoEvent { entity_id, pos_x, pos_y, radius }) => {
                host.plane_pos_set(entity_id, [pos_x, pos_y, radius]);
            }
            GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id, alive }) => {
                if !host.life_has_pending_death(entity_id) {
                    let current_tick = host.tick_handler_get_current_tick();
                    let death_tick = if alive { None } else { Some(current_tick) };
                    host.life_set_alive(entity_id, alive, death_tick);
                }
            }
            GraphwarEvent::LifeQueuedDeath(ge::LifeQueuedDeathEvent { entity_id, tick }) => {
                host.life_set_queued_death(entity_id, tick);
            }
            GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent { game_name }) => {
                host.gsm_set_name(game_name);
            }
            GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state }) => {
                host.gsm_set_state(game_state);
            }
            GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id }) => {
                host.gsm_report_fired_function(soldier_id);
            }
            GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent { owner_id, function, corrected_function }) => {
                host.function_set(owner_id, &function, corrected_function.as_deref());
            }
            GraphwarEvent::FunctionActive(ge::FunctionActiveEvent { owner_id, active_tick }) => {
                host.function_set_active_tick(owner_id, Some(active_tick));
            }
            GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent { owner_id, start_x, start_y, end_x }) => {
                return Self::handle_function_points_event(owner_id, start_x, start_y, end_x, host);
            }
            GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}) => {
                host.obstacle_clear();
            }
            GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x, pos_y, radius }) => {
                host.obstacle_add(pos_x, pos_y, radius);
            }
            GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent { pos_x, pos_y, radius }) => {
                if host.obstacle_has_queued_destruction(pos_x, pos_y, radius) {
                    return false;
                }
                host.obstacle_destroy(pos_x, pos_y, radius);
            }
            GraphwarEvent::QueueDestroyObstacle(ge::QueueDestroyObstacleEvent {
                pos_x,
                pos_y,
                radius,
                tick,
            }) => {
                host.obstacle_queue_destroy(pos_x, pos_y, radius, tick);
            }
            GraphwarEvent::TurnInfo(ge::TurnInfoEvent { player_id, soldier_id }) => {
                host.turn_set(player_id, soldier_id);
            }
            GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
                effect_id,
                pos_x,
                pos_y,
                effect_type,
                start_tick,
            }) => {
                host.effect_add(effect_id, (pos_x, pos_y), effect_type, start_tick);
            }
            GraphwarEvent::AxisModeInfo(ge::AxisModeInfoEvent { axis_mode }) => {
                host.mode_set_axis(axis_mode);
            }
            GraphwarEvent::FunctionModeInfo(ge::FunctionModeInfoEvent { function_mode }) => {
                host.mode_set_function(function_mode);
            }
            GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent { turn_mode }) => {
                host.turn_set_mode(turn_mode);
            }
            GraphwarEvent::TimeModeInfo(ge::TimeModeInfoEvent { time_mode }) => {
                host.mode_set_time(time_mode);
            }
            GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent { end_of_turn_tick, time_mode }) => {
                let tick = if time_mode == TimeMode::TimerInf { None } else { Some(end_of_turn_tick) };
                host.turn_set_end_of_turn_tick(tick);
            }
            GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent { entity_id, graphics_str }) => {
                host.graphics_set_skin(entity_id, graphics_str);
            }
            GraphwarEvent::FaceGraphicsInfo(ge::FaceGraphicsInfoEvent { entity_id, graphics_str }) => {
                host.graphics_set_face(entity_id, graphics_str);
            }
            GraphwarEvent::HatGraphicsInfo(ge::HatGraphicsInfoEvent { entity_id, graphics_str }) => {
                host.graphics_set_hat(entity_id, graphics_str);
            }
            GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent { entity_id, effect_type }) => {
                host.entity_effect_set(entity_id, effect_type);
            }
            GraphwarEvent::TurnLimitInfo(ge::TurnLimitInfoEvent { turn_limit }) => {
                host.gsm_set_turn_limit(turn_limit);
            }
            GraphwarEvent::TurnCountInfo(ge::TurnCountInfoEvent { turn_count }) => {
                host.gsm_set_turn_count(turn_count);
            }
            GraphwarEvent::NameInfo(ge::NameInfoEvent { entity_id, name }) => {
                host.name_set(entity_id, name);
            }
            GraphwarEvent::ColorInfo(ge::ColorInfoEvent { entity_id, color }) => {
                host.color_set(entity_id, color);
            }
            GraphwarEvent::RankInfo(ge::RankInfoEvent { entity_id, rank }) => {
                host.rank_set(entity_id, rank);
            }
            GraphwarEvent::LockInfo(ge::LockInfoEvent { lock }) => {
                host.gsm_set_lock(lock);
            }
            message @ GraphwarEvent::ChatMessage(_) => host.push_event(message),
            other => {
                host.log_unhandled_event(other.event());
            }
        }
        true
    }

    /// 〔观测〕macOS 四版双架构的两个 retain 闭包同属此方法。
    /// Linux 0x3e2d5a / 0x3e44aa 交换端点引用后调用同一个 0x3cae50。
    /// bool 仅供分派适配层报告是否写入。两次查询在缺少函数时也都执行。
    fn handle_function_points_event<H: ServerRemoteHost>(
        owner_id: u32,
        start_x: f64,
        start_y: f64,
        end_x: f64,
        host: &mut H,
    ) -> bool {
        let function = host.function_get(owner_id);
        let team = host.team_get(owner_id);
        let (Some(function), Some(team)) = (function, team) else {
            return false;
        };
        let mode = host.mode_get_function();
        let mut points =
            host.calculate_function(&function, team, mode, start_x, start_y, FUNCTION_POINTS_STEP);
        match team {
            GraphwarTeam::Team1 => points.retain(|&(x, _)| start_x <= x && x <= end_x),
            GraphwarTeam::Team2 => points.retain(|&(x, _)| end_x <= x && x <= start_x),
        }
        host.function_set_points(owner_id, points);
        true
    }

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
    /// 9. `FunctionsCalculated`(38)：交给 `GSM::set_function_calculated`，仅当 `game_state == GameState::SynchronizingResults` 时对
    ///    `sync_waiting` 执行 `Vec::retain(|&c| c != connection_id)`，若结果为空（含原本即空）则立即调
    ///    `GSM::execute_results()`；
    /// 10. `ChatMessageRequest`(70)：不查 `PlayerManager`，直接比对 `entity_id == 发送方连接号`，不符则打
    ///     `incorrect id` 日志，相符则推入 `ChatMessage{entity_id: connection_id, message}`。
    ///
    /// Linux 0x45b480 和 0x45b4fd 均传入连接号、完整事件、当前流与连接管理器
    /// +104 / +112 的两个引用。直接写回不占用队列，流与容器引用只在本次调用有效。
    pub fn handle_client_remote_event<S: std::io::Write>(
        connection_id: u32,
        event: GraphwarEvent,
        stream: &mut crate::graphwar_stream_buffer::GraphwarStreamBuffer<S>,
        event_queue: &Rc<RefCell<crate::graphwar_event_queue::GraphwarEventQueue>>,
        modules: &Weak<RefCell<GraphwarModuleContainer>>,
    ) {
        let mut host = StreamRequest { stream, event_queue, modules };
        Self::dispatch_client_request(connection_id, event, &mut host);
    }

    /// 同一张分派表也用于隔离管理器的单臂对拍。
    pub fn dispatch_client_request<H: ClientRemoteHost>(
        connection_id: u32,
        event: GraphwarEvent,
        host: &mut H,
    ) {
        match event {
            GraphwarEvent::TickRequest(ge::TickRequestEvent {}) => {
                let current_tick = host.tick_handler_get_current_tick();
                host.stream_write_tick_reply(current_tick);
            }
            GraphwarEvent::NewConnectionRequest(ge::NewConnectionRequestEvent {
                major_version,
                minor_version: _,
            }) => {
                if major_version != REQUIRED_MAJOR_VERSION {
                    host.log_diagnostic(ClientRemoteLog::IncompatibleVersion);
                    host.push_event(GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                        connection_id,
                        reason: Some(REASON_INCOMPATIBLE_VERSION.to_string()),
                    }));
                } else if host.ban_list_is_connection_banned(connection_id) {
                    host.push_event(GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                        connection_id,
                        reason: Some(REASON_KICKED.to_string()),
                    }));
                } else {
                    host.push_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id }));
                }
            }
            GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent { connection_id: _, reason: _ }) => {
                host.push_event(GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                    connection_id,
                    reason: None,
                }));
            }
            GraphwarEvent::NewPlayerRequest(ge::NewPlayerRequestEvent { connection_id: requested_id }) => {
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
            GraphwarEvent::NewBotRequest(ge::NewBotRequestEvent { connection_id: requested_id, level }) => {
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
                        host.push_event(GraphwarEvent::BotAdded(ge::BotAddedEvent {
                            connection_id,
                            player_id,
                            level,
                        }));
                    }
                }
            }
            GraphwarEvent::ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id }) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_change_team(player_id);
                }
            }
            GraphwarEvent::RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id }) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_remove_player(player_id);
                }
            }
            GraphwarEvent::AddSoldierRequest(ge::AddSoldierRequestEvent { player_id }) => {
                if host.is_leader(connection_id) && host.gsm_get_state() == GameState::Setup {
                    host.gsm_add_soldier_to_player(player_id);
                }
            }
            GraphwarEvent::RemoveSoldierRequest(ge::RemoveSoldierRequestEvent { player_id }) => {
                if host.is_leader(connection_id) && host.gsm_get_state() == GameState::Setup {
                    host.gsm_remove_soldier_from_player(player_id);
                }
            }
            GraphwarEvent::AxisModeChangeRequest(ge::AxisModeChangeRequestEvent {}) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_axis_mode_change();
                }
            }
            GraphwarEvent::FunctionModeChangeRequest(ge::FunctionModeChangeRequestEvent {}) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_function_mode_change();
                }
            }
            GraphwarEvent::TurnModeChangeRequest(ge::TurnModeChangeRequestEvent {}) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_turn_mode_change();
                }
            }
            GraphwarEvent::TimeModeChangeRequest(ge::TimeModeChangeRequestEvent {}) => {
                if host.is_leader(connection_id) {
                    host.gsm_request_time_mode_change();
                }
            }
            GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent { game_name }) => {
                if host.is_leader(connection_id) {
                    host.gsm_set_name(truncate_game_name(&game_name));
                }
            }
            GraphwarEvent::GameStartRequest(ge::GameStartRequestEvent {}) => {
                if host.is_leader(connection_id) && host.gsm_get_state() == GameState::Setup {
                    host.gsm_setup_and_start_game();
                }
            }
            GraphwarEvent::FunctionFireRequest(ge::FunctionFireRequestEvent { player_id }) => {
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
            GraphwarEvent::FunctionUpdateRequest(ge::FunctionUpdateRequestEvent { player_id, function }) => {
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
            GraphwarEvent::FunctionsCalculated(ge::FunctionsCalculatedEvent {}) => {
                host.gsm_set_function_calculated(connection_id);
            }
            GraphwarEvent::SkinGraphicsRequest(ge::SkinGraphicsRequestEvent { entity_id, graphics_str }) => {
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
            GraphwarEvent::FaceGraphicsRequest(ge::FaceGraphicsRequestEvent { entity_id, graphics_str }) => {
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
            GraphwarEvent::HatGraphicsRequest(ge::HatGraphicsRequestEvent { entity_id, graphics_str }) => {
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
            GraphwarEvent::NameRequest(ge::NameRequestEvent { entity_id, name }) => {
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
            GraphwarEvent::RankRequest(ge::RankRequestEvent { entity_id, rank }) => {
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
            GraphwarEvent::LockRequest(ge::LockRequestEvent { lock }) => {
                if host.is_leader(connection_id) {
                    host.gsm_set_lock(lock);
                }
            }
            GraphwarEvent::ChatMessageRequest(ge::ChatMessageRequestEvent { entity_id, message }) => {
                if entity_id != connection_id {
                    host.log_diagnostic(ClientRemoteLog::IncorrectId {
                        event: Event::ChatMessageRequest,
                        connection_id,
                        requested_id: entity_id,
                    });
                } else {
                    host.push_event(GraphwarEvent::ChatMessage(ge::ChatMessageEvent {
                        entity_id: connection_id,
                        message,
                    }));
                }
            }
            other => {
                host.log_diagnostic(ClientRemoteLog::UnhandledEvent { event: other.event() });
            }
        }
    }
}

/// `handle_client_remote_event` 跳表中的全部 25 个显式上行事件判别值（按升序）。
///
/// 其余 49 个 `GraphwarEvent` 判别值全部落入诊断默认臂（入口见 `fixtures/remote_dispatch_entries.tsv`，跨端诊断见 §110）。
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
/// 其余 33 个 `GraphwarEvent` 判别值全部落入诊断默认臂（入口见 `fixtures/remote_dispatch_entries.tsv`，跨端诊断见 §110）。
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

impl<H: ServerResponseContext> ServerRemoteHost for H {
    fn push_event(&mut self, event: GraphwarEvent) {
        self.queue().borrow_mut().add_event(event);
    }

    fn log_connection_removed(&mut self, reason: Option<&str>) {
        self.report(ServerRemoteLog::ConnectionRemoved(reason));
    }

    fn log_unhandled_event(&mut self, event: Event) {
        self.report(ServerRemoteLog::UnhandledEvent(event));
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
        self.game_state_manager().borrow_mut().set_state(state);
    }

    fn gsm_set_disconnection_reason(&mut self, reason: Option<String>) {
        self.game_state_manager()
            .borrow_mut()
            .set_disconnect_reason(reason);
    }

    fn gsm_set_name(&mut self, name: String) {
        self.game_state_manager().borrow_mut().set_name(&name);
    }

    fn gsm_report_fired_function(&mut self, soldier_id: u32) {
        self.game_state_manager()
            .borrow_mut()
            .report_fired_function(soldier_id);
    }

    fn gsm_set_turn_limit(&mut self, turn_limit: Option<u32>) {
        self.game_state_manager()
            .borrow_mut()
            .set_turn_limit(turn_limit);
    }

    fn gsm_set_turn_count(&mut self, turn_count: u32) {
        self.game_state_manager()
            .borrow_mut()
            .set_turn_count(turn_count);
    }

    fn gsm_set_lock(&mut self, lock: bool) {
        self.game_state_manager().borrow_mut().set_lock(lock);
    }

    fn computer_player_add(
        &mut self,
        player_id: u32,
        level: u32,
        elite_count: u32,
        per_slot_individuals: u32,
        limit: u32,
    ) {
        use crate::graphwar_computer_player_manager::{ComputerPlayers, NewBot};
        let bots = self.get_module::<ComputerPlayers>();
        match self.bot_name_index() {
            Some(word) => bots.borrow_mut().add_with_name_word(
                NewBot::with_params(player_id, level, elite_count, per_slot_individuals, limit),
                word,
            ),
            None => bots.borrow_mut().add_computer_player(
                player_id, level, elite_count, per_slot_individuals, limit,
            ),
        }
    }

    fn player_add(&mut self, player_id: u32, connection_id: u32) {
        let pm = self.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
        pm.borrow_mut().add_player(player_id, connection_id);
    }

    fn soldier_add(&mut self, soldier_id: u32, player_id: u32) {
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        sm.borrow_mut().add_soldier(soldier_id, player_id);
    }

    fn target_add(&mut self, target_id: u32) {
        let tm = self.get_module::<crate::graphwar_target_manager::GraphwarTargetManager>();
        tm.borrow_mut().add_target(target_id);
    }

    fn team_add(&mut self, entity_id: u32, team: GraphwarTeam) {
        self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>()
            .borrow_mut().add_to_team(entity_id, team);
    }

    fn team_remove(&mut self, entity_id: u32) {
        self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>()
            .borrow_mut().remove_from_team(entity_id);
    }

    fn team_get(&mut self, entity_id: u32) -> Option<GraphwarTeam> {
        let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
        let team = tm.borrow().get_team(entity_id);
        team
    }

    fn plane_pos_set(&mut self, entity_id: u32, pos: [f64; 3]) {
        let pm = self.get_module::<crate::graphwar_plane_pos_manager::GraphwarPlanePosManager>();
        pm.borrow().set_position(entity_id, pos.into());
    }

    fn life_has_pending_death(&mut self, entity_id: u32) -> bool {
        let lm = self.get_module::<crate::graphwar_life_manager::LifeState>();
        let queued = lm.borrow().has_pending_entity(entity_id);
        queued
    }

    fn life_set_alive(&mut self, entity_id: u32, alive: bool, death_tick: Option<u32>) {
        self.get_module::<crate::graphwar_life_manager::LifeState>()
            .borrow_mut().set_alive(entity_id, alive, death_tick);
    }

    fn life_set_queued_death(&mut self, entity_id: u32, tick: u32) {
        self.get_module::<crate::graphwar_life_manager::LifeState>()
            .borrow_mut().set_queued_death(entity_id, tick);
    }

    fn function_set(&mut self, owner_id: u32, function: &str, corrected_function: Option<&str>) {
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        fm.borrow_mut()
            .set_function(owner_id, function, corrected_function);
    }

    fn function_get(&mut self, owner_id: u32) -> Option<crate::math_function::MathFunction> {
        let fm = self.get_module::<crate::graphwar_function_manager::GraphwarFunctionManager>();
        let function = fm.borrow().get_function(owner_id);
        function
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
        self.get_module::<crate::graphwar_obstacle_manager::GraphwarObstacleManager>()
            .borrow().clear_obstacles();
    }

    fn obstacle_add(&mut self, pos_x: f64, pos_y: f64, radius: f64) {
        self.get_module::<crate::graphwar_obstacle_manager::GraphwarObstacleManager>()
            .borrow().add_obstacle([pos_x, pos_y], radius);
    }

    fn obstacle_has_queued_destruction(&mut self, pos_x: f64, pos_y: f64, radius: f64) -> bool {
        self.get_module::<crate::graphwar_obstacle_manager::GraphwarObstacleManager>()
            .borrow().is_destruction_queued([pos_x, pos_y], radius)
    }

    fn obstacle_destroy(&mut self, pos_x: f64, pos_y: f64, radius: f64) {
        self.get_module::<crate::graphwar_obstacle_manager::GraphwarObstacleManager>()
            .borrow().destroy_obstacle([pos_x, pos_y], radius);
    }

    fn obstacle_queue_destroy(&mut self, pos_x: f64, pos_y: f64, radius: f64, tick: u32) {
        self.get_module::<crate::graphwar_obstacle_manager::GraphwarObstacleManager>()
            .borrow_mut().queue_destroy_obstacle([pos_x, pos_y], radius, tick);
    }

    fn turn_set(&mut self, player_id: u32, soldier_id: u32) {
        self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>()
            .borrow_mut().set_turn(player_id, soldier_id);
    }

    fn turn_set_mode(&mut self, mode: TurnMode) {
        self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>()
            .borrow_mut().set_turn_mode(mode);
    }

    fn turn_set_end_of_turn_tick(&mut self, end_of_turn_tick: Option<u32>) {
        self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>()
            .borrow_mut().set_end_of_turn_tick(
                u32::from(end_of_turn_tick.is_some()), end_of_turn_tick.unwrap_or(0),
            );
    }

    fn effect_add(
        &mut self,
        effect_id: u32,
        pos: (f64, f64),
        effect_type: EffectType,
        start_tick: u32,
    ) {
        let em = self.get_module::<crate::graphwar_effect_manager::GraphwarEffectManager>();
        em.borrow_mut().add_effect(effect_id, pos, effect_type, start_tick);
    }

    fn mode_set_axis(&mut self, mode: AxisMode) {
        self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>()
            .borrow_mut().set_axis_mode(mode);
    }

    fn mode_set_function(&mut self, mode: FunctionMode) {
        self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>()
            .borrow_mut().set_function_mode(mode);
    }

    fn mode_get_function(&mut self) -> FunctionMode {
        let mm = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        let mode = mm.borrow().get_function_mode();
        mode
    }

    fn mode_set_time(&mut self, mode: TimeMode) {
        self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>()
            .borrow_mut().set_time_mode(mode);
    }

    fn graphics_set_skin(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        gm.borrow_mut().set_skin_graphics(entity_id, graphics_str);
    }

    fn graphics_set_face(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        gm.borrow_mut().set_face_graphics(entity_id, graphics_str);
    }

    fn graphics_set_hat(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        gm.borrow_mut().set_hat_graphics(entity_id, graphics_str);
    }

    fn entity_effect_set(&mut self, entity_id: u32, effect_type: EffectType) {
        let eem =
            self.get_module::<crate::graphwar_entity_effect_manager::GraphwarEntityEffectManager>();
        eem.borrow_mut().set_entity_effect(entity_id, effect_type);
    }

    fn name_set(&mut self, entity_id: u32, name: String) {
        let nm = self.get_module::<crate::graphwar_name_manager::GraphwarNameManager>();
        nm.borrow_mut().set_name(entity_id, name);
    }

    fn color_set(&mut self, entity_id: u32, color: GraphwarColor) {
        let cm = self.get_module::<crate::graphwar_color_manager::GraphwarColorManager>();
        cm.borrow_mut().set_color(entity_id, color);
    }

    fn rank_set(&mut self, entity_id: u32, rank: Option<u32>) {
        use crate::graphwar_rank_manager::GraphwarRankManager;

        let rm = self.get_module::<GraphwarRankManager>();
        rm.borrow_mut().set_rank(entity_id, rank);
    }
}

// ---------------------------------------------------------------------------
// 4.9 客户端 → 服务端上行远端事件类型、宿主 trait 与容器接线
// ---------------------------------------------------------------------------

/// 下行 `0x3e3a9e`、`0x3e42f7` 的两个 _print 调用。见 tools/remote_output_oracle.py。
pub enum ServerRemoteLog<'a> {
    ConnectionRemoved(Option<&'a str>),
    UnhandledEvent(Event),
}

impl ServerRemoteLog<'_> {
    pub fn format_line(&self, utc: &str) -> String {
        let prefix = format!("[{utc}] src/graphwar_remote_event_handler.rs");
        match self {
            Self::ConnectionRemoved(reason) => format!("{prefix}:465 - {reason:?}"),
            Self::UnhandledEvent(event) => format!(
                r#"{prefix}:129 - Server event handler can't handle event "Discriminant({})"."#,
                event.wire_tag(),
            ),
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
    /// 0x3dee00 的 _print 模板。155 行没有消息参数，默认臂输出判别值的 Debug。
    /// Linux 实际格式化的字节见 tools/server_tick_oracle.py。
    pub fn format_line(&self, utc: &str) -> String {
        let prefix = format!("[{utc}] src/graphwar_remote_event_handler.rs:{}", self.source_line());
        match self {
            Self::IncompatibleVersion => prefix,
            Self::UnhandledEvent { event } => format!(
                r#"{prefix} - Client event handler can't handle event "Discriminant({})"."#,
                event.wire_tag(),
            ),
            Self::IncorrectId { connection_id, requested_id, .. } => format!(
                r#"{prefix} - Client "{connection_id}" sent request with incorrect id "{requested_id}"."#,
            ),
            Self::IncorrectPlayerId { connection_id, player_id, .. } => format!(
                r#"{prefix} - Client "{connection_id}" sent request with incorrect player id "{player_id}"."#,
            ),
        }
    }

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

impl<H: ClientRequestContext> ClientRemoteHost for H {
    fn stream_write_tick_reply(&mut self, current_tick: u32) {
        self.reply(current_tick);
    }

    fn push_event(&mut self, event: GraphwarEvent) {
        if let Some(trace) = self.trace() {
            trace.pushed_client_events.push(event.clone());
        }
        self.queue().borrow_mut().add_event(event);
    }

    fn log_diagnostic(&mut self, log: ClientRemoteLog) {
        if let Some(trace) = self.trace() {
            trace.diagnostics.push(log);
        } else {
            println!("{}", log.format_line(&chrono::Utc::now().to_string()));
        }
    }

    fn is_leader(&mut self, connection_id: u32) -> bool {
        GraphwarRemoteEventHandler::is_leader(self.registry(), connection_id)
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
        let forced_id = self.trace().and_then(|trace| {
            trace.pending_new_player_requests.push(connection_id);
            trace.next_new_player_id.take()
        });
        let state = self.gsm_get_state();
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
                state,
                &mut p,
                &mut t,
                &mut c,
                connection_id,
                forced_id,
                &mut *self.generator().borrow_mut(),
            );
            plan
        };
        plan.map(|plan| plan.player_id)
    }

    fn gsm_add_soldier_to_player(&mut self, player_id: u32) {
        if let Some(trace) = self.trace() {
            trace.pending_add_soldier_requests.push(player_id);
        }
        self.game_state_manager()
            .borrow_mut()
            .add_soldier_to_player(player_id);
    }

    fn gsm_request_change_team(&mut self, player_id: u32) {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let tm = self.get_module::<crate::graphwar_team_manager::GraphwarTeamManager>();
        let cm = self.get_module::<crate::graphwar_color_manager::GraphwarColorManager>();
        let sm = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        let mut g = gsm.borrow_mut();
        let mut c = cm.borrow_mut();
        g.request_change_team(state, &mut tm.borrow_mut(), &mut c, &sm.borrow(), player_id, &mut *self.generator().borrow_mut());
    }

    fn gsm_request_remove_player(&mut self, player_id: u32) {
        let players = self.get_module::<crate::graphwar_player_manager::GraphwarPlayerManager>();
        let state = self.gsm_get_state();
        self.game_state_manager()
            .borrow_mut()
            .request_remove_player(state, &players.borrow(), player_id);
    }

    fn gsm_remove_soldier_from_player(&mut self, player_id: u32) {
        let soldiers = self.get_module::<crate::graphwar_soldier_manager::SoldierTable>();
        self.game_state_manager()
            .borrow_mut()
            .remove_soldier_from_player(&soldiers.borrow(), player_id);
    }

    fn gsm_request_axis_mode_change(&mut self) {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let modes = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        let mut gsm = gsm.borrow_mut();
        gsm.request_axis_mode_change(state, &mut modes.borrow_mut());
    }

    fn gsm_request_function_mode_change(&mut self) {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let modes = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        let mut gsm = gsm.borrow_mut();
        gsm.request_function_mode_change(state, &mut modes.borrow_mut());
    }

    fn gsm_request_turn_mode_change(&mut self) {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let modes = self.get_module::<crate::graphwar_turn_manager::GraphwarTurnManager>();
        let mut gsm = gsm.borrow_mut();
        gsm.request_turn_mode_change(state, &mut modes.borrow_mut());
    }

    fn gsm_request_time_mode_change(&mut self) {
        let state = self.gsm_get_state();
        let gsm = self.get_module::<crate::game::GraphwarGameStateManager>();
        let modes = self.get_module::<crate::graphwar_mode_manager::GraphwarModeManager>();
        let mut gsm = gsm.borrow_mut();
        gsm.request_time_mode_change(state, &mut modes.borrow_mut());
    }

    fn gsm_set_name(&mut self, game_name: String) {
        self.game_state_manager().borrow_mut().set_name(&game_name);
    }

    fn gsm_setup_and_start_game(&mut self) {
        let manager = self.game_state_manager();
        let ok = if self.trace().is_none_or(|trace| trace.live_lifecycle) {
            manager
                .borrow_mut()
                .setup_and_start_game(&mut self.generator().borrow_mut())
                .is_some()
        } else {
            manager.borrow().can_start()
        };
        if let Some(trace) = self.trace() {
            trace.setup_and_start_results.push(ok);
        }
    }

    fn gsm_request_fire_function(&mut self, player_id: u32) {
        if self
            .game_state_manager()
            .borrow_mut()
            .request_fire_function(player_id)
        {
            if let Some(trace) = self.trace() {
                trace.auto_fire_triggers += 1;
            }
        }
    }

    fn gsm_request_update_function(&mut self, player_id: u32, function: &str) {
        if let Some(trace) = self.trace() {
            trace.pending_function_updates.push((player_id, function.to_string()));
        }
        self.game_state_manager()
            .borrow_mut()
            .request_update_function(player_id, function);
    }

    fn gsm_set_function_calculated(&mut self, connection_id: u32) {
        let plan = self.game_state_manager().borrow_mut().set_function_calculated(connection_id);
        if let Some(trace) = self.trace() {
            trace.execute_results_triggers += usize::from(plan.is_some());
        }
    }

    fn gsm_set_lock(&mut self, lock: bool) {
        self.game_state_manager().borrow_mut().set_lock(lock);
    }

    fn graphics_set_skin(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        gm.borrow_mut().set_skin_graphics(entity_id, graphics_str);
    }

    fn graphics_set_face(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        gm.borrow_mut().set_face_graphics(entity_id, graphics_str);
    }

    fn graphics_set_hat(&mut self, entity_id: u32, graphics_str: String) {
        let gm = self.get_module::<crate::graphwar_graphics_manager::GraphwarGraphicsManager>();
        gm.borrow_mut().set_hat_graphics(entity_id, graphics_str);
    }

    fn name_set(&mut self, entity_id: u32, name: String) {
        let nm = self.get_module::<crate::graphwar_name_manager::GraphwarNameManager>();
        nm.borrow_mut().set_name(entity_id, name);
    }

    fn rank_set(&mut self, entity_id: u32, rank: Option<u32>) {
        use crate::graphwar_rank_manager::GraphwarRankManager;

        let rm = self.get_module::<GraphwarRankManager>();
        rm.borrow_mut().set_rank(entity_id, rank);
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
// 违反 `AGENTS.md` §1.4「文件名就是证据」。T36 审计（`docs/06-verification.md` (6-86.4)）把这列为第 ④ 处。
//
// 演示入口保留解析过的借用字段及调用记录。连接、函数、障碍消息在此处
// 转成 GraphwarEvent。该接线只供调试，线上由下行分派直接处理。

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
use std::cell::RefCell;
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
/// 演示入口的诊断记录。原版证据独立取自 ELF。
pub type Calls = Vec<&'static str>;

/// 把一条事件派发给复原出来的 manager，返回**调到的 manager 方法**。
///
/// 内核通道未安装、字段不能转换或被派发器的前置判断拦下时，返回空表。
#[cfg(feature = "gdext-bindings")]
pub fn dispatch(ev: &WireEvent<'_>) -> Calls {
    let Some(bus) = kernel_bus() else {
        return Calls::new();
    };
    let mut calls = Calls::new();
    match *ev {
        WireEvent::NewConnection { connection_id } => {
            if let Ok(connection_id) = u32::try_from(connection_id) {
                dispatch_session(&bus, GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id }));
                calls.push("event_queue::connected_to_server");
            }
        }
        WireEvent::PlayerInfo { player_id, connection_id } => {
            if let (Ok(pid), Ok(cid)) = (u32::try_from(player_id), u32::try_from(connection_id)) {
                if let Some(m) = manager(&bus, |w| w.player_manager()) {
                    m.borrow_mut().add_player(pid, cid);
                    drain(&bus, m.borrow().local_outbox().drain_entries());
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
            let removed = GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: id });
            // 每个 manager 自己都订了 `entity_removed_event`（逐 manager 证据见文件头表）。
            if let Some(slot) = manager(&bus, |w| w.plane_pos_manager()) {
                slot.borrow_mut().handle_entity_removed_event(&removed);
                calls.push("plane_pos_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.name_manager()) {
                m.borrow_mut().handle_entity_removed_event(&removed);
                drain(&bus, m.borrow().local_outbox().drain_entries());
                calls.push("name_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.graphics_manager()) {
                m.borrow_mut().handle_entity_removed_event(&removed);
                drain(&bus, m.borrow().local_outbox().drain_entries());
                calls.push("graphics_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.target_manager()) {
                m.borrow_mut().handle_entity_removed_event(&removed);
                calls.push("target_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.entity_effect_manager()) {
                m.borrow_mut().handle_entity_removed_event(&removed);
                drain(&bus, m.borrow().local_outbox().drain_entries());
                calls.push("entity_effect_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.life_manager()) {
                m.borrow_mut().handle_entity_removed_event(&removed);
                drain(&bus, m.borrow().local_outbox().drain_entries());
                calls.push("life_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.color_manager()) {
                m.borrow_mut().handle_entity_removed_event(&removed);
                drain(&bus, m.borrow().local_outbox().drain_entries());
                calls.push("color_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.team_manager()) {
                m.borrow_mut().handle_entity_removed_event(&removed);
                calls.push("team_manager::handle_entity_removed_event");
            }
            if let Some(m) = manager(&bus, |w| w.turn_manager()) {
                m.borrow_mut().handle_entity_removed_event(i64::from(id));
                drain(&bus, m.borrow_mut().take_local_events());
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
                        m.borrow_mut().set_alive(id, alive, None);
                        drain(&bus, m.borrow().local_outbox().drain_entries());
                        calls.push("life_manager::set_alive");
                    }
                }
            }
        }
        WireEvent::LifeQueuedDeath { entity_id, tick } => {
            if let Ok(id) = u32::try_from(entity_id) {
                if let Some(m) = manager(&bus, |w| w.life_manager()) {
                    m.borrow_mut().set_queued_death(id, tick);
                    drain(&bus, m.borrow().local_outbox().drain_entries());
                    calls.push("life_manager::set_queued_death");
                }
            }
        }
        WireEvent::AddObstacle { x, y, radius } => {
            dispatch_session(&bus, GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x: x, pos_y: y, radius }));
            calls.push("obstacle_manager::add_obstacle");
        }
        WireEvent::ClearObstacles => {
            dispatch_session(&bus, GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {}));
            calls.push("obstacle_manager::clear_obstacles");
        }
        WireEvent::QueueDestroyObstacle { x, y, radius, tick } => {
            if let Ok(tick) = u32::try_from(tick) {
                dispatch_session(&bus, GraphwarEvent::QueueDestroyObstacle(ge::QueueDestroyObstacleEvent {
                    pos_x: x, pos_y: y, radius, tick,
                }));
                calls.push("obstacle_manager::queue_destroy_obstacle");
            }
        }
        WireEvent::DestroyObstacle { x, y, radius } => {
            if dispatch_session(&bus, GraphwarEvent::DestroyObstacle(ge::DestroyObstacleEvent { pos_x: x, pos_y: y, radius })) {
                calls.push("obstacle_manager::destroy_obstacle");
            }
        }
        WireEvent::TurnInfo { player_id, soldier_id } => {
            if let Some(m) = manager(&bus, |w| w.turn_manager()) {
                m.borrow_mut().set_turn(player_id, soldier_id);
                drain(&bus, m.borrow_mut().take_local_events());
                calls.push("turn_manager::set_turn");
            }
        }
        WireEvent::TurnModeInfo { turn_mode } => {
            if let Some(mode) = parse_turn_mode(turn_mode) {
                if let Some(m) = manager(&bus, |w| w.turn_manager()) {
                    m.borrow_mut().set_turn_mode(mode);
                    drain(&bus, m.borrow_mut().take_local_events());
                    calls.push("turn_manager::set_turn_mode");
                }
            }
        }
        WireEvent::AxisModeInfo { axis_mode } => {
            if let Some(mode) = parse_axis_mode(axis_mode) {
                if let Some(m) = manager(&bus, |w| w.mode_manager()) {
                    m.borrow_mut().set_axis_mode(mode);
                    drain(&bus, m.borrow().event_queue.borrow_mut().drain_entries());
                    calls.push("mode_manager::set_axis_mode");
                }
            }
        }
        WireEvent::FunctionModeInfo { function_mode } => {
            if let Some(mode) = parse_function_mode(function_mode) {
                if let Some(m) = manager(&bus, |w| w.mode_manager()) {
                    m.borrow_mut().set_function_mode(mode);
                    drain(&bus, m.borrow().event_queue.borrow_mut().drain_entries());
                    calls.push("mode_manager::set_function_mode");
                }
            }
        }
        WireEvent::TimeModeInfo { time_mode } => {
            if let Some(mode) = parse_time_mode(time_mode) {
                if let Some(m) = manager(&bus, |w| w.mode_manager()) {
                    m.borrow_mut().set_time_mode(mode);
                    drain(&bus, m.borrow().event_queue.borrow_mut().drain_entries());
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
                    m.borrow_mut().set_entity_effect(id, EffectType::Ash);
                    drain(&bus, m.borrow().local_outbox().drain_entries());
                    calls.push("entity_effect_manager::set_entity_effect(Ash)");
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
                    m.borrow_mut().set_entity_effect(id, kind);
                    drain(&bus, m.borrow().local_outbox().drain_entries());
                    calls.push("entity_effect_manager::set_entity_effect");
                }
            }
        }
        WireEvent::NameInfo { entity_id, name } => {
            if let Ok(id) = u32::try_from(entity_id) {
                if let Some(m) = manager(&bus, |w| w.name_manager()) {
                    m.borrow_mut().set_name(id, name.to_owned());
                    drain(&bus, m.borrow().local_outbox().drain_entries());
                    calls.push("name_manager::set_name");
                }
            }
        }
        WireEvent::ColorInfo { entity_id, r, g, b } => {
            if let Ok(id) = u32::try_from(entity_id) {
                if let Some(m) = manager(&bus, |w| w.color_manager()) {
                    m.borrow_mut().set_color(id, GraphwarColor::new(r, g, b));
                    drain(&bus, m.borrow().local_outbox().drain_entries());
                    calls.push("color_manager::set_color");
                }
            }
        }
        WireEvent::FunctionFire { soldier_id } => {
            if let Ok(soldier_id) = u32::try_from(soldier_id) {
                dispatch_session(&bus, GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id }));
                calls.push("game_state_manager::report_fired_function");
            }
        }
        WireEvent::FunctionInfo { owner_id, function, corrected } => {
            if let Ok(owner_id) = u32::try_from(owner_id) {
                dispatch_session(&bus, GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
                    owner_id, function: function.into(), corrected_function: Some(corrected.into()),
                }));
                calls.push("function_manager::set_function");
            }
        }
        WireEvent::FunctionActive { owner_id, active_tick } => {
            if let (Ok(owner_id), Ok(active_tick)) = (u32::try_from(owner_id), u32::try_from(active_tick)) {
                dispatch_session(&bus, GraphwarEvent::FunctionActive(ge::FunctionActiveEvent { owner_id, active_tick }));
                calls.push("function_manager::set_function_active_tick");
            }
        }
        WireEvent::FunctionPoints { owner_id, start_x, start_y, end_x } => {
            if let Ok(owner_id) = u32::try_from(owner_id) {
                if dispatch_session(&bus, GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent { owner_id, start_x, start_y, end_x })) {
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
                    drain(&bus, m.borrow().local_outbox().drain_entries());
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

/// 复用原版的远端分派。只有条件调用的两条需要为兼容层的调用记录读取结果。
#[cfg(feature = "gdext-bindings")]
fn dispatch_session(bus: &Rc<RefCell<KernelBus>>, event: GraphwarEvent) -> bool {
    let bus = bus.borrow();
    let wiring = bus.wiring();
    let mut host = ModuleContainerRemoteHost::new(
        wiring.session_queue(),
        Rc::downgrade(&wiring.container()),
    );
    let called = GraphwarRemoteEventHandler::dispatch_server_response(event, &mut host);
    let queue = bus.queue();
    let mut queue = queue.borrow_mut();
    for entry in wiring.pump_session() {
        queue.add_event(entry);
    }
    called
}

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
fn drain(bus: &Rc<RefCell<KernelBus>>, events: Vec<GraphwarEvent>) {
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
    fn table() -> (Rc<RefCell<GraphwarModuleContainer>>, Rc<RefCell<GraphwarPlayerManager>>) {
        let modules = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let players = Rc::new(RefCell::new(GraphwarPlayerManager::default()));
        modules.borrow_mut().add_module(players.clone());
        (modules, players)
    }

    #[test]
    fn absent_or_borrowed_player_manager_follows_the_original_failure_paths() {
        use std::panic::{catch_unwind, AssertUnwindSafe};
        let empty = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let (modules, players) = table();
        let weak = Rc::downgrade(&modules);
        let held = players.borrow_mut();
        for unavailable in [Weak::new(), Rc::downgrade(&empty), weak.clone()] {
            assert!(catch_unwind(AssertUnwindSafe(|| {
                GraphwarRemoteEventHandler::is_leader(&unavailable, 1)
            }))
            .is_err());
        }
        drop(held);
        let read = players.borrow();
        assert!(!GraphwarRemoteEventHandler::is_leader(&weak, 1));
        drop(read);
        assert!(players.try_borrow_mut().is_ok());
        assert_eq!(Rc::strong_count(&players), 2);
        assert_eq!(Rc::strong_count(&modules), 1);
        drop(modules);
        assert!(
            catch_unwind(AssertUnwindSafe(|| { GraphwarRemoteEventHandler::is_leader(&weak, 1) })).is_err()
        );
    }

    /// 空表：**恒 false** —— 这是原版 `test r14,r14 / setne cl`（x86 `0x3e5a20`）那一条，
    /// arm64 同一条是 `cmp x20,#0` + `ccmp w21,w19,#0,ne` + `cset w0,eq`。
    #[test]
    fn an_empty_player_table_has_no_leader() {
        let (modules, _) = table();
        let weak = Rc::downgrade(&modules);
        for conn in [0u32, 1, 7, u32::MAX] {
            assert!(!GraphwarRemoteEventHandler::is_leader(&weak, conn), "conn = {conn}");
        }
    }

    /// 单人局：那个人就是 leader（`cmovb` 的初值就是第一个命中的槽）。
    #[test]
    fn a_single_player_is_the_leader() {
        let (modules, mgr) = table();
        let weak = Rc::downgrade(&modules);
        mgr.borrow_mut().add_player(233, 7042);
        assert!(GraphwarRemoteEventHandler::is_leader(&weak, 7042));
        assert!(!GraphwarRemoteEventHandler::is_leader(&weak, 7041));
        assert!(!GraphwarRemoteEventHandler::is_leader(&weak, 7043));
        let _ = mgr.borrow_mut().take_outbox();
    }

    /// 多人局：**只有连接 id 最小的那个是 leader**（`0x3e59dd cmovb` 的取小）。
    ///
    /// 注意入参是 **connection_id（表的 value）**，不是 player_id（表的 key）：
    /// 桶里取的是第 2 个 u32（x86 `[r8-4]`），而表的 (key,value) 次序已在
    /// `src/graphwar_player_manager.rs` 复原为 `(player_id, connection_id)`。
    #[test]
    fn only_the_smallest_connection_id_is_the_leader() {
        let (modules, mgr) = table();
        let weak = Rc::downgrade(&modules);
        mgr.borrow_mut().add_player(233, 704); // player 233 → conn 704
        mgr.borrow_mut().add_player(11, 5);
        mgr.borrow_mut().add_player(7, 900);
        let _ = mgr.borrow_mut().take_outbox();
        // 最小值 5 那条
        assert!(GraphwarRemoteEventHandler::is_leader(&weak, 5));
        // 其它连接都不是（即使是别的玩家自己的 connection_id）
        for conn in [704u32, 900, 4, 6, 901] {
            assert!(!GraphwarRemoteEventHandler::is_leader(&weak, conn), "conn = {conn}");
        }
        // 反面对照：把 player_id 当入参也不行（704 是 conn 但也可能是别人的 player id 量级）
        mgr.borrow_mut().add_player(704, 3); // 现在最小 conn = 3
        let _ = mgr.borrow_mut().take_outbox();
        assert!(GraphwarRemoteEventHandler::is_leader(&weak, 3));
        assert!(!GraphwarRemoteEventHandler::is_leader(&weak, 5), "被 3 顶掉了");
        assert!(!GraphwarRemoteEventHandler::is_leader(&weak, 704), "704 是 player id 不是最小 conn");
    }

    /// 与 `Match::request_remove_player` 里那段 min 扫描**同一语义**（交叉对照）。
    ///
    /// T111 落 `0x475590` 时的注释写着"最小值 = leader"，但当时 `is_leader` 只有登记、
    /// 没有函数体 ⇒ 那条只能算"同源推断"。本轮两条都在，可以真的对一次：
    /// 同表同连接 id 下，`is_leader` 为真 ⟺ `request_remove_player` **不发**那条 72。
    #[test]
    fn agrees_with_request_remove_player_min_scan() {
        use crate::events::Event;
        use crate::game::GraphwarGameStateManager;
        use crate::turnstate::GameState;
        let (modules, mgr) = table();
        let weak = Rc::downgrade(&modules);
        mgr.borrow_mut().add_player(1, 10); // player 1 → conn 10
        mgr.borrow_mut().add_player(2, 20);
        mgr.borrow_mut().add_player(3, 30);
        let _ = mgr.borrow_mut().take_outbox();
        let min_conn = *mgr.borrow().players.values().min().unwrap();
        assert_eq!(min_conn, 10, "最小值 10 落在连接 10 上");

        // leader 那一方：is_leader 真 ⇒ request_remove_player **不发** 72
        assert!(GraphwarRemoteEventHandler::is_leader(&weak, 10));
        let mut m = GraphwarGameStateManager::default();
        let req = m.request_remove_player(GameState::Setup, &mgr.borrow(), 1);
        assert!(req.ban.is_none(), "leader 不该被踢");
        assert_eq!(req.events, vec![Event::EntityRemoved], "但 14 照发（无条件）");

        // 非 leader：is_leader 假 ⇒ request_remove_player 发 72 且载荷 = (自己的 conn, 最小 conn)
        assert!(!GraphwarRemoteEventHandler::is_leader(&weak, 20));
        let mut m2 = GraphwarGameStateManager::default();
        let req2 = m2.request_remove_player(GameState::Setup, &mgr.borrow(), 2);
        assert_eq!(req2.ban, Some((20, 10)));
        assert_eq!(req2.events, vec![Event::BanConnectionRequest, Event::EntityRemoved]);
    }
}
